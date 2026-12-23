import os
import tempfile
import unittest

from mailcow_pm.Control import Commands
from mailcow_pm.Service import Exec, ServiceCommands, load


class ServiceCommandsTest(unittest.TestCase):
  def setUp(self):
    self.commands = Commands()
    self.commands.register('status', lambda request: {'ok': True})
    self.service = ServiceCommands(self.commands)
    self.seen = []

    def handler(args):
      self.seen.append(args)
      return {'ok': True}
    self.handler = handler

  def call(self, name, **args):
    return self.commands.handle({'cmd': name, 'args': args})

  def test_arguments_reach_the_handler(self):
    self.service.add('sieve-list', self.handler, username=r'[^\s/]+@[a-z0-9.-]+', script='[a-z]*')
    self.assertEqual(self.call('sieve-list', username='a@example.org'), {'ok': True})
    self.assertEqual(self.seen, [{'username': 'a@example.org', 'script': ''}])
    self.assertEqual(self.service.names, ['sieve-list'])

  def test_arguments_must_match_as_a_whole(self):
    self.service.add('sieve-list', self.handler, username=r'[^\s/]+@[a-z0-9.-]+')
    for args in ({}, {'username': ''}, {'username': 'a@example.org; id'}, {'username': '../a@example.org'},
                 {'username': ['a@example.org']}, {'username': 5}):
      self.assertEqual(self.call('sieve-list', **args), {'ok': False, 'error': 'invalid argument username'}, args)
    self.assertEqual(self.call('sieve-list', username='a@example.org', other='x'), {'ok': False, 'error': 'unknown argument other'})
    self.assertEqual(self.commands.handle({'cmd': 'sieve-list', 'args': ['a@example.org']}), {'ok': False, 'error': 'args must be an object'})
    self.assertEqual(self.seen, [])

  def test_list_arguments(self):
    self.service.add('mailq-delete', self.handler, ids=['[A-F0-9]{6,}'])
    self.assertEqual(self.call('mailq-delete', ids=['ABC123', 'DEF4567']), {'ok': True})
    self.assertEqual(self.seen, [{'ids': ['ABC123', 'DEF4567']}])
    for ids in ([], ['ABC123', 'x'], 'ABC123', [5], None):
      self.assertEqual(self.call('mailq-delete', ids=ids), {'ok': False, 'error': 'invalid argument ids'}, ids)
    self.assertEqual(self.call('mailq-delete'), {'ok': False, 'error': 'invalid argument ids'})

  def test_names(self):
    for name in ('Sieve', 'sieve list', '', '-x', None):
      with self.assertRaises(ValueError):
        self.service.add(name, self.handler)
    self.service.add('sieve-list', self.handler)
    for name in ('sieve-list', 'status'):
      with self.assertRaisesRegex(ValueError, 'exists already'):
        self.service.add(name, self.handler)

  def test_handler_may_answer_with_a_process(self):
    self.service.add('df', lambda args: Exec(['df', '-H', '/var/vmail'], user='vmail'))
    answer = self.call('df')
    self.assertIsInstance(answer, Exec)
    self.assertEqual((answer.argv, answer.user, answer.timeout, answer.detach), (['df', '-H', '/var/vmail'], 'vmail', 30, False))

  def test_exec_needs_a_list_of_strings(self):
    for argv in ('df -H', [], ['df', 5], ['df', ''], None):
      with self.assertRaises(ValueError):
        Exec(argv)
    self.assertEqual(Exec(['cat'], stdin='text').stdin, b'text')


class LoadTest(unittest.TestCase):
  def write(self, source):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    path = os.path.join(directory.name, 'commands.py')
    with open(path, 'w') as f:
      f.write(source)
    return path

  def test_command_file_registers_its_commands(self):
    path = self.write('def register(commands):\n'
                      '  commands.add("hello", lambda args: {"ok": True, "name": args["name"]}, name="[a-z]+")\n'
                      '  commands.add("bye", lambda args: {"ok": True})\n')
    commands = Commands()
    self.assertEqual(load(path, commands), ['hello', 'bye'])
    self.assertEqual(commands.handle({'cmd': 'hello', 'args': {'name': 'cow'}}), {'ok': True, 'name': 'cow'})

  def test_broken_command_file_fails_at_start(self):
    with self.assertRaises(SyntaxError):
      load(self.write('def register(commands)\n'), Commands())
    with self.assertRaises(AttributeError):
      load(self.write('x = 1\n'), Commands())


if __name__ == '__main__':
  unittest.main()
