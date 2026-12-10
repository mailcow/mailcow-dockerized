"""Loopback integration tests. Run with Python 3, PHP CLI (OpenSSL) and openssl CLI.
No external services, DNS, mail delivery or third-party Python packages required.
"""
import hashlib
import pathlib
import select
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent


class Peer:
    def __init__(self, conn):
        self.conn = conn
        self.commands = []

    def send(self, data, fragment=False):
        if fragment:
            for i in range(0, len(data), 3):
                self.conn.sendall(data[i:i + 3])
                time.sleep(0.002)
        else:
            self.conn.sendall(data)

    def silent(self, delay=0.15):
        readable, _, _ = select.select([self.conn], [], [], delay)
        if readable:
            data = self.conn.recv(4096)
            if data:
                raise AssertionError('Premature client command/TLS: ' + repr(data))
            raise AssertionError('Client closed before reply completed')

    def command(self, expected):
        data = b''
        while not data.endswith(b'\n'):
            part = self.conn.recv(1)
            if not part:
                break
            data += part
        self.commands.append(data)
        if data != expected:
            raise AssertionError((data, expected))

    def closed(self):
        # Failure must close the socket without sending another command/TLS bytes.
        data = self.conn.recv(4096)
        if data:
            raise AssertionError('Unexpected data after failed reply: ' + repr(data))


