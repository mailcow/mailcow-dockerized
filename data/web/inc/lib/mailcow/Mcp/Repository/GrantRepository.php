<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Repository;

use Mailcow\Core\Repository;
use Mailcow\Mcp\Model\Grant;

/**
 * SQL for `mcp_grants`: what a mailbox permitted an MCP agent. Deleting the client removes its rows (foreign key).
 */
class GrantRepository extends Repository
{
    public function save(string $username, string $clientId, Grant $grant): void
    {
        $this->query("INSERT INTO `mcp_grants` (`username`, `client_id`, `can_modify`, `can_send`)
            VALUES (:username, :client_id, :can_modify, :can_send)
            ON DUPLICATE KEY UPDATE `can_modify` = VALUES(`can_modify`), `can_send` = VALUES(`can_send`)", [
            'username' => $username,
            'client_id' => $clientId,
            'can_modify' => $grant->modify ? 1 : 0,
            'can_send' => $grant->send ? 1 : 0,
        ]);
    }

    /** The grant of the mailbox for the client, read only if there is none */
    public function find(string $username, string $clientId): Grant
    {
        $row = $this->query("SELECT `can_modify`, `can_send` FROM `mcp_grants` WHERE `username` = :username AND `client_id` = :client_id",
            ['username' => $username, 'client_id' => $clientId])->fetch(\PDO::FETCH_ASSOC);
        return $row ? Grant::fromRow($row) : new Grant();
    }
}
