<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Mcp\RegistrationError;
use Mailcow\Mcp\Service\ClientRegistrationService;
use Mailcow\Mcp\Service\MetadataService;
use PDOException;

/**
 * Public OAuth endpoints for MCP clients: /oauth/register (RFC 7591) and
 * /.well-known/oauth-authorization-server (RFC 8414). JSON in, [HTTP status, JSON body] out; the entry
 * points (oauth/register.php, oauth/metadata.php) send it.
 */
class McpOAuthController
{
    public function __construct(private ClientRegistrationService $registration, private MetadataService $metadata,
        private bool $enabled)
    {
    }

    /** @return array{0: int, 1: array} */
    public function metadata(): array
    {
        if (!$this->enabled) {
            return [404, ['error' => 'not_found']];
        }
        return [200, $this->metadata->authorizationServer()];
    }

    /** @return array{0: int, 1: array} */
    public function register(string $method, string $body, ?string $remoteIp = null): array
    {
        if (!$this->enabled) {
            return [404, ['error' => 'not_found']];
        }
        if ($method !== 'POST') {
            return [405, ['error' => 'invalid_request', 'error_description' => 'POST required']];
        }
        $metadata = json_decode($body, true);
        if (!is_array($metadata) || array_is_list($metadata) && $metadata !== []) {
            return [400, ['error' => 'invalid_client_metadata', 'error_description' => 'The body must be a JSON object']];
        }
        try {
            return [201, $this->registration->register($metadata, $remoteIp)->toRegistrationResponse(time())];
        } catch (RegistrationError $e) {
            return [400, $e->toArray()];
        } catch (PDOException $e) {
            error_log('MCP client registration failed: ' . $e->getMessage());
            return [500, ['error' => 'server_error']];
        }
    }
}
