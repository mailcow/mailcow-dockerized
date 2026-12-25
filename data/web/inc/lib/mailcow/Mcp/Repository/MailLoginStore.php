<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Repository;

/**
 * Short-lived secrets of mcp-mailcow in Redis: mail logins (see TokenService::exchange) and receipts of audit log
 * entries whose result is still to come (TokenService::audit). Only the SHA-256 of a secret is stored. A mail login
 * is kept with the mailbox and the MCP client it was issued for. Redis expires both.
 */
class MailLoginStore
{
    private const PREFIX = 'MCP_MAIL_LOGIN:';
    private const RECEIPT = 'MCP_AUDIT_RECEIPT:';

    /** @param object $redis a connected \Redis */
    public function __construct(private object $redis)
    {
    }

    public function put(string $secret, string $username, string $clientId, int $ttl): void
    {
        $this->redis->setex(self::PREFIX . hash('sha256', $secret), $ttl, json_encode(['username' => $username, 'client_id' => $clientId]));
    }

    /** @return array{username: string, client_id: string}|null */
    public function get(string $secret): ?array
    {
        $value = $this->redis->get(self::PREFIX . hash('sha256', $secret));
        $entry = is_string($value) ? json_decode($value, true) : null;
        if (!is_array($entry) || !is_string($entry['username'] ?? null) || !is_string($entry['client_id'] ?? null)) {
            return null;
        }
        return ['username' => $entry['username'], 'client_id' => $entry['client_id']];
    }

    public function putReceipt(string $receipt, int $auditId, int $ttl): void
    {
        $this->redis->setex(self::RECEIPT . hash('sha256', $receipt), $ttl, (string)$auditId);
    }

    /** The audit log entry of the receipt, once */
    public function takeReceipt(string $receipt): ?int
    {
        $key = self::RECEIPT . hash('sha256', $receipt);
        $id = $this->redis->get($key);
        return is_string($id) && $this->redis->del($key) === 1 ? (int)$id : null;
    }
}
