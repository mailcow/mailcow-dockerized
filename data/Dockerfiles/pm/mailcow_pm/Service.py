import importlib.util
import re

from mailcow_pm.Manifest import NAME


class Exec:
  """A process as the answer of a command. The supervisor starts it next to its loop and replies when it ends with
  `ok`, `exit`, `stdout` and `stderr`; `result` may turn that into another answer. With `detach` the reply does not
  wait and the output goes to the log of the container."""

  def __init__(self, argv, timeout=30, user=None, stdin=None, detach=False, max_output=1048576, result=None):
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(part, str) and part for part in argv):
      raise ValueError('argv must be a list of strings')
    self.argv = list(argv)
    self.timeout = timeout
    self.user = user
    self.stdin = stdin.encode() if isinstance(stdin, str) else stdin
    self.detach = detach
    self.max_output = max_output
    self.result = result


class ServiceCommands:
  """Commands of a service next to status, reload and run. The command file of an image gets this object in
  register() and adds its commands; the arguments of a request are checked before the handler runs."""

  def __init__(self, commands):
    self.commands = commands
    self.names = []

  def add(self, name, handler, /, **patterns):
    """handler(args) returns an answer (dict) or an Exec. Every argument has a pattern its value must match as a
    whole; a pattern in a list takes a list of such values with at least one entry. Arguments are strings, a
    missing one is the empty string."""
    if not isinstance(name, str) or not NAME.match(name):
      raise ValueError(f'invalid command name {name!r}')
    if name in self.commands.handlers:
      raise ValueError(f'command {name} exists already')
    checks = {arg: (isinstance(pattern, list), re.compile(pattern[0] if isinstance(pattern, list) else pattern))
              for arg, pattern in patterns.items()}

    def checked(request):
      given = request.get('args', {})
      if not isinstance(given, dict):
        return {'ok': False, 'error': 'args must be an object'}
      for arg in given:
        if arg not in checks:
          return {'ok': False, 'error': f'unknown argument {arg}'}
      args = {}
      for arg, (many, pattern) in checks.items():
        value = given.get(arg, [] if many else '')
        values = value if many and isinstance(value, list) and value else [value]
        if (many and not (isinstance(value, list) and value)) or not all(isinstance(v, str) and pattern.fullmatch(v) for v in values):
          return {'ok': False, 'error': f'invalid argument {arg}'}
        args[arg] = value
      return handler(args)

    self.commands.register(name, checked)
    self.names.append(name)


def load(path, commands):
  """Runs register() of the command file of an image; returns the names it added"""
  spec = importlib.util.spec_from_file_location('mailcow_pm_service_commands', path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  service = ServiceCommands(commands)
  module.register(service)
  return service.names
