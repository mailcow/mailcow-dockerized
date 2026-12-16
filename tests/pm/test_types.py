import os
import unittest

from mailcow_pm.Manifest import Manifest
from mailcow_pm.Types import TYPES, valid

ACME = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'Dockerfiles', 'acme', 'mailcow-pm.json')
CERTIFICATE = '-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIU\nAbCd+/==\n-----END CERTIFICATE-----'


class TypesTest(unittest.TestCase):
  """Stored values in the form Mailcow\\ServiceSettings\\Types (PHP) writes them, nothing else"""

  def check(self, kind, accepted, refused, **definition):
    for value in accepted:
      self.assertTrue(valid({'type': kind, **definition}, value), f'{kind} {value!r}')
    for value in refused:
      self.assertFalse(valid({'type': kind, **definition}, value), f'{kind} {value!r}')

  def test_bool(self):
    self.check('bool', ['y', 'n'], ['yes', 'Y', '1', '', None, 1])

  def test_hosts(self):
    self.check('hosts', ['', 'mail.example.org', 'mail.example.org,smtp.*,*.example.org', 'autodiscover.*'],
               ['*', '*.*', '*.org', 'a.*.example.org', 'Mail.example.org', 'mail.example.org, smtp.example.org', 'a,,b',
                '-a.example.org', 'mail.example.org\n', 'a_b.example.org', 'mail.example.org;id'])

  def test_url(self):
    self.check('url', ['', 'https://acme.example.org/directory', 'https://acme.example.org:8443/v1.2/directory?x=1'],
               ['http://acme.example.org/directory', 'acme.example.org', 'https://', 'https://acme.example.org/../directory',
                'https://acme.example.org/dir/..', 'https://acme.example.org/./dir', 'https://acme.example.org/%2E%2e/dir',
                'https://acme.example.org/"x', "https://acme.example.org/'x", 'https://acme.example.org/a b', 'https://[::1/x',
                'https://acme.example.org/\n', 'file:///etc/hostname'])

  def test_email(self):
    self.check('email', ['acme@example.org', 'acme+le@example.org'], ["o'brien@example.org", 'a`b@example.org', '"a b"@example.org', 'acme', ''])

  def test_text(self):
    self.check('text', ['', 'kid-1', 'a/b=c:d~e+f.g_h'], ['a b', 'a;b', 'a$b', "a'b", 'x' * 257, 'a\n'])

  def test_secret(self):
    self.check('secret', ['', 'abcdefgh', 'Ab1_+/=-' * 4], ['short', 'abcdefgh!', 'abcd efgh', 'x' * 513])

  def test_choice(self):
    self.check('choice', ['ecdsa', 'rsa'], ['RSA', 'dsa', '', '-x'], values=['ecdsa', 'rsa', '-x'])
    self.check('choice', ['dns_cf', 'dns_1984hosting'], ['../dns_cf', 'dns_cf/x', '-dns', '', 'dns cf', 'dns_cf\n'], values_from='dns_apis')

  def test_pem(self):
    self.check('pem', ['', CERTIFICATE, CERTIFICATE + '\n' + CERTIFICATE],
               [CERTIFICATE + '\n', 'x\n' + CERTIFICATE, CERTIFICATE.replace('CERTIFICATE', 'PRIVATE KEY'), '\n'.join([CERTIFICATE] * 11)])

  def test_credentials(self):
    self.check('credentials', ['', 'CF_Token=ab', 'CF_Token=ab\nCF_Account_ID=', 'PLESK_Pass=a$b"c`d=f'],
               ['CF_Token = ab', 'CF_Token=a b', "CF_Token=a'b", 'CF_Token=a\\b', 'CF_Token=a\tb', 'CF_Token=a\x01b', '1X=a', 'CF_Token',
                'CF_Token=ab\n', '\n'.join(f'X{i}=a' for i in range(51)), 'X=' + 'a' * 1025])

  def test_unknown_types_take_nothing(self):
    self.assertFalse(valid({'type': 'path'}, '/tmp'))
    self.assertFalse(valid({}, 'x'))

  def test_every_type_of_the_acme_manifest_is_known(self):
    manifest = Manifest.load(ACME)
    self.assertTrue(manifest.definitions)
    for name, definition in manifest.definitions.items():
      self.assertIn(definition['type'], TYPES, name)


if __name__ == '__main__':
  unittest.main()
