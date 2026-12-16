# mailcow-pm

Process manager of a mailcow container. It runs as PID 1 and

- loads the settings of the service: values of the table `service_settings` (service before `global`) replace the
  environment variables from mailcow.conf, but only for the names the manifest lists,
- renders the templates of the manifest with these values,
- runs the jobs of the manifest and schedules the next run by their exit code,
- reaps every child, passes SIGTERM to the jobs and answers the commands `status`, `reload` and `run`,
- answers the commands a service adds for itself (command file),
- publishes in Redis which settings the service takes, so the mailcow UI needs no list of its own.

The loop of mailcow-pm never waits for a process: jobs, the status command, the commands of a service and
publishing run next to it, so signals and other requests are handled at once.


## Manifest

`/etc/mailcow-pm/manifest.json` in the image, e.g. `data/Dockerfiles/acme/mailcow-pm.json`:

```json
{
  "service": "acme",
  "settings": {"ADDITIONAL_SAN": "hosts", "ACME_KEY_TYPE": {"type": "choice", "values": ["ecdsa", "rsa"]}},
  "templates": [{"template": "/etc/demo/demo.conf.j2", "target": "/etc/demo/demo.conf", "mode": "0644"}],
  "jobs": [{"name": "acme", "command": ["/srv/acme.sh"], "next_run": {"0": 86400, "4": null}, "next_run_default": 1800}],
  "status_command": ["/srv/acme-status.py"],
  "describe_command": ["/bin/cat", "/etc/acme/dns-apis.json"],
  "commands": "/etc/mailcow-pm/commands.py"
}
```

- `settings`: names the database may set, each with its type. Anything else (`PATH`, database access, hostname)
  always comes from the environment. The UI and the API accept exactly these names and check the values by type
  (`Mailcow\ServiceSettings\Types`). mailcow-pm checks the stored values again with the same rules
  (`mailcow_pm/Types.py`) and ignores a value of another form (`settings_error` in `status`); a new type needs its
  check in both:
  - `bool`, `hosts`, `url` (https), `email`, `text`, `pem` (certificates) and `secret`,
  - `choice`: `{"type": "choice", "values": [...]}`, or `"values_from": "<key>"` for the entries the describe
    command lists under that key,
  - `credentials`: `KEY=value` lines, values without spaces; with `"names_from": "<key>", "selected_by": "<SETTING>"`
    only the fields the describe command lists under that key for the value of that setting
    (`{"<value>": {"name": "...", "fields": {"KEY": "text|secret|url"}}}`), a `url` field only with an https address.

  Values of the types `secret` and `credentials` are write-only: neither `status` nor the API return them.
- `next_run`: seconds until the next run per exit code, `null` for no automatic run; other codes use
  `next_run_default`. A job also runs at start, after a settings change and on `run`. New settings never apply in the
  middle of a run.
- `status_command`: prints JSON that `status` passes on as `service_status`.
- `describe_command`: prints a JSON object with what only the running container knows about its settings
  (for acme the DNS APIs of acme.sh and their variables); published as `info`.
- `commands`: the command file of the image, see below. Optional, like everything but `service`.

## Description in Redis

At start and once an hour mailcow-pm writes what the service takes to the hash `PM_SERVICES` in Redis:

```json
{"service": "acme", "settings": {"ADDITIONAL_SAN": {"type": "hosts"}}, "secrets": [], "info": {}, "published": 1764200000}
```

The web code reads it there (`Mailcow\ServiceSettings\Pm\RedisDescriptions`), so values can be stored while the
container is down. The container needs `REDISPASS` in its environment. A failed attempt is repeated every 30
seconds, only the first one writes its reason to the log; `mailcow-pm publish` shows it by hand.

## Commands

```
mailcow-pm start            # PID 1 (CMD of the image)
mailcow-pm status           # JSON: settings with source, jobs, service_status
mailcow-pm reload           # read the settings again, jobs run when a value changed (also SIGHUP)
mailcow-pm run [job]        # run a job now, all without a name
mailcow-pm publish          # write the description to Redis now
mailcow-pm call <command> [name=value ...]   # a command of the service; one JSON object works as arguments too
```

The CLI talks to `/run/mailcow-pm.sock` (root only). The UI reaches it through dockerapi
(`exec`, cmd `pm`, task `status|reload|run|call`) and `Mailcow\ServiceSettings\Pm\PmClient`. A later transport
(NATS) passes its requests to the same `Commands` in `Control.py`.

## Commands of a service

What a container can do beyond reload and run (list the mail queue, read a sieve script, ...) belongs into its
image as a command file, e.g. `data/Dockerfiles/dovecot/pm-commands.py`, copied to the path the manifest names.
mailcow-pm loads it at start and calls `register()`:

```python
from mailcow_pm.Service import Exec

MAILBOX = r'[a-z0-9][a-z0-9._+-]*@[a-z0-9.-]+'


def sieve_list(args):
  return Exec(['doveadm', 'sieve', 'list', '-u', args['username']], user='vmail')


def fts_rescan(args):
  return Exec(['doveadm', 'fts', 'rescan', '-u', args['username']], user='vmail', detach=True, timeout=None)


def register(commands):
  commands.add('sieve-list', sieve_list, username=MAILBOX)
  commands.add('fts-rescan', fts_rescan, username=MAILBOX)
```

- `commands.add(name, handler, argument=pattern, ...)`: a request must give every argument as a string that matches
  its pattern as a whole, otherwise the handler does not run. A pattern in a list (`ids=['[A-F0-9]+']`) takes a list
  of such strings. Arguments the command does not name are refused. Keep the patterns tight: no leading `-`, so a
  value can never be read as an option of the program, and no `*` or `?` where the program reads them as wildcards
  (`doveadm -u`).
- The handler returns the answer as a dict or an `Exec`: a command line as a list (never a shell string built from
  arguments), run with the settings of the service as environment. The answer is then
  `{"ok": exit == 0, "exit": ..., "stdout": ..., "stderr": ...}`.
- `Exec` options: `timeout` in seconds (default 30, the process is killed after it and the answer has
  `"error": "timeout"`), `user`, `stdin`, `max_output` (bytes kept per stream, default 1 MiB, `"truncated": true`
  beyond), `result` (a function that turns the answer into another one, e.g. parses JSON) and `detach` for long
  work: the answer `{"ok": true, "started": true}` comes at once, the output goes to the log of the container.
- `status` lists the names as `commands`. A broken command file stops mailcow-pm at start.

`mailcow-pm call sieve-list username=user@example.org` runs a command by hand.

## Images

The images take the code and its Python packages (`requirements.txt`) from the build context `pm`:

```dockerfile
COPY --from=pm requirements.txt /opt/mailcow-pm/requirements.txt
RUN pip3 install --no-cache-dir -r /opt/mailcow-pm/requirements.txt
COPY --from=pm mailcow-pm /opt/mailcow-pm/mailcow-pm
COPY --from=pm mailcow_pm /opt/mailcow-pm/mailcow_pm
```

Tests: `helper-scripts/dev_tests/run_pm_unit_tests.sh`.
