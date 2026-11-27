import json
import re

NAME = re.compile(r'^[a-z0-9][a-z0-9-]*$')
SETTING = re.compile(r'^[A-Z][A-Z0-9_]*$')
EXIT_CODE = re.compile(r'^-?[0-9]+$')
MIN_NEXT_RUN = 60


class ManifestError(Exception):
  pass


class Job:
  def __init__(self, name, command, next_run, next_run_default, next_run_file=None):
    self.name = name
    self.command = command
    self.next_run = next_run
    self.next_run_default = next_run_default
    self.next_run_file = next_run_file

  def delay(self, exit_code):
    """Seconds until the next run after a run that ended with exit_code, None for no automatic run"""
    return self.next_run.get(str(exit_code), self.next_run_default)

  def requested_delay(self):
    """Seconds the job asked for in its next_run_file (at least MIN_NEXT_RUN), None without a valid request"""
    if self.next_run_file is None:
      return None
    try:
      with open(self.next_run_file) as f:
        seconds = int(f.read().strip())
    except (OSError, ValueError):
      return None
    return max(MIN_NEXT_RUN, seconds)


class Manifest:
  """What mailcow-pm does in a container: the settings it takes from the database, the templates it renders,
  the jobs it runs, the command that reports the state of the service and the file with further commands"""

  def __init__(self, service, settings, templates, jobs, status_command, secrets=(), commands=None):
    self.service = service
    self.settings = settings
    self.secrets = list(secrets)
    self.templates = templates
    self.jobs = jobs
    self.status_command = status_command
    self.commands = commands

  @classmethod
  def load(cls, path):
    with open(path) as f:
      return cls.parse(json.load(f))

  @classmethod
  def parse(cls, data):
    if not isinstance(data, dict):
      raise ManifestError('the manifest must be an object')
    service = data.get('service')
    if not isinstance(service, str) or not NAME.match(service) or service == 'global':
      raise ManifestError('invalid service name')
    settings = data.get('settings', [])
    if not isinstance(settings, list) or not all(isinstance(name, str) and SETTING.match(name) for name in settings):
      raise ManifestError('settings must be a list of variable names')
    secrets = data.get('secrets', [])
    if not isinstance(secrets, list) or not all(isinstance(name, str) and name in settings for name in secrets):
      raise ManifestError('secrets must be a list of settings')
    templates = [cls.parse_template(entry) for entry in data.get('templates', [])]
    jobs = {}
    for entry in data.get('jobs', []):
      job = cls.parse_job(entry)
      if job.name in jobs:
        raise ManifestError(f'duplicate job {job.name}')
      jobs[job.name] = job
    status_command = data.get('status_command')
    if status_command is not None and not cls.is_command(status_command):
      raise ManifestError('status_command must be a list of strings')
    commands = data.get('commands')
    if commands is not None and not (isinstance(commands, str) and commands.startswith('/')):
      raise ManifestError('commands must be the absolute path of the command file')
    return cls(service, settings, templates, jobs, status_command, secrets, commands)

  @classmethod
  def parse_template(cls, entry):
    if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) and entry[key].startswith('/') for key in ('template', 'target')):
      raise ManifestError('templates need an absolute template and target path')
    mode = entry.get('mode', '0644')
    if not isinstance(mode, str) or not re.match(r'^0?[0-7]{3}$', mode):
      raise ManifestError(f'invalid mode for {entry["target"]}')
    return {'template': entry['template'], 'target': entry['target'], 'mode': int(mode, 8)}

  @classmethod
  def parse_job(cls, entry):
    if not isinstance(entry, dict) or not isinstance(entry.get('name'), str) or not NAME.match(entry['name']):
      raise ManifestError('invalid job name')
    name = entry['name']
    if not cls.is_command(entry.get('command')):
      raise ManifestError(f'job {name}: command must be a list of strings')
    next_run = entry.get('next_run', {})
    if not isinstance(next_run, dict) or not all(EXIT_CODE.match(code) and cls.is_delay(delay) for code, delay in next_run.items()):
      raise ManifestError(f'job {name}: next_run maps exit codes to seconds or null')
    default = entry.get('next_run_default')
    if not cls.is_delay(default):
      raise ManifestError(f'job {name}: next_run_default must be seconds or null')
    next_run_file = entry.get('next_run_file')
    if next_run_file is not None and not (isinstance(next_run_file, str) and next_run_file.startswith('/')):
      raise ManifestError(f'job {name}: next_run_file must be an absolute path')
    return Job(name, entry['command'], next_run, default, next_run_file)

  @staticmethod
  def is_command(value):
    return isinstance(value, list) and len(value) > 0 and all(isinstance(part, str) and part for part in value)

  @staticmethod
  def is_delay(value):
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
