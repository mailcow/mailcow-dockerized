import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from mailcow_pm.Control import request
from mailcow_pm.Manifest import Manifest
from mailcow_pm.Settings import Settings
from mailcow_pm.Supervisor import Supervisor

DRIVER = r'''
import json
import sys
import mailcow_pm.Supervisor
from mailcow_pm.Manifest import Manifest
from mailcow_pm.Settings import Settings
from mailcow_pm.Supervisor import Supervisor

manifest_path, rows_path, socket_path = sys.argv[1:4]
publish = json.loads(sys.argv[4])
mailcow_pm.Supervisor.SETTINGS_RETRY = 0.2
mailcow_pm.Supervisor.PUBLISH_RETRY = 0.2


def rows(service):
  with open(rows_path) as f:
    data = json.load(f)
  if data == 'down':
    raise OSError('database down')
  return [tuple(row) for row in data]


manifest = Manifest.load(manifest_path)
settings = Settings(manifest.service, manifest.definitions, {'PATH': '/usr/bin:/bin', 'DEMO_VALUE': 'env'}, rows)
sys.exit(Supervisor(manifest, settings, socket_path, grace=2, publish=publish).run())
'''


COMMANDS = r'''
import json
from mailcow_pm.Service import Exec


def register(commands):
  commands.add('echo', lambda args: Exec(['/bin/sh', '-c', 'printf "%s:%s" "$1" "$DEMO_VALUE"; echo warn >&2; exit "$2"', 'sh',
                                          args['text'], args['code'] or '0']), text='[a-z]+', code='[0-9]*')
  commands.add('slow', lambda args: Exec(['/bin/sleep', args['seconds']], timeout=float(args['limit'] or 30)),
               seconds='[0-9.]+', limit='[0-9.]*')
  commands.add('detached', lambda args: Exec(['/bin/sh', '-c', 'sleep 0.3; echo done > "$1"; echo logged', 'sh', args['path']],
                                              detach=True, timeout=None), path='/[^ ]+')
  commands.add('whoami', lambda args: Exec(['id', '-un'], user='nobody'))
  commands.add('cat', lambda args: Exec(['cat'], stdin=args['text']), text='(?s).*')
  commands.add('big', lambda args: Exec(['/bin/sh', '-c', 'head -c 5000 /dev/zero | tr "\\0" x'], max_output=10))
  commands.add('parsed', lambda args: Exec(['/bin/sh', '-c', 'echo \'{"n": 5}\''],
                                            result=lambda answer: {'ok': True, 'n': json.loads(answer['stdout'])['n']}))
  commands.add('missing', lambda args: Exec(['/nonexistent/command']))
  commands.add('plain', lambda args: {'ok': True, 'ids': args['ids']}, ids=['[A-F0-9]+'])
'''


class Clock:
  def __init__(self):
    self.now = 1000.0

  def __call__(self):
    return self.now


