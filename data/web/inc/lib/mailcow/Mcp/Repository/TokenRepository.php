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
    /**
     * The token's mailbox (active, of an active domain, not shared: nobody logs in to a shared mailbox), its protocol
     * access and its grant for the agent. Without a grant the token is worth nothing: a token refresh that ran while
     * the agent was disconnected may store new tokens afterwards. Nor is it without the user ACL "mcp".
     */
    private const MAILBOX_TOKEN = "SELECT `t`.`user_id`, `t`.`client_id`, UNIX_TIMESTAMP(`t`.`expires`) AS `expires_ts`,
              `c`.`client_name`, `o`.`redirect_uri`, `m`.`name`,
              COALESCE(JSON_VALUE(`m`.`attributes`, '$.imap_access'), '1') AS `imap_access`,
              COALESCE(JSON_VALUE(`m`.`attributes`, '$.smtp_access'), '1') AS `smtp_access`,
              `g`.`can_modify`, `g`.`can_send`
            FROM `oauth_access_tokens` `t`
            JOIN `mcp_clients` `c` ON `c`.`client_id` = `t`.`client_id`
            JOIN `oauth_clients` `o` ON `o`.`client_id` = `t`.`client_id`
            JOIN `mailbox` `m` ON `m`.`username` = `t`.`user_id` AND `m`.`active` = '1'
              AND COALESCE(JSON_VALUE(`m`.`attributes`, '$.shared'), '0') != '1'
            JOIN `domain` `d` ON `d`.`domain` = `m`.`domain` AND `d`.`active` = '1'
            JOIN `user_acl` `a` ON `a`.`username` = `m`.`username` AND `a`.`mcp` = 1
            JOIN `mcp_grants` `g` ON `g`.`username` = `t`.`user_id` AND `g`.`client_id` = `t`.`client_id`";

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

    /**
     * find_contacts of mcp-mailcow: contacts in the SOGo address books of the mailbox, and mailboxes of its domain if
     * the domain has a global address list. Each word must be in one of the searched fields.
     *
     * @param string[] $words
     * @return array<int, array<string, ?string>> name, email (several addresses separated by commas), organization,
     *         phone, address_book (null: the global address list)
     */
    public function contacts(string $username, array $words, int $limit): array
    {
        $personal = $domain = '';
        $params = ['username' => $username];
        foreach (array_values($words) as $i => $word) {
            $personal .= " AND CONCAT_WS('\n', `q`.`c_cn`, `q`.`c_givenname`, `q`.`c_sn`, `q`.`c_mail`, `q`.`c_o`) LIKE :word$i";
            $domain .= " AND CONCAT_WS('\n', `m`.`name`, `m`.`username`) LIKE :word$i";
            $params["word$i"] = '%' . addcslashes($word, '\\%_') . '%';
        }
        $own = $this->query("SELECT `q`.`c_cn` AS `name`, `q`.`c_mail` AS `email`, `q`.`c_o` AS `organization`,
              `q`.`c_telephonenumber` AS `phone`, `f`.`c_foldername` AS `address_book`
            FROM `sogo_quick_contact` `q`
            JOIN `sogo_folder_info` `f` ON `f`.`c_folder_id` = `q`.`c_folder_id`
            WHERE `f`.`c_path2` = :username AND `f`.`c_folder_type` = 'Contact' AND `q`.`c_component` = 'vcard'
              AND `q`.`c_mail` LIKE '%@%'$personal
            ORDER BY `q`.`c_cn` LIMIT $limit", $params)->fetchAll(PDO::FETCH_ASSOC);
        $colleagues = $this->query("SELECT `m`.`name`, `m`.`username` AS `email`, NULL AS `organization`, NULL AS `phone`, NULL AS `address_book`
            FROM `mailbox` `u`
            JOIN `domain` `d` ON `d`.`domain` = `u`.`domain` AND `d`.`gal` = 1
            JOIN `mailbox` `m` ON `m`.`domain` = `u`.`domain` AND `m`.`active` = '1'
            WHERE `u`.`username` = :username$domain
            ORDER BY `m`.`name` LIMIT $limit", $params)->fetchAll(PDO::FETCH_ASSOC);
        return array_slice(array_merge($own, $colleagues), 0, $limit);
    }

    /** get_my_account of mcp-mailcow: the mailbox, its aliases and the addresses it may send as */
    public function account(string $username): array
    {
        $mailbox = $this->query("SELECT `username`, `name`, `domain`, `quota`, `created` FROM `mailbox` WHERE `username` = :username",
            ['username' => $username])->fetch(PDO::FETCH_ASSOC) ?: [];
        $aliases = $this->query("SELECT `address` FROM `alias` WHERE FIND_IN_SET(:u1, REPLACE(`goto`, ' ', ''))
              AND `address` != :u2 AND `active` = '1' AND `address` NOT LIKE '@%'", ['u1' => $username, 'u2' => $username])
            ->fetchAll(PDO::FETCH_COLUMN);
        // What Postfix lets the mailbox send as (mysql_virtual_sender_acl.cf). @domain stands for a whole domain, * for any address
        $senders = $this->query("SELECT `address` FROM `alias` WHERE FIND_IN_SET(:u1, REPLACE(`goto`, ' ', ''))
              AND `active` = '1' AND `sender_allowed` = '1' AND (`domain` IN (SELECT `domain` FROM `domain` WHERE `active` = '1')
                OR `domain` IN (SELECT `alias_domain` FROM `alias_domain` WHERE `active` = '1'))
            UNION SELECT `send_as` FROM `sender_acl` WHERE `logged_in_as` = :u2
            UNION SELECT CONCAT(SUBSTRING_INDEX(`s`.`send_as`, '@', 1), '@', `a`.`alias_domain`)
              FROM (SELECT `username` AS `send_as` FROM `mailbox` WHERE `username` = :u3
                UNION SELECT `send_as` FROM `sender_acl` WHERE `logged_in_as` = :u4) `s`
              JOIN `alias_domain` `a` ON `a`.`target_domain` = SUBSTRING_INDEX(`s`.`send_as`, '@', -1) AND `a`.`active` = '1'",
            ['u1' => $username, 'u2' => $username, 'u3' => $username, 'u4' => $username])->fetchAll(PDO::FETCH_COLUMN);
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
}
