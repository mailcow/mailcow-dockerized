from mailcow_pm.Types import valid


class Settings:
  """Environment of the service. Values from the table service_settings replace the environment variables of the
  container (mailcow.conf), but only for the names the manifest lists and only in the form of their type (Types.py).
  Values of the service win over global ones."""

  def __init__(self, service, definitions, base_env, rows):
    self.service = service
    self.definitions = dict(definitions)
    self.base_env = dict(base_env)
    self.rows = rows
    self.env = None
    self.values = {}
    self.invalid = []

  def load(self):
    """Reads the rows; returns True on the first load and when a listed value changed. Names with a stored value of
    another form end up in invalid, the value that applies without it stays."""
    rows = self.rows(self.service)
    env = dict(self.base_env)
    values = {name: {'value': env[name], 'source': 'env'} for name in self.definitions if name in env}
    invalid = set()
    for scope in ('global', self.service):
      for service, name, value in rows:
        if service != scope or name not in self.definitions:
          continue
        if not valid(self.definitions[name], value):
          invalid.add(name)
          continue
        env[name] = value
        values[name] = {'value': value, 'source': 'global' if scope == 'global' else 'service'}
    changed = self.env is None or any(env.get(name) != self.env.get(name) for name in self.definitions)
    self.env = env
    self.values = values
    self.invalid = sorted(invalid)
    return changed

  def public(self, secrets):
    """The values for the status; for secrets only whether they are set"""
    return {name: {'value': None, 'set': bool(entry['value']), 'source': entry['source']} if name in secrets else entry
            for name, entry in self.values.items()}
