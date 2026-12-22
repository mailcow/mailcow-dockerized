"""Values of the table service_settings, checked by the type of their setting with the rules of
Mailcow\\ServiceSettings\\Types (PHP): the table holds a value in the form the UI writes it. A value of another form did
not come through the UI, mailcow-pm ignores it."""
import re
import urllib.parse

TYPES = ('bool', 'hosts', 'url', 'email', 'text', 'choice', 'secret', 'pem', 'credentials')

HOST_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
# a name, a wildcard name (*.example.org) or name.* (the name in every mail domain)
HOST = re.compile(rf'\*\.{HOST_LABEL}(?:\.{HOST_LABEL})+|{HOST_LABEL}(?:\.{HOST_LABEL})*(?:\.\*)?')
CHOICE_VALUE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')
EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+')
TEXT = re.compile(r'[A-Za-z0-9._~:+/=-]{0,256}')
SECRET = re.compile(r'(?:[A-Za-z0-9_+/=-]{8,512})?')
CERTIFICATE = re.compile(r'-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+\n-----END CERTIFICATE-----')
CREDENTIAL = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}=[^\s'\\]{0,1024}", re.ASCII)
URL_UNSAFE = re.compile(r'[\s"\'`\\]|/\.\.?(?:/|\?|#|$)|%2e', re.I | re.ASCII)
CONTROL = re.compile(r'[\x00-\x1f\x7f]')


def valid(definition, value):
  """Whether a stored value has the form the UI writes for the type of its setting"""
  kind = definition.get('type')
  if not isinstance(value, str):
    return False
  if kind == 'pem':
    certificates = CERTIFICATE.findall(value)
    return value == '' or (len(value) <= 65535 and 0 < len(certificates) <= 10 and value == '\n'.join(certificates))
  if kind == 'credentials':
    lines = value.split('\n') if value else []
    return len(lines) <= 50 and all(CREDENTIAL.fullmatch(line) and not CONTROL.search(line) for line in lines)
  if len(value) > 2048 or CONTROL.search(value):
    return False
  if kind == 'bool':
    return value in ('y', 'n')
  if kind == 'choice':
    values = definition.get('values')
    if isinstance(values, list):
      return value in [str(choice) for choice in values if isinstance(choice, (str, int)) and CHOICE_VALUE.fullmatch(str(choice))]
    # values_from: the entries come from the describe command, the form keeps the value a plain name
    return bool(CHOICE_VALUE.fullmatch(value))
  if kind == 'hosts':
    return value == '' or all(len(host) <= 253 and HOST.fullmatch(host) for host in value.split(','))
  if kind == 'url':
    if value == '':
      return True
    try:
      host = urllib.parse.urlsplit(value).hostname
    except ValueError:
      return False
    return value.lower().startswith('https://') and bool(host) and not URL_UNSAFE.search(value)
  if kind == 'email':
    return bool(EMAIL.fullmatch(value))
  if kind == 'text':
    return bool(TEXT.fullmatch(value))
  if kind == 'secret':
    return bool(SECRET.fullmatch(value))
  return False
