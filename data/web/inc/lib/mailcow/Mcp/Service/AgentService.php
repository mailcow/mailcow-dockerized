<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Service;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\Dovecot\Service\DovecotService;
use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Model\Grant;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Repository\AuditRepository;
use Mailcow\Mcp\Repository\McpClientRepository;

/**
 * The agents (MCP clients) of the logged-in mailbox user and their audit log: list the connected agents,
 * disconnect one (revokes the tokens of this mailbox only), read the own audit log.
 * Admins read the audit log of all mailboxes, and remove an agent from all of them.
 */
class AgentService
{
    /** Entries in one answer */
    public const AUDIT_LIMIT = 1000;

    public function __construct(private McpClientRepository $clients, private AuditRepository $audit, private Context $context,
        private DovecotService $dovecot, private ?string $remoteIp = null)
    {
    }

    /** @return McpClient[] agents connected to the own mailbox; [] for other roles */
    public function connected(): array
    {
        return $this->isMailboxUser() ? $this->clients->connectedForUser((string)$this->context->username) : [];
    }

    /**
     * Ends the sessions of an agent for the own mailbox and logs it. Also drops the mailbox from Dovecot's auth cache,
     * which would otherwise accept a mail login the agent got before for up to auth_cache_ttl.
     *
     * @throws UserError access_denied, mcp_client_unknown
     */
    public function disconnect(string $clientId): McpClient
    {
        $this->requireMailboxUser();
        $client = $this->clients->find($clientId) ?? throw new UserError('mcp_client_unknown', [$clientId]);
        $this->clients->revokeUser($clientId, (string)$this->context->username);
        $this->flushAuthCache([(string)$this->context->username]);
        $this->log($client, AuditEntry::EVENT_DISCONNECT, 'Disconnected in the mailcow UI');
        return $client;
    }

    /**
     * An admin ends the sessions of an agent for all mailboxes, or deletes it: disconnect() for all its mailboxes.
     *
     * @throws UserError access_denied, mcp_client_unknown
     */
    public function disconnectAll(string $clientId, bool $delete = false): McpClient
    {
        $this->requireAdmin();
        $client = $this->clients->find($clientId) ?? throw new UserError('mcp_client_unknown', [$clientId]);
        $users = $this->clients->usersOf($clientId);
        $delete ? $this->clients->delete($clientId) : $this->clients->revokeAll($clientId);
        $this->flushAuthCache($users);
        foreach ($users as $username) {
            $this->log($client, AuditEntry::EVENT_DISCONNECT, $delete ? 'Deleted by an admin' : 'Disconnected by an admin', $username);
        }
        return $client;
    }

    /** The admin allows the logged-in mailbox to use agents (user ACL "mcp"), whoever is logged in as it */
    public function allowed(): bool
    {
        return $this->isMailboxUser() && $this->clients->mayUseAgents((string)$this->context->username);
    }

    /** The agent and mailbox a refresh token or authorization code was issued to, null for other OAuth2 apps */
    public function ownerOf(string $refreshTokenOrCode): ?array
    {
        return $this->clients->ownerOf($refreshTokenOrCode);
    }

    /** Issues new tokens to an agent (oauth/token.php), never while it is being disconnected. Null if it is not connected */
    public function issueTokens(array $owner, callable $issue): mixed
    {
        return $this->clients->whileConnected($owner, $issue);
    }

    /**
     * Called after the mailbox user permitted a client on the consent page: stores what the agent may do beyond
     * reading (replacing an earlier choice) and logs it. From now on the client is kept until an admin deletes it.
     * Does nothing for other OAuth2 apps. Like disconnect(), it drops the mailbox from Dovecot's auth cache, so that a
     * cached SMTP mail login ends when "send mail" is unticked. $impersonatedBy is the admin who is logged in as the user.
     */
    public function recordConnect(string $clientId, Grant $grant, string $redirectUri, ?string $impersonatedBy = null): void
    {
        $client = $this->clients->find($clientId);
        if ($client === null || !$this->isMailboxUser()) {
            return;
        }
        $this->clients->connect($clientId, (string)$this->context->username, $grant);
        $this->flushAuthCache([(string)$this->context->username]);
        $this->log($client, AuditEntry::EVENT_CONNECT, 'Permitted on the consent page: ' . $grant->describe() .
            ' (redirect to ' . McpClient::returnsTo($redirectUri) . ')' .
            ($impersonatedBy === null ? '' : ", by $impersonatedBy, logged in as this mailbox"));
    }

    /** Hook of the mailbox rename: agents stay with neither name, the user connects them again */
    public function onMailboxRenamed(string $old, string $new): void
    {
        $this->clients->renameUser($old, $new);
    }

    /**
     * Newest audit entries: mailbox users see their own, admins those of all mailboxes or of $username.
     *
     * @return AuditEntry[]
     */
    public function auditLog(?string $username = null, int $limit = self::AUDIT_LIMIT): array
    {
        if ($this->context->hasAdminRights()) {
            return $this->audit->latest($username, $limit);
        }
        if ($this->isMailboxUser() && ($username === null || $username === $this->context->username)) {
            return $this->audit->latest((string)$this->context->username, $limit);
        }
        return [];
    }

    /**
     * One page of the audit log for the DataTables $request: mailbox users search their own entries, admins those of all
     * mailboxes. Never the whole log at once.
     *
     * @throws AccessDenied for other roles
     */
    public function searchAuditLog(array $request): array
    {
        if (!$this->context->hasAdminRights()) {
            $this->requireMailboxUser();
        }
        $length = (int)($request['length'] ?? 0);
        $request['start'] = max(0, (int)($request['start'] ?? 0));
        $request['length'] = $length >= 1 ? min($length, self::AUDIT_LIMIT) : self::AUDIT_LIMIT;
        return $this->audit->search($this->context->hasAdminRights() ? null : (string)$this->context->username, $request);
    }

    /** @throws AccessDenied unless an admin (login or read-write API key) */
    public function requireAdmin(): void
    {
        $this->context->requireAdmin();
    }

    /** @throws AccessDenied */
    public function requireMailboxUser(): void
    {
        if (!$this->isMailboxUser()) {
            throw new AccessDenied();
        }
    }

    private function isMailboxUser(): bool
    {
        return $this->context->isUser() && $this->context->username !== null && $this->context->username !== '';
    }

    private function log(McpClient $client, string $event, string $summary, ?string $username = null): void
    {
        $entry = new AuditEntry();
        $entry->username = $username ?? (string)$this->context->username;
        $entry->clientId = $client->clientId;
        $entry->clientName = $client->clientName;
        $entry->event = $event;
        $entry->summary = $summary;
        $entry->remoteIp = $this->remoteIp;
        $this->audit->add($entry);
    }

    /** Best effort: the tokens are gone either way, a cached login then ends with auth_cache_ttl */
    private function flushAuthCache(array $usernames): void
    {
        try {
            $this->dovecot->flushAuthCache($usernames);
        } catch (\Throwable $e) {
            error_log('MCP: could not flush the Dovecot auth cache: ' . $e->getMessage());
        }
    }
}
