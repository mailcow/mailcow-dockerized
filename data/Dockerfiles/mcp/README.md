# mcp-mailcow

A hosted [Model Context Protocol](https://modelcontextprotocol.io) server for mailcow. AI agents such as
Claude (claude.ai custom connectors) or any other MCP client connect to `https://<MAILCOW_HOSTNAME>/mcp`.

## Enable

In `mailcow.conf`:

```
SKIP_MCP=n
# optional: public URL if mailcow is behind a reverse proxy on another host/port
#MCP_BASE_URL=https://mail.example.org
# optional: days to keep the audit log (default 90)
MCP_AUDIT_RETENTION_DAYS=90
```

Then `docker compose up -d`. The nginx image must contain the `bootstrap.py` of this version.

## How agents log in

The server is an OAuth 2.1 protected resource. Its authorization server is mailcow's own OAuth2 server:

| What | Where |
| --- | --- |
| Protected resource metadata (RFC 9728) | `/.well-known/oauth-protected-resource/mcp` |
| Authorization server metadata (RFC 8414) | `/.well-known/oauth-authorization-server` |
| Dynamic client registration (RFC 7591) | `/oauth/register` |
| Authorize (PKCE S256 required for MCP clients) | `/oauth/authorize` |
| Token | `/oauth/token` |

1. The agent registers itself at `/oauth/register`. Registered clients nobody connected within an hour are removed; one IPv4 address or IPv6 /64 may hold at most 10 such unused clients.
2. The mailbox user logs in to mailcow and permits access on the consent page, which names the agent and where it returns to.
3. The agent gets an access token that is only accepted by the MCP server if it was issued to a registered MCP
   client. Tokens of other OAuth2 apps are refused.

Admins can use a mailcow API key as bearer token instead (disable with `MCP_DISABLE_API_KEYS=y`).

An admin or domain admin who is logged in as a mailbox ("login as") can permit an agent on the consent page like
the mailbox owner, as with every mailcow OAuth2 app; the agent keeps its token after the admin logs out. With
`MCP_DENY_IMPERSONATED_CONSENT=y` the consent page refuses MCP clients in such a session (the client gets
`access_denied`); other OAuth2 apps are not affected.

## Tools

Mailbox users: `list_folders`, `search_emails`, `read_email`, `send_email`, `move_emails`, `mark_emails`,
`delete_emails`, `create_folder`, `get_my_account`. Mail is read via IMAP (Dovecot master login) and sent via
SMTP submission, so all mailcow sender restrictions apply.

API keys: `server_status`, `list_domains`, `list_mailboxes`, `get_mailbox`, `list_aliases`, `get_logs`,
`get_mail_queue`, `create_mailbox`, `set_mailbox_active`, `create_alias`, `delete_alias` (read-only keys can
only read). These call the mailcow API with the key.

Each login sees only its own tools.

## Audit log and agents

Every tool call, connect and disconnect is written to `mcp_audit_log` with user, agent, tool, a summary
without message contents, result and client IP.

- Users: *User settings → AI agents* lists the connected agents (disconnect ends their access at once) and the
  audit log of the own mailbox.
- Admins: *System → Configuration → OAuth2 Apps → MCP clients* lists registered agents; API:
  `GET /api/v1/get/mcp-client/all`, `GET /api/v1/get/mcp-audit/all`, `POST /api/v1/delete/mcp-client`.

## Development

```
pip install -r tests/mcp/requirements-dev.txt
python -m pytest tests/mcp
```
