<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Auth\Controller\PkceAuthorizeController;
use Mailcow\Mcp\Service\ClientRegistrationService;
use OAuth2\ScopeInterface;
use OAuth2\Server;
use OAuth2\Storage\AuthorizationCodeInterface;
use OAuth2\Storage\ClientInterface;

/**
 * The authorize controller of the mailcow OAuth2 server when the MCP server is enabled: clients of the MCP server
 * must send an S256 code challenge, as the MCP authorization spec requires. Other OAuth2 apps are unchanged.
 */
class McpAuthorizeController extends PkceAuthorizeController
{
    public function __construct(ClientInterface $clientStorage, array $responseTypes, array $config, ScopeInterface $scopeUtil,
        private ClientRegistrationService $mcpClients)
    {
        parent::__construct($clientStorage, $responseTypes, $config, $scopeUtil);
    }

    public static function forMcpServer(Server $server, AuthorizationCodeInterface&ClientInterface $storage,
        ClientRegistrationService $mcpClients): self
    {
        return new self($storage, self::responseTypesOf($server, $storage), self::configOf($server), $server->getScopeUtil(), $mcpClients);
    }

    protected function pkceRequired(string $clientId): bool
    {
        return $this->mcpClients->isMcpClient($clientId) || parent::pkceRequired($clientId);
    }

    protected function challengeMethods(string $clientId): array
    {
        return $this->mcpClients->isMcpClient($clientId) ? ['S256'] : parent::challengeMethods($clientId);
    }
}
