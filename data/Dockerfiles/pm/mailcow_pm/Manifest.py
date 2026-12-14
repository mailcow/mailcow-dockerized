import json
import re

from mailcow_pm.Types import TYPES

NAME = re.compile(r'^[a-z0-9][a-z0-9-]*$')
SETTING = re.compile(r'^[A-Z][A-Z0-9_]*$')
TYPE = re.compile(r'^[a-z][a-z0-9_]*$')
# values of these types are write-only: neither status nor the API return them
SECRET_TYPES = ('secret', 'credentials')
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
  """What mailcow-pm does in a container: the settings it takes from the database (with their types), the
  templates it renders, the jobs it runs, the commands that report the state and describe the service and the
  file with further commands"""

  def __init__(self, service, definitions, templates, jobs, status_command, commands=None, describe_command=None):
    self.service = service
    self.definitions = definitions
    self.settings = list(definitions)
    self.secrets = [name for name, definition in definitions.items() if definition['type'] in SECRET_TYPES]
    self.templates = templates
    self.jobs = jobs
    self.status_command = status_command
    self.commands = commands
    self.describe_command = describe_command

  def description(self):
    """What the service publishes about itself: the settings it takes and which of them are write-only"""
    return {'service': self.service, 'settings': self.definitions, 'secrets': self.secrets}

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
    settings = data.get('settings', {})
    if not isinstance(settings, dict) or not all(SETTING.match(name) for name in settings):
      raise ManifestError('settings must map variable names to their type')
    definitions = {name: cls.parse_definition(name, definition) for name, definition in settings.items()}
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
    describe_command = data.get('describe_command')
    if describe_command is not None and not cls.is_command(describe_command):
      raise ManifestError('describe_command must be a list of strings')
    commands = data.get('commands')
    if commands is not None and not (isinstance(commands, str) and commands.startswith('/')):
      raise ManifestError('commands must be the absolute path of the command file')
    return cls(service, definitions, templates, jobs, status_command, commands, describe_command)

  @classmethod
  def parse_definition(cls, name, definition):
    """A type name or an object with `type` and what the type needs (e.g. the values of a choice)"""
    if isinstance(definition, str):
      definition = {'type': definition}
    if not isinstance(definition, dict) or not isinstance(definition.get('type'), str) or not TYPE.match(definition['type']):
      raise ManifestError(f'setting {name}: a type name or an object with type is needed')
    if definition['type'] not in TYPES:
      raise ManifestError(f'setting {name}: unknown type {definition["type"]}')
    return definition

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
