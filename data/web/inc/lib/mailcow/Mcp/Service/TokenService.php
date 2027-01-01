<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Model\Grant;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Repository\AuditRepository;
use Mailcow\Mcp\Repository\MailLoginStore;
use Mailcow\Mcp\Repository\TokenRepository;

/**
 * The tokens mcp-mailcow works with. mcp-mailcow holds no credential of its own that opens a mailbox: no Dovecot
 * master login and no database access.
 *
 * - exchange() and mailLogin(): the access token an agent sends to mcp-mailcow is never passed on (MCP authorization
 *   spec, no token passthrough). mcp-mailcow exchanges it at the internal endpoint for a separate, short-lived mail
 *   login (random secret, bound to the token's mailbox and MCP client), and logs in to Dovecot (IMAP) and Postfix
 *   (SMTP AUTH, which asks Dovecot) as the mailbox user with that login as the password. mailcowauth.php accepts
 *   it only on the MCP doors (Dovecot's MCP port and Postfix port 592, see McpModule::mailLoginService) and checks
 *   it here, independently of mcp-mailcow: it must belong to exactly this mailbox, and the agent must still be
 *   connected. A bug in mcp-mailcow can therefore not open a mailbox it holds no token for. Access tokens themselves
 *   are never accepted as passwords.
 * - introspect(), audit(), account(), contacts(): the internal endpoint of mcp-mailcow (data/conf/phpfpm/mcp-internal), i.e. the
 *   authorization server that issued the token. Everything is looked up from the token the caller presents, never
 *   from a user name the caller sends.
 */
class TokenService
{
    private const OAUTH_TOKEN = '/^[0-9a-f]{40}$/';
    private const MAIL_LOGIN = '/^[0-9a-f]{64}$/';
    /** Seconds a mail login is valid: one tool call (IMAP, and SMTP for send_email) */
    public const MAIL_LOGIN_TTL = 300;
    /** Seconds a tool call may take to report its result */
    public const AUDIT_RECEIPT_TTL = 3600;

    /** Most contacts of one search */
    public const MAX_CONTACTS = 50;
    /** Longest search text of find_contacts, as in server.py */
    private const MAX_CONTACT_QUERY = 200;

    /** @param string[]|null $allowedRedirectHosts MCP_ALLOWED_REDIRECT_HOSTS, null for anywhere */
    public function __construct(private TokenRepository $tokens, private AuditRepository $audit, private MailLoginStore $logins,
                                private ?array $allowedRedirectHosts = null)
    {
    }

    /**
     * Every mailbox tool reads the mailbox: without IMAP access a token is of no use. Nor is it if the agent returns to
     * an address that is no longer allowed: a shorter MCP_ALLOWED_REDIRECT_HOSTS also ends the access of connected agents.
     */
    private function isUsable(?array $row): bool
    {
        return $row !== null && (string)$row['imap_access'] === '1'
            && ClientRegistrationService::allRedirectsAllowed(McpClient::fromRow($row)->redirectUris, $this->allowedRedirectHosts);
    }

    /**
     * Exchanges a valid MCP access token for a mail login of its mailbox: a random secret mcp-mailcow uses as the
     * IMAP/SMTP password instead of the token. Null if the token is not a valid mailbox token.
     *
     * @return array{username: string, login: string, expires_in: int}|null
     */
    public function exchange(string $token): ?array
    {
        $info = $this->introspect($token);
        if ($info === null) {
            return null;
        }
        $secret = bin2hex(random_bytes(32));
        $this->logins->put($secret, $info['username'], $info['client_id'], self::MAIL_LOGIN_TTL);
        return ['username' => $info['username'], 'login' => $secret, 'expires_in' => self::MAIL_LOGIN_TTL];
    }

