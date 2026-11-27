# mailcow-pm

Process manager of a mailcow container. It runs as PID 1 and

- loads the settings of the service: values of the table `service_settings` (service before `global`) replace the
  environment variables from mailcow.conf, but only for the names the manifest lists,
- renders the templates of the manifest with these values,
- runs the jobs of the manifest and schedules the next run by their exit code,
- reaps every child, passes SIGTERM to the jobs and answers the commands `status`, `reload` and `run`,
- answers the commands a service adds for itself (command file).

The loop of mailcow-pm never waits for a process: jobs, the status command and the commands of a service run next
to it, so signals and other requests are handled at once.


## Manifest

`/etc/mailcow-pm/manifest.json` in the image, e.g. `data/Dockerfiles/acme/mailcow-pm.json`:

```json
{
  "service": "acme",
  "settings": ["ADDITIONAL_SAN", "ACME_KEY_TYPE"],
  "templates": [{"template": "/etc/demo/demo.conf.j2", "target": "/etc/demo/demo.conf", "mode": "0644"}],
  "jobs": [{"name": "acme", "command": ["/srv/acme.sh"], "next_run": {"0": 86400, "4": null}, "next_run_default": 1800}],
  "status_command": ["/srv/acme-status.py"],
  "commands": "/etc/mailcow-pm/commands.py"
}
```

- `settings`: names the database may set. Anything else (`PATH`, database access, hostname) always comes from the
  environment. The names must match the catalog of the UI (`Mailcow\ServiceSettings\Catalog`).
- `next_run`: seconds until the next run per exit code, `null` for no automatic run; other codes use
  `next_run_default`. A job also runs at start, after a settings change and on `run`. New settings never apply in the
  middle of a run.
- `status_command`: prints JSON that `status` passes on as `service_status`.
- `commands`: the command file of the image, see below. Optional, like `templates`, `jobs` and `status_command`.

## Commands

```
mailcow-pm start            # PID 1 (CMD of the image)
mailcow-pm status           # JSON: settings with source, jobs, service_status
mailcow-pm reload           # read the settings again, jobs run when a value changed (also SIGHUP)
mailcow-pm run [job]        # run a job now, all without a name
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

MAILBOX = r'[a-z0-9][^\s/\\\'"]*@[a-z0-9.-]+'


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
  value can never be read as an option of the program.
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

The images take the code from the build context `pm`:

```dockerfile
COPY --from=pm mailcow-pm /opt/mailcow-pm/mailcow-pm
COPY --from=pm mailcow_pm /opt/mailcow-pm/mailcow_pm
```

Tests: `helper-scripts/dev_tests/run_pm_unit_tests.sh`.
