<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Repository;

use Mailcow\Core\Repository;
use Mailcow\Mcp\Model\Grant;
use Mailcow\Mcp\Model\McpClient;
use PDO;

/**
 * SQL for the MCP clients: `mcp_clients` plus the `oauth_clients` row the OAuth2 server works with.
 * Deleting the `oauth_clients` row removes the `mcp_clients` row (foreign key, ON DELETE CASCADE).
 */
class McpClientRepository extends Repository
{
    private const SELECT = "SELECT `m`.`client_id`, `m`.`client_name`, `m`.`client_uri`, `m`.`token_endpoint_auth_method`,
          `m`.`created`, `o`.`client_secret`, `o`.`redirect_uri`,
          (SELECT COUNT(DISTINCT `t`.`user_id`) FROM `oauth_refresh_tokens` `t`
            WHERE `t`.`client_id` = `m`.`client_id` AND `t`.`expires` > NOW()) AS `active_users`
        FROM `mcp_clients` `m` JOIN `oauth_clients` `o` ON `o`.`client_id` = `m`.`client_id`";

    /** @return McpClient[] newest first */
    public function all(): array
    {
        return array_map([McpClient::class, 'fromRow'],
            $this->query(self::SELECT . " ORDER BY `m`.`created` DESC, `m`.`client_id`")->fetchAll(PDO::FETCH_ASSOC));
    }

    public function find(string $clientId): ?McpClient
    {
        $row = $this->query(self::SELECT . " WHERE `m`.`client_id` = :client_id", ['client_id' => $clientId])->fetch(PDO::FETCH_ASSOC);
        return $row ? McpClient::fromRow($row) : null;
    }

    public function isMcpClient(string $clientId): bool
    {
        return $this->query("SELECT 1 FROM `mcp_clients` WHERE `client_id` = :client_id", ['client_id' => $clientId])->fetchColumn() !== false;
    }

    /** Not permanent, and nobody holds a token of it */
    private const UNUSED = "`m`.`permanent` = 0
              AND NOT EXISTS (SELECT 1 FROM `oauth_access_tokens` `a` WHERE `a`.`client_id` = `m`.`client_id`)
              AND NOT EXISTS (SELECT 1 FROM `oauth_refresh_tokens` `r` WHERE `r`.`client_id` = `m`.`client_id`)";

    /** Clients nobody connected yet (see deleteUnused) */
    public function countUnused(): int
    {
        return (int)$this->query("SELECT COUNT(*) FROM `mcp_clients` `m` WHERE " . self::UNUSED)->fetchColumn();
    }

    /** Clients registered from $remoteNet (an IPv4 address or IPv6 /64) that nobody connected yet */
    public function countUnusedFrom(string $remoteNet): int
    {
        return (int)$this->query("SELECT COUNT(*) FROM `mcp_clients` `m` WHERE `m`.`remote_net` = :remote_net AND " . self::UNUSED,
            ['remote_net' => $remoteNet])->fetchColumn();
    }

    /** Clients registered from $remoteBlock (an IPv4 /24 or IPv6 /48) that nobody connected yet */
    public function countUnusedFromBlock(string $remoteBlock): int
    {
        return (int)$this->query("SELECT COUNT(*) FROM `mcp_clients` `m` WHERE `m`.`remote_block` = :remote_block AND " . self::UNUSED,
            ['remote_block' => $remoteBlock])->fetchColumn();
    }

