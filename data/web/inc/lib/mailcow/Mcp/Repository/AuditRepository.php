<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Repository;

use Mailcow\Core\Repository;
use Mailcow\Mcp\Model\AuditEntry;
use PDO;

/**
 * SQL for the MCP audit log (`mcp_audit_log`), pruned daily by data/conf/phpfpm/crons/mcp-audit-prune.php.
 */
class AuditRepository extends Repository
{
    /** Columns of search(), by their number in the table of the UI (the last two are not shown there) */
    private const COLUMNS = ['id', 'created', 'client_name', 'event', 'tool', 'summary', 'status', 'remote_ip', 'username', 'client_id'];

    public function add(AuditEntry $entry): void
    {
        $entry->id = $this->insertRow('mcp_audit_log', [
            'username' => $entry->username,
            'client_id' => $entry->clientId,
            'client_name' => mb_substr($entry->clientName, 0, 255),
            'event' => $entry->event,
            'tool' => $entry->tool,
            'summary' => mb_substr($entry->summary, 0, 16000),
            'status' => $entry->status,
            'remote_ip' => $entry->remoteIp,
        ]);
    }

    /** The result of a tool call that add() recorded before it ran */
    public function finish(int $id, string $summary, string $status): void
    {
        $this->query("UPDATE `mcp_audit_log` SET `summary` = :summary, `status` = :status WHERE `id` = :id",
            ['summary' => mb_substr($summary, 0, 16000), 'status' => $status, 'id' => $id]);
    }

    /** Deletes entries older than $days days, returns how many */
    public function prune(int $days): int
    {
        return $this->query("DELETE FROM `mcp_audit_log` WHERE `created` < NOW() - INTERVAL :days DAY", ['days' => max(1, $days)])->rowCount();
    }

    /**
     * Newest entries first, of one mailbox or (null) of all.
     *
     * @return AuditEntry[]
     */
    public function latest(?string $username, int $limit): array
    {
        $limit = max(1, min($limit, 10000));
        if ($username === null) {
            $stmt = $this->query("SELECT * FROM `mcp_audit_log` ORDER BY `id` DESC LIMIT $limit");
        } else {
            $stmt = $this->query("SELECT * FROM `mcp_audit_log` WHERE `username` = :username ORDER BY `id` DESC LIMIT $limit",
                ['username' => $username]);
        }
        return array_map([AuditEntry::class, 'fromRow'], $stmt->fetchAll(PDO::FETCH_ASSOC));
    }

    /**
     * One page of the entries of one mailbox or (null) of all, searched and sorted as the DataTables request says.
     *
     * @return array the DataTables answer, its data as AuditEntry[]
     */
    public function search(?string $username, array $request): array
    {
        $columns = array_map(fn(int $number, string $name): array => ['db' => $name, 'dt' => $number], array_keys(self::COLUMNS), self::COLUMNS);
        $columns[1]['order_subquery'] = '`l`.`id`'; // several entries can have the same time
        $result = \SSP::complex($request, $this->pdo, ['mcp_audit_log', 'l'], 'id', $columns, null,
            $username === null ? null : ['condition' => '`l`.`username` = :username', 'bindings' => ['username' => $username]]);
        $result['data'] = array_map(fn(array $row): AuditEntry => AuditEntry::fromRow(array_combine(self::COLUMNS, $row)), $result['data']);
        return $result;
    }
}
