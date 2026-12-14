import json
import os
import socket

SOCKET_PATH = '/run/mailcow-pm.sock'
MAX_REQUEST = 65536


class Commands:
  """Commands of the process manager. A transport (the local socket, later NATS) only passes requests to handle().
  A handler returns the answer or, for a process the supervisor has to run first, an Exec (Service.py)."""

  def __init__(self):
    self.handlers = {}

  def register(self, name, handler):
    self.handlers[name] = handler

  def handle(self, request):
    if not isinstance(request, dict) or not isinstance(request.get('cmd'), str):
      return {'ok': False, 'error': 'invalid request'}
    handler = self.handlers.get(request['cmd'])
    if handler is None:
      return {'ok': False, 'error': f'unknown command {request["cmd"]}'}
    try:
      return handler(request)
    except Exception as e:
      return {'ok': False, 'error': f'{type(e).__name__}: {e}'}


class SocketServer:
  """Local transport: one JSON line per connection on a Unix socket only root can open, answered with one JSON line.
  The CLI uses it, dockerapi runs the CLI in the container."""

  def __init__(self, path, commands):
    self.path = path
    self.commands = commands
    if os.path.exists(path):
      os.unlink(path)
    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    umask = os.umask(0o177)
    try:
      self.sock.bind(path)
    finally:
      os.umask(umask)
    os.chmod(path, 0o600)
    self.sock.listen(8)
    self.sock.setblocking(False)

  def receive(self):
    """The next connection with its request, None if nothing waits. The caller answers it with reply()."""
    try:
      connection, _ = self.sock.accept()
    except BlockingIOError:
      return None
    connection.settimeout(2)
    try:
      data = b''
      while not data.endswith(b'\n') and len(data) < MAX_REQUEST:
        chunk = connection.recv(4096)
        if not chunk:
          break
        data += chunk
    except OSError:
      connection.close()
      return None
    try:
      request = json.loads(data)
    except (ValueError, RecursionError):
      request = None
    return connection, request

  @staticmethod
  def reply(connection, answer):
    try:
      if not isinstance(answer, dict):
        raise TypeError('the answer is not an object')
      data = json.dumps(answer)
    except (TypeError, ValueError) as e:
      data = json.dumps({'ok': False, 'error': f'invalid answer: {e}'})
    with connection:
      connection.settimeout(5)
      try:
        connection.sendall(data.encode() + b'\n')
      except OSError:
        pass

  def handle(self):
    """Answers one request at once; a command that needs a process only works in the supervisor"""
    received = self.receive()
    if received is not None:
      connection, request = received
      self.reply(connection, self.commands.handle(request))

  def close(self):
    self.sock.close()
    try:
      os.unlink(self.path)
    except FileNotFoundError:
      pass


def request(path, payload, timeout=60):
  """Client side of the local socket: sends one request and returns the answer; timeout None waits without limit"""
  with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
    s.settimeout(timeout)
    s.connect(path)
    s.sendall(json.dumps(payload).encode() + b'\n')
    data = b''
    while not data.endswith(b'\n'):
      chunk = s.recv(65536)
      if not chunk:
        break
      data += chunk
  return json.loads(data)
