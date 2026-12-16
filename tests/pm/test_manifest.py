import os
import re
import tempfile
import unittest

from mailcow_pm.Manifest import Manifest, ManifestError

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')


def compose_services():
  """Environment variable names per service of docker-compose.yml"""
  services = {}
  current = None
  with open(os.path.join(REPO, 'docker-compose.yml')) as f:
    for line in f:
      match = re.match(r'^    ([a-z0-9-]+):\s*$', line)
      if match:
        current = match.group(1)
        services[current] = set()
        continue
      match = re.match(r'^\s+- ([A-Z][A-Z0-9_]*)=', line)
      if current and match:
        services[current].add(match.group(1))
  return services


class ManifestTest(unittest.TestCase):
  def data(self, **changes):
    data = {
      'service': 'demo',
      'settings': {'DEMO_VALUE': 'text'},
      'jobs': [{'name': 'demo', 'command': ['/bin/true'], 'next_run': {'0': 10, '4': None}, 'next_run_default': 5}],
    }
    data.update(changes)
    return data

  def test_acme_manifest(self):
    manifest = Manifest.load(os.path.join(REPO, 'data', 'Dockerfiles', 'acme', 'mailcow-pm.json'))
    self.assertEqual(manifest.service, 'acme')
    job = manifest.jobs['acme']
    self.assertEqual(job.command, ['/srv/acme.sh'])
    self.assertEqual(job.delay(0), 86400)
    self.assertEqual(job.delay(1), 1800)
    self.assertEqual(job.delay(2), 60)
    self.assertEqual(job.delay(3), 3600)
    self.assertIsNone(job.delay(4))
    self.assertEqual(job.delay(-9), 1800)

  def test_acme_settings_belong_to_acme_only(self):
    manifest = Manifest.load(os.path.join(REPO, 'data', 'Dockerfiles', 'acme', 'mailcow-pm.json'))
    services = compose_services()
    for name in manifest.settings:
      if name not in ('ACME_CA_CERT', 'ACME_DNS_CREDENTIALS'):
        self.assertIn(name, services['acme-mailcow'], name)
      users = [service for service, names in services.items() if name in names and service != 'acme-mailcow']
      self.assertEqual(users, [], name)
    self.assertNotIn('SKIP_LETS_ENCRYPT', manifest.settings)

  def test_acme_secrets_and_next_run_file(self):
    manifest = Manifest.load(os.path.join(REPO, 'data', 'Dockerfiles', 'acme', 'mailcow-pm.json'))
    self.assertEqual(sorted(manifest.secrets), ['ACME_DNS_CREDENTIALS', 'ACME_EAB_HMAC_KEY'])
    self.assertEqual(manifest.jobs['acme'].next_run_file, '/tmp/acme-next-run')

  def test_acme_description(self):
    manifest = Manifest.load(os.path.join(REPO, 'data', 'Dockerfiles', 'acme', 'mailcow-pm.json'))
    description = manifest.description()
    self.assertEqual(description['service'], 'acme')
    self.assertEqual(list(description['settings']), manifest.settings)
    self.assertEqual(description['settings']['AUTODISCOVER_SAN'], {'type': 'bool'})
    self.assertEqual(description['settings']['ACME_KEY_TYPE'], {'type': 'choice', 'values': ['ecdsa', 'rsa']})
    self.assertEqual(description['secrets'], manifest.secrets)
    self.assertEqual(manifest.describe_command, ['/bin/cat', '/etc/acme/dns-apis.json'])

  def test_setting_types(self):
    manifest = Manifest.parse(self.data(settings={
      'DEMO_VALUE': 'text', 'DEMO_MODE': {'type': 'choice', 'values': ['a', 'b']}, 'DEMO_KEY': 'secret', 'DEMO_ACCESS': 'credentials'}))
    self.assertEqual(manifest.settings, ['DEMO_VALUE', 'DEMO_MODE', 'DEMO_KEY', 'DEMO_ACCESS'])
    self.assertEqual(manifest.definitions['DEMO_VALUE'], {'type': 'text'})
    self.assertEqual(manifest.definitions['DEMO_MODE'], {'type': 'choice', 'values': ['a', 'b']})
    self.assertEqual(manifest.secrets, ['DEMO_KEY', 'DEMO_ACCESS'])
    self.assertEqual(Manifest.parse({'service': 'demo'}).description(), {'service': 'demo', 'settings': {}, 'secrets': []})

  def test_requested_delay(self):
    with tempfile.TemporaryDirectory() as directory:
      path = os.path.join(directory, 'next-run')
      job = Manifest.parse(self.data(jobs=[{'name': 'demo', 'command': ['/bin/true'], 'next_run_file': path}])).jobs['demo']
      self.assertIsNone(job.requested_delay())
      for content, delay in (('3600\n', 3600), ('5', 60), ('soon', None), ('', None)):
        with open(path, 'w') as f:
          f.write(content)
        self.assertEqual(job.requested_delay(), delay, content)
    self.assertIsNone(Manifest.parse(self.data()).jobs['demo'].requested_delay())

  def test_delay_by_exit_code(self):
    job = Manifest.parse(self.data()).jobs['demo']
    self.assertEqual(job.delay(0), 10)
    self.assertIsNone(job.delay(4))
    self.assertEqual(job.delay(1), 5)

  def test_templates(self):
    manifest = Manifest.parse(self.data(templates=[{'template': '/t/a.j2', 'target': '/etc/a', 'mode': '0640'}]))
    self.assertEqual(manifest.templates, [{'template': '/t/a.j2', 'target': '/etc/a', 'mode': 0o640}])

  def test_command_file(self):
    self.assertIsNone(Manifest.parse(self.data()).commands)
    self.assertEqual(Manifest.parse(self.data(commands='/etc/mailcow-pm/commands.py')).commands, '/etc/mailcow-pm/commands.py')

  def test_describe_command(self):
    self.assertIsNone(Manifest.parse(self.data()).describe_command)
    self.assertEqual(Manifest.parse(self.data(describe_command=['/srv/describe'])).describe_command, ['/srv/describe'])

  def test_invalid(self):
    cases = [
      self.data(service='Demo'),
      self.data(service='global'),
      self.data(settings={'lower': 'text'}),
      self.data(settings='DEMO'),
      self.data(settings=['DEMO_VALUE']),
      self.data(settings={'DEMO_VALUE': 5}),
      self.data(settings={'DEMO_VALUE': 'Text'}),
      self.data(settings={'DEMO_VALUE': {'values': ['a']}}),
      self.data(settings={'DEMO_VALUE': 'path'}),
      self.data(jobs=[{'name': 'demo', 'command': []}]),
      self.data(jobs=[{'name': 'demo', 'command': '/bin/true'}]),
      self.data(jobs=[{'name': 'demo', 'command': ['/bin/true'], 'next_run': {'x': 1}}]),
      self.data(jobs=[{'name': 'demo', 'command': ['/bin/true'], 'next_run': {'0': -1}}]),
      self.data(jobs=[{'name': 'demo', 'command': ['/bin/true'], 'next_run_default': True}]),
      self.data(jobs=[{'name': 'demo', 'command': ['/bin/true']}, {'name': 'demo', 'command': ['/bin/true']}]),
      self.data(templates=[{'template': 'a.j2', 'target': '/etc/a'}]),
      self.data(templates=[{'template': '/t/a.j2', 'target': '/etc/a', 'mode': '999'}]),
      self.data(status_command='/bin/true'),
      self.data(describe_command='/bin/true'),
      self.data(jobs=[{'name': 'demo', 'command': ['/bin/true'], 'next_run_file': 'relative'}]),
      self.data(commands='commands.py'),
      self.data(commands=['/etc/mailcow-pm/commands.py']),
      [],
    ]
    for data in cases:
      with self.assertRaises(ManifestError, msg=data):
        Manifest.parse(data)


if __name__ == '__main__':
  unittest.main()
