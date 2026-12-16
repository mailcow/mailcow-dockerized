import unittest

from mailcow_pm.Settings import Settings


class SettingsTest(unittest.TestCase):
  def setUp(self):
    self.rows = []
    self.env = {'A': 'env-a', 'B': 'env-b', 'PATH': '/bin'}
    self.settings = Settings('acme', {'A': {'type': 'text'}, 'B': {'type': 'text'}, 'C': {'type': 'text'}}, self.env, lambda service: self.rows)

  def test_environment_without_rows(self):
    self.assertTrue(self.settings.load())
    self.assertEqual(self.settings.env, self.env)
    self.assertEqual(self.settings.values, {'A': {'value': 'env-a', 'source': 'env'}, 'B': {'value': 'env-b', 'source': 'env'}})

  def test_service_wins_over_global_and_environment(self):
    self.rows = [('acme', 'A', 'service-a'), ('global', 'A', 'global-a'), ('global', 'B', 'global-b'), ('acme', 'C', 'service-c')]
    self.settings.load()
    self.assertEqual(self.settings.env['A'], 'service-a')
    self.assertEqual(self.settings.env['B'], 'global-b')
    self.assertEqual(self.settings.env['C'], 'service-c')
    self.assertEqual(self.settings.values['A'], {'value': 'service-a', 'source': 'service'})
    self.assertEqual(self.settings.values['B'], {'value': 'global-b', 'source': 'global'})

  def test_names_outside_the_manifest_are_ignored(self):
    self.rows = [('acme', 'PATH', '/tmp'), ('acme', 'LD_PRELOAD', '/tmp/x.so'), ('other', 'A', 'other-a')]
    self.settings.load()
    self.assertEqual(self.settings.env, self.env)
    self.assertNotIn('LD_PRELOAD', self.settings.values)

  def test_change_detection(self):
    self.assertTrue(self.settings.load())
    self.assertFalse(self.settings.load())
    self.rows = [('acme', 'A', 'new')]
    self.assertTrue(self.settings.load())
    self.assertFalse(self.settings.load())
    self.rows = [('acme', 'A', 'new'), ('acme', 'PATH', '/tmp')]
    self.assertFalse(self.settings.load())
    self.rows = []
    self.assertTrue(self.settings.load())
    self.assertEqual(self.settings.env['A'], 'env-a')

  def test_secrets_only_tell_whether_they_are_set(self):
    self.rows = [('acme', 'B', 'secret-b')]
    self.settings.load()
    public = self.settings.public(['B', 'C'])
    self.assertEqual(public['A'], {'value': 'env-a', 'source': 'env'})
    self.assertEqual(public['B'], {'value': None, 'set': True, 'source': 'service'})
    self.assertNotIn('C', public)
    self.assertEqual(self.settings.env['B'], 'secret-b')
    self.rows = [('acme', 'B', '')]
    self.settings.load()
    self.assertFalse(self.settings.public(['B'])['B']['set'])

  def test_values_of_another_form_are_ignored(self):
    settings = Settings('acme', {'A': {'type': 'hosts'}, 'B': {'type': 'url'}, 'C': {'type': 'bool'}}, self.env, lambda service: self.rows)
    self.rows = [('global', 'A', 'mail.example.org'), ('acme', 'A', '*'), ('acme', 'B', 'https://acme.example.org/../x'), ('acme', 'C', 'yes')]
    self.assertTrue(settings.load())
    self.assertEqual(settings.env['A'], 'mail.example.org', 'the global value applies')
    self.assertEqual(settings.env['B'], 'env-b', 'the environment applies')
    self.assertNotIn('C', settings.env)
    self.assertEqual(settings.invalid, ['A', 'B', 'C'])
    self.assertEqual(settings.values['A'], {'value': 'mail.example.org', 'source': 'global'})
    self.rows = [('acme', 'A', 'mail.example.org,*.example.org,smtp.*'), ('acme', 'C', 'y')]
    self.assertTrue(settings.load())
    self.assertEqual(settings.invalid, [])
    self.assertEqual(settings.env['A'], 'mail.example.org,*.example.org,smtp.*')

  def test_error_keeps_the_previous_environment(self):
    self.rows = [('acme', 'A', 'db-a')]
    self.settings.load()

    def broken(service):
      raise OSError('database down')
    self.settings.rows = broken
    with self.assertRaises(OSError):
      self.settings.load()
    self.assertEqual(self.settings.env['A'], 'db-a')


if __name__ == '__main__':
  unittest.main()
