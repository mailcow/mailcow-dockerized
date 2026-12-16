import json
import subprocess
import sys
import time

from mailcow_pm.Redis import RedisError, connect

KEY = 'PM_SERVICES'
DESCRIBE_TIMEOUT = 60
MAX_INFO = 1048576
REDIS_FAILED = 2
DESCRIBE_FAILED = 3


def describe(command, env):
  """The JSON object the describe command of the service prints"""
  result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, env=env, timeout=DESCRIBE_TIMEOUT)
  if result.returncode != 0:
    raise ValueError(f'exit {result.returncode}: {result.stderr.decode("utf-8", "replace").strip()[-500:]}')
  if len(result.stdout) > MAX_INFO:
    raise ValueError('the output is too large')
  info = json.loads(result.stdout)
  if not isinstance(info, dict):
    raise ValueError('the output is not an object')
  return info


def log(message):
  print(f'{time.strftime("%a %b %d %H:%M:%S %Z %Y")} - mailcow-pm: {message}', file=sys.stderr, flush=True)


def publish(manifest, env, log=log, connect=connect):
  """Writes the description of the service to the hash PM_SERVICES in Redis, where the mailcow UI reads what it may
  set. Returns 0, or what failed; without the output of the describe command the rest is published all the same."""
  description = manifest.description()
  code = 0
  if manifest.describe_command:
    try:
      description['info'] = describe(manifest.describe_command, env)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
      log(f'the describe command failed: {type(e).__name__}: {e}')
      code = DESCRIBE_FAILED
  description['published'] = round(time.time())
  try:
    with connect(env) as client:
      client.hset(KEY, manifest.service, json.dumps(description))
  except (OSError, ValueError, RedisError) as e:
    log(f'cannot publish the description to Redis: {type(e).__name__}: {e}')
    return REDIS_FAILED
  return code
