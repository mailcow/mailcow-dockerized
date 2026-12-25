<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Model;

/**
 * What a mailbox permitted an MCP agent (table `mcp_grants`). Reading is always allowed once the agent is connected;
 * changing mail (move, flag, delete, create and delete folders) and sending mail must be ticked on the consent page.
 * Dovecot and mailcowauth.php enforce it, mcp-mailcow only hides the tools the agent may not use.
 */
final class Grant
{
    public function __construct(public readonly bool $modify = false, public readonly bool $send = false)
    {
    }

    /** The checkboxes of the consent page (oauth/authorize.twig): unticked or missing means not permitted */
    public static function fromConsent(array $post): self
    {
        return new self(($post['mcp_modify'] ?? '') === '1', ($post['mcp_send'] ?? '') === '1');
    }

    public static function fromRow(array $row): self
    {
        return new self((int)($row['can_modify'] ?? 0) === 1, (int)($row['can_send'] ?? 0) === 1);
    }

    /** For the API and mcp-mailcow */
    public function toArray(): array
    {
        return ['read' => true, 'modify' => $this->modify, 'send' => $this->send];
    }

    /**
     * Global ACL file (data/conf/dovecot/auth/<name>.acl) Dovecot applies to the IMAP login on top of the user's rights,
     * null if the agent may change mail: then it has the rights of the user
     */
    public function dovecotAcl(): ?string
    {
        return $this->modify ? null : ($this->send ? 'mcp-read-send' : 'mcp-read');
    }

    /** For the audit log, e.g. "read, change, send" */
    public function describe(): string
    {
        return implode(', ', array_merge(['read'], $this->modify ? ['change'] : [], $this->send ? ['send'] : []));
    }
}
