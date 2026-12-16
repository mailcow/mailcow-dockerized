<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\UserError;
use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Service\AgentService;
use PDOException;

/**
 * HTTP API adapter for json_api.php: routes `mcp-agent` (agents of the own mailbox) and `mcp-audit` (audit log).
 * Messages are logged as ['mcp', action, 'agent', data].
 */
class AgentApiController
{
    public function __construct(private AgentService $agents, private ApiResponse $response)
    {
    }

    /** GET mcp-agent/all */
    public function getAgents(): array
    {
        return array_map(fn(McpClient $client): array => $client->toAgentArray(), $this->agents->connected());
    }

    /** POST delete/mcp-agent: one message per client id */
    public function disconnectAgents(array $items): bool
    {
        $log = ['mcp', 'delete', 'agent', ['client_id' => $items]];
        try {
            $this->agents->requireMailboxUser();
            foreach ($items as $clientId) {
                try {
                    $client = $this->agents->disconnect(is_scalar($clientId) ? (string)$clientId : '');
                    $this->response->success(['mcp_agent_disconnected', htmlspecialchars($client->clientName)], $log);
                } catch (UserError $e) {
                    $this->response->error($e, $log);
                }
            }
            $result = true;
        } catch (UserError $e) {
            $result = $this->response->error($e, $log);
        } catch (PDOException $e) {
            $result = $this->response->danger(['mysql_error', $e->getMessage()], $log);
        }
        $this->response->flush();
        return $result;
    }

    /** GET mcp-audit/all, mcp-audit/<mailbox> (admins) */
    public function getAuditLog(mixed $username = null): array
    {
        $username = (is_string($username) && $username !== '' && $username !== 'all') ? $username : null;
        return array_map(fn(AuditEntry $entry): array => $entry->toArray(), $this->agents->auditLog($username));
    }
}
