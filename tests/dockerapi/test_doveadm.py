"""
dockerapi runs doveadm inside the dovecot container, where doveadm_port makes every per-user command
look up the passdb for proxying first. The fake doveadm below fails that way unless the port is disabled.

python3 -m unittest discover -s tests/dockerapi
"""
import os
import subprocess
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '../../data/Dockerfiles/dockerapi'))


class FakeResponse:
  def __init__(self, content, media_type=None):
    self.body = content


# Only the doveadm endpoints are exercised, the web and host stats libraries are not needed
sys.modules.setdefault('psutil', types.ModuleType('psutil'))
sys.modules.setdefault('fastapi', types.SimpleNamespace(FastAPI=None, Response=FakeResponse, Request=None))

from modules.DockerApi import DockerApi

FAKE_DOVEADM = '''#!/bin/bash
if [ "$1 $2" != "-o doveadm_port=0" ]; then
  echo "passdb lookup failed (to see if user is proxied, because doveadm_port is set)" >&2
  exit 75
fi
shift 2
case "$1 $2" in
  "mailbox list") echo INBOX ;;
  "acl get") printf 'ID Rights\\nuser=member@example.org lookup read\\n' ;;
esac
'''


class Result:
  def __init__(self, exit_code, output):
    self.exit_code = exit_code
    self.output = output


class FakeContainer:
  def __init__(self, path):
    self.path = path
    self.results = []

  def exec_run(self, cmd, environment=None, **kwargs):
    cmd = [part.replace('/usr/bin/doveadm', 'doveadm') for part in cmd]
    env = dict(os.environ, **(environment or {}))
    env['PATH'] = self.path + os.pathsep + env['PATH']
    run = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    self.results.append(Result(run.returncode, run.stdout))
    return self.results[-1]


class DoveadmTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    doveadm = os.path.join(tmp.name, 'doveadm')
    with open(doveadm, 'w') as f:
      f.write(FAKE_DOVEADM)
    os.chmod(doveadm, 0o755)

    self.container = FakeContainer(tmp.name)
    client = types.SimpleNamespace(containers=types.SimpleNamespace(list=lambda **kwargs: [self.container]))
    self.api = DockerApi(None, client, None, None)

  def test_per_user_commands_skip_the_proxy_lookup(self):
    user = 'member@example.org'
    acl = { 'user': 'shared@example.org', 'mailbox': 'INBOX', 'id': user, 'rights': ['lookup', 'read'] }
    calls = [
      ('set_acl_all', acl),
      ('set_acl_all', dict(acl, rights=[])),
      ('set_acl', acl),
      ('delete_acl', acl),
      ('get_acl', { 'id': user }),
      ('subscribe_shared', { 'owner': 'shared@example.org', 'users': [user] }),
      ('subscribe_shared', { 'owner': 'shared@example.org', 'users': [user], 'unsubscribe': True }),
    ]
    calls = [('container_post__exec__doveadm__' + task, request) for task, request in calls]
    calls += [
      ('container_post__exec__sieve__list', { 'username': user }),
      ('container_post__exec__sieve__print', { 'username': user, 'script_name': 'script' }),
      ('container_post__exec__system__fts_rescan', { 'username': user }),
      ('container_post__exec__system__fts_rescan', { 'all': True }),
    ]

    for name, request in calls:
      with self.subTest(name, request=request):
        self.container.results = []
        getattr(self.api, name)(request, container_name='dovecot-mailcow')
        self.assertTrue(self.container.results)
        for result in self.container.results:
          self.assertEqual(result.exit_code, 0, result.output.decode())


if __name__ == '__main__':
  unittest.main()
