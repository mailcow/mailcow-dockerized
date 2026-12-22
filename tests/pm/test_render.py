import os
import stat
import tempfile
import unittest

from jinja2 import UndefinedError

from mailcow_pm.Render import render


class RenderTest(unittest.TestCase):
  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.template = os.path.join(self.directory.name, 'templates', 'demo.conf.j2')
    os.makedirs(os.path.dirname(self.template))
    with open(self.template, 'w') as f:
      f.write('name = {{ NAME }}\n{% if FLAG == "y" %}flag\n{% endif %}')
    self.target = os.path.join(self.directory.name, 'etc', 'demo.conf')
    self.templates = [{'template': self.template, 'target': self.target, 'mode': 0o640}]

  def read(self):
    with open(self.target) as f:
      return f.read()

  def test_renders_with_mode(self):
    self.assertEqual(render(self.templates, {'NAME': 'acme', 'FLAG': 'y'}), [self.target])
    self.assertEqual(self.read(), 'name = acme\nflag\n')
    self.assertEqual(stat.S_IMODE(os.stat(self.target).st_mode), 0o640)

  def test_unchanged_content_is_not_written(self):
    render(self.templates, {'NAME': 'acme', 'FLAG': 'n'})
    self.assertEqual(render(self.templates, {'NAME': 'acme', 'FLAG': 'n'}), [])
    self.assertEqual(render(self.templates, {'NAME': 'other', 'FLAG': 'n'}), [self.target])
    self.assertEqual(self.read(), 'name = other\n')

  def test_missing_variable_fails_and_keeps_the_target(self):
    render(self.templates, {'NAME': 'acme', 'FLAG': 'n'})
    with self.assertRaises(UndefinedError):
      render(self.templates, {'FLAG': 'n'})
    self.assertEqual(self.read(), 'name = acme\n')
    self.assertEqual(sorted(os.listdir(os.path.dirname(self.target))), ['demo.conf'])

  def test_no_templates(self):
    self.assertEqual(render([], {}), [])


if __name__ == '__main__':
  unittest.main()
