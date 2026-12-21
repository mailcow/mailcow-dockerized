<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Model\Grant;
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
 * - introspect(), audit(), account(): the internal endpoint of mcp-mailcow (data/conf/phpfpm/mcp-internal), i.e. the
 *   authorization server that issued the token. Everything is looked up from the token the caller presents, never
 *   from a user name the caller sends.
 */
class TokenService
{
    public const KIND_MAILBOX = 'mailbox';
    public const KIND_API = 'api';

    private const OAUTH_TOKEN = '/^[0-9a-f]{40}$/';
    private const API_KEY = '/^[A-Za-z0-9-]{16,255}$/';
    private const MAIL_LOGIN = '/^[0-9a-f]{64}$/';
    /** Seconds a mail login is valid: one tool call (IMAP, and SMTP for send_email) */
    public const MAIL_LOGIN_TTL = 300;

    public function __construct(private TokenRepository $tokens, private AuditRepository $audit, private bool $allowApiKeys = true,
        private ?MailLoginStore $logins = null, private ?\Closure $warn = null)
    {
        $this->warn ??= error_log(...);
    }

    /**
     * Exchanges a valid MCP access token for a mail login of its mailbox: a random secret mcp-mailcow uses as the
     * IMAP/SMTP password instead of the token. Null if the token is not a valid mailbox token.
     *
     * @return array{username: string, login: string, expires_in: int}|null
     */
    public function exchange(string $token): ?array
    {
        $info = $this->introspect($token, null);
        if ($info === null || $info['kind'] !== self::KIND_MAILBOX || $this->logins === null) {
            return null;
        }
        $secret = bin2hex(random_bytes(32));
        $this->logins->put($secret, $info['username'], $info['client_id'], self::MAIL_LOGIN_TTL);
        return ['username' => $info['username'], 'login' => $secret, 'expires_in' => self::MAIL_LOGIN_TTL];
    }

    /**
     * Whether $login (from exchange()) lets mcp-mailcow log in as $username for the Dovecot service $service: the
     * login was issued for this mailbox, the mailbox still holds a valid token of the same MCP client (disconnecting
     * the agent ends it), imap needs IMAP access; smtp (Postfix SMTP AUTH) needs SMTP access and "send mail"
     * permitted on the consent page. Other services (pop3, sieve, submission, ...) are never allowed.
     */
    public function mailLogin(string $username, string $login, string $service): bool
    {
        if (preg_match(self::MAIL_LOGIN, $login) !== 1 || $this->logins === null) {
            return false;
        }
        $entry = $this->logins->get($login);
        if ($entry === null || strcasecmp($entry['username'], $username) !== 0) {
            return false;
        }
        $row = $this->tokens->mailboxClient($entry['username'], $entry['client_id']);
        if ($row === null) {
            return false;
        }
        return match (strtolower($service)) {
            'imap' => (string)$row['imap_access'] === '1',
            'smtp' => (string)$row['imap_access'] === '1' && (string)$row['smtp_access'] === '1' && Grant::fromRow($row)->send,
            default => false,
        };
    }

    /**
     * What the token stands for, null if it is not valid:
     *   kind mailbox: username, client_id, client_name, name, expires (unix time), smtp_access, imap_access,
     *                 permissions {read, modify, send}
     *   kind api:     id, access (ro/rw), client_name
     * An API key is only valid from an address of its IP allow list ($clientIp is the client of /mcp).
     */
    public function introspect(string $token, ?string $clientIp): ?array
    {
        if (preg_match(self::OAUTH_TOKEN, $token) === 1) {
            $row = $this->tokens->mailboxToken($token);
            // Every mailbox tool reads the mailbox: without IMAP access the token is of no use
            if ($row === null || (string)$row['imap_access'] !== '1') {
                return null;
            }
            return [
                'kind' => self::KIND_MAILBOX,
                'username' => (string)$row['user_id'],
                'client_id' => (string)$row['client_id'],
                'client_name' => (string)($row['client_name'] ?: $row['client_id']),
                'name' => (string)($row['name'] ?? ''),
                'expires' => isset($row['expires_ts']) ? (int)$row['expires_ts'] : null,
                'imap_access' => (string)$row['imap_access'] === '1',
                'smtp_access' => (string)$row['smtp_access'] === '1',
                'permissions' => Grant::fromRow($row)->toArray(),
            ];
        }
        if ($this->allowApiKeys && preg_match(self::API_KEY, $token) === 1) {
            $row = $this->tokens->apiKey($token);
            if ($row === null) {
                return null;
            }
            if ((string)($row['skip_ip_check'] ?? '0') !== '1' && !self::ipAllowed($clientIp, (string)($row['allow_from'] ?? ''))) {
                ($this->warn)('MCP: API key ' . (int)$row['id'] . ' refused from ' . (filter_var($clientIp, FILTER_VALIDATE_IP) ?: 'an unknown address')
                    . ', not in its IP allow list');
                return null;
            }
            return [
                'kind' => self::KIND_API,
                'id' => (int)$row['id'],
                'access' => (string)$row['access'],
                'client_name' => 'API key ' . ((string)($row['description'] ?? '') ?: $row['id']),
            ];
        }
        return null;
    }

