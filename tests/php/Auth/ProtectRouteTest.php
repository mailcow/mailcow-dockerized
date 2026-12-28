<?php

declare(strict_types=1);

namespace Mailcow\Tests\Auth;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

// protect_route() ends a refused request with exit, so every case runs in a PHP process of its own.
// API keys are for the API only: protect_route() ends their session and sends the browser to the login page.
class ProtectRouteTest extends TestCase
{
    /** @return array{output: string, status: int|false, session: array} */
    private static function route(array $session, array $roles, string $uri): array
    {
        $script = sprintf(<<<'PHP'
            require %s;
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
            $_SERVER['REQUEST_URI'] = %s;
            ob_start();
            register_shutdown_function(function () {
                $output = ob_get_clean();
                echo json_encode(['output' => $output, 'status' => http_response_code(), 'session' => $_SESSION]);
            });
            protect_route(%s);
            echo 'page';
            PHP,
            var_export(realpath(__DIR__ . '/../../../data/web/inc/functions.inc.php'), true),
            var_export($session, true),
            var_export($uri, true),
            var_export($roles, true)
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

    public function testAdminSessionOpensAdminPage(): void
    {
        $session = ['mailcow_cc_username' => 'admin', 'mailcow_cc_role' => 'admin'];

        $result = self::route($session, ['admin'], '/admin/dashboard');

        $this->assertSame('page', $result['output']);
        $this->assertFalse($result['status']);
        $this->assertSame($session, $result['session']);
    }

    public static function apiKeys(): array
    {
        return [
            'read-only key' => ['ro'],
            'read/write key' => ['rw'],
        ];
    }

    #[DataProvider('apiKeys')]
    public function testApiKeySessionIsEnded(string $access): void
    {
        $session = ['mailcow_cc_username' => 'API', 'mailcow_cc_role' => 'admin', 'mailcow_cc_api' => true, 'mailcow_cc_api_access' => $access];

        $result = self::route($session, ['admin'], '/admin/dashboard');

        $this->assertSame('', $result['output']);
        $this->assertSame(302, $result['status']);
        $this->assertSame([], $result['session']);
    }
}
