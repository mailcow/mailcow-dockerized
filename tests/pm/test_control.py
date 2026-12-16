import os
import select
import socket
import tempfile
import threading
import unittest

from mailcow_pm.Control import Commands, SocketServer, request


class CommandsTest(unittest.TestCase):
  def setUp(self):
    self.commands = Commands()
    self.commands.register('echo', lambda request: {'ok': True, 'request': request})

    def broken(request):
      raise RuntimeError('broken')
    self.commands.register('broken', broken)

  def test_dispatch(self):
    self.assertEqual(self.commands.handle({'cmd': 'echo', 'job': 'acme'}), {'ok': True, 'request': {'cmd': 'echo', 'job': 'acme'}})

  def test_errors(self):
    self.assertEqual(self.commands.handle(None), {'ok': False, 'error': 'invalid request'})
    self.assertEqual(self.commands.handle({'cmd': 5}), {'ok': False, 'error': 'invalid request'})
    self.assertEqual(self.commands.handle({'cmd': 'missing'}), {'ok': False, 'error': 'unknown command missing'})
    self.assertEqual(self.commands.handle({'cmd': 'broken'}), {'ok': False, 'error': 'RuntimeError: broken'})


class SocketServerTest(unittest.TestCase):
  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.path = os.path.join(self.directory.name, 'pm.sock')
    commands = Commands()
    commands.register('ping', lambda request: {'ok': True, 'cmd': request['cmd']})
    commands.register('nothing', lambda request: None)
    commands.register('object', lambda request: {'ok': True, 'value': object()})
    self.server = SocketServer(self.path, commands)
    self.addCleanup(self.server.close)

  def exchange(self, payload):
    answers = []
    client = threading.Thread(target=lambda: answers.append(request(self.path, payload, timeout=5)))
    client.start()
    readable, _, _ = select.select([self.server.sock], [], [], 5)
    self.assertTrue(readable)
    self.server.handle()
    client.join(5)
    return answers[0]

  def test_roundtrip(self):
    self.assertEqual(self.exchange({'cmd': 'ping'}), {'ok': True, 'cmd': 'ping'})
    self.assertEqual(self.exchange({'cmd': 'unknown'}), {'ok': False, 'error': 'unknown command unknown'})

  def test_answer_that_cannot_be_sent(self):
    self.assertEqual(self.exchange({'cmd': 'nothing'}), {'ok': False, 'error': 'invalid answer: the answer is not an object'})
    answer = self.exchange({'cmd': 'object'})
    self.assertFalse(answer['ok'])
    self.assertIn('invalid answer', answer['error'])
    self.assertEqual(self.exchange({'cmd': 'ping'}), {'ok': True, 'cmd': 'ping'})

  def test_request_and_reply_apart(self):
    answers = []
    client = threading.Thread(target=lambda: answers.append(request(self.path, {'cmd': 'ping'}, timeout=5)))
    client.start()
    select.select([self.server.sock], [], [], 5)
    connection, received = self.server.receive()
    self.assertEqual(received, {'cmd': 'ping'})
    self.assertEqual(answers, [])
    self.server.reply(connection, {'ok': True, 'later': True})
    client.join(5)
    self.assertEqual(answers, [{'ok': True, 'later': True}])
    self.assertIsNone(self.server.receive())

  def test_only_root_may_connect(self):
    self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

  def test_the_umask_stays(self):
    before = os.umask(0o022)
    os.umask(before)
    server = SocketServer(self.path + '.2', Commands())
    self.addCleanup(server.close)
    after = os.umask(before)
    self.assertEqual(after, before)

  def test_deeply_nested_request(self):
    answers = []

    def client():
      with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(self.path)
        s.sendall(b'{"cmd": "ping", "args": ' + b'[' * 30000 + b']' * 30000 + b'}\n')
        answers.append(s.recv(65536))
    thread = threading.Thread(target=client)
    thread.start()
    select.select([self.server.sock], [], [], 5)
    self.server.handle()
    thread.join(5)
    self.assertEqual(answers, [b'{"ok": false, "error": "invalid request"}\n'])
    self.assertEqual(self.exchange({'cmd': 'ping'}), {'ok': True, 'cmd': 'ping'})

  def test_stale_socket_is_replaced(self):
    self.server.close()
    with open(self.path, 'w') as f:
      f.write('stale')
    server = SocketServer(self.path, Commands())
    self.addCleanup(server.close)
    self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

  def test_close_removes_the_socket(self):
    self.server.close()
    self.assertFalse(os.path.exists(self.path))


if __name__ == '__main__':
  unittest.main()
