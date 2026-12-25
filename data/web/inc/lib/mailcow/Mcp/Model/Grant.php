<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Model;

/**
 * What a mailbox permitted an MCP agent (table `mcp_grants`). Reading is always allowed once the agent is connected;
 * changing mail (move, flag, delete, create folders) and sending mail must be ticked on the consent page.
 * $shared: the mailboxes shared with the user through mailbox groups that the agent may use as well, also ticked there.
 */
final class Grant
{
    /** @param string[] $shared */
    public function __construct(public readonly bool $modify = false, public readonly bool $send = false, public readonly array $shared = [])
    {
    }

    /**
     * The checkboxes of the consent page (oauth/authorize.twig): unticked or missing means not permitted
     *
     * @param string[] $available the mailboxes shared with the user, others are ignored
     */
    public static function fromConsent(array $post, array $available = []): self
    {
        $grant = new self(($post['mcp_modify'] ?? '') === '1', ($post['mcp_send'] ?? '') === '1', array_filter((array)($post['mcp_shared'] ?? []), 'is_string'));
        return $grant->limitedTo($available);
    }

    public static function fromRow(array $row): self
    {
        $shared = json_decode((string)($row['shared_mailboxes'] ?? ''), true);
        return new self((int)($row['can_modify'] ?? 0) === 1, (int)($row['can_send'] ?? 0) === 1, is_array($shared) ? $shared : []);
    }

    /**
     * Only the shared mailboxes the user can still open: a group may have lost the access, or the user the group
     *
     * @param string[] $available
     */
    public function limitedTo(array $available): self
    {
        return new self($this->modify, $this->send, array_values(array_intersect($available, $this->shared)));
    }

    /** For the API and mcp-mailcow */
    public function toArray(): array
    {
        return ['read' => true, 'modify' => $this->modify, 'send' => $this->send, 'shared' => $this->shared];
    }

    /** For the audit log, e.g. "read, change, send, shared mailboxes: info@example.org" */
    public function describe(): string
    {
        return implode(', ', array_merge(['read'], $this->modify ? ['change'] : [], $this->send ? ['send'] : [],
            $this->shared ? ['shared mailboxes: ' . implode(' ', $this->shared)] : []));
    }
}
