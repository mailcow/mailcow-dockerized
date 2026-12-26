<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\RegistrationError;
use Mailcow\Mcp\Repository\McpClientRepository;

/**
 * Administration of the MCP clients: list them, add one for an agent that cannot register itself.
 * AgentService::remove() deletes one. Admins only; a read-only API key may only list.
 */
class McpClientService
{
    public function __construct(private McpClientRepository $repo, private Context $context, private ClientRegistrationService $registration)
    {
    }

    /** @return McpClient[] all clients; [] for other callers */
    public function all(): array
    {
        return $this->context->hasAdminRights() ? $this->repo->all() : [];
    }

    /**
     * Adds a client with a secret for an agent that cannot register itself, e.g. Gemini Enterprise.
     *
     * @param string[] $redirectUris
     * @throws UserError access_denied, mcp_client_invalid
     */
    public function add(string $name, array $redirectUris): McpClient
    {
        $this->context->requireAdmin();
        try {
            return $this->registration->addPermanent($name, $redirectUris);
        } catch (RegistrationError $e) {
            throw new UserError('mcp_client_invalid', [htmlspecialchars($e->description)]);
        }
    }
}
