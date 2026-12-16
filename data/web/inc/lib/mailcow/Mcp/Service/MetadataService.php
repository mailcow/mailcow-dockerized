<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

/**
 * OAuth 2.0 Authorization Server Metadata (RFC 8414) of the mailcow OAuth2 server, the document MCP clients
 * read at /.well-known/oauth-authorization-server after the protected resource metadata of mcp-mailcow
 * (RFC 9728) named mailcow as authorization server.
 *
 * $issuer is the public base URL without trailing slash, e.g. https://mail.example.org; it must be the same
 * value mcp-mailcow announces (MCP_BASE_URL or https://MAILCOW_HOSTNAME[:HTTPS_PORT]).
 */
class MetadataService
{
    public function __construct(private string $issuer)
    {
    }

    public function issuer(): string
    {
        return $this->issuer;
    }

    /**
     * Public base URL from the container environment: MCP_BASE_URL, else https://MAILCOW_HOSTNAME with
     * HTTPS_PORT unless it is 443.
     */
    public static function issuerFromEnv(array $env): string
    {
        $base = trim((string)($env['MCP_BASE_URL'] ?? ''));
        if ($base !== '') {
            return rtrim($base, '/');
        }
        $host = strtolower(trim((string)($env['MAILCOW_HOSTNAME'] ?? '')));
        $port = trim((string)($env['HTTPS_PORT'] ?? '443'));
        return 'https://' . $host . (($port === '' || $port === '443') ? '' : ':' . $port);
    }

    public function authorizationServer(): array
    {
        return [
            'issuer' => $this->issuer,
            'authorization_endpoint' => $this->issuer . '/oauth/authorize',
            'token_endpoint' => $this->issuer . '/oauth/token',
            'registration_endpoint' => $this->issuer . '/oauth/register',
            'scopes_supported' => ['profile'],
            'response_types_supported' => ['code'],
            'response_modes_supported' => ['query'],
            'grant_types_supported' => ['authorization_code', 'refresh_token'],
            'token_endpoint_auth_methods_supported' => ['client_secret_basic', 'client_secret_post', 'none'],
            'code_challenge_methods_supported' => ['S256'],
        ];
    }
}
