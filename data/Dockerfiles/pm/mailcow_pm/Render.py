import os
import tempfile


def render(templates, variables):
  """Renders the templates of the manifest with the environment of the service; returns the targets that changed"""
  if not templates:
    return []
  from jinja2 import Environment, FileSystemLoader, StrictUndefined
  changed = []
  for entry in templates:
    directory, name = os.path.split(entry['template'])
    environment = Environment(loader=FileSystemLoader(directory), undefined=StrictUndefined, keep_trailing_newline=True)
    content = environment.get_template(name).render(variables)
    target = entry['target']
    try:
      with open(target) as f:
        if f.read() == content:
          continue
    except FileNotFoundError:
      pass
    os.makedirs(os.path.dirname(target), exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(target))
    try:
      with os.fdopen(fd, 'w') as f:
        f.write(content)
      os.chmod(temporary, entry['mode'])
      os.replace(temporary, target)
    except BaseException:
      os.unlink(temporary)
      raise
    changed.append(target)
  return changed