class TLSATest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.contexts = {}
        cls.digests = {}
        for kind, args in [('rsa', ['rsa:2048']), ('ec', ['ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1'])]:
            key = pathlib.Path(cls.tmp.name) / (kind + '.key')
            cert = pathlib.Path(cls.tmp.name) / (kind + '.pem')
            subprocess.run(['openssl', 'req', '-x509', '-newkey', *args, '-nodes', '-days', '1',
                            '-subj', '/CN=localhost', '-keyout', str(key), '-out', str(cert)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            public = subprocess.check_output(['openssl', 'x509', '-in', str(cert), '-pubkey', '-noout'])
            der = subprocess.run(['openssl', 'pkey', '-pubin', '-outform', 'DER'], input=public,
                                 check=True, capture_output=True).stdout
            cls.digests[kind] = '3 1 1 ' + hashlib.sha256(der).hexdigest()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            cls.contexts[kind] = context

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def probe(self, scenario, expected, starttls=True, kind='rsa', timeout=15):
        errors = []
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        listener.settimeout(timeout)
        port = listener.getsockname()[1]

        def serve():
            try:
                conn, _ = listener.accept()
                conn.settimeout(timeout)
                with conn:
                    scenario(Peer(conn))
            except BaseException as e:
                errors.append(e)
            finally:
                listener.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        start = time.monotonic()
        client = subprocess.run(['php', str(HERE / 'probe.php'), str(port), str(int(starttls))],
                                capture_output=True, text=True, timeout=timeout + 2)
        duration = time.monotonic() - start
        thread.join(timeout + 1)
        self.assertFalse(thread.is_alive(), 'fixture did not finish')
        self.assertEqual(errors, [], repr(errors))
        self.assertEqual(client.returncode, 0, client.stderr)
        self.assertEqual(client.stderr, '')
        if expected == 'digest':
            self.assertEqual(client.stdout.strip(), self.digests[kind])
        else:
            self.assertIn(expected, client.stdout)
            self.assertNotIn('Warning:', client.stdout)
            self.assertNotIn('3 1 1 ', client.stdout)
        return duration

    def tls(self, peer, kind='rsa'):
        with self.contexts[kind].wrap_socket(peer.conn, server_side=True) as secure:
            # The helper only needs the certificate and must close after reading it.
            self.assertEqual(secure.recv(1), b'')

    def smtp(self, peer, greeting=b'220 ready\r\n', helo=b'250 hello\r\n', ready=b'220 go\r\n', fragment=False):
        peer.send(greeting, fragment)
        peer.command(b'HELO tlsa.generator.local\r\n')
        peer.send(helo, fragment)
        peer.command(b'STARTTLS\r\n')
        peer.send(ready, fragment)
        self.tls(peer)

    def test_smtp_single_line(self):
        self.probe(self.smtp, 'digest')

    def test_smtp_bare_reply_codes(self):
        self.probe(lambda p: self.smtp(p, b'220\r\n', b'250\r\n', b'220\r\n'), 'digest')

    def test_smtp_fragmented_all_replies(self):
        self.probe(lambda p: self.smtp(p, fragment=True), 'digest')

    def test_smtp_postscreen_delay(self):
        def scenario(p):
            p.send(b'220-postscreen teaser\r\n')
            p.silent(3)
            self.smtp(p, b'220 ready\r\n')
        self.probe(scenario, 'digest')

    def test_smtp_multiline_every_stage(self):
        def scenario(p):
            for interim, final, command in [
                (b'220-first\r\n220-second\r\n', b'220 ready\r\n', b'HELO tlsa.generator.local\r\n'),
                (b'250-first\r\n250-second\r\n', b'250 hello\r\n', b'STARTTLS\r\n')]:
                p.send(interim); p.silent(); p.send(final); p.command(command)
            p.send(b'220-starting\r\n'); p.silent(); p.send(b'220 go\r\n'); self.tls(p)
        self.probe(scenario, 'digest')

    def test_smtp_coalesced_multiline(self):
        self.probe(lambda p: self.smtp(p, b'220-one\r\n220 two\r\n', b'250-one\r\n250 two\r\n'), 'digest')

    def test_smtp_bad_greetings(self):
        for greeting in [b'421 unavailable\r\n', b'550 denied\r\n', b'220Xinvalid\r\n', b'220-hello\r\n250 wrong\r\n']:
            with self.subTest(greeting=greeting):
                def scenario(p):
                    p.send(greeting); p.closed()
                self.probe(scenario, 'banner' if not greeting.startswith(b'220-') else 'SMTP greeting')

    def test_smtp_incomplete_greetings(self):
        for greeting in [b'', b'22', b'220 partial', b'220-only continuation\r\n']:
            with self.subTest(greeting=greeting):
                def scenario(p):
                    p.send(greeting); p.conn.shutdown(socket.SHUT_WR); p.closed()
                self.probe(scenario, 'Error:')

    def test_smtp_reply_limits(self):
        for greeting in [b'220 ' + b'x' * 4096, b'220-hello\r\n' * 101]:
            with self.subTest(length=len(greeting)):
                def scenario(p):
                    p.send(greeting)
                    try: p.closed()
                    except ConnectionResetError: pass  # unread excessive server data
                self.probe(scenario, 'Error:')

    def test_smtp_bad_helo(self):
        for reply in [b'550 denied\r\n', b'250-more\r\n550 changed code\r\n', b'250 partial']:
            with self.subTest(reply=reply):
                def scenario(p):
                    p.send(b'220 ready\r\n'); p.command(b'HELO tlsa.generator.local\r\n')
                    p.send(reply); p.conn.shutdown(socket.SHUT_WR); p.closed()
                self.probe(scenario, 'SMTP HELO response')

    def test_smtp_bad_starttls(self):
        for reply in [b'454 TLS unavailable\r\n', b'500 unknown command\r\n', b'220-incomplete\r\n', b'220 partial']:
            with self.subTest(reply=reply):
                def scenario(p):
                    p.send(b'220 ready\r\n'); p.command(b'HELO tlsa.generator.local\r\n'); p.send(b'250 hello\r\n')
                    p.command(b'STARTTLS\r\n'); p.send(reply); p.conn.shutdown(socket.SHUT_WR); p.closed()
                self.probe(scenario, 'SMTP STARTTLS')

    def test_smtp_timeout(self):
        def scenario(p):
            p.send(b'220-wait forever\r\n'); p.closed()
        duration = self.probe(scenario, 'SMTP greeting')
        self.assertGreaterEqual(duration, 9)
        self.assertLess(duration, 13)

    def test_smtp_slow_continuations_share_deadline(self):
        def scenario(p):
            for _ in range(4):
                p.send(b'220-still waiting\r\n'); p.silent(2)
            p.closed()
        duration = self.probe(scenario, 'SMTP greeting')
        self.assertGreaterEqual(duration, 9)
        self.assertLess(duration, 13)

    def test_tls_handshake_failure(self):
        def scenario(p):
            p.send(b'220 ready\r\n'); p.command(b'HELO tlsa.generator.local\r\n'); p.send(b'250 hello\r\n')
            p.command(b'STARTTLS\r\n'); p.send(b'220 go\r\n')
            self.assertTrue(p.conn.recv(4096))  # ClientHello is allowed only now
            p.send(b'not a TLS server\r\n')
        self.probe(scenario, 'STARTTLS handshake failed')

    def test_imap(self):
        def scenario(p):
            p.send(b'* OK [CAPABILITY IMAP4rev1 STARTTLS] ready\r\n', True)
            p.command(b'A1 STARTTLS\r\n')
            p.send(b'* OK still here\r\n'); p.silent()
            p.send(b'A1 OK begin TLS\r\n', True); self.tls(p)
        self.probe(scenario, 'digest')

    def test_imap_rejected(self):
        for reply in [b'A1 NO unavailable\r\n', b'A1 BAD command\r\n', b'A2 OK wrong tag\r\n']:
            with self.subTest(reply=reply):
                def scenario(p):
                    p.send(b'* OK IMAP4rev1 STARTTLS\r\n'); p.command(b'A1 STARTTLS\r\n'); p.send(reply); p.closed()
                self.probe(scenario, 'IMAP STARTTLS')

    def test_pop3(self):
        def scenario(p):
            p.send(b'+OK ready\r\n', True); p.command(b'STLS\r\n'); p.send(b'+OK begin TLS\r\n', True); self.tls(p)
        self.probe(scenario, 'digest')

    def test_pop3_rejected(self):
        def scenario(p):
            p.send(b'+OK ready\r\n'); p.command(b'STLS\r\n'); p.send(b'-ERR unavailable\r\n'); p.closed()
        self.probe(scenario, 'POP3 STLS')

    def test_sieve(self):
        def scenario(p):
            p.send(b'"IMPLEMENTATION" "fixture"\r\n"STARTTLS"\r\n'); p.silent()
            p.send(b'"SIEVE" "fileinto"\r\nOK ready\r\n', True)
            p.command(b'STARTTLS\r\n'); p.send(b'OK begin TLS\r\n', True); self.tls(p)
        self.probe(scenario, 'digest')

    def test_sieve_bare_ok(self):
        def scenario(p):
            p.send(b'OK\r\n'); p.command(b'STARTTLS\r\n'); p.send(b'OK\r\n'); self.tls(p)
        self.probe(scenario, 'digest')

    def test_sieve_rejected(self):
        def scenario(p):
            p.send(b'"STARTTLS"\r\nOK ready\r\n'); p.command(b'STARTTLS\r\n'); p.send(b'NO unavailable\r\n'); p.closed()
        self.probe(scenario, 'Sieve STARTTLS')

    def test_sieve_incomplete(self):
        def scenario(p):
            p.send(b'"STARTTLS"\r\n'); p.conn.shutdown(socket.SHUT_WR); p.closed()
        self.probe(scenario, 'Sieve greeting')

    def test_implicit_tls_rsa_and_ec(self):
        for kind in ['rsa', 'ec']:
            with self.subTest(kind=kind):
                self.probe(lambda p: self.tls(p, kind), 'digest', starttls=False, kind=kind)


if __name__ == '__main__':
    unittest.main(verbosity=2)
