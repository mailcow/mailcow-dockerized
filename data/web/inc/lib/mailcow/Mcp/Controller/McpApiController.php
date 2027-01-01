<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\ApiResponse;
use Mailcow\Core\UserError;
use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Service\AgentService;
use Mailcow\Mcp\Service\McpClientService;
use PDOException;

/**
 * HTTP API adapter for json_api.php: routes `mcp-client` (admins), `mcp-agent` (agents of the own mailbox) and
 * `mcp-audit` (audit log). Messages are logged as ['mcp', action, type, data].
 */
class McpApiController
{
    public function __construct(private McpClientService $clients, private AgentService $agents, private ApiResponse $response)
    {
    }

    /** GET mcp-client/all */
    public function getClients(): array
    {
        return array_map(fn(McpClient $client): array => $client->toArray(), $this->clients->all());
    }

    /** POST add/mcp-client: client_name and redirect_uris (a list, or text with one URI per line) */
    public function addClient(array $attr): bool
    {
        $name = is_string($attr['client_name'] ?? null) ? $attr['client_name'] : '';
        $uris = $attr['redirect_uris'] ?? [];
        $uris = is_string($uris) ? (preg_split('/\s+/', $uris, -1, PREG_SPLIT_NO_EMPTY) ?: []) : (array)$uris;
        return $this->handle('add', 'client', ['client_name' => $name, 'redirect_uris' => $uris],
            fn(array $log): bool => $this->response->success(['mcp_client_added', self::label($this->clients->add($name, $uris))], $log));
    }

    /** POST delete/mcp-client: one message per client id */
    public function deleteClients(array $items): bool
    {
        return $this->handle('delete', 'client', ['client_id' => $items], function (array $log) use ($items): bool {
            $this->agents->requireAdmin();
            return $this->batch($items, $log, fn(string $id): array => ['mcp_client_removed', self::label($this->agents->disconnectAll($id, true))]);
        });
    }

    /** GET mcp-agent/all */
    public function getAgents(): array
    {
        return array_map(fn(McpClient $client): array => $client->toAgentArray(), $this->agents->connected());
    }

    /** POST delete/mcp-agent: one message per client id */
    public function disconnectAgents(array $items): bool
    {
        return $this->handle('delete', 'agent', ['client_id' => $items], function (array $log) use ($items): bool {
            $this->agents->requireMailboxUser();
            return $this->batch($items, $log,
                fn(string $id): array => ['mcp_agent_disconnected', htmlspecialchars($this->agents->disconnect($id)->clientName)]);
        });
    }

    /** GET mcp-audit/all, mcp-audit/<mailbox> (admins) */
    public function getAuditLog(string $username): array
    {
        return array_map(fn(AuditEntry $entry): array => $entry->toArray(), $this->agents->auditLog($username === 'all' ? null : $username));
    }

    /** POST search/mcp-audit: one page for the DataTables request, null if the role has no audit log */
    public function searchAuditLog(mixed $request): ?array
    {
        try {
            $result = $this->agents->searchAuditLog(is_array($request) ? $request : []);
        } catch (AccessDenied) {
            return null;
        }
        $result['data'] = array_map(fn(AuditEntry $entry): array => $entry->toArray(), $result['data']);
        return $result;
    }

    private static function label(McpClient $client): string
    {
        return htmlspecialchars($client->clientName . ' (' . $client->clientId . ')');
    }

    /** Runs one write call; a UserError or a database error becomes one message */
    private function handle(string $action, string $type, array $data, callable $work): bool
    {
        $log = ['mcp', $action, $type, $data];
        try {
            $result = $work($log);
        } catch (UserError $e) {
            $result = $this->response->error($e, $log);
        } catch (PDOException $e) {
            $result = $this->response->danger(['mysql_error', $e->getMessage()], $log);
        }
        $this->response->flush();
        return $result;
    }

    /** One message per id: the success message returned by $work(id), or the UserError */
    private function batch(array $ids, array $log, callable $work): bool
    {
        foreach ($ids as $id) {
            try {
                $this->response->success($work(is_scalar($id) ? (string)$id : ''), $log);
            } catch (UserError $e) {
                $this->response->error($e, $log);
            }
        }
        return true;
    }
}
