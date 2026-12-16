<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Model;

/**
 * One entry of the MCP audit log (table `mcp_audit_log`): an agent was connected or disconnected, or it
 * called a tool. Tool calls are written by mcp-mailcow, connect/disconnect by the mailcow UI.
 * `summary` describes the call without message content (e.g. "folder INBOX, uid 4711", "to bob@example.org").
 */
class AuditEntry
{
    public const EVENT_CONNECT = 'connect';
    public const EVENT_DISCONNECT = 'disconnect';
    public const EVENT_TOOL_CALL = 'tool_call';
    public const STATUS_SUCCESS = 'success';
    public const STATUS_ERROR = 'error';
    public const STATUS_DENIED = 'denied';

    public ?int $id = null;
    public string $username = '';
    public ?string $clientId = null;
    public string $clientName = '';
    public string $event = self::EVENT_TOOL_CALL;
    public ?string $tool = null;
    public string $summary = '';
    public string $status = self::STATUS_SUCCESS;
    public ?string $remoteIp = null;
    public ?string $created = null;

    public static function fromRow(array $row): self
    {
        $entry = new self();
        $entry->id = isset($row['id']) ? (int)$row['id'] : null;
        $entry->username = (string)($row['username'] ?? '');
        $entry->clientId = isset($row['client_id']) ? (string)$row['client_id'] : null;
        $entry->clientName = (string)($row['client_name'] ?? '');
        $entry->event = (string)($row['event'] ?? self::EVENT_TOOL_CALL);
        $entry->tool = isset($row['tool']) ? (string)$row['tool'] : null;
        $entry->summary = (string)($row['summary'] ?? '');
        $entry->status = (string)($row['status'] ?? self::STATUS_SUCCESS);
        $entry->remoteIp = isset($row['remote_ip']) ? (string)$row['remote_ip'] : null;
        $entry->created = isset($row['created']) ? (string)$row['created'] : null;
        return $entry;
    }

    /** API representation (GET mcp-audit) */
    public function toArray(): array
    {
        return [
            'id' => $this->id,
            'created' => $this->created,
            'username' => $this->username,
            'client_id' => $this->clientId,
            'client_name' => $this->clientName,
            'event' => $this->event,
            'tool' => $this->tool,
            'summary' => $this->summary,
            'status' => $this->status,
            'remote_ip' => $this->remoteIp,
        ];
    }
}