    /** Stores the OAuth2 client (authorization code and refresh token grants, scope profile) and its MCP data */
    public function insert(McpClient $client, ?string $remoteNet = null, ?string $remoteBlock = null): void
    {
        $this->transaction(function () use ($client, $remoteNet, $remoteBlock): void {
            $this->query("INSERT INTO `oauth_clients` (`client_id`, `client_secret`, `redirect_uri`, `grant_types`, `scope`)
                VALUES (:client_id, :client_secret, :redirect_uri, 'authorization_code refresh_token', 'profile')", [
                'client_id' => $client->clientId,
                'client_secret' => $client->clientSecret,
                'redirect_uri' => implode(' ', $client->redirectUris),
            ]);
            $this->query("INSERT INTO `mcp_clients` (`client_id`, `client_name`, `client_uri`, `token_endpoint_auth_method`, `permanent`, `remote_net`, `remote_block`)
                VALUES (:client_id, :client_name, :client_uri, :method, :permanent, :remote_net, :remote_block)", [
                'client_id' => $client->clientId,
                'client_name' => $client->clientName,
                'client_uri' => $client->clientUri,
                'method' => $client->tokenEndpointAuthMethod,
                'permanent' => (int)$client->permanent,
                'remote_net' => $remoteNet,
                'remote_block' => $remoteBlock,
            ]);
        });
    }

    /**
     * A mailbox connected the client: it stays until an admin deletes it. One client can serve a whole company
     * (ChatGPT, Gemini), which cannot register it again when its last user disconnects or all tokens expire.
     */
    public function keep(string $clientId): void
    {
        $this->query("UPDATE `mcp_clients` SET `permanent` = 1 WHERE `client_id` = :client_id", ['client_id' => $clientId]);
    }

    /** @return string[] the mailboxes that hold a code or token of the client */
    public function usersOf(string $clientId): array
    {
        return $this->query("SELECT `user_id` FROM `oauth_access_tokens` WHERE `client_id` = :a
            UNION SELECT `user_id` FROM `oauth_refresh_tokens` WHERE `client_id` = :r
            UNION SELECT `user_id` FROM `oauth_authorization_codes` WHERE `client_id` = :c",
            ['a' => $clientId, 'r' => $clientId, 'c' => $clientId])->fetchAll(PDO::FETCH_COLUMN);
    }

    /** Deletes the client with all its codes and tokens: every session of the client ends at once */
    public function delete(string $clientId): void
    {
        $this->transaction(function () use ($clientId): void {
            foreach (['oauth_access_tokens', 'oauth_refresh_tokens', 'oauth_authorization_codes', 'oauth_clients'] as $table) {
                $this->query("DELETE FROM `$table` WHERE `client_id` = :client_id", ['client_id' => $clientId]);
            }
        });
    }

    /**
     * Deletes clients that registered themselves more than $hours hours ago and that nobody connected (abandoned or
     * bogus registrations, the registration endpoint is public). Returns the number of deleted clients.
     */
    public function deleteUnused(int $hours): int
    {
        $ids = $this->query("SELECT `m`.`client_id` FROM `mcp_clients` `m`
            WHERE `m`.`created` < NOW() - INTERVAL :hours HOUR AND " . self::UNUSED . "
              AND NOT EXISTS (SELECT 1 FROM `oauth_authorization_codes` `c` WHERE `c`.`client_id` = `m`.`client_id`)",
            ['hours' => $hours])->fetchAll(PDO::FETCH_COLUMN);
        foreach ($ids as $id) {
            $this->delete((string)$id);
        }
        return count($ids);
    }

    /**
     * Clients the mailbox currently has a valid access or refresh token of: the agents connected to the mailbox.
     * connected = first connect in the audit log, last_used = last tool call.
     *
     * @return McpClient[] with connectedAt / lastUsed set
     */
    public function connectedForUser(string $username): array
    {
        $rows = $this->query(self::SELECT . "
            WHERE (EXISTS (SELECT 1 FROM `oauth_refresh_tokens` `r` WHERE `r`.`client_id` = `m`.`client_id` AND `r`.`user_id` = :u1 AND `r`.`expires` > NOW())
                OR EXISTS (SELECT 1 FROM `oauth_access_tokens` `a` WHERE `a`.`client_id` = `m`.`client_id` AND `a`.`user_id` = :u2 AND `a`.`expires` > NOW()))
            ORDER BY `m`.`client_name`, `m`.`client_id`", ['u1' => $username, 'u2' => $username])->fetchAll(PDO::FETCH_ASSOC);
        $clients = [];
        foreach ($rows as $row) {
            $times = $this->query("SELECT
                  MIN(CASE WHEN `event` = 'connect' THEN `created` END) AS `connected`,
                  MAX(CASE WHEN `event` = 'tool_call' THEN `created` END) AS `last_used`
                FROM `mcp_audit_log` WHERE `username` = :username AND `client_id` = :client_id",
                ['username' => $username, 'client_id' => $row['client_id']])->fetch(PDO::FETCH_ASSOC) ?: [];
            $grant = $this->query("SELECT `can_modify`, `can_send` FROM `mcp_grants` WHERE `username` = :username AND `client_id` = :client_id",
                ['username' => $username, 'client_id' => $row['client_id']])->fetch(PDO::FETCH_ASSOC);
            $client = McpClient::fromRow($row);
            $client->grant = $grant ? Grant::fromRow($grant) : new Grant();
            $client->connectedAt = isset($times['connected']) ? (string)$times['connected'] : null;
            $client->lastUsed = isset($times['last_used']) ? (string)$times['last_used'] : null;
            $clients[] = $client;
        }
        return $clients;
    }

    /** Revokes the codes, tokens and permissions one mailbox holds for one client: the mailbox disconnects the agent */
    public function revokeUser(string $clientId, string $username): void
    {
        $this->transaction(function () use ($clientId, $username): void {
            foreach (['oauth_access_tokens', 'oauth_refresh_tokens', 'oauth_authorization_codes'] as $table) {
                $this->query("DELETE FROM `$table` WHERE `client_id` = :client_id AND `user_id` = :user_id",
                    ['client_id' => $clientId, 'user_id' => $username]);
            }
            $this->query("DELETE FROM `mcp_grants` WHERE `client_id` = :client_id AND `username` = :username",
                ['client_id' => $clientId, 'username' => $username]);
        });
    }

    /** Ends the sessions of all agents of a renamed mailbox, its audit log moves to the new name */
    public function renameUser(string $old, string $new): void
    {
        foreach (['oauth_access_tokens', 'oauth_refresh_tokens', 'oauth_authorization_codes'] as $table) {
            $this->query("DELETE FROM `$table` WHERE `user_id` = :old AND `client_id` IN (SELECT `client_id` FROM `mcp_clients`)",
                ['old' => $old]);
        }
        $this->query("DELETE FROM `mcp_grants` WHERE `username` = :old", ['old' => $old]);
        $this->query("UPDATE `mcp_audit_log` SET `username` = :new WHERE `username` = :old", ['new' => $new, 'old' => $old]);
    }
}
