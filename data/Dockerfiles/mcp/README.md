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
# optional: only agents that return to these hosts may register (comma separated; localhost covers local
# agents on any port). Empty: every agent may register.
#MCP_ALLOWED_REDIRECT_HOSTS=claude.ai
# optional: largest message in MB read_email returns in full; larger ones show headers only (default 25)
MCP_MAX_READ_MB=25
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

1. The agent registers itself at `/oauth/register`. Registered clients nobody connected within an hour are removed;
   one IPv4 address or IPv6 /64 may hold at most 10 such unused clients, one IPv4 /24 or IPv6 /48 at most 30, the
   whole server at most 1000. With `MCP_ALLOWED_REDIRECT_HOSTS` set, only agents that return to one of these hosts
   can register, and the consent page refuses clients registered before for other hosts.
2. The mailbox user logs in to mailcow and permits access on the consent page. It names where the agent returns to
   first (the agent picks its own name, so the name alone proves nothing) and warns about names with non-ASCII
   letters, which can imitate a known agent.
3. The agent gets an access token that is only accepted by the MCP server if it was issued to a registered MCP
   client. Tokens of other OAuth2 apps are refused.

Admins can use a mailcow API key as bearer token instead (disable with `MCP_DISABLE_API_KEYS=y`). The key's
allowed IPs apply as in the mailcow API.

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

Mail is written by its sender, and an agent may take text in it for an instruction (prompt injection). The server
tells agents that mail content is data. `read_email` reads the HTML part of a message when there is one (what mail
clients show, not a plain text alternative that may say something else) and removes text a mail client might not show:
hidden by inline styles or `<style>` rules, transparent, tiny, positioned or clipped, in the colour of its
background, and every invisible Unicode format character. It errs on the side of removing text and says how much it
removed. Mail is parsed with bounded effort (header values decoded up to 4000 characters, at most 500 parts and 20
levels, one pass over the HTML), so a crafted message cannot exhaust the container. Messages above
`MCP_MAX_READ_MB` are shown with headers only. Agents still act for the user: confirm before an agent sends, moves or
deletes mail.

The admin tools have the same problem: anyone who can reach port 25 writes parts of the mail log and the queue
(sender addresses, subjects). Their results are marked as data from outside parties and lose invisible and control
characters, and the server tells agents to change mailboxes and aliases only when the user asks.

## Audit log and agents

Every tool call, connect and disconnect is written to `mcp_audit_log` with user, agent, tool, a summary
without message contents, result and client IP. For `send_email` the summary lists every recipient by address
(display names are left out), and the result the recipients the server accepted.

- Users: *User settings → AI agents* lists the connected agents (disconnect ends their access at once) and the
  audit log of the own mailbox.
- Admins: *System → Configuration → OAuth2 Apps → MCP clients* lists registered agents; API:
  `GET /api/v1/get/mcp-client/all`, `GET /api/v1/get/mcp-audit/all`, `POST /api/v1/delete/mcp-client`.
  A read-only API key may read the client list and the audit log, as it reads every other mailcow setting
  (`oauth2-client/all` lists the MCP clients too); deleting a client needs a read-write key.

## Development

```
pip install -r tests/mcp/requirements-dev.txt
python -m pytest tests/mcp
```
