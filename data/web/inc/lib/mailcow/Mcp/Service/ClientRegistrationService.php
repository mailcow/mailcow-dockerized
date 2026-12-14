<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\RegistrationError;
use Mailcow\Mcp\Repository\McpClientRepository;

/**
 * Dynamic client registration (RFC 7591) for MCP clients, the way MCP hosts such as claude.ai connect
 * to an MCP server they have never seen before.
 *
 * The endpoint is public by design: a registered client gets nothing until a mailbox user logs in and
 * permits it on the consent page. To keep the table small, clients that never got a token are deleted
 * after UNUSED_HOURS, and the number of clients is capped ($maxClients).
 *
 * Rules: response type `code` only, grant types authorization code + refresh token, scope `profile`,
 * PKCE S256 is enforced on the authorize request (PkceAuthorizeController). Redirect URIs: https, http only
 * to loopback hosts (native apps, RFC 8252) and private-use schemes (e.g. cursor://), never dangerous ones.
 */
class ClientRegistrationService
{
    public const UNUSED_HOURS = 24;
    private const MAX_REDIRECT_URIS = 10;
    /** `oauth_clients`.`redirect_uri` is VARCHAR(2000), the URIs are stored space separated */
    private const MAX_REDIRECT_LENGTH = 2000;
    private const BLOCKED_SCHEMES = ['javascript', 'data', 'file', 'vbscript', 'about', 'blob', 'ftp', 'ws', 'wss'];
    private const LOOPBACK_HOSTS = ['localhost', '127.0.0.1', '[::1]', '::1'];

    public function __construct(private McpClientRepository $repo, private int $maxClients = 1000)
    {
    }

    /**
     * Registers a client from its RFC 7591 metadata.
     *
     * @throws RegistrationError invalid_redirect_uri, invalid_client_metadata
     */
    public function register(array $metadata): McpClient
    {
        $client = new McpClient();
        $client->redirectUris = $this->redirectUris($metadata['redirect_uris'] ?? null);
        $client->tokenEndpointAuthMethod = $this->authMethod($metadata['token_endpoint_auth_method'] ?? null);
        $this->checkGrantTypes($metadata['grant_types'] ?? null);
        $this->checkResponseTypes($metadata['response_types'] ?? null);
        $client->clientName = $this->text($metadata['client_name'] ?? null, 255) ?? 'MCP client';
        $client->clientUri = $this->clientUri($metadata['client_uri'] ?? null);

        $this->repo->deleteUnused(self::UNUSED_HOURS);
        if ($this->repo->count() >= $this->maxClients) {
            throw new RegistrationError('invalid_client_metadata', 'The server does not accept new clients at the moment');
        }
        $client->clientId = 'mcp-' . bin2hex(random_bytes(12));
        $client->clientSecret = ($client->tokenEndpointAuthMethod === McpClient::AUTH_NONE) ? null : bin2hex(random_bytes(24));
        $this->repo->insert($client);
        return $client;
    }

    /** Client data for the consent page; null when the client is no MCP client */
    public function describe(string $clientId): ?McpClient
    {
        return $this->repo->find($clientId);
    }

    public function isMcpClient(string $clientId): bool
    {
        return $this->repo->isMcpClient($clientId);
    }

    /** @return string[] */
    private function redirectUris(mixed $uris): array
    {
        if (!is_array($uris) || $uris === [] || !array_is_list($uris) || count($uris) > self::MAX_REDIRECT_URIS) {
            throw new RegistrationError('invalid_redirect_uri', 'redirect_uris must be a list of 1 to ' . self::MAX_REDIRECT_URIS . ' URIs');
        }
        $valid = [];
        foreach ($uris as $uri) {
            if (!is_string($uri) || !self::isValidRedirectUri($uri)) {
                throw new RegistrationError('invalid_redirect_uri', 'Invalid redirect URI: ' . (is_string($uri) ? mb_substr($uri, 0, 200) : gettype($uri)));
            }
            $valid[] = $uri;
        }
        $valid = array_values(array_unique($valid));
        if (strlen(implode(' ', $valid)) > self::MAX_REDIRECT_LENGTH) {
            throw new RegistrationError('invalid_redirect_uri', 'The redirect URIs are too long');
        }
        return $valid;
    }

    public static function isValidRedirectUri(string $uri): bool
    {
        // No whitespace (the URIs are stored space separated), no control characters, no fragment (RFC 6749 3.1.2)
        if ($uri === '' || preg_match('/[\s\x00-\x1f\x7f]/', $uri) || str_contains($uri, '#')) {
            return false;
        }
        $parts = parse_url($uri);
        if ($parts === false || !isset($parts['scheme'])) {
            return false;
        }
        $scheme = strtolower($parts['scheme']);
        if (!preg_match('/^[a-z][a-z0-9+.-]*$/', $scheme) || in_array($scheme, self::BLOCKED_SCHEMES, true)) {
            return false;
        }
        $host = strtolower((string)($parts['host'] ?? ''));
        if ($scheme === 'https') {
            return $host !== '' && !isset($parts['user']) && !isset($parts['pass']);
        }
        if ($scheme === 'http') {
            return in_array($host, self::LOOPBACK_HOSTS, true);
        }
        // Private-use URI scheme of a native app (RFC 8252 7.1), e.g. cursor://anysphere.cursor-retrieval/oauth
        return true;
    }

    private function authMethod(mixed $method): string
    {
        $method ??= McpClient::AUTH_BASIC;
        if (!in_array($method, [McpClient::AUTH_NONE, McpClient::AUTH_BASIC, McpClient::AUTH_POST], true)) {
            throw new RegistrationError('invalid_client_metadata', 'Unsupported token_endpoint_auth_method');
        }
        return $method;
    }

    private function checkGrantTypes(mixed $types): void
    {
        if ($types === null) {
            return;
        }
        if (!is_array($types) || $types === [] || count(array_filter($types, 'is_string')) !== count($types)
            || array_diff($types, ['authorization_code', 'refresh_token']) !== []
            || !in_array('authorization_code', $types, true)) {
            throw new RegistrationError('invalid_client_metadata', 'Supported grant_types: authorization_code, refresh_token');
        }
    }

    private function checkResponseTypes(mixed $types): void
    {
        if ($types !== null && $types !== ['code']) {
            throw new RegistrationError('invalid_client_metadata', 'Supported response_types: code');
        }
    }

    private function clientUri(mixed $uri): ?string
    {
        $uri = $this->text($uri, 2000);
        if ($uri === null) {
            return null;
        }
        $scheme = strtolower((string)parse_url($uri, PHP_URL_SCHEME));
        return in_array($scheme, ['https', 'http'], true) ? $uri : null;
    }

    /** Printable text, trimmed and cut to $max characters; null when empty or no string */
    private function text(mixed $value, int $max): ?string
    {
        if (!is_string($value)) {
            return null;
        }
        $value = trim((string)preg_replace('/[\x00-\x1f\x7f]+/u', ' ', $value));
        return $value === '' ? null : mb_substr($value, 0, $max);
    }
}
