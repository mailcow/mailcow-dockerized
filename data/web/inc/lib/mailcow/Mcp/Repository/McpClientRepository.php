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
    private const SELECT = "SELECT `m`.`client_id`, `m`.`client_name`, `m`.`token_endpoint_auth_method`,
          `m`.`created`, `o`.`client_secret`, `o`.`redirect_uri`,
          (SELECT COUNT(DISTINCT `t`.`user_id`) FROM `oauth_refresh_tokens` `t`
            WHERE `t`.`client_id` = `m`.`client_id` AND `t`.`expires` > NOW()) AS `active_users`
        FROM `mcp_clients` `m` JOIN `oauth_clients` `o` ON `o`.`client_id` = `m`.`client_id`";

    /** What an agent holds, the grants first: see whileConnected() */
    private const SESSIONS = ['mcp_grants', 'oauth_access_tokens', 'oauth_refresh_tokens', 'oauth_authorization_codes'];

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

    /** Clients nobody connected yet (see deleteUnused), of all or registered from $remoteBlock (IPv4 /24 or IPv6 /48) */
    public function countUnused(?string $remoteBlock = null): int
    {
        return (int)$this->query("SELECT COUNT(*) FROM `mcp_clients` WHERE `permanent` = 0" . ($remoteBlock === null ? '' : " AND `remote_block` = :remote_block"),
            $remoteBlock === null ? [] : ['remote_block' => $remoteBlock])->fetchColumn();
    }

    /** Stores the OAuth2 client (authorization code and refresh token grants, scope profile) and its MCP data */
    public function insert(McpClient $client, ?string $remoteBlock = null): void
    {
        $this->transaction(function () use ($client, $remoteBlock): void {
            $this->query("INSERT INTO `oauth_clients` (`client_id`, `client_secret`, `redirect_uri`, `grant_types`, `scope`)
                VALUES (:client_id, :client_secret, :redirect_uri, 'authorization_code refresh_token', 'profile')", [
                'client_id' => $client->clientId,
                'client_secret' => $client->clientSecret,
                'redirect_uri' => implode(' ', $client->redirectUris),
            ]);
            $this->query("INSERT INTO `mcp_clients` (`client_id`, `client_name`, `token_endpoint_auth_method`, `permanent`, `remote_block`)
                VALUES (:client_id, :client_name, :method, :permanent, :remote_block)", [
                'client_id' => $client->clientId,
                'client_name' => $client->clientName,
                'method' => $client->tokenEndpointAuthMethod,
                'permanent' => (int)$client->permanent,
                'remote_block' => $remoteBlock,
            ]);
        });
    }

    /**
     * A mailbox connected the client: stores what it permitted, and keeps the client until an admin deletes it. One
     * client can serve a whole company (ChatGPT, Gemini), which cannot register it again when its last user disconnects.
     */
    public function connect(string $clientId, string $username, Grant $grant): void
    {
        $this->transaction(function () use ($clientId, $username, $grant): void {
            $this->query("UPDATE `mcp_clients` SET `permanent` = 1 WHERE `client_id` = :client_id", ['client_id' => $clientId]);
            $this->query("REPLACE INTO `mcp_grants` (`username`, `client_id`, `can_modify`, `can_send`) VALUES (:username, :client_id, :modify, :send)",
                ['username' => $username, 'client_id' => $clientId, 'modify' => (int)$grant->modify, 'send' => (int)$grant->send]);
        });
    }

    /** The MCP client and the mailbox a refresh token or an authorization code belongs to, null for other OAuth2 apps */
    public function ownerOf(string $refreshTokenOrCode): ?array
    {
        return $this->query("SELECT `user_id`, `client_id` FROM `mcp_clients` JOIN (
              SELECT `user_id`, `client_id` FROM `oauth_refresh_tokens` WHERE `refresh_token` = :token
              UNION ALL SELECT `user_id`, `client_id` FROM `oauth_authorization_codes` WHERE `authorization_code` = :code) `t` USING (`client_id`)",
            ['token' => $refreshTokenOrCode, 'code' => $refreshTokenOrCode])->fetch(PDO::FETCH_ASSOC) ?: null;
    }

    /**
     * Runs $issue, which exchanges a refresh token or an authorization code of $owner for new tokens, while no one can
     * disconnect the agent: it holds the grant, which every disconnect deletes first. Otherwise an exchange that read its
     * token just before the disconnect would store new ones after it. Null without a grant: the agent is not connected.
     */
    public function whileConnected(array $owner, callable $issue): mixed
    {
        return $this->transaction(function () use ($owner, $issue): mixed {
            $grant = $this->query("SELECT 1 FROM `mcp_grants` WHERE `username` = :user_id AND `client_id` = :client_id FOR UPDATE", $owner);
            return $grant->fetchColumn() === false ? null : $issue();
        });
    }

    /** @return string[] the mailboxes that permitted the client and did not disconnect it */
    public function usersOf(string $clientId): array
    {
        return $this->query("SELECT `username` FROM `mcp_grants` WHERE `client_id` = :client_id",
            ['client_id' => $clientId])->fetchAll(PDO::FETCH_COLUMN);
    }

    /** Deletes all codes, tokens and permissions of the client: every session of the client ends at once */
    public function revokeAll(string $clientId): void
    {
        $this->deleteFrom(self::SESSIONS, $clientId);
    }

    /** Deletes the client itself too */
    public function delete(string $clientId): void
    {
        $this->deleteFrom([...self::SESSIONS, 'oauth_clients'], $clientId);
    }

    /** @param string[] $tables */
    private function deleteFrom(array $tables, string $clientId): void
    {
        $this->transaction(function () use ($tables, $clientId): void {
            foreach ($tables as $table) {
                $this->query("DELETE FROM `$table` WHERE `client_id` = :client_id", ['client_id' => $clientId]);
            }
        });
    }

    /**
     * Deletes clients that registered themselves more than $hours hours ago and that nobody connected (abandoned or
     * bogus registrations, the registration endpoint is public). Consent makes a client permanent (connect()).
     */
    public function deleteUnused(int $hours): void
    {
        $this->query("DELETE FROM `oauth_clients` WHERE `client_id` IN (SELECT `client_id` FROM `mcp_clients`
            WHERE `permanent` = 0 AND `created` < NOW() - INTERVAL :hours HOUR)", ['hours' => $hours]);
    }

    /** Deletes the oldest client nobody connected of the network that holds the most of them */
    public function evictUnused(): void
    {
        $clientId = $this->query("SELECT `m`.`client_id` FROM `mcp_clients` `m`
            JOIN (SELECT `remote_block` FROM `mcp_clients` WHERE `permanent` = 0
              GROUP BY `remote_block` ORDER BY COUNT(*) DESC, MIN(`created`) LIMIT 1) `b` ON `b`.`remote_block` <=> `m`.`remote_block`
            WHERE `m`.`permanent` = 0 ORDER BY `m`.`created`, `m`.`client_id` LIMIT 1")->fetchColumn();
        // Still unused: a mailbox may have connected it meanwhile
        $this->query("DELETE FROM `oauth_clients` WHERE `client_id` IN (SELECT `client_id` FROM `mcp_clients`
            WHERE `permanent` = 0 AND `client_id` = :client_id)", ['client_id' => (string)$clientId]);
    }

    /** The user ACL "mcp": the mailbox may use agents (TokenRepository checks it for every token too) */
    public function mayUseAgents(string $username): bool
    {
        return $this->query("SELECT 1 FROM `user_acl` WHERE `username` = :username AND `mcp` = 1", ['username' => $username])->fetchColumn() !== false;
    }

    /**
     * Clients the mailbox permitted and currently has a valid access or refresh token of: the agents connected to the mailbox.
     * connected = when the mailbox permitted it (connect() stores a new grant), last_used = last tool call since then.
     *
     * @return McpClient[] with connectedAt / lastUsed set
     */
    public function connectedForUser(string $username): array
    {
        $rows = $this->query("SELECT `c`.*, `g`.`can_modify`, `g`.`can_send`, `g`.`modified` AS `connected`,
                (SELECT MAX(`created`) FROM `mcp_audit_log` `l` WHERE `l`.`username` = :u1 AND `l`.`client_id` = `c`.`client_id`
                  AND `l`.`event` = 'tool_call' AND `l`.`created` >= `g`.`modified`) AS `last_used`
            FROM (" . self::SELECT . ") `c` JOIN `mcp_grants` `g` ON `g`.`client_id` = `c`.`client_id` AND `g`.`username` = :u2
            WHERE `c`.`client_id` IN (SELECT `client_id` FROM `oauth_refresh_tokens` WHERE `user_id` = :u3 AND `expires` > NOW()
                UNION SELECT `client_id` FROM `oauth_access_tokens` WHERE `user_id` = :u4 AND `expires` > NOW())
            ORDER BY `c`.`client_name`, `c`.`client_id`", array_fill_keys(['u1', 'u2', 'u3', 'u4'], $username))->fetchAll(PDO::FETCH_ASSOC);
        return array_map([McpClient::class, 'fromRow'], $rows);
    }

    /** Revokes the codes, tokens and permissions one mailbox holds for one client: the mailbox disconnects the agent */
    public function revokeUser(string $clientId, string $username): void
    {
        $this->transaction(function () use ($clientId, $username): void {
            // The grant first, see whileConnected()
            $this->query("DELETE FROM `mcp_grants` WHERE `client_id` = :client_id AND `username` = :username",
                ['client_id' => $clientId, 'username' => $username]);
            foreach (['oauth_access_tokens', 'oauth_refresh_tokens', 'oauth_authorization_codes'] as $table) {
                $this->query("DELETE FROM `$table` WHERE `client_id` = :client_id AND `user_id` = :user_id",
                    ['client_id' => $clientId, 'user_id' => $username]);
            }
        });
    }

    /** Ends the sessions of all agents of a renamed mailbox, its audit log moves to the new name */
    public function renameUser(string $old, string $new): void
    {
        // The grants first, see whileConnected()
        $this->query("DELETE FROM `mcp_grants` WHERE `username` = :old", ['old' => $old]);
        foreach (['oauth_access_tokens', 'oauth_refresh_tokens', 'oauth_authorization_codes'] as $table) {
            $this->query("DELETE FROM `$table` WHERE `user_id` = :old AND `client_id` IN (SELECT `client_id` FROM `mcp_clients`)",
                ['old' => $old]);
        }
        $this->query("UPDATE `mcp_audit_log` SET `username` = :new WHERE `username` = :old", ['new' => $new, 'old' => $old]);
    }
}