    /**
     * What $login (from exchange()) lets mcp-mailcow do as $username at the Dovecot service $service, null if it must not
     * log in: the login was issued for this mailbox, the mailbox still holds a valid token of the same MCP client
     * (disconnecting the agent ends it), imap needs IMAP access; smtp (Postfix SMTP AUTH) needs SMTP access and "send
     * mail" permitted on the consent page. Other services (pop3, sieve, submission, ...) are never allowed. Without
     * "change mail" Dovecot makes the login read-only (Grant::dovecotAcl).
     */
    public function mailLogin(string $username, string $login, string $service): ?Grant
    {
        if (preg_match(self::MAIL_LOGIN, $login) !== 1) {
            return null;
        }
        $entry = $this->logins->get($login);
        if ($entry === null || strcasecmp($entry['username'], $username) !== 0) {
            return null;
        }
        $row = $this->tokens->mailboxClient($entry['username'], $entry['client_id']);
        if (!$this->isUsable($row)) {
            return null;
        }
        $grant = Grant::fromRow($row);
        return match (strtolower($service)) {
            'imap' => $grant,
            'smtp' => (string)$row['smtp_access'] === '1' && $grant->send ? $grant : null,
            default => null,
        };
    }

    /**
     * The mailbox of the token, null if it is not valid: username, client_id, client_name, name, expires (unix time),
     * smtp_access, imap_access, permissions {read, modify, send}
     */
    public function introspect(string $token): ?array
    {
        $row = preg_match(self::OAUTH_TOKEN, $token) === 1 ? $this->tokens->mailboxToken($token) : null;
        if (!$this->isUsable($row)) {
            return null;
        }
        return [
            'username' => (string)$row['user_id'],
            'client_id' => (string)$row['client_id'],
            'client_name' => (string)($row['client_name'] ?: $row['client_id']),
            'name' => (string)($row['name'] ?? ''),
            'expires' => isset($row['expires_ts']) ? (int)$row['expires_ts'] : null,
            'smtp_access' => (string)$row['smtp_access'] === '1',
            'permissions' => Grant::fromRow($row)->toArray(),
        ];
    }

    /**
     * Writes a tool call to the audit log, for the mailbox of $token: mcp-mailcow cannot write entries
     * into the log of a mailbox it holds no token for. Null if the token is not valid.
     *
     * mcp-mailcow records a call before it runs, with status "started", and reports the result with the returned
     * receipt (auditResult), which works even if the token expired or the agent was disconnected meanwhile. Until
     * then the entry is an error without a result.
     */
    public function audit(string $token, string $tool, string $summary, string $status, string $remoteIp): ?string
    {
        $info = $this->introspect($token);
        if ($info === null) {
            return null;
        }
        $entry = new AuditEntry();
        $entry->username = $info['username'];
        $entry->clientId = $info['client_id'];
        $entry->clientName = $info['client_name'];
        $entry->event = AuditEntry::EVENT_TOOL_CALL;
        $entry->tool = mb_substr($tool, 0, 100);
        $entry->summary = $status === 'started' ? ltrim($summary . '; no result reported', '; ') : $summary;
        $entry->status = self::auditStatus($status);
        $entry->remoteIp = filter_var($remoteIp, FILTER_VALIDATE_IP) ?: null;
        $this->audit->add($entry);
        $receipt = bin2hex(random_bytes(32));
        $this->logins->putReceipt($receipt, (int)$entry->id, self::AUDIT_RECEIPT_TTL);
        return $receipt;
    }

    /** The result of a call recorded with audit(). False if the receipt is unknown, used or expired. */
    public function auditResult(string $receipt, string $summary, string $status): bool
    {
        $id = $this->logins->takeReceipt($receipt);
        if ($id === null) {
            return false;
        }
        $this->audit->finish($id, $summary, self::auditStatus($status));
        return true;
    }

    private static function auditStatus(string $status): string
    {
        return in_array($status, [AuditEntry::STATUS_SUCCESS, AuditEntry::STATUS_DENIED], true) ? $status : AuditEntry::STATUS_ERROR;
    }

    /**
     * find_contacts: contacts of the token's mailbox that match all words of $query, null if the token is not a valid
     * mailbox token
     */
    public function contacts(string $token, string $query): ?array
    {
        $info = $this->introspect($token);
        if ($info === null) {
            return null;
        }
        $words = preg_split('/[\s,;]+/u', mb_substr($query, 0, self::MAX_CONTACT_QUERY), -1, PREG_SPLIT_NO_EMPTY) ?: [];
        return $words === [] ? [] : $this->tokens->contacts($info['username'], $words, self::MAX_CONTACTS);
    }

    /** get_my_account: the token's own mailbox, null if the token is not a valid mailbox token */
    public function account(string $token): ?array
    {
        $info = $this->introspect($token);
        if ($info === null) {
            return null;
        }
        return $this->tokens->account($info['username']);
    }
}