    /**
     * Writes a tool call to the audit log, for the mailbox (or API key) of $token: mcp-mailcow cannot write entries
     * into the log of a mailbox it holds no token for. Returns false if the token is not valid.
     */
    public function audit(string $token, ?string $clientIp, string $tool, string $summary, string $status, ?string $remoteIp): bool
    {
        $info = $this->introspect($token, $clientIp);
        if ($info === null) {
            return false;
        }
        $entry = new AuditEntry();
        if ($info['kind'] === self::KIND_MAILBOX) {
            $entry->username = $info['username'];
            $entry->clientId = $info['client_id'];
        } else {
            $entry->username = 'API';
            $entry->clientId = 'api-key-' . $info['id'];
        }
        $entry->clientName = $info['client_name'];
        $entry->event = AuditEntry::EVENT_TOOL_CALL;
        $entry->tool = mb_substr($tool, 0, 100);
        $entry->summary = mb_substr($summary, 0, 16000);
        $entry->status = in_array($status, [AuditEntry::STATUS_SUCCESS, AuditEntry::STATUS_ERROR, AuditEntry::STATUS_DENIED], true)
            ? $status : AuditEntry::STATUS_ERROR;
        $entry->remoteIp = ($remoteIp !== null && filter_var($remoteIp, FILTER_VALIDATE_IP) !== false) ? $remoteIp : null;
        $this->audit->add($entry);
        return true;
    }

    /** get_my_account: the token's own mailbox, null if the token is not a valid mailbox token */
    public function account(string $token): ?array
    {
        $info = $this->introspect($token, null);
        if ($info === null || $info['kind'] !== self::KIND_MAILBOX) {
            return null;
        }
        return $this->tokens->account($info['username']);
    }

    public function pruneAudit(int $days): int
    {
        return $this->tokens->pruneAudit($days);
    }

    /** $ip is in the IP allow list of an API key (addresses and networks separated by spaces, commas, semicolons or lines) */
    public static function ipAllowed(?string $ip, string $allowFrom): bool
    {
        $address = @inet_pton(trim((string)$ip));
        if ($address === false) {
            return false;
        }
        foreach (preg_split('/[\s,;]+/', $allowFrom, -1, PREG_SPLIT_NO_EMPTY) as $entry) {
            [$net, $bits] = array_pad(explode('/', $entry, 2), 2, null);
            $network = @inet_pton($net);
            if ($network === false || strlen($network) !== strlen($address)) {
                continue;
            }
            $max = strlen($address) * 8;
            $bits = ($bits === null) ? $max : (ctype_digit($bits) ? (int)$bits : -1);
            if ($bits < 0 || $bits > $max) {
                continue;
            }
            $bytes = intdiv($bits, 8);
            $rest = $bits % 8;
            if (substr($address, 0, $bytes) !== substr($network, 0, $bytes)) {
                continue;
            }
            if ($rest === 0 || ((ord($address[$bytes]) ^ ord($network[$bytes])) & (0xFF << (8 - $rest)) & 0xFF) === 0) {
                return true;
            }
        }
        return false;
    }
}
