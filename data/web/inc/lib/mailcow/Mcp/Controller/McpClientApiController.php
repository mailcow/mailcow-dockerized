<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\UserError;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Service\McpClientService;
use PDOException;

/**
 * HTTP API adapter for json_api.php (routes `mcp-client`).
 * Messages are logged as ['mcp', action, 'client', data].
 */
class McpClientApiController
{
    public function __construct(private McpClientService $clients, private ApiResponse $response)
    {
    }

    /** GET mcp-client/all */
    public function getClients(): array
    {
        return array_map(fn(McpClient $client): array => $client->toArray(), $this->clients->all());
    }

    /** GET mcp-client/<client_id> */
    public function getClient(mixed $clientId): array
    {
        $client = is_string($clientId) ? $this->clients->get($clientId) : null;
        return ($client === null) ? [] : $client->toArray();
    }

    /** POST delete/mcp-client: one message per client id */
    public function deleteClients(array $items): bool
    {
        $log = ['mcp', 'delete', 'client', ['client_id' => $items]];
        try {
            $this->clients->requireAdmin();
            foreach ($items as $clientId) {
                try {
                    $client = $this->clients->delete(is_scalar($clientId) ? (string)$clientId : '');
                    $this->response->success(['mcp_client_removed', htmlspecialchars($client->clientName . ' (' . $client->clientId . ')')], $log);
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
}
