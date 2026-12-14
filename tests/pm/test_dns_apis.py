import json
import os
import re
import unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
LIST = os.path.join(REPO, 'data', 'conf', 'acme', 'dns-apis.json')


class DnsApisTest(unittest.TestCase):
  """data/conf/acme/dns-apis.json: the DNS APIs the UI offers, the acme container takes only these fields from the UI"""

  @classmethod
  def setUpClass(cls):
    with open(LIST) as f:
      cls.data = json.load(f)
    cls.apis = cls.data['dns_apis']

  def test_every_api_has_a_name_and_typed_fields(self):
    self.assertGreater(len(self.apis), 150)
    self.assertEqual(list(self.apis), sorted(self.apis), 'sorted by API')
    for api, entry in self.apis.items():
      self.assertRegex(api, r'^dns_[a-z0-9_]{1,64}$')
      self.assertEqual(set(entry), {'name', 'fields'}, api)
      self.assertTrue(isinstance(entry['name'], str) and 0 < len(entry['name']) <= 64, api)
      self.assertTrue(isinstance(entry['fields'], dict) and 0 < len(entry['fields']) <= 16, api)
      for name, kind in entry['fields'].items():
        self.assertRegex(name, r'^[A-Za-z_][A-Za-z0-9_]{0,63}$', api)
        self.assertIn(kind, ('text', 'secret', 'url'), f'{api} {name}')

  def test_known_providers(self):
    self.assertEqual(self.apis['dns_servercow'], {'name': 'ServerCow.de', 'fields': {'SERVERCOW_API_Username': 'text', 'SERVERCOW_API_Password': 'secret'}})
    self.assertEqual(self.apis['dns_cf']['fields']['CF_Token'], 'secret')
    self.assertEqual(self.apis['dns_pdns']['fields']['PDNS_Url'], 'url')

  def test_what_the_ui_must_not_set_is_not_listed(self):
    for api in ('dns_nsd', 'dns_nsupdate', 'dns_maradns', 'dns_knot', 'dns_lexicon', 'dns_gcloud', 'dns_openstack', 'dns_mydevil', 'dns_myapi', 'dns_conoha'):
      self.assertNotIn(api, self.apis, 'local tools, commands or addresses from answers')
    for api in ('dns_da', 'dns_edgedns', 'dns_ispconfig', 'dns_opnsense'):
      self.assertNotIn(api, self.apis, 'sets HTTPS_INSECURE, acme.sh then skips the certificate check')
    left_out = {'dns_azure': 'AZUREDNS_MANAGEDIDENTITY', 'dns_transip': 'TRANSIP_Key_File', 'dns_oci': 'OCI_CLI_KEY_FILE', 'dns_yc': 'YC_SA_Key_File_Path',
                'dns_dynv6': 'KEY', 'dns_omglol': 'OMG_Address', 'dns_spaceship': 'SPACESHIP_ROOT_DOMAIN'}
    for api, name in left_out.items():
      self.assertNotIn(name, self.apis[api]['fields'], 'file, certificate check, metadata service or part of a sed program')

  def test_no_field_is_a_switch_of_the_shell_or_the_container(self):
    switch = re.compile(r'^(PATH|HOME|SHELL|ENV|IFS|PS4|TZ|LD_.*|BASH.*|PYTHON.*|SSL_.*|CURL_.*|OPENSSL.*|ACME_.*|DB.*|REDIS.*|MAILCOW_.*|SKIP_.*'
                        r'|DIRECTORY_URL|HTTPS?_.*|.*_PROXY|CA_BUNDLE|CA_PATH|DEBUG|LOG_FILE|.*INSECURE.*)$', re.I)
    self.assertEqual([name for entry in self.apis.values() for name in entry['fields'] if switch.match(name)], [])

  def test_the_image_installs_the_reviewed_release(self):
    with open(os.path.join(REPO, 'data', 'Dockerfiles', 'acme', 'Dockerfile')) as f:
      version = re.search(r'^ARG ACME_SH_VERSION=(\S+)$', f.read(), re.M).group(1)
    self.assertTrue(self.data['reviewed'].startswith(f'acme.sh {version} '), self.data['reviewed'])


if __name__ == '__main__':
  unittest.main()
