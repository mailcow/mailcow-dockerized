# mcp-mailcow

A hosted [Model Context Protocol](https://modelcontextprotocol.io) server for mailcow. AI agents such as
Claude (claude.ai custom connectors) or any other MCP client connect to `https://<MAILCOW_HOSTNAME>/mcp`.

## Enable

In `mailcow.conf`:

```
SKIP_MCP=n
# optional: public URL if mailcow is behind a reverse proxy on another host/port
#MCP_BASE_URL=https://mail.example.org
# optional: days to keep the audit log (default 90, pruned by php-fpm)
MCP_AUDIT_RETENTION_DAYS=90
# optional: only agents that return to these hosts may register (comma separated; localhost covers local
# agents on any port). Empty: every agent may register.
#MCP_ALLOWED_REDIRECT_HOSTS=claude.ai
# optional: largest message in MB read_email returns in full; larger ones show headers only (default 25)
MCP_MAX_READ_MB=25
```

Then `docker compose up -d`. The nginx image must contain the `bootstrap.py` of this version.

Notes for existing installations (they apply with `SKIP_MCP=y` too):

- nginx-mailcow joins a second, internal network (`mcp-network`, subnet chosen by Docker).
- The internal ports 8081, 9081 and 9082 of nginx accept only the mailcow network (`IPV4_NETWORK` and, with
  `ENABLE_IPV6`, `IPV6_NETWORK`). Containers on the mailcow network that call them by the name `nginx` are not
  affected. Anything else that called these ports, such as a container on another Docker network, is refused.
- If you attach nginx-mailcow to further Docker networks (a reverse proxy network, for example), containers there
  reach port 9083 of nginx and, with `SKIP_MCP=n`, the forwarded ports 11993 and 592. All three require a valid MCP
  token or mail login.
- Dovecot gets a new IMAPS port (11993, `dovecot.conf`) and a new auth cache key, Postfix a new port (592,
  `master.cf`) and php-fpm new code. `update.sh` stops and starts the whole stack, so nothing else is needed
  there. After a manual `git pull` and `docker compose up -d --remove-orphans`, also run
  `docker compose restart dovecot-mailcow postfix-mailcow php-fpm-mailcow`: these containers are not recreated,
  so Dovecot and Postfix would not listen on the new ports (agents could not read or send) and php-fpm could keep
  running cached code.

## How agents log in

The server is an OAuth 2.1 protected resource. Its authorization server is mailcow's own OAuth2 server:

| What | Where |
| --- | --- |
| Protected resource metadata (RFC 9728) | `/.well-known/oauth-protected-resource/mcp` |
| Authorization server metadata (RFC 8414) | `/.well-known/oauth-authorization-server` |
| Dynamic client registration (RFC 7591) | `/oauth/register` |
| Authorize (PKCE S256 required for MCP clients) | `/oauth/authorize` |
| Token | `/oauth/token` |

1. The agent registers itself at `/oauth/register`. A client nobody connects within an hour is removed; once a
   mailbox permitted it, it stays until an admin deletes it, because one client can serve a whole company (ChatGPT,
   Gemini). For an agent that cannot register itself, an admin adds a client with a secret (see below).
   one IPv4 address or IPv6 /64 may hold at most 10 such unused clients, one IPv4 /24 or IPv6 /48 at most 30, the
   whole server at most 1000. With `MCP_ALLOWED_REDIRECT_HOSTS` set, only agents that return to one of these hosts
   can register, and the consent page refuses clients registered before for other hosts.
2. The mailbox user logs in to mailcow and permits access on the consent page. It names where the agent returns to
   first (the agent picks its own name, so the name alone proves nothing) and warns about names with non-ASCII
   letters, which can imitate a known agent. The agent may read by default; changing mail (move, flag, delete,
   create folders) and sending mail are two separate checkboxes, unticked by default. To change them later, the
   user connects the agent again.
3. The agent gets an access token that is only accepted by the MCP server if it was issued to a registered MCP
   client. Tokens of other OAuth2 apps are refused.

An admin or domain admin who is logged in as a mailbox ("login as") can permit an agent on the consent page like
the mailbox owner, as with every mailcow OAuth2 app; the agent keeps its token after the admin logs out. With
`MCP_DENY_IMPERSONATED_CONSENT=y` the consent page refuses MCP clients in such a session (the client gets
`access_denied`); other OAuth2 apps are not affected.

## ChatGPT and Gemini Enterprise

ChatGPT (developer mode, web): create an app with the server URL `https://<MAILCOW_HOSTNAME>/mcp` and OAuth. ChatGPT
registers itself; each user then logs in with their own mailbox.

Gemini Enterprise (custom MCP server data store) cannot register itself:

1. In mailcow: *System → Configuration → OAuth2 Apps → Add MCP client*, redirect URI
   `https://vertexaisearch.cloud.google.com/oauth-redirect`. The client ID and secret are then in the table of OAuth2
   clients.
2. In Gemini: MCP server URL `https://<MAILCOW_HOSTNAME>/mcp`, authorization URL
   `https://<MAILCOW_HOSTNAME>/oauth/authorize`, token URL `https://<MAILCOW_HOSTNAME>/oauth/token`, the client ID and
   secret, scope `profile` and "Enable PKCE Support" ticked (logins without PKCE and other scopes such as
   `offline_access` are refused).

Google accepts only RSA and P-256 certificates, not the P-384 ones of `ACME_KEY_TYPE=ecdsa` (the default of new
installations): set it to `rsa`. With
`MCP_ALLOWED_REDIRECT_HOSTS` set, add `chatgpt.com` or `vertexaisearch.cloud.google.com`.

## No credential of its own

mcp-mailcow holds nothing that opens a mailbox by itself: no Dovecot master login and no database access.

- It never passes the agent's access token on (MCP authorization spec: no token passthrough). For each tool call it
  exchanges the token at mailcow for a short-lived mail login of that mailbox (a random secret, valid 5 minutes,
  stored as a hash in Redis) and logs in to Dovecot (IMAP) and Postfix (SMTP AUTH) as the mailbox user with it.
  `mailcowauth.php` accepts such a login only on the two MCP ports (below), only for the mailbox it was issued
  for, and only while the mailbox still holds a valid token of the same agent (the mailbox and domain active, IMAP
  access). SMTP also needs SMTP access and "send mail" permitted on the consent page. On the MCP ports, passwords
  and access tokens are refused. On every other port and service (IMAP 993, submission, POP3, Sieve, ...) a mail
  login is not accepted: it is no password. Dovecot's auth cache keys logins by port as well, so a login verified
  on the MCP port is not reused on another.
- Token checks, the exchange, audit log entries, `get_my_account` and `find_contacts` go through an internal endpoint of mailcow,
  the authorization server that issued the token (nginx port 9083, PHP in `data/conf/phpfpm/mcp-internal`, not
  published). Every call carries the caller's token and mailcow looks everything up from it, never from a user name
  mcp-mailcow sends. There is no address check: whoever holds a token can already use it at the public `/mcp`.
- mcp-mailcow is not on the mailcow network, where several services trust every container (FastCGI of php-fpm,
  dockerapi, SOGo's login header, Postfix relaying for `mynetworks`, LMTP). It sits alone with nginx-mailcow on an
  internal network (`mcp-network`, no route anywhere else) and reaches nothing but nginx. There it finds:
  - the web server everyone reaches from the internet (with the mailcow API), and the internal endpoint;
  - two forwarded ports (a `stream` block in `nginx.conf.j2`, rendered only with `SKIP_MCP=n`), the MCP ports of
    Dovecot and Postfix: IMAPS port 11993 (`dovecot.conf`), and port 592 (`master.cf`). Postfix tells Dovecot that a
    login came in on 592 by its SASL service name, `mcp-smtp`. Port 592 requires a login and trusts no network, so
    there is no relaying and no delivery without a mail login, and the sender checks of Postfix apply.

  The MCP path is told apart by the port a login comes in on, not by an address. Containers on the mailcow network
  can reach these ports too, but they hold no mail login. Neither port is published. The other internal ports of
  nginx (8081, 9081 and 9082: Rspamd maps, quarantine, `mailcowauth.php`) accept only the mailcow network, so
  mcp-mailcow is refused there.

  nginx believes `X-Forwarded-For` from private networks (for reverse proxies), mcp-mailcow's included, so a
  compromised mcp-mailcow could claim any client address on the web server, in logs and in failed logins that
  netfilter-mailcow bans. It gains no mail access from this; every container on the mailcow network can do the same.

A bug in mcp-mailcow, or a compromised container, can therefore reach only the mailboxes whose agents are calling it
with live tokens, with what those users permitted, and not every mailbox on the server. Disconnecting an agent, or
an admin deleting it, ends its access at once: mailcow also drops the mailbox from Dovecot's auth cache (as does
connecting it again, so a changed permission applies at once). When the tokens only expire, a mail login Dovecot has
already verified stays usable by mcp-mailcow until the cache entry expires (`auth_cache_ttl`, 5 minutes). "Change
mail" is enforced by mcp-mailcow: a mail login has the IMAP rights of the mailbox, so a compromised mcp-mailcow can
change mail in the mailboxes it holds a login for.

## Tools

Mailbox users: `list_folders`, `search_emails`, `read_email`, `find_contacts` and `get_my_account` always; `move_emails`,
`mark_emails`, `delete_emails`, `create_folder` and `read_email` with `mark_as_read` only with "change mail"
permitted; `send_email` and `forward_email` only with "send mail" permitted (also enforced by `mailcowauth.php` at
the SMTP login). An agent sees only the tools it may use. Mail is sent via SMTP submission as the user, so all mailcow sender
restrictions apply. A reply or forward flags the original as answered or forwarded only after it was sent
and only with "change mail" permitted.

`forward_email` builds a new message from the original: an optional note, the main headers, the text and HTML, inline
images and all attachments, including attached messages. The agent never handles their content, it only gets the names.
Messages above `MCP_MAX_READ_MB`, with more than 5 MB of text or with too many parts are refused.

`find_contacts` searches the user's own SOGo address books (not those others share with them) and, if the domain has
its global address list enabled, the mailboxes of the domain. The audit log records only the number of matches.

Mail is written by its sender, and an agent may take text in it for an instruction (prompt injection). The server
tells agents that mail content is data. `read_email` reads the HTML part of a message when there is one (what mail
clients show, not a plain text alternative that may say something else) and removes text a mail client might not show:
hidden by inline styles or `<style>` rules, transparent, tiny, positioned or clipped, in the colour of its
background, and every invisible Unicode format character. It errs on the side of removing text and says how much it
removed. Mail is parsed with bounded effort (header values decoded up to 4000 characters, at most 500 parts and 20
levels, one pass over the HTML), so a crafted message cannot exhaust the container. Messages above
`MCP_MAX_READ_MB` are shown with headers only. Agents still act for the user: confirm before an agent sends, moves or
deletes mail.

## Audit log and agents

Every tool call, connect and disconnect is written to `mcp_audit_log` with user, agent, tool, a summary
without message contents, result and client IP. For `send_email` and `forward_email` the summary lists every recipient by address
(display names are left out), and the result the recipients the server accepted.

- Users: *User settings → AI agents* lists the connected agents with what they may do (disconnect ends their access
  at once) and the audit log of the own mailbox.
- Admins: *System → Configuration → OAuth2 Apps → MCP clients* lists the agents and adds or removes them; API:
  `GET /api/v1/get/mcp-client/all`, `GET /api/v1/get/mcp-audit/all`, `POST /api/v1/add/mcp-client`,
  `POST /api/v1/delete/mcp-client`.
  A read-only API key may read the client list and the audit log, as it reads every other mailcow setting
  (`oauth2-client/all` lists the MCP clients too); adding or deleting a client needs a read-write key.

## Development

```
pip install -r tests/mcp/requirements-dev.txt
python -m pytest tests/mcp
```
