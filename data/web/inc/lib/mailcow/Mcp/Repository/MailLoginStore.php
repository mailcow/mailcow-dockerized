<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Repository;

/**
 * Short-lived mail logins of mcp-mailcow in Redis (see TokenService::exchange). Only the SHA-256 of the secret is
 * stored, under MCP_MAIL_LOGIN:<hash>, with the mailbox and the MCP client it was issued for; Redis expires it.
 */
class MailLoginStore
{
    private const PREFIX = 'MCP_MAIL_LOGIN:';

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
}