class SchedulingTest(unittest.TestCase):
  def setUp(self):
    self.rows = []
    manifest = Manifest.parse({
      'service': 'demo',
      'settings': {'DEMO_VALUE': 'text'},
      'jobs': [{'name': 'demo', 'command': ['/bin/true'], 'next_run': {'0': 100, '4': None}, 'next_run_default': 30}],
    })
    settings = Settings('demo', manifest.definitions, {'DEMO_VALUE': 'env'}, lambda service: self.rows)
    self.clock = Clock()
    self.pm = Supervisor(manifest, settings, '/nonexistent', clock=self.clock, wall=self.clock)
    self.job = self.pm.jobs['demo']

  def test_first_load_runs_the_jobs(self):
    self.assertFalse(self.pm.ready)
    self.assertTrue(self.pm.load_settings())
    self.assertTrue(self.pm.ready)
    self.assertEqual(self.job.due, 1000.0)
    self.assertEqual(self.pm.status({})['jobs']['demo']['state'], 'waiting')

  def test_exit_code_decides_the_next_run(self):
    self.pm.load_settings()
    for code, due in ((0, 1100.0), (1, 1030.0), (137, 1030.0), (4, None)):
      self.job.pid = 42
      self.pm.finished(self.job, code)
      self.assertEqual(self.job.due, due, code)
      self.assertEqual(self.job.last_exit, code)
    status = self.pm.status({})['jobs']['demo']
    self.assertEqual((status['state'], status['next_run']), ('idle', None))

  def test_next_run_in_status(self):
    self.pm.load_settings()
    self.job.pid = 42
    self.pm.finished(self.job, 0)
    self.clock.now = 1040.0
    self.assertEqual(self.pm.status({})['jobs']['demo']['next_run'], 1100)

  def test_run_during_a_run_repeats_it_once(self):
    self.pm.load_settings()
    self.job.pid = 42
    self.job.due = None
    self.pm.request_run()
    self.pm.request_run()
    self.assertIsNone(self.job.due)
    self.assertEqual(self.pm.status({})['jobs']['demo']['state'], 'running')
    self.pm.finished(self.job, 0)
    self.assertEqual(self.job.due, 1000.0)
    self.assertFalse(self.job.rerun)

  def test_reload_without_change_keeps_the_schedule(self):
    self.pm.load_settings()
    self.job.pid = 42
    self.pm.finished(self.job, 0)
    self.assertEqual(self.pm.reload({}), {'ok': True, 'changed': False})
    self.assertEqual(self.job.due, 1100.0)
    self.rows = [('demo', 'DEMO_VALUE', 'db')]
    self.assertEqual(self.pm.reload({}), {'ok': True, 'changed': True})
    self.assertEqual(self.job.due, 1000.0)

  def test_reload_error_is_reported(self):
    self.pm.load_settings()

    def broken(service):
      raise OSError('database down')
    self.pm.settings.rows = broken
    answer = self.pm.commands.handle({'cmd': 'reload'})
    self.assertFalse(answer['ok'])
    self.assertIn('database down', answer['error'])
    self.assertIn('database down', self.pm.status({})['settings_error'])

  def test_job_can_ask_for_an_earlier_run(self):
    with tempfile.TemporaryDirectory() as directory:
      path = os.path.join(directory, 'next-run')
      manifest = Manifest.parse({
        'service': 'demo', 'settings': {'DEMO_VALUE': 'text'},
        'jobs': [{'name': 'demo', 'command': ['/bin/true'], 'next_run': {'0': 1000, '4': None}, 'next_run_default': 30, 'next_run_file': path}],
      })
      pm = Supervisor(manifest, Settings('demo', manifest.definitions, {}, lambda service: []), '/nonexistent', clock=self.clock, wall=self.clock)
      job = pm.jobs['demo']
      pm.load_settings()
      for content, code, due in (('120', 0, 1120.0), ('5000', 0, 2000.0), ('120', 1, 1030.0), ('120', 4, None), ('x', 0, 2000.0)):
        with open(path, 'w') as f:
          f.write(content)
        job.pid = 42
        pm.finished(job, code)
        self.assertEqual(job.due, due, (content, code))
      job.pid = None
      job.due = self.clock.now
      pm.tick()
      self.assertFalse(os.path.exists(path))
      os.waitpid(job.pid, 0)

  def test_secrets_are_not_in_the_status(self):
    manifest = Manifest.parse({'service': 'demo', 'settings': {'DEMO_VALUE': 'text', 'DEMO_KEY': 'secret'}})
    pm = Supervisor(manifest, Settings('demo', manifest.definitions, {'DEMO_KEY': 'hidden'}, lambda service: [('demo', 'DEMO_VALUE', 'db')]),
                    '/nonexistent', clock=self.clock, wall=self.clock)
    pm.load_settings()
    status = json.dumps(pm.status({}))
    self.assertNotIn('hidden', status)
    self.assertEqual(pm.status({})['settings']['DEMO_KEY'], {'value': None, 'set': True, 'source': 'env'})
    self.assertEqual(pm.settings.env['DEMO_KEY'], 'hidden')

  def test_unknown_job(self):
    self.assertEqual(self.pm.commands.handle({'cmd': 'run', 'job': 'other'}), {'ok': False, 'error': 'unknown job other'})

  def test_values_of_another_form_are_ignored(self):
    self.rows = [('demo', 'DEMO_VALUE', 'a b')]
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
      self.pm.load_settings()
    self.assertTrue(self.pm.ready)
    self.assertEqual(self.pm.settings.env['DEMO_VALUE'], 'env')
    self.assertEqual(self.pm.status({})['settings_error'], 'values of another form ignored: DEMO_VALUE')
    self.assertIn('values of another form ignored: DEMO_VALUE', output.getvalue())
    self.rows = [('demo', 'DEMO_VALUE', 'db')]
    with contextlib.redirect_stdout(io.StringIO()):
      self.pm.load_settings()
    self.assertIsNone(self.pm.status({})['settings_error'])
    self.assertEqual(self.pm.settings.env['DEMO_VALUE'], 'db')

  def test_a_failing_request_gets_an_answer(self):
    replies = []

    class Server:
      def receive(self):
        return 'connection', {'cmd': 'ping'}

      def reply(self, connection, answer):
        replies.append(answer)

    def broken(request):
      raise RecursionError('too deep')
    self.pm.commands.handle = broken
    self.pm.control(Server())
    self.assertEqual(replies, [{'ok': False, 'error': 'RecursionError: too deep'}])


