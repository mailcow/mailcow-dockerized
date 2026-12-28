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
 * after UNUSED_HOURS (connected ones stay until an admin deletes them), one public network may hold
 * MAX_UNUSED_PER_BLOCK of them, and their number is capped ($maxClients). At the cap a new client replaces the oldest
 * one of the network that holds the most: whoever fills the table pushes out their own clients, and keeps no one out.
 *
 * Every client gets response type `code`, grant types authorization code + refresh token and scope `profile`,
 * whatever it asks for (the response says so, RFC 7591 3.2.1). PKCE S256 is enforced on the authorize request
 * (PkceAuthorizeController). Redirect URIs: https, http only to loopback hosts (native apps, RFC 8252) and
 * private-use schemes (e.g. cursor://), never dangerous ones.
 */
class ClientRegistrationService
{
    public const UNUSED_HOURS = 1;
    /** Unused clients one IPv4 /24 or IPv6 /48 may have registered within UNUSED_HOURS */
    public const MAX_UNUSED_PER_BLOCK = 30;
    private const MAX_REDIRECT_URIS = 10;
    /** `oauth_clients`.`redirect_uri` is VARCHAR(2000), the URIs are stored space separated */
    private const MAX_REDIRECT_LENGTH = 2000;
    private const BLOCKED_SCHEMES = ['javascript', 'data', 'file', 'vbscript', 'about', 'blob', 'ftp', 'ws', 'wss',
        'intent', 'search', 'search-ms', 'shell', 'mailto', 'tel', 'sms', 'smb', 'ssh', 'sftp', 'telnet', 'ldap', 'news', 'nntp'];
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
        return self::allRedirectsAllowed($client->redirectUris, $this->allowedRedirectHosts);
    }

    /** @param string[] $uris */
    public static function allRedirectsAllowed(array $uris, ?array $allowed): bool
    {
        foreach ($uris as $uri) {
            if (!self::isAllowedRedirect($uri, $allowed)) {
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
        $block = self::block($remoteIp);
        // A private address may be the Docker gateway or a proxy that stands for every client: no limit of its own
        if ($block !== null && self::isPublic($block) && $this->repo->countUnused($block) >= self::MAX_UNUSED_PER_BLOCK) {
            throw new RegistrationError('invalid_client_metadata', 'Too many registrations, try again later');
        }
        // Only clients nobody connected count and go: agents in use stay, and never keep new ones out
        if ($this->repo->countUnused() >= $this->maxClients) {
            $this->repo->evictUnused();
        }
        $this->repo->insert($client, $block);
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
        $client->clientName = $this->text($metadata['client_name'] ?? null, 255) ?? 'MCP client';
        $client->clientId = 'mcp-' . bin2hex(random_bytes(12));
        $client->clientSecret = ($client->tokenEndpointAuthMethod === McpClient::AUTH_NONE) ? null : bin2hex(random_bytes(24));
        return $client;
    }

    private static function isPublic(string $block): bool
    {
        return filter_var(strstr($block, '/', true), FILTER_VALIDATE_IP, FILTER_FLAG_GLOBAL_RANGE) !== false;
    }

    /** The /24 of an IPv4 address or the /48 of an IPv6 address; null for no IP */
    public static function block(?string $ip): ?string
    {
        if ($ip === null || filter_var($ip, FILTER_VALIDATE_IP) === false) {
            return null;
        }
        $bin = (string)inet_pton($ip);
        if (str_starts_with($bin, str_repeat("\0", 10) . "\xff\xff")) {
            $bin = substr($bin, 12); // IPv4-mapped
        }
        return (strlen($bin) === 4) ? inet_ntop(substr($bin, 0, 3) . "\0") . '/24'
            : inet_ntop(substr($bin, 0, 6) . str_repeat("\0", 10)) . '/48';
    }

    /** Client data for the consent page; null when the client is no MCP client */
    public function describe(string $clientId): ?McpClient
    {
        return $this->repo->find($clientId);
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
        if (!preg_match('/^(?!ms-)[a-z][a-z0-9+.-]*$/', $scheme) || in_array($scheme, self::BLOCKED_SCHEMES, true)) {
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
        // IP literals [..]; the host name filter also takes IPv4 addresses
        return filter_var(trim($host, '[]'), FILTER_VALIDATE_IP, FILTER_FLAG_IPV6) !== false
            || filter_var($host, FILTER_VALIDATE_DOMAIN, FILTER_FLAG_HOSTNAME) !== false;
    }

    private function authMethod(mixed $method): string
    {
        $method ??= McpClient::AUTH_BASIC;
        if (!in_array($method, [McpClient::AUTH_NONE, McpClient::AUTH_BASIC, McpClient::AUTH_POST], true)) {
            throw new RegistrationError('invalid_client_metadata', 'Unsupported token_endpoint_auth_method');
        }
        return $method;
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
