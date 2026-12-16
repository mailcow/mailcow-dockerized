import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from mailcow_pm.Manifest import Manifest
from mailcow_pm.Publish import DESCRIBE_FAILED, KEY, REDIS_FAILED, publish
from mailcow_pm.Redis import RedisError

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')


class Client:
  """What publish() uses of the Redis client"""

  def __init__(self, hashes, error=None):
    self.hashes = hashes
    self.error = error

  def __enter__(self):
    return self

  def __exit__(self, *exc):
    return False

  def hset(self, key, field, value):
    if self.error:
      raise self.error
    self.hashes.setdefault(key, {})[field] = value


class PublishTest(unittest.TestCase):
  def setUp(self):
    self.hashes = {}
    self.env = {'PATH': '/usr/bin:/bin'}
    self.messages = []

  def manifest(self, **changes):
    data = {'service': 'demo', 'settings': {'DEMO_VALUE': 'text', 'DEMO_MODE': {'type': 'choice', 'values_from': 'modes'}, 'DEMO_KEY': 'secret'}}
    data.update(changes)
    return Manifest.parse(data)

  def publish(self, manifest, env=None, error=None):
    return publish(manifest, env or self.env, self.messages.append, connect=lambda env: Client(self.hashes, error))

  def published(self):
    return json.loads(self.hashes[KEY]['demo'])

  def test_description(self):
    self.assertEqual(self.publish(self.manifest()), 0)
    description = self.published()
    self.assertIsInstance(description.pop('published'), int)
    self.assertEqual(description, {
      'service': 'demo',
      'settings': {'DEMO_VALUE': {'type': 'text'}, 'DEMO_MODE': {'type': 'choice', 'values_from': 'modes'}, 'DEMO_KEY': {'type': 'secret'}},
      'secrets': ['DEMO_KEY'],
    })
    self.assertEqual(self.messages, [])

  def test_describe_command(self):
    command = ['/bin/sh', '-c', 'printf \'{"modes": {"a": ["%s"], "b": []}}\' "$DEMO_EXTRA"']
    self.assertEqual(self.publish(self.manifest(describe_command=command), dict(self.env, DEMO_EXTRA='x')), 0)
    self.assertEqual(self.published()['info'], {'modes': {'a': ['x'], 'b': []}})

  def test_failing_describe_command_still_publishes_the_settings(self):
    for command, reason in ((['/bin/sh', '-c', 'echo broken >&2; exit 5'], 'exit 5: broken'), (['/bin/echo', 'no json'], 'JSONDecodeError'),
                            (['/bin/echo', '[]'], 'not an object'), (['/nonexistent/describe'], 'FileNotFoundError')):
      self.messages.clear()
      self.assertEqual(self.publish(self.manifest(describe_command=command)), DESCRIBE_FAILED, command)
      self.assertNotIn('info', self.published())
      self.assertIn('DEMO_VALUE', self.published()['settings'])
      self.assertIn(reason, self.messages[0])

  def test_redis_refuses(self):
    self.assertEqual(self.publish(self.manifest(), error=RedisError('invalid username-password pair')), REDIS_FAILED)
    self.assertIn('cannot publish the description to Redis: RedisError: invalid username-password pair', self.messages[0])
    self.assertEqual(self.hashes, {})

  def test_cli_without_redis(self):
    with socket.socket() as placeholder:
      placeholder.bind(('127.0.0.1', 0))
      port = placeholder.getsockname()[1]
    with tempfile.TemporaryDirectory() as directory:
      path = os.path.join(directory, 'manifest.json')
      with open(path, 'w') as f:
        json.dump({'service': 'demo', 'settings': {'DEMO_VALUE': 'text'}}, f)
      cli = [sys.executable, os.path.join(REPO, 'data', 'Dockerfiles', 'pm', 'mailcow-pm'), 'publish', '--manifest', path]
      started = time.monotonic()
      result = subprocess.run(cli, env=dict(self.env, REDIS_SLAVEOF_IP='127.0.0.1', REDIS_SLAVEOF_PORT=str(port)),
                              capture_output=True, text=True, timeout=30)
    self.assertEqual((result.returncode, result.stdout), (REDIS_FAILED, ''))
    self.assertIn('mailcow-pm: cannot publish the description to Redis: ConnectionError', result.stderr)
    self.assertLess(time.monotonic() - started, 3, 'the client itself must not try again')


if __name__ == '__main__':
  unittest.main()