class PublishSchedulingTest(unittest.TestCase):
  def setUp(self):
    manifest = Manifest.parse({'service': 'demo', 'settings': {'DEMO_VALUE': 'text'}})
    settings = Settings('demo', manifest.definitions, {'PATH': '/usr/bin:/bin'}, lambda service: [])
    self.clock = Clock()
    self.pm = Supervisor(manifest, settings, '/nonexistent', clock=self.clock, wall=self.clock, publish=['/bin/true'])

  def finished(self, code):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
      self.pm.publish_finished(code)
    return output.getvalue()

  def test_publishes_at_start_and_again_every_hour(self):
    self.assertIsNone(self.pm.status({})['published'])
    self.pm.tick()
    self.assertIsNotNone(self.pm.publish_pid)
    self.assertTrue(self.pm.running())
    os.waitpid(self.pm.publish_pid, 0)
    self.assertIn('description published', self.finished(0))
    self.assertEqual(self.pm.publish_due, 4600.0)
    self.assertEqual(self.pm.status({})['published'], 1000)
    self.assertEqual(self.pm.timeout(), 60)
    self.clock.now = 4600.0
    self.pm.tick()
    os.waitpid(self.pm.publish_pid, 0)
    self.assertEqual(self.finished(0), '')

  def test_failure_is_retried_soon_and_logged_once(self):
    self.pm.load_settings()
    self.assertIn('cannot publish the description (exit 2)', self.finished(2))
    self.assertEqual(self.pm.publish_due, 1030.0)
    self.assertEqual(self.pm.timeout(), 30.0)
    self.assertIsNone(self.pm.status({})['published'])
    self.assertEqual(self.finished(2), '')
    self.assertIn('exit 3', self.finished(3))
    self.assertIn('description published', self.finished(0))

  def test_command_that_cannot_start(self):
    self.pm.publish = ['/nonexistent/mailcow-pm', 'publish']
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
      self.pm.tick()
    self.assertIsNone(self.pm.publish_pid)
    self.assertIn('exit 127', output.getvalue())
    self.assertEqual(self.pm.publish_due, 1030.0)

  def test_without_publish_command(self):
    pm = Supervisor(self.pm.manifest, self.pm.settings, '/nonexistent', clock=self.clock, wall=self.clock)
    pm.tick()
    self.assertIsNone(pm.publish_pid)
    self.assertIsNone(pm.publish_due)


