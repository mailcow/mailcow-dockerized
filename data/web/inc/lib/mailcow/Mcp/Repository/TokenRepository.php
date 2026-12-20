<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Repository;

use Mailcow\Core\Repository;
use PDO;

/**
 * SQL behind TokenService: the tokens mcp-mailcow is called with and the data it may read about the token's mailbox.
 * mcp-mailcow has no database access of its own.
 */
class TokenRepository extends Repository
{
    /** The token's mailbox (active, of an active domain), its protocol access and the grant of the mailbox */
    private const MAILBOX_TOKEN = "SELECT `t`.`user_id`, `t`.`client_id`, UNIX_TIMESTAMP(`t`.`expires`) AS `expires_ts`,
              `c`.`client_name`, `m`.`name`,
              COALESCE(JSON_VALUE(`m`.`attributes`, '$.imap_access'), '1') AS `imap_access`,
              COALESCE(JSON_VALUE(`m`.`attributes`, '$.smtp_access'), '1') AS `smtp_access`,
              COALESCE(`g`.`can_modify`, 0) AS `can_modify`, COALESCE(`g`.`can_send`, 0) AS `can_send`
            FROM `oauth_access_tokens` `t`
            JOIN `mcp_clients` `c` ON `c`.`client_id` = `t`.`client_id`
            JOIN `mailbox` `m` ON `m`.`username` = `t`.`user_id` AND `m`.`active` = '1'
            JOIN `domain` `d` ON `d`.`domain` = `m`.`domain` AND `d`.`active` = '1'
            LEFT JOIN `mcp_grants` `g` ON `g`.`username` = `t`.`user_id` AND `g`.`client_id` = `t`.`client_id`";

    /**
     * The access token, if it is valid, was issued to an MCP client (not to another OAuth2 app) and belongs to an
     * active mailbox of an active domain. With the mailbox's protocol access and the grant of the mailbox.
     */
    public function mailboxToken(string $token): ?array
    {
        $row = $this->query(self::MAILBOX_TOKEN . " WHERE `t`.`access_token` = :token AND `t`.`expires` > NOW()",
            ['token' => $token])->fetch(PDO::FETCH_ASSOC);
        return $row ?: null;
    }

    /**
     * The same for any valid access token the mailbox holds for the MCP client: whether the agent is still connected
     * (disconnecting deletes the tokens), checked on every mail login of mcp-mailcow.
     */
    public function mailboxClient(string $username, string $clientId): ?array
    {
        $row = $this->query(self::MAILBOX_TOKEN . " WHERE `t`.`user_id` = :username AND `t`.`client_id` = :client_id
              AND `t`.`expires` > NOW() ORDER BY `t`.`expires` DESC LIMIT 1",
            ['username' => $username, 'client_id' => $clientId])->fetch(PDO::FETCH_ASSOC);
        return $row ?: null;
    }

    /** An active mailcow API key (admin tools) */
    public function apiKey(string $key): ?array
    {
        $row = $this->query("SELECT `id`, `access`, `description`, `allow_from`, `skip_ip_check` FROM `api`
            WHERE `api_key` = :key AND `active` = '1'", ['key' => $key])->fetch(PDO::FETCH_ASSOC);
        return $row ?: null;
    }

    /** get_my_account of mcp-mailcow: the mailbox, its aliases and the addresses it may send as */
    public function account(string $username): array
    {
        $mailbox = $this->query("SELECT `username`, `name`, `domain`, `quota`, `created` FROM `mailbox` WHERE `username` = :username",
            ['username' => $username])->fetch(PDO::FETCH_ASSOC) ?: [];
        $aliases = $this->query("SELECT `address` FROM `alias` WHERE FIND_IN_SET(:u1, REPLACE(`goto`, ' ', ''))
              AND `address` != :u2 AND `active` = '1' AND `address` NOT LIKE '@%'", ['u1' => $username, 'u2' => $username])
            ->fetchAll(PDO::FETCH_COLUMN);
        $senders = $this->query("SELECT `send_as` FROM `sender_acl` WHERE `logged_in_as` = :username AND `external` = '0'",
            ['username' => $username])->fetchAll(PDO::FETCH_COLUMN);
        return [
            'address' => $username,
            'name' => (string)($mailbox['name'] ?? ''),
            'domain' => $mailbox['domain'] ?? null,
            'quota_bytes' => ((int)($mailbox['quota'] ?? 0)) ?: null,
            'created' => isset($mailbox['created']) ? (string)$mailbox['created'] : null,
            'aliases' => array_map('strval', $aliases),
            'may_send_as' => array_map('strval', $senders),
        ];
    }

    /** Deletes audit entries older than $days days, returns how many */
    public function pruneAudit(int $days): int
    {
        return $this->query("DELETE FROM `mcp_audit_log` WHERE `created` < NOW() - INTERVAL :days DAY", ['days' => max(1, $days)])->rowCount();
    }
}
