<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\Dovecot\Service\DovecotService;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\RegistrationError;
use Mailcow\Mcp\Repository\McpClientRepository;

/**
 * Administration of the MCP clients: list them, add one for an agent that cannot register itself, delete them (ends all their sessions).
 * Admins only; a read-only API key may only list.
 */
class McpClientService
{
    public function __construct(private McpClientRepository $repo, private Context $context, private ?DovecotService $dovecot = null,
        private ?ClientRegistrationService $registration = null)
    {
    }

    /** @return McpClient[] all clients; [] for other callers */
    public function all(): array
    {
        return $this->context->hasAdminRights() ? $this->repo->all() : [];
    }

    public function get(string $clientId): ?McpClient
    {
        return $this->context->hasAdminRights() ? $this->repo->find($clientId) : null;
    }

    /** @throws AccessDenied unless an admin (login or read-write API key) */
    public function requireAdmin(): void
    {
        $this->context->requireAdmin();
    }

    /**
     * Adds a client with a secret for an agent that cannot register itself, e.g. Gemini Enterprise.
     *
     * @param string[] $redirectUris
     * @throws UserError access_denied, mcp_client_invalid
     */
    public function add(string $name, array $redirectUris): McpClient
    {
        $this->requireAdmin();
        try {
            return $this->registration->addPermanent($name, $redirectUris);
        } catch (RegistrationError $e) {
            throw new UserError('mcp_client_invalid', [htmlspecialchars($e->description)]);
        }
    }

    /**
     * Deletes a client with its tokens and returns it, and drops its mailboxes from Dovecot's auth cache (see
     * AgentService::disconnect()).
     *
     * @throws UserError access_denied, mcp_client_unknown
     */
    public function delete(string $clientId): McpClient
    {
        $this->requireAdmin();
        $client = $this->repo->find($clientId) ?? throw new UserError('mcp_client_unknown', [$clientId]);
        $users = $this->dovecot !== null ? $this->repo->usersOf($clientId) : [];
        $this->repo->delete($clientId);
        AgentService::flushAuthCache($this->dovecot, $users);
        return $client;
    }
}