class ProcessTest(unittest.TestCase):
  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.path = lambda name: os.path.join(self.directory.name, name)
    self.socket = self.path('pm.sock')
    self.process = None

  def tearDown(self):
    if self.process and self.process.poll() is None:
      self.process.kill()
      self.process.wait()

  def write_rows(self, rows):
    with open(self.path('rows.json'), 'w') as f:
      json.dump(rows, f)

  def start(self, command, next_run=None, rows=(), status_command=None, commands=None, publish=None):
    manifest = {
      'service': 'demo',
      'settings': {'DEMO_VALUE': 'text'},
      'jobs': [{'name': 'demo', 'command': command, 'next_run': next_run or {'0': None}, 'next_run_default': None}],
    }
    if status_command:
      manifest['status_command'] = status_command
    if commands:
      manifest['commands'] = self.path('commands.py')
      with open(self.path('commands.py'), 'w') as f:
        f.write(commands)
    with open(self.path('manifest.json'), 'w') as f:
      json.dump(manifest, f)
    self.write_rows(list(rows) if rows != 'down' else 'down')
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    with open(self.path('pm.log'), 'w') as log:
      self.process = subprocess.Popen([sys.executable, '-c', DRIVER, self.path('manifest.json'), self.path('rows.json'), self.socket,
                                       json.dumps(publish)], stdout=log, stderr=subprocess.STDOUT, env=env)
    self.wait_for(lambda: os.path.exists(self.socket))

  def command(self, **payload):
    return request(self.socket, payload, timeout=10)

  def status(self):
    return self.command(cmd='status')

  def wait_for(self, predicate, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
      try:
        if predicate():
          return
      except OSError:
        pass
      time.sleep(0.05)
    with open(self.path('pm.log')) as f:
      self.fail(f'timeout, log:\n{f.read()}')

  def job(self):
    return self.status()['jobs']['demo']

  def output(self):
    with open(self.path('out')) as f:
      return f.read()

  def test_job_gets_the_database_value_and_runs_again_after_a_change(self):
    self.start(['/bin/sh', '-c', f'printf "%s;" "$DEMO_VALUE" >> {self.path("out")}; exit 4'], next_run={'4': None},
               rows=[('demo', 'DEMO_VALUE', 'db')])
    self.wait_for(lambda: self.job()['runs'] == 1 and self.job()['state'] == 'idle')
    self.assertEqual(self.job()['last_exit'], 4)
    self.assertEqual(self.output(), 'db;')
    self.assertEqual(self.status()['settings'], {'DEMO_VALUE': {'value': 'db', 'source': 'service'}})
    self.assertEqual(self.command(cmd='reload'), {'ok': True, 'changed': False})
    time.sleep(0.3)
    self.assertEqual(self.job()['runs'], 1)
    self.write_rows([])
    self.assertEqual(self.command(cmd='reload'), {'ok': True, 'changed': True})
    self.wait_for(lambda: self.job()['runs'] == 2 and self.job()['state'] == 'idle')
    self.assertEqual(self.output(), 'db;env;')

  def test_run_now_and_hangup(self):
    self.start(['/bin/sh', '-c', f'printf x >> {self.path("out")}'])
    self.wait_for(lambda: self.job()['runs'] == 1 and self.job()['state'] == 'idle')
    self.assertEqual(self.command(cmd='run'), {'ok': True})
    self.wait_for(lambda: self.job()['runs'] == 2 and self.job()['state'] == 'idle')
    self.assertEqual(self.command(cmd='run', job='demo'), {'ok': True})
    self.wait_for(lambda: self.job()['runs'] == 3 and self.job()['state'] == 'idle')
    self.write_rows([('demo', 'DEMO_VALUE', 'changed')])
    self.process.send_signal(signal.SIGHUP)
    self.wait_for(lambda: self.job()['runs'] == 4 and self.job()['state'] == 'idle')
    self.assertEqual(self.output(), 'xxxx')

  def test_settings_are_loaded_before_the_first_run(self):
    self.start(['/bin/sh', '-c', f'printf "%s" "$DEMO_VALUE" >> {self.path("out")}'], rows='down')
    time.sleep(0.5)
    status = self.status()
    self.assertFalse(status['ready'])
    self.assertIn('database down', status['settings_error'])
    self.assertEqual(status['jobs']['demo']['runs'], 0)
    self.write_rows([('demo', 'DEMO_VALUE', 'db')])
    self.wait_for(lambda: self.job()['runs'] == 1 and self.job()['state'] == 'idle')
    self.assertEqual(self.output(), 'db')
    self.assertIsNone(self.status()['settings_error'])

  def test_status_command_gets_the_environment(self):
    self.start(['/bin/true'], rows=[('demo', 'DEMO_VALUE', 'db')],
               status_command=['/bin/sh', '-c', 'printf \'{"value": "%s"}\' "$DEMO_VALUE"'])
    self.wait_for(lambda: self.status()['ready'])
    self.assertEqual(self.status()['service_status'], {'value': 'db'})

  def test_status_command_with_broken_output(self):
    self.start(['/bin/true'], status_command=['/bin/sh', '-c', 'echo no json; exit 1'])
    self.wait_for(lambda: self.status()['ready'])
    status = self.status()
    self.assertIn('JSONDecodeError', status['service_status']['error'])
    self.assertEqual(status['jobs']['demo']['runs'], 1)

  def start_with_commands(self):
    self.start(['/bin/true'], rows=[('demo', 'DEMO_VALUE', 'db')], commands=COMMANDS)
    self.wait_for(lambda: self.status()['ready'])

  def call(self, name, **args):
    return self.command(cmd=name, args=args)

  def test_service_command_runs_a_process_with_the_settings(self):
    self.start_with_commands()
    self.assertEqual(self.status()['commands'], ['big', 'cat', 'detached', 'echo', 'missing', 'parsed', 'plain', 'slow', 'whoami'])
    self.assertEqual(self.call('echo', text='moo'), {'ok': True, 'exit': 0, 'stdout': 'moo:db', 'stderr': 'warn\n'})
    self.assertEqual(self.call('echo', text='moo', code='3'), {'ok': False, 'exit': 3, 'stdout': 'moo:db', 'stderr': 'warn\n'})
    self.assertEqual(self.call('echo', text='moo; id'), {'ok': False, 'error': 'invalid argument text'})
    self.assertEqual(self.call('plain', ids=['AB12', 'CD34']), {'ok': True, 'ids': ['AB12', 'CD34']})
    self.assertEqual(self.call('nothing'), {'ok': False, 'error': 'unknown command nothing'})

  def test_service_command_input_output_and_result(self):
    self.start_with_commands()
    self.assertEqual(self.call('cat', text='line one\nsecret'), {'ok': True, 'exit': 0, 'stdout': 'line one\nsecret', 'stderr': ''})
    self.assertEqual(self.call('big'), {'ok': True, 'exit': 0, 'stdout': 'x' * 10, 'stderr': '', 'truncated': True})
    self.assertEqual(self.call('parsed'), {'ok': True, 'n': 5})
    answer = self.call('missing')
    self.assertFalse(answer['ok'])
    self.assertIn('FileNotFoundError', answer['error'])

  @unittest.skipUnless(os.geteuid() == 0, 'only root can change the user')
  def test_service_command_as_another_user(self):
    self.start_with_commands()
    self.assertEqual(self.call('whoami')['stdout'], 'nobody\n')

  def test_service_command_runs_next_to_the_loop(self):
    self.start_with_commands()
    answers = []
    client = threading.Thread(target=lambda: answers.append(self.call('slow', seconds='1.5')))
    started = time.monotonic()
    client.start()
    time.sleep(0.2)
    self.assertEqual(self.command(cmd='ping'), {'ok': True})
    self.assertEqual(self.call('echo', text='moo')['stdout'], 'moo:db')
    self.assertLess(time.monotonic() - started, 1.2)
    client.join(10)
    self.assertEqual(answers, [{'ok': True, 'exit': 0, 'stdout': '', 'stderr': ''}])
    self.assertGreaterEqual(time.monotonic() - started, 1.4)

  def test_service_command_is_killed_after_its_timeout(self):
    self.start_with_commands()
    started = time.monotonic()
    answer = self.call('slow', seconds='30', limit='0.5')
    self.assertEqual((answer['ok'], answer['error'], answer['exit']), (False, 'timeout', -signal.SIGKILL))
    self.assertLess(time.monotonic() - started, 3)
    self.assertEqual(self.command(cmd='ping'), {'ok': True})

  def test_detached_service_command(self):
    self.start_with_commands()
    started = time.monotonic()
    self.assertEqual(self.call('detached', path=self.path('done')), {'ok': True, 'started': True})
    self.assertLess(time.monotonic() - started, 0.25)
    self.wait_for(lambda: os.path.exists(self.path('done')))

    def logged():
      with open(self.path('pm.log')) as f:
        return 'command detached exited with 0' in f.read()
    self.wait_for(logged)
    with open(self.path('pm.log')) as f:
      self.assertIn('logged\n', f.read())

  def test_stop_ends_a_running_service_command(self):
    self.start_with_commands()
    answers = []
    client = threading.Thread(target=lambda: answers.append(self.call('slow', seconds='60')))
    client.start()
    time.sleep(0.3)
    started = time.monotonic()
    self.process.send_signal(signal.SIGTERM)
    self.assertEqual(self.process.wait(5), 0)
    self.assertLess(time.monotonic() - started, 2)
    client.join(5)
    self.assertEqual((answers[0]['ok'], answers[0]['exit']), (False, -signal.SIGTERM))

  def test_job_has_default_signal_handlers(self):
    # Python ignores SIGPIPE and SIGXFSZ, shell pipelines of the jobs need the defaults
    self.start(['/bin/sh', '-c', f'grep SigIgn /proc/self/status > {self.path("out")}'])
    self.wait_for(lambda: self.job()['runs'] == 1 and self.job()['state'] == 'idle')
    ignored = int(self.output().split()[1], 16)
    self.assertFalse(ignored & (1 << (signal.SIGPIPE - 1)))
    self.assertFalse(ignored & (1 << (signal.SIGXFSZ - 1)))

  def test_stop_terminates_the_running_job(self):
    self.start(['/bin/sh', '-c', f'echo $$ > {self.path("pid")}; exec sleep 60'])
    self.wait_for(lambda: os.path.exists(self.path('pid')) and self.job()['state'] == 'running')
    with open(self.path('pid')) as f:
      pid = int(f.read())
    started = time.monotonic()
    self.process.send_signal(signal.SIGTERM)
    self.assertEqual(self.process.wait(5), 0)
    self.assertLess(time.monotonic() - started, 2)
    with self.assertRaises(ProcessLookupError):
      os.kill(pid, 0)
    self.assertFalse(os.path.exists(self.socket))

  def test_stop_kills_a_job_that_ignores_sigterm(self):
    self.start(['/bin/sh', '-c', f'trap "" TERM; echo $$ > {self.path("pid")}; while :; do sleep 0.1; done'])
    self.wait_for(lambda: os.path.exists(self.path('pid')) and self.job()['state'] == 'running')
    started = time.monotonic()
    self.process.send_signal(signal.SIGTERM)
    self.assertEqual(self.process.wait(10), 0)
    self.assertGreaterEqual(time.monotonic() - started, 1.5)

  def log(self):
    with open(self.path('pm.log')) as f:
      return f.read()

  def test_description_is_published_at_start(self):
    self.start(['/bin/true'], publish=['/bin/sh', '-c', f'echo "$DEMO_VALUE" >> {self.path("out")}'], rows=[('demo', 'DEMO_VALUE', 'db')])
    self.wait_for(lambda: self.status()['published'] is not None)
    self.assertEqual(self.output(), 'env\n')
    self.assertEqual(self.log().count('description published'), 1)

  def test_failed_publishing_is_retried_and_tells_its_reason_once(self):
    self.start(['/bin/true'], publish=['/bin/sh', '-c', f'[ -e {self.path("redis")} ] && exit 0; echo no redis >&2; exit 2'])
    self.wait_for(lambda: self.status()['ready'])
    time.sleep(1)
    self.assertIsNone(self.status()['published'])
    self.assertEqual(self.log().count('no redis'), 1)
    self.assertEqual(self.log().count('cannot publish the description (exit 2)'), 1)
    open(self.path('redis'), 'w').close()
    self.wait_for(lambda: self.status()['published'] is not None)
    self.assertEqual(self.log().count('description published'), 1)

  def test_stop_ends_a_running_publish(self):
    self.start(['/bin/true'], publish=['/bin/sleep', '60'])
    self.wait_for(lambda: self.status()['ready'])
    started = time.monotonic()
    self.process.send_signal(signal.SIGTERM)
    self.assertEqual(self.process.wait(5), 0)
    self.assertLess(time.monotonic() - started, 2)


if __name__ == '__main__':
  unittest.main()
