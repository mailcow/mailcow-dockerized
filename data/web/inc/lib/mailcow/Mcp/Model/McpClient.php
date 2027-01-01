<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Model;

/**
 * An OAuth2 client registered for the MCP server (table `mcp_clients`, joined with its `oauth_clients` row).
 *
 * MCP clients (claude.ai, Claude Code, other MCP hosts) register themselves through dynamic client
 * registration (RFC 7591, /oauth/register); an admin adds those that cannot (Gemini Enterprise). Only tokens of these clients are accepted by mcp-mailcow, so
 * a token issued to another OAuth2 app of mailcow never gives access to the mailbox through MCP.
 * The secret stays in the model, but never in toArray().
 */
class McpClient
{
    public const AUTH_NONE = 'none';
    public const AUTH_BASIC = 'client_secret_basic';
    public const AUTH_POST = 'client_secret_post';
    /** Characters of the name the consent page shows */
    public const MAX_SHORT_NAME = 32;

    public string $clientId = '';
    /** null for public clients (token_endpoint_auth_method none) */
    public ?string $clientSecret = null;
    public string $clientName = '';
    /** @var string[] */
    public array $redirectUris = [];
    public string $tokenEndpointAuthMethod = self::AUTH_BASIC;
    /** An admin added it, or a mailbox connected it once: never deleted automatically (only set when storing it) */
    public bool $permanent = false;
    public ?string $created = null;
    /** Number of mailboxes holding an access or refresh token of this client (read only) */
    public int $activeUsers = 0;
    /** For the agents of one mailbox: first permit and last tool call (audit log) */
    public ?string $connectedAt = null;
    public ?string $lastUsed = null;
    /** What the mailbox permitted the agent */
    public ?Grant $grant = null;

    /** Builds a client from a joined `mcp_clients`/`oauth_clients` row */
    public static function fromRow(array $row): self
    {
        $client = new self();
        $client->clientId = (string)($row['client_id'] ?? '');
        $secret = $row['client_secret'] ?? null;
        $client->clientSecret = ($secret === null || $secret === '') ? null : (string)$secret;
        $client->clientName = (string)($row['client_name'] ?? '');
        $client->redirectUris = array_values(array_filter(explode(' ', (string)($row['redirect_uri'] ?? '')), 'strlen'));
        $client->tokenEndpointAuthMethod = (string)($row['token_endpoint_auth_method'] ?? self::AUTH_BASIC);
        $client->created = isset($row['created']) ? (string)$row['created'] : null;
        $client->activeUsers = (int)($row['active_users'] ?? 0);
        $client->connectedAt = isset($row['connected']) ? (string)$row['connected'] : null;
        $client->lastUsed = isset($row['last_used']) ? (string)$row['last_used'] : null;
        $client->grant = Grant::fromRow($row);
        return $client;
    }

    public function isPublic(): bool
    {
        return $this->clientSecret === null;
    }

    /**
     * Where the redirect URIs lead, shown on the consent page: the host (and port) of https URIs, scheme and
     * host of all others, so that cursor://claude.ai never reads as claude.ai
     */
    public function redirectHosts(): array
    {
        return array_values(array_unique(array_map([self::class, 'returnsTo'], $this->redirectUris)));
    }

    /** Where one redirect URI leads, as redirectHosts() shows it (and MCP_ALLOWED_REDIRECT_HOSTS names it) */
    public static function returnsTo(string $uri): string
    {
        $parts = parse_url($uri) ?: [];
        $scheme = strtolower((string)($parts['scheme'] ?? ''));
        $host = strtolower((string)($parts['host'] ?? '')) . (isset($parts['port']) ? ':' . $parts['port'] : '');
        return match (true) {
            $scheme === 'https' => $host,
            $host !== '' => $scheme . '://' . $host,
            default => $scheme . ':',
        };
    }

    /** The URI opens an app on the device of the user, not a website: its scheme can still read like a host (claude.ai:/) */
    public static function isAppLink(string $uri): bool
    {
        return !in_array(strtolower((string)parse_url($uri, PHP_URL_SCHEME)), ['https', 'http'], true);
    }

    /** The name for the consent page, cut: the agent chose it, and a long one could speak to the user in place of the page */
    public function shortName(): string
    {
        return mb_strlen($this->clientName) <= self::MAX_SHORT_NAME ? $this->clientName
            : rtrim(mb_substr($this->clientName, 0, self::MAX_SHORT_NAME - 1)) . '…';
    }

    /** The name has characters outside printable ASCII, which can imitate other names (e.g. a Cyrillic С in Claude) */
    public function nameHasNonAscii(): bool
    {
        return (bool)preg_match('/[^\x20-\x7e]/', $this->clientName);
    }

    /** API representation (GET mcp-client) */
    public function toArray(): array
    {
        return [
            'client_id' => $this->clientId,
            'client_name' => $this->clientName,
            'redirect_uris' => $this->redirectUris,
            'redirect_hosts' => $this->redirectHosts(),
            'token_endpoint_auth_method' => $this->tokenEndpointAuthMethod,
            'active_users' => $this->activeUsers,
            'created' => $this->created,
        ];
    }

    /** Representation for the mailbox user (GET mcp-agent): no other users, no secrets */
    public function toAgentArray(): array
    {
        return [
            'client_id' => $this->clientId,
            'client_name' => $this->clientName,
            'redirect_hosts' => $this->redirectHosts(),
            'connected' => $this->connectedAt,
            'last_used' => $this->lastUsed,
            'permissions' => ($this->grant ?? new Grant())->toArray(),
        ];
    }

    /** RFC 7591 client information response; the only place the secret is handed out */
    public function toRegistrationResponse(int $issuedAt): array
    {
        $response = [
            'client_id' => $this->clientId,
            'client_id_issued_at' => $issuedAt,
            'client_name' => $this->clientName,
            'redirect_uris' => $this->redirectUris,
            'grant_types' => ['authorization_code', 'refresh_token'],
            'response_types' => ['code'],
            'token_endpoint_auth_method' => $this->tokenEndpointAuthMethod,
            'scope' => 'profile',
        ];
        if (!$this->isPublic()) {
            $response['client_secret'] = $this->clientSecret;
            $response['client_secret_expires_at'] = 0;
        }
        return $response;
    }
}
