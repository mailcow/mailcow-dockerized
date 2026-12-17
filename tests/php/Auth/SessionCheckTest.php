<?php

declare(strict_types=1);

namespace Mailcow\Tests\Auth;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

// sessions.inc.php checks the CSRF token of a logged-in browser session when it is loaded and may end the request,
// so every case loads it in a PHP process of its own. Forms send the token as field csrf_token, scripts with a JSON
// body as header X-CSRF-Token.
class SessionCheckTest extends TestCase
{
    private const TOKEN = 'token-of-the-session';
    private const SESSION = [
        'mailcow_cc_username' => 'admin',
        'mailcow_cc_role' => 'admin',
        'SESS_REMOTE_UA' => 'browser',
        'CSRF' => ['TOKEN' => self::TOKEN],
    ];

    /** @return array{status: int|false, post: array, token: string, warnings: list<string>} */
    private static function load(string $method, array $post = [], array $server = [], array $get = []): array
    {
        $script = sprintf(<<<'PHP'
            session_set_save_handler(new class implements SessionHandlerInterface {
                public function open(string $path, string $name): bool { return true; }
                public function close(): bool { return true; }
                public function read(string $id): string|false { return ''; }
                public function write(string $id, string $data): bool { return true; }
                public function destroy(string $id): bool { return true; }
                public function gc(int $max_lifetime): int|false { return 0; }
            });
            ini_set('session.use_cookies', '0');
            session_start();
            $_SESSION = %s;
            $_SERVER = %s + $_SERVER;
            $_GET = %s;
            $_POST = %s;
            register_shutdown_function(function () {
                echo json_encode(['status' => http_response_code(), 'post' => $_POST, 'token' => $_SESSION['CSRF']['TOKEN'],
                    'warnings' => array_column($_SESSION['return'] ?? [], 'msg')]);
            });
            require %s;
            PHP,
            var_export(self::SESSION, true),
            var_export(['REQUEST_METHOD' => $method, 'HTTP_USER_AGENT' => 'browser'] + $server, true),
            var_export($get, true),
            var_export($post, true),
            var_export(realpath(__DIR__ . '/../../../data/web/inc/sessions.inc.php'), true)
        );
        $process = proc_open([PHP_BINARY, '-d', 'display_errors=stderr', '-r', $script], [0 => ['file', '/dev/null', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $pipes);
        $stdout = stream_get_contents($pipes[1]);
        $stderr = stream_get_contents($pipes[2]);
        fclose($pipes[1]);
        fclose($pipes[2]);
        proc_close($process);
        $result = json_decode($stdout, true);
        self::assertIsArray($result, $stdout . $stderr);
        self::assertSame('', $stderr);
        return $result;
    }

    public function testReadsNeedNoToken(): void
    {
        $result = self::load('GET', [], [], ['query' => 'get/domain/all']);

        $this->assertFalse($result['status']);
        $this->assertSame([], $result['warnings']);
        $this->assertSame(self::TOKEN, $result['token']);
    }

    // The token stays the same for the whole session, so pages in other tabs keep working after a form was sent.
    public function testFormWithTokenIsAcceptedAndTheTokenKept(): void
    {
        $result = self::load('POST', ['attr' => '{}', 'csrf_token' => self::TOKEN]);

        $this->assertSame(['attr' => '{}'], $result['post']);
        $this->assertSame([], $result['warnings']);
        $this->assertSame(self::TOKEN, $result['token']);
    }

    public static function invalidFormTokens(): array
    {
        return [
            'missing' => [[]],
            'wrong' => [['csrf_token' => 'token-of-another-session']],
            'array' => [['csrf_token' => [self::TOKEN]]],
        ];
    }

    #[DataProvider('invalidFormTokens')]
    public function testFormWithoutValidTokenIsDropped(array $token): void
    {
        $result = self::load('POST', ['attr' => '{}'] + $token);

        $this->assertFalse($result['status']);
        $this->assertSame([], $result['post']);
        $this->assertSame(['session_token'], $result['warnings']);
        $this->assertSame(self::TOKEN, $result['token']);
    }

    public function testJsonBodyWithTokenHeaderIsAccepted(): void
    {
        $result = self::load('POST', [], ['HTTP_X_CSRF_TOKEN' => self::TOKEN, 'HTTP_CONTENT_TYPE' => 'application/json'], ['query' => 'search/mailbox']);

        $this->assertFalse($result['status']);
        $this->assertSame([], $result['warnings']);
        $this->assertSame(self::TOKEN, $result['token']);
    }

    public static function requestsWithoutValidTokenHeader(): array
    {
        return [
            'JSON body' => ['POST', [], ['query' => 'add/alias']],
            'search of the mailbox table' => ['POST', [], ['query' => 'search/mailbox']],
            'search of the domain table' => ['POST', [], ['query' => 'search/domain']],
            'wrong token' => ['POST', ['HTTP_X_CSRF_TOKEN' => 'token-of-another-session'], ['query' => 'add/alias']],
            'empty token' => ['POST', ['HTTP_X_CSRF_TOKEN' => ''], ['query' => 'add/alias']],
            'PUT' => ['PUT', [], ['query' => 'edit/alias']],
            'DELETE' => ['DELETE', [], ['query' => 'delete/alias']],
        ];
    }

    #[DataProvider('requestsWithoutValidTokenHeader')]
    public function testBodyWithoutValidTokenHeaderIsRefused(string $method, array $server, array $get): void
    {
        $result = self::load($method, [], $server + ['HTTP_CONTENT_TYPE' => 'application/json'], $get);

        $this->assertSame(403, $result['status']);
        $this->assertSame(['session_token'], $result['warnings']);
    }
}
