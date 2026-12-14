import argparse
import json
import os
import sys

from mailcow_pm.Control import SOCKET_PATH, request
from mailcow_pm.Database import ServiceSettingsTable
from mailcow_pm.Manifest import Manifest
from mailcow_pm.Settings import Settings
from mailcow_pm.Supervisor import Supervisor

MANIFEST = '/etc/mailcow-pm/manifest.json'


def main(argv=None):
  parser = argparse.ArgumentParser(prog='mailcow-pm', description='mailcow process manager')
  parser.add_argument('--socket', default=SOCKET_PATH)
  commands = parser.add_subparsers(dest='command', required=True)
  start = commands.add_parser('start', help='run as PID 1 of the container')
  start.add_argument('--manifest', default=MANIFEST)
  commands.add_parser('status', help='state of settings, jobs and service')
  commands.add_parser('reload', help='read the settings again, jobs run when they changed')
  run = commands.add_parser('run', help='run a job now, all jobs without a name')
  run.add_argument('job', nargs='?')
  call = commands.add_parser('call', help='a command of the service, arguments as name=value or as one JSON object')
  call.add_argument('name')
  call.add_argument('args', nargs='*')
  publisher = commands.add_parser('publish', help='write the description of the service to Redis, as the supervisor does by itself')
  publisher.add_argument('--manifest', default=MANIFEST)
  args = parser.parse_args(argv)

  if args.command == 'start':
    manifest = Manifest.load(args.manifest)
    env = dict(os.environ)
    settings = Settings(manifest.service, manifest.definitions, env, ServiceSettingsTable(env))
    return Supervisor(manifest, settings, args.socket,
                      publish=[os.path.abspath(sys.argv[0]), 'publish', '--manifest', args.manifest]).run()

  if args.command == 'publish':
    # only this process needs the Redis client, not the supervisor
    from mailcow_pm.Publish import publish
    return publish(Manifest.load(args.manifest), dict(os.environ))

  payload = {'cmd': args.command}
  timeout = 60
  if args.command == 'run' and args.job:
    payload['job'] = args.job
  if args.command == 'call':
    # the supervisor ends a command after its own timeout
    timeout = None
    try:
      values = json.loads(args.args[0]) if len(args.args) == 1 and args.args[0].startswith('{') else dict(arg.split('=', 1) for arg in args.args)
    except ValueError:
      parser.error('arguments must be name=value or one JSON object')
    payload = {'cmd': args.name, 'args': values}
  try:
    answer = request(args.socket, payload, timeout)
  except (OSError, ValueError) as e:
    answer = {'ok': False, 'error': f'mailcow-pm is not reachable: {e}'}
  print(json.dumps(answer))
  return 0 if answer.get('ok') else 1
