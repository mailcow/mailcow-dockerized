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
 * permits it on the consent page. To keep the table small, clients nobody connected are deleted
 * after UNUSED_HOURS (connected ones stay until an admin deletes them), one network may hold
 * MAX_UNUSED_PER_NETWORK of them, and their number is capped ($maxClients).
 *
 * Rules: response type `code` only, grant types authorization code + refresh token, scope `profile`,
 * PKCE S256 is enforced on the authorize request (PkceAuthorizeController). Redirect URIs: https, http only
 * to loopback hosts (native apps, RFC 8252) and private-use schemes (e.g. cursor://), never dangerous ones.
 */
class ClientRegistrationService
{
    public const UNUSED_HOURS = 1;
    /** Unused clients one IPv4 address or IPv6 /64 may have registered within UNUSED_HOURS */
    public const MAX_UNUSED_PER_NETWORK = 10;
    /** Unused clients of one IPv4 /24 or IPv6 /48 (a single site has 65536 /64s) */
    public const MAX_UNUSED_PER_BLOCK = 30;
    private const MAX_REDIRECT_URIS = 10;
    /** `oauth_clients`.`redirect_uri` is VARCHAR(2000), the URIs are stored space separated */
    private const MAX_REDIRECT_LENGTH = 2000;
    private const BLOCKED_SCHEMES = ['javascript', 'data', 'file', 'vbscript', 'about', 'blob', 'ftp', 'ws', 'wss'];
    private const LOOPBACK_HOSTS = ['localhost', '127.0.0.1', '[::1]', '::1'];

    /**
     * @param string[]|null $allowedRedirectHosts MCP_ALLOWED_REDIRECT_HOSTS: where agents may return to, null for anywhere
     */
    public function __construct(private McpClientRepository $repo, private int $maxClients = 1000,
                                private ?array $allowedRedirectHosts = null)
    {
    }

    /**
     * MCP_ALLOWED_REDIRECT_HOSTS (mailcow.conf): where agents may return to, as the consent page shows it - a host
     * (and port) for https, scheme://host or scheme: for other schemes; "localhost" stands for http to a loopback
     * address on any port. Separated by commas or spaces; null (unset or empty) allows every valid redirect URI.
     *
     * @return string[]|null
     */
    public static function allowedRedirectHostsFromEnv(array $env): ?array
    {
        $hosts = [];
        foreach (preg_split('/[\s,;]+/', strtolower((string)($env['MCP_ALLOWED_REDIRECT_HOSTS'] ?? ''))) ?: [] as $entry) {
            $entry = rtrim(preg_replace('#^https://#', '', $entry), '/');
            if ($entry !== '') {
                $hosts[] = $entry;
            }
        }
        return $hosts === [] ? null : array_values(array_unique($hosts));
    }

    /** The redirect URI leads to one of $allowed (see allowedRedirectHostsFromEnv); null allows all */
    public static function isAllowedRedirect(string $uri, ?array $allowed): bool
    {
        if ($allowed === null) {
            return true;
        }
        $target = McpClient::returnsTo($uri);
        // "localhost" stands for http to a loopback address only (native apps, RFC 8252), never https://localhost
        if ($target !== 'localhost' && in_array($target, $allowed, true)) {
            return true;
        }
        $parts = parse_url($uri) ?: [];
        return in_array('localhost', $allowed, true) && strtolower((string)($parts['scheme'] ?? '')) === 'http'
            && in_array(strtolower((string)($parts['host'] ?? '')), self::LOOPBACK_HOSTS, true);
    }

    /** All redirect URIs of the client lead to allowed targets (clients registered before the list was set) */
    public function redirectsAllowed(McpClient $client): bool
    {
        foreach ($client->redirectUris as $uri) {
            if (!self::isAllowedRedirect($uri, $this->allowedRedirectHosts)) {
                return false;
            }
        }
        return true;
    }

    /**
     * Registers a client from its RFC 7591 metadata.
     *
     * @throws RegistrationError invalid_redirect_uri, invalid_client_metadata
     */
    public function register(array $metadata, ?string $remoteIp = null): McpClient
    {
        $client = $this->client($metadata);
        $this->repo->deleteUnused(self::UNUSED_HOURS);
        $remoteNet = self::network($remoteIp);
        $remoteBlock = self::block($remoteIp);
        if (($remoteNet !== null && $this->repo->countUnusedFrom($remoteNet) >= self::MAX_UNUSED_PER_NETWORK)
            || ($remoteBlock !== null && $this->repo->countUnusedFromBlock($remoteBlock) >= self::MAX_UNUSED_PER_BLOCK)) {
            throw new RegistrationError('invalid_client_metadata', 'Too many registrations, try again later');
        }
        // Only clients nobody connected count: agents in use never keep new ones out
        if ($this->repo->countUnused() >= $this->maxClients) {
            error_log('MCP client registration refused: ' . $this->maxClients . ' unused clients registered within the last '
                . self::UNUSED_HOURS . ' hour(s)');
            throw new RegistrationError('invalid_client_metadata', 'The server does not accept new clients at the moment');
        }
        $this->repo->insert($client, $remoteNet, $remoteBlock);
        return $client;
    }

    /**
     * Stores a client an admin adds for an agent that cannot register itself (McpClientService::add). It has a secret
     * and is never deleted automatically.
     *
     * @param string[] $redirectUris
     * @throws RegistrationError invalid_redirect_uri
     */
    public function addPermanent(string $name, array $redirectUris): McpClient
    {
        $client = $this->client(['client_name' => $name, 'redirect_uris' => $redirectUris]);
        $client->permanent = true;
        $this->repo->insert($client);
        return $client;
    }

    /** A new client from its RFC 7591 metadata, not stored yet */
    private function client(array $metadata): McpClient
    {
        $client = new McpClient();
        $client->redirectUris = $this->redirectUris($metadata['redirect_uris'] ?? null);
        $client->tokenEndpointAuthMethod = $this->authMethod($metadata['token_endpoint_auth_method'] ?? null);
        $this->checkGrantTypes($metadata['grant_types'] ?? null);
        $this->checkResponseTypes($metadata['response_types'] ?? null);
        $client->clientName = $this->text($metadata['client_name'] ?? null, 255) ?? 'MCP client';
        $client->clientUri = $this->clientUri($metadata['client_uri'] ?? null);
        $client->clientId = 'mcp-' . bin2hex(random_bytes(12));
        $client->clientSecret = ($client->tokenEndpointAuthMethod === McpClient::AUTH_NONE) ? null : bin2hex(random_bytes(24));
        return $client;
    }

    /** The /24 of an IPv4 address or the /48 of an IPv6 address; null for no IP */
    public static function block(?string $ip): ?string
    {
        $net = self::network($ip);
        if ($net === null) {
            return null;
        }
        if (!str_ends_with($net, '/64')) {
            return (string)inet_ntop(substr((string)inet_pton($net), 0, 3) . "\0") . '/24';
        }
        return inet_ntop(substr((string)inet_pton(substr($net, 0, -3)), 0, 6) . str_repeat("\0", 10)) . '/48';
    }

    /** The IPv4 address, or the /64 of an IPv6 address (one host usually has a whole /64); null for no IP */
    public static function network(?string $ip): ?string
    {
        if ($ip === null || filter_var($ip, FILTER_VALIDATE_IP) === false) {
            return null;
        }
        if (filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false) {
            return $ip;
        }
        $bin = (string)inet_pton($ip);
        if (str_starts_with($bin, str_repeat("\0", 10) . "\xff\xff")) {
            return (string)inet_ntop(substr($bin, 12)); // IPv4-mapped
        }
        return inet_ntop(substr($bin, 0, 8) . str_repeat("\0", 8)) . '/64';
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
            if (!self::isAllowedRedirect($uri, $this->allowedRedirectHosts)) {
                throw new RegistrationError('invalid_redirect_uri', 'This server only accepts agents that return to: '
                    . implode(', ', $this->allowedRedirectHosts ?? []));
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
        // Only characters RFC 3986 allows in a URI (ASCII, no whitespace - the URIs are stored space
        // separated -, no quotes or angle brackets), no fragment (RFC 6749 3.1.2)
        if ($uri === '' || strlen($uri) > self::MAX_REDIRECT_LENGTH
            || !preg_match('/^[A-Za-z0-9\-._~:\/?\[\]@!$&\'()*+,;=%]+\z/', $uri)
            || preg_match('/%(?![0-9A-Fa-f]{2})/', $uri)) {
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
        if (isset($parts['user']) || isset($parts['pass'])) {
            return false;
        }
        if ($scheme === 'https') {
            return self::isValidHost($host);
        }
        if ($scheme === 'http') {
            return in_array($host, self::LOOPBACK_HOSTS, true);
        }
        // Private-use URI scheme of a native app (RFC 8252 7.1), e.g. cursor://anysphere.cursor-retrieval/oauth
        return true;
    }

    /** A DNS name or an IP literal, nothing the consent page could show as something else */
    private static function isValidHost(string $host): bool
    {
        if ($host === '' || str_contains($host, '%')) {
            return false;
        }
        if (str_starts_with($host, '[')) {
            return str_ends_with($host, ']') && filter_var(substr($host, 1, -1), FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) !== false;
        }
        if (filter_var($host, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) !== false) {
            return true;
        }
        return filter_var($host, FILTER_VALIDATE_DOMAIN, FILTER_FLAG_HOSTNAME) !== false;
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
        // control and format characters (e.g. right-to-left overrides that turn a name around)
        $value = trim((string)preg_replace('/[\p{Cc}\p{Cf}\p{Z}\s]+/u', ' ', $value));
        return $value === '' ? null : mb_substr($value, 0, $max);
    }
}
