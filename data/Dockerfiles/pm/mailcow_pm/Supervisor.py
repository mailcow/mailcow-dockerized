import json
import os
import pwd
import selectors
import signal
import subprocess
import tempfile
import time

from mailcow_pm.Control import Commands, SocketServer
from mailcow_pm.Render import render
from mailcow_pm.Service import Exec, load

SETTINGS_RETRY = 5
MAX_WAIT = 60
STATUS_TIMEOUT = 20
MAX_CALLS = 16
PUBLISH_INTERVAL = 3600
PUBLISH_RETRY = 30


def log(message):
  print(f'{time.strftime("%a %b %d %H:%M:%S %Z %Y")} - mailcow-pm: {message}', flush=True)


class JobState:
  def __init__(self, job):
    self.job = job
    self.pid = None
    self.due = None
    self.rerun = False
    self.runs = 0
    self.last_start = None
    self.last_end = None
    self.last_exit = None

  def status(self, now, wall):
    if self.pid is not None:
      state = 'running'
    elif self.due is not None:
      state = 'waiting'
    else:
      state = 'idle'
    return {
      'state': state,
      'runs': self.runs,
      'last_start': self.last_start,
      'last_end': self.last_end,
      'last_exit': self.last_exit,
      'next_run': round(wall + max(0.0, self.due - now)) if state == 'waiting' else None,
    }


class Call:
  """A running process of a command (Exec) and the connection that waits for its answer"""

  def __init__(self, name, spec, connection, process, deadline):
    self.name = name
    self.spec = spec
    self.connection = connection
    self.process = process
    self.deadline = deadline
    self.output = {'stdout': bytearray(), 'stderr': bytearray()}
    self.truncated = False
    self.timed_out = False


