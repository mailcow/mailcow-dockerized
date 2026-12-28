# mcp-mailcow

A hosted [Model Context Protocol](https://modelcontextprotocol.io) server for mailcow. AI agents such as Claude, ChatGPT
or Gemini connect to `https://<MAILCOW_HOSTNAME>/mcp` and work with the mailbox of the user who permitted them.

## Enable

In `mailcow.conf`:

```
SKIP_MCP=n
# optional: public URL if mailcow is behind a reverse proxy on another host/port
#MCP_BASE_URL=https://mail.example.org
# optional: days to keep the audit log (default 90)
MCP_AUDIT_RETENTION_DAYS=90
# optional: only agents that return to these hosts may register and work (comma separated; localhost covers local
# agents on any port). Empty: every agent may. Connected agents that return elsewhere lose their access.
#MCP_ALLOWED_REDIRECT_HOSTS=claude.ai
# admins logged in as a mailbox ("login as") may not connect agents to it (default y)
MCP_DENY_IMPERSONATED_CONSENT=y
```

Then `docker compose up -d`. After a manual `git pull` (without `update.sh`), also run
`docker compose restart dovecot-mailcow postfix-mailcow php-fpm-mailcow`: they would not listen on the new ports.

Which mailboxes may use agents is a user permission, "Connect AI agents (MCP)", next to the one for app passwords (ACL of
the mailbox and mailbox templates, `mcp` in the API). It is on by default. Without it a mailbox cannot connect agents, and
connected ones stop working until it is back.

If you attach nginx-mailcow to further Docker networks (a reverse proxy network, for example), containers there reach
its ports 9083, 11993 and 592 while the MCP server is on. All three require a valid MCP token or mail login.

## How agents log in

The server is an OAuth 2.1 protected resource. Its authorization server is mailcow's own OAuth2 server:

| What | Where |
| --- | --- |
| Protected resource metadata (RFC 9728) | `/.well-known/oauth-protected-resource/mcp` |
| Authorization server metadata (RFC 8414) | `/.well-known/oauth-authorization-server` |
| Dynamic client registration (RFC 7591) | `/oauth/register` |
| Authorize (PKCE S256 required for MCP clients) | `/oauth/authorize` |
| Token | `/oauth/token` |

1. The agent registers itself, or an admin adds a client for it. A client nobody connects within an hour is removed, when
   the next one registers or overnight. There are at most 30 of them per public IPv4 /24 or IPv6 /48 and 1000 in total;
   then a new one replaces the oldest of the network that has the most. Once a mailbox permitted it, it stays until an
   admin deletes it, because one client can serve a whole company.
2. The user logs in to mailcow (with any 2FA setup or password change that is required) and permits access on the
   consent page. An invalid request ends in an error page and never redirects to the agent: anyone can register one, so
   mailcow would forward to any address. The consent page names where the agent returns to first: the agent picks its own
   name, so the name alone proves nothing. Reading is always allowed; changing mail and sending mail are two checkboxes,
   unticked by default. To change them later, the user connects the agent again.
3. The agent gets an access token for the MCP server. Tokens of other OAuth2 apps are refused.

A shared mailbox has no login, so no agent either. Renaming a mailbox disconnects its agents.

### ChatGPT and Gemini Enterprise

ChatGPT (developer mode, web): create an app with the server URL `https://<MAILCOW_HOSTNAME>/mcp` and OAuth. It registers
itself; each user then logs in with their own mailbox.

Gemini Enterprise (custom MCP server data store) cannot register itself:

1. In mailcow: *System → Configuration → OAuth2 Apps → Add MCP client*, redirect URI
   `https://vertexaisearch.cloud.google.com/oauth-redirect`. The client ID and secret are then in the table of OAuth2
   clients.
2. In Gemini: MCP server URL `https://<MAILCOW_HOSTNAME>/mcp`, authorization URL
   `https://<MAILCOW_HOSTNAME>/oauth/authorize`, token URL `https://<MAILCOW_HOSTNAME>/oauth/token`, the client ID and
   secret, scope `profile` and "Enable PKCE Support" ticked.

Google accepts only RSA and P-256 certificates: set `ACME_KEY_TYPE=rsa` (new installations default to `ecdsa`, P-384).
With `MCP_ALLOWED_REDIRECT_HOSTS` set, add `chatgpt.com` or `vertexaisearch.cloud.google.com`.

## Security

- **No credential of its own.** mcp-mailcow has no Dovecot master login and no database access. For each tool call it
  exchanges the agent's token at mailcow (nginx port 9083) for a mail login of that mailbox: a random secret, valid
  5 minutes, stored as a hash in Redis. It logs in to Dovecot and Postfix as the user with it.
- **Own ports.** `mailcowauth.php` accepts mail logins only on Dovecot port 11993 and Postfix port 592, only for the mailbox
  they were issued for, and only while the agent is connected. Passwords are refused there. No port is published.
- **Permissions are enforced by the mail servers,** not only by mcp-mailcow. Without "change mail", Dovecot makes the
  login read-only, in the user's own and in shared folders (`data/conf/dovecot/auth/mcp-read*.acl`). With "send mail", the
  login can also add mail, to any folder: the ACL cannot name Sent only. Without "change mail", that copy stays unread.
  Subscriptions of folders are not covered by ACLs. Without "send mail", there is no login at Postfix.
- **Own network.** mcp-mailcow shares an internal network with nginx only, which forwards the two mail ports. nginx's
  public ports and its internal ports 8081, 9081 and 9082 refuse it, own server blocks on other ports do not. As in every Docker network, it can still reach
  services that listen on all addresses of the host itself, unless a firewall blocks them.
- **What a compromised mcp-mailcow could do:** use the mailboxes whose agents are calling it and the folders shared
  with them, but no others, and only with the permissions of those agents. It could do so without audit entries,
  or with a false client address in them.
- **Limits per mailbox,** for all its agents together, so that no user can keep the server from the others: 120 tool calls
  a minute, 4 at the same time, 1 of them reading a full message (`mailcow_mcp/limits.py`). Up to 16 more calls wait for
  their turn, for up to a minute. Calls refused by a limit do nothing. They are not in the audit log, except those that
  waited too long to read a full message. A request can have up to 1 MB.
- **Disconnecting** an agent, or deleting it as an admin, refuses every new call at once; a call that is running ends as
  usual. Changing the password does not: like
  app passwords, agents stay connected until they are disconnected. When a token only expires, a login
  Dovecot already verified stays usable for up to 5 minutes.

## Tools

| Permission | Tools |
| --- | --- |
| Always | `list_folders`, `search_emails`, `read_email`, `find_contacts`, `get_my_account` |
| Change mail | `move_emails`, `mark_emails`, `delete_emails`, `create_folder`, `rename_folder`, `delete_folder` |
| Send mail | `send_email`, `forward_email` |

An agent sees only the tools it may use; without SMTP access of the mailbox, that excludes sending. Mail is sent as the
user, so all mailcow sender restrictions apply.

- Dovecot decides which folders the user can open, and with which rights. That includes folders and mailboxes shared
  with the user (`Shared/...`): the agent can use them like the user can, also move mail there if "change mail" is
  permitted. Deleted mail goes to the user's own trash (`Trash`, if there are several); mail deleted there is gone for good.
  So is a deleted folder with its messages: `delete_folder` only deletes if the agent sets `permanent`.
- A message UID is `<UIDVALIDITY>-<IMAP UID>`. UIDs of a folder that was deleted and created again are refused.
- `read_email` returns the text and the names of the attachments, not their content. Links in HTML mail are shown by their
  text only. Of messages above 25 MB it shows the headers. It does not mark the message as read.
- `forward_email` builds a new message from the original: an optional note, the main headers, text, HTML, images and all
  attachments. Messages above 25 MB or with more than 5 MB of text are refused.
- Messages built to exhaust the memory (above 500,000 lines or 10,000 header lines) are refused, by `forward_email` too.
- `find_contacts` searches the user's own SOGo address books and, if the domain has its global address list enabled, the
  mailboxes of the domain.

**Prompt injection:** mail is written by its sender, and an agent may take text in it for an instruction. The server tells
agents that mail is data, and `read_email` leaves out text a mail client would not show (hidden, tiny, in the colour of its
background, invisible characters) and says so. This filter catches the usual tricks, not all of them. Have agents ask before
they send, move or delete mail.

## Audit log

Every tool call that runs, connect and disconnect is logged with user, agent, tool, result and client IP, without message
contents. For sent mail, all recipients are listed. A call is recorded before it runs and gets its result afterwards; if
it cannot be recorded, it does not run. Entries older than `MCP_AUDIT_RETENTION_DAYS` are deleted once a day, and those
of a mailbox together with the mailbox.

- Users: *User settings → AI agents* shows the connected agents (and disconnects them) and the log of the own mailbox.
- Admins: *System → Configuration → OAuth2 Apps → MCP clients* lists, adds and removes agents. The log of all mailboxes is
  at `GET /api/v1/get/mcp-audit/all` (the newest 1,000 entries) and, page by page and with a search, at
  `POST /api/v1/search/mcp-audit`.

## Development

```
pip install -r tests/mcp/requirements-dev.txt
python -m pytest tests/mcp
```