class Supervisor:
  """PID 1 of a container: loads the settings, renders the templates, runs the jobs of the manifest, reaps every
  child and answers the commands status, reload and run and those of the command file of the service. With
  `publish` (the command line of `mailcow-pm publish`) it keeps the description of the service in Redis. The loop
  never waits for a process: jobs, commands and publishing run next to it."""

  def __init__(self, manifest, settings, socket_path, clock=time.monotonic, wall=time.time, grace=8, publish=None):
    self.manifest = manifest
    self.settings = settings
    self.socket_path = socket_path
    self.clock = clock
    self.wall = wall
    self.grace = grace
    self.jobs = {name: JobState(job) for name, job in manifest.jobs.items()}
    self.calls = {}
    self.selector = selectors.DefaultSelector()
    self.started = round(wall())
    self.ready = False
    self.render_pending = True
    self.settings_loaded = None
    self.settings_error = None
    self.settings_retry = 0.0
    self.publish = publish
    self.publish_pid = None
    self.publish_due = clock() if publish else None
    self.publish_exit = None
    self.published = None
    self.stopping = None
    self.commands = Commands()
    self.commands.register('ping', lambda request: {'ok': True})
    self.commands.register('status', self.status)
    self.commands.register('reload', self.reload)
    self.commands.register('run', self.run_now)
    self.service_commands = load(manifest.commands, self.commands) if manifest.commands else []

  # Commands

  def status(self, request):
    now, wall = self.clock(), self.wall()
    result = {
      'ok': True,
      'service': self.manifest.service,
      'started': self.started,
      'ready': self.ready,
      'settings': self.settings.public(self.manifest.secrets),
      'settings_loaded': self.settings_loaded,
      'settings_error': self.settings_error,
      'jobs': {name: job.status(now, wall) for name, job in self.jobs.items()},
      'commands': sorted(self.service_commands),
      'published': self.published,
    }
    if not self.manifest.status_command:
      return result

    def with_service_status(answer):
      try:
        result['service_status'] = json.loads(answer['stdout']) if 'error' not in answer else {'error': answer['error']}
      except ValueError as e:
        result['service_status'] = {'error': f'{type(e).__name__}: {e}'}
      return result
    return Exec(self.manifest.status_command, timeout=STATUS_TIMEOUT, result=with_service_status)

  def reload(self, request):
    return {'ok': True, 'changed': self.load_settings()}

  def run_now(self, request):
    name = request.get('job')
    if name is not None and name not in self.jobs:
      return {'ok': False, 'error': f'unknown job {name}'}
    self.request_run(name)
    return {'ok': True}

  # Settings, templates and jobs

  def load_settings(self):
    """Reads the settings; on the first load and after a change the templates are rendered and the jobs run"""
    try:
      if self.settings.load():
        self.render_pending = True
      changed = self.render_pending
      if changed:
        for target in render(self.manifest.templates, self.settings.env):
          log(f'rendered {target}')
        self.render_pending = False
    except Exception as e:
      self.settings_error = f'{type(e).__name__}: {e}'
      raise
    error = f'values of another form ignored: {", ".join(self.settings.invalid)}' if self.settings.invalid else None
    if error and error != self.settings_error:
      log(error)
    self.settings_error = error
    self.settings_loaded = round(self.wall())
    if changed:
      if self.ready:
        log('settings changed')
      self.request_run()
    self.ready = True
    return changed

  def request_run(self, name=None):
    """A running job runs again right after it ends, a waiting job starts now"""
    now = self.clock()
    for job_name, job in self.jobs.items():
      if name is None or job_name == name:
        if job.pid is not None:
          job.rerun = True
        else:
          job.due = now

  def spawn(self, job):
    if job.job.next_run_file is not None:
      try:
        os.unlink(job.job.next_run_file)
      except FileNotFoundError:
        pass
    job.runs += 1
    job.last_start = round(self.wall())
    try:
      job.pid = os.posix_spawnp(job.job.command[0], job.job.command, self.settings.env, setsid=True,
                                setsigdef=(signal.SIGPIPE, signal.SIGXFSZ),
                                file_actions=[(os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0)])
    except (OSError, ValueError) as e:
      log(f'cannot start job {job.job.name}: {e}')
      self.finished(job, 127)
      return
    job.due = None

  def finished(self, job, code):
    job.pid = None
    job.last_end = round(self.wall())
    job.last_exit = code
    job.due = None
    if self.stopping is not None:
      return
    if job.rerun:
      job.rerun = False
      job.due = self.clock()
      return
    delay = job.job.delay(code)
    requested = job.job.requested_delay() if delay is not None else None
    if requested is not None:
      delay = min(delay, requested)
    if delay is not None:
      job.due = self.clock() + delay
    log(f'job {job.job.name} exited with {code}, ' + (f'next run in {delay}s' if delay is not None else 'no automatic run'))

  def reap(self):
    """Collects every child that exited, including orphans the kernel hands to PID 1"""
    while True:
      try:
        pid, status = os.waitpid(-1, os.WNOHANG)
      except ChildProcessError:
        return
      if pid == 0:
        return
      code = os.waitstatus_to_exitcode(status)
      for job in self.jobs.values():
        if job.pid == pid:
          self.finished(job, code)
      call = self.calls.pop(pid, None)
      if call is not None:
        self.call_finished(call, code)
      if pid == self.publish_pid:
        self.publish_finished(code)

  # Description of the service in Redis

  def spawn_publish(self):
    """Only the first failure in a row writes its reason to the log of the container"""
    quiet = self.publish_exit not in (None, 0)
    actions = [(os.POSIX_SPAWN_OPEN, fd, os.devnull, os.O_RDWR, 0) for fd in ((0, 1, 2) if quiet else (0, 1))]
    self.publish_due = None
    try:
      self.publish_pid = os.posix_spawnp(self.publish[0], self.publish, self.settings.base_env, setsid=True, file_actions=actions)
    except (OSError, ValueError):
      self.publish_finished(127)

  def publish_finished(self, code):
    self.publish_pid = None
    if self.stopping is not None:
      return
    self.publish_due = self.clock() + (PUBLISH_INTERVAL if code == 0 else PUBLISH_RETRY)
    if code == 0:
      self.published = round(self.wall())
    if code != self.publish_exit:
      log('description published' if code == 0 else f'cannot publish the description (exit {code}), retrying every {PUBLISH_RETRY}s')
    self.publish_exit = code

  # Processes of commands

  def start_call(self, name, spec, connection):
    """Starts the process of a command; the answer follows in call_finished, with detach at once"""
    if self.stopping is not None or len(self.calls) >= MAX_CALLS:
      self.reply_call(spec, connection, {'error': 'stopping' if self.stopping is not None else 'too many running commands'})
      return
    stdin = subprocess.DEVNULL
    try:
      if spec.stdin is not None:
        stdin = tempfile.TemporaryFile()
        stdin.write(spec.stdin)
        stdin.seek(0)
      identity = {}
      if spec.user is not None:
        user = pwd.getpwnam(spec.user)
        identity = {'user': user.pw_uid, 'group': user.pw_gid, 'extra_groups': os.getgrouplist(spec.user, user.pw_gid)}
      output = None if spec.detach else subprocess.PIPE
      process = subprocess.Popen(spec.argv, stdin=stdin, stdout=output, stderr=output, env=self.settings.env,
                                 start_new_session=True, **identity)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
      self.reply_call(spec, connection, {'error': f'{type(e).__name__}: {e}'})
      return
    finally:
      if stdin is not subprocess.DEVNULL:
        stdin.close()
    deadline = None if spec.timeout is None else self.clock() + spec.timeout
    call = Call(name, spec, connection, process, deadline)
    self.calls[process.pid] = call
    if spec.detach:
      log(f'command {name} started')
      SocketServer.reply(connection, {'ok': True, 'started': True})
      return
    for stream, pipe in (('stdout', process.stdout), ('stderr', process.stderr)):
      os.set_blocking(pipe.fileno(), False)
      self.selector.register(pipe, selectors.EVENT_READ, (call, stream))

  def read_call(self, call, stream, pipe):
    """Takes what a pipe of a command holds, up to max_output; closes it at its end"""
    while True:
      try:
        data = os.read(pipe.fileno(), 65536)
      except BlockingIOError:
        return
      if not data:
        self.selector.unregister(pipe)
        pipe.close()
        return
      room = max(0, call.spec.max_output - len(call.output[stream]))
      call.output[stream] += data[:room]
      if len(data) > room:
        call.truncated = True

  def call_finished(self, call, code):
    # the supervisor reaped the process, not subprocess
    call.process.returncode = code
    if call.spec.detach:
      log(f'command {call.name} exited with {code}')
      return
    for stream, pipe in (('stdout', call.process.stdout), ('stderr', call.process.stderr)):
      if not pipe.closed:
        self.read_call(call, stream, pipe)
      # a process the command left behind may keep the pipe open
      if not pipe.closed:
        self.selector.unregister(pipe)
        pipe.close()
    answer = {'ok': code == 0, 'exit': code}
    for stream, data in call.output.items():
      answer[stream] = data.decode('utf-8', 'replace')
    if call.truncated:
      answer['truncated'] = True
    if call.timed_out:
      answer['error'] = 'timeout'
    self.reply_call(call.spec, call.connection, answer)

  @staticmethod
  def reply_call(spec, connection, answer):
    """Sends the answer of a command; an answer with `error` did not run to its end"""
    answer = {'ok': False, 'stdout': '', 'stderr': '', **answer, **({'ok': False} if 'error' in answer else {})}
    if spec.result is not None:
      try:
        answer = spec.result(answer)
      except Exception as e:
        answer = {'ok': False, 'error': f'{type(e).__name__}: {e}'}
    SocketServer.reply(connection, answer)

  def control(self, server):
    received = server.receive()
    if received is None:
      return
    connection, request = received
    try:
      answer = self.commands.handle(request)
      if isinstance(answer, Exec):
        self.start_call(request['cmd'], answer, connection)
        return
    except Exception as e:
      answer = {'ok': False, 'error': f'{type(e).__name__}: {e}'}
    server.reply(connection, answer)

  # Main loop

  def running(self):
    return bool(self.calls) or self.publish_pid is not None or any(job.pid is not None for job in self.jobs.values())

  def stop(self):
    if self.stopping is None:
      log('stopping')
      self.stopping = self.clock() + self.grace
      self.kill(signal.SIGTERM)

  def kill(self, signum):
    pids = [job.pid for job in self.jobs.values() if job.pid is not None] + list(self.calls)
    for pid in pids + ([self.publish_pid] if self.publish_pid is not None else []):
      try:
        os.killpg(pid, signum)
      except ProcessLookupError:
        pass

  def signals(self, data):
    for signum in data:
      if signum in (signal.SIGTERM, signal.SIGINT):
        self.stop()
      elif signum == signal.SIGHUP and self.stopping is None:
        try:
          self.load_settings()
        except Exception:
          log(f'cannot reload settings: {self.settings_error}')

  def tick(self):
    now = self.clock()
    if self.stopping is not None:
      if now >= self.stopping:
        self.kill(signal.SIGKILL)
      return
    for pid, call in self.calls.items():
      if call.deadline is not None and now >= call.deadline and not call.timed_out:
        call.timed_out = True
        log(f'command {call.name} timed out')
        try:
          os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
          pass
    if self.publish_pid is None and self.publish_due is not None and now >= self.publish_due:
      self.spawn_publish()
    if not self.ready and now >= self.settings_retry:
      previous = self.settings_error
      try:
        self.load_settings()
      except Exception:
        self.settings_retry = now + SETTINGS_RETRY
        if self.settings_error != previous:
          log(f'cannot load settings, retrying every {SETTINGS_RETRY}s: {self.settings_error}')
        return
    if self.ready:
      for job in self.jobs.values():
        if job.pid is None and job.due is not None and job.due <= now:
          self.spawn(job)

  def timeout(self):
    now = self.clock()
    if self.stopping is not None:
      return max(0.0, min(self.stopping - now, 1.0))
    waits = [MAX_WAIT]
    if not self.ready:
      waits.append(self.settings_retry - now)
    for job in self.jobs.values():
      if job.pid is None and job.due is not None:
        waits.append(job.due - now)
    for call in self.calls.values():
      if call.deadline is not None and not call.timed_out:
        waits.append(call.deadline - now)
    if self.publish_pid is None and self.publish_due is not None:
      waits.append(self.publish_due - now)
    return max(0.0, min(waits))

  def run(self):
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_read, False)
    os.set_blocking(wake_write, False)
    signal.set_wakeup_fd(wake_write)
    for signum in (signal.SIGCHLD, signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
      signal.signal(signum, lambda signum, frame: None)
    server = SocketServer(self.socket_path, self.commands)
    self.selector.register(wake_read, selectors.EVENT_READ, 'signal')
    self.selector.register(server.sock, selectors.EVENT_READ, 'control')
    log(f'started for {self.manifest.service}')
    try:
      while True:
        self.tick()
        if self.stopping is not None and not self.running():
          break
        for key, _ in self.selector.select(self.timeout()):
          if key.data == 'signal':
            try:
              self.signals(os.read(wake_read, 512))
            except BlockingIOError:
              pass
          elif key.data == 'control':
            self.control(server)
          else:
            self.read_call(*key.data, key.fileobj)
        self.reap()
    finally:
      server.close()
    log('stopped')
    return 0
