<?php

declare(strict_types=1);

namespace {
    if (!class_exists('RedisException')) {
        class RedisException extends \RuntimeException {}
    }
}

namespace Mailcow\Tests\Mailbox {

    use PDO;
    use RedisException;
    use PHPUnit\Framework\Attributes\DataProvider;
    use PHPUnit\Framework\Attributes\PreserveGlobalState;
    use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
    use PHPUnit\Framework\TestCase;

    interface SpamAliasDomainSelectionRedisClient
    {
        public function SMembers(string $key): array|false;
    }

    #[RunTestsInSeparateProcesses]
    #[PreserveGlobalState(false)]
    class SpamAliasDomainSelectionTest extends TestCase
    {
        private PDO $pdo;

        protected function setUp(): void
        {
            require_once __DIR__ . '/../../../data/web/inc/functions.inc.php';

            $this->pdo = new PDO('sqlite::memory:');
            $this->pdo->setAttribute(
                PDO::ATTR_ERRMODE,
                PDO::ERRMODE_EXCEPTION
            );

            $GLOBALS['pdo'] = $this->pdo;

            $_SESSION = [
                'mailcow_cc_username' => 'user@main.example',
                'mailcow_cc_role' => 'user',
            ];

            $this->pdo->exec("
                CREATE TABLE domain (
                    domain TEXT PRIMARY KEY,
                    active INTEGER NOT NULL
                );

                CREATE TABLE alias_domain (
                    alias_domain TEXT PRIMARY KEY,
                    target_domain TEXT NOT NULL,
                    active INTEGER NOT NULL
                );

                CREATE TABLE mailbox (
                    username TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    kind TEXT
                );

                CREATE TABLE domain_admins (
                    username TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    active INTEGER NOT NULL
                );

                INSERT INTO domain VALUES
                    ('main.example', 1),
                    ('anonymous.example', 1),
                    ('other.example', 1),
                    ('inactive.example', 0);

                INSERT INTO alias_domain VALUES
                    ('alias.example', 'main.example', 1),
                    ('disabled-alias.example', 'main.example', 0),
                    ('inactive-target.example', 'inactive.example', 1);

                INSERT INTO mailbox VALUES
                    ('user@main.example', 'main.example', ''),
                    ('second@main.example', 'main.example', ''),
                    ('user@other.example', 'other.example', ''),
                    ('nullkind@main.example', 'main.example', NULL),
                    ('room@main.example', 'main.example', 'location');

                INSERT INTO domain_admins VALUES
                    ('manager', 'main.example', 1);
            ");
        }

        private function redis(
            array|false $anonymous,
            array|false $disabled
        ): SpamAliasDomainSelectionRedisClient {
            $redis = $this->createMock(
                SpamAliasDomainSelectionRedisClient::class
            );

            $redis->method('SMembers')->willReturnMap([
                ['SPAM_ALIAS_DOMAINS', $anonymous],
                ['OWN_SPAM_ALIAS_DISABLED_DOMAINS', $disabled],
            ]);

            return $redis;
        }

        public static function selectionCases(): array
        {
            return [
                'default own domains' => [
                    [], [],
                    ['main.example', 'alias.example']
                ],
                'anonymous and own domains' => [
                    ['anonymous.example'], [],
                    ['anonymous.example', 'main.example', 'alias.example']
                ],
                'anonymous only' => [
                    ['anonymous.example'], ['main.example'],
                    ['anonymous.example']
                ],
                'no domains available' => [
                    [], ['main.example'], []
                ],
                'duplicate domain' => [
                    ['main.example'], [],
                    ['main.example', 'alias.example']
                ],
                'own domain also enabled anonymously' => [
                    ['main.example'], ['main.example'],
                    ['main.example']
                ],
                'inactive anonymous domain' => [
                    ['inactive.example'], [],
                    ['main.example', 'alias.example']
                ],
                'unknown anonymous domain' => [
                    ['missing.example'], [],
                    ['main.example', 'alias.example']
                ],
                'inactive alias domain' => [
                    ['disabled-alias.example'], [],
                    ['main.example', 'alias.example']
                ],
                'alias with inactive target' => [
                    ['inactive-target.example'], [],
                    ['main.example', 'alias.example']
                ],
                'unrelated own domain disabled' => [
                    [], ['other.example'],
                    ['main.example', 'alias.example']
                ],
                'anonymous Redis read failure' => [
                    false, [],
                    ['main.example', 'alias.example']
                ],
                'disabled Redis read failure' => [
                    ['anonymous.example'], false,
                    ['main.example', 'alias.example']
                ],
            ];
        }

        #[DataProvider('selectionCases')]
        public function testDomainSelection(
            array|false $anonymous,
            array|false $disabled,
            array $expected
        ): void {
            $this->assertSame(
                $expected,
                get_temporary_alias_domains(
                    $this->pdo,
                    $this->redis($anonymous, $disabled),
                    'user@main.example'
                )
            );
        }

        public static function accessCases(): array
        {
            return [
                'own mailbox' => [
                    'user@main.example', 'user',
                    'user@main.example', true
                ],
                'another mailbox on same domain' => [
                    'user@main.example', 'user',
                    'second@main.example', false
                ],
                'mailbox on foreign domain' => [
                    'user@main.example', 'user',
                    'user@other.example', false
                ],
                'administrator' => [
                    'admin', 'admin',
                    'user@main.example', true
                ],
                'assigned domain administrator' => [
                    'manager', 'domainadmin',
                    'user@main.example', true
                ],
                'foreign domain administrator' => [
                    'manager', 'domainadmin',
                    'user@other.example', false
                ],
                'missing mailbox' => [
                    'admin', 'admin',
                    'missing@main.example', false
                ],
                'missing own mailbox' => [
                    'missing@main.example', 'user',
                    'missing@main.example', false
                ],
                'invalid mailbox address' => [
                    'admin', 'admin',
                    'invalid-address', false
                ],
                'resource instead of mailbox' => [
                    'admin', 'admin',
                    'room@main.example', false
                ],
                'mailbox with NULL kind' => [
                    'admin', 'admin',
                    'nullkind@main.example', true
                ],
            ];
        }

        #[DataProvider('accessCases')]
        public function testMailboxAccess(
            string $actor,
            string $role,
            string $target,
            bool $allowed
        ): void {
            $_SESSION['mailcow_cc_username'] = $actor;
            $_SESSION['mailcow_cc_role'] = $role;

            $redis = $this->redis(['anonymous.example'], []);

            if (!$allowed) {
                $redis->expects($this->never())->method('SMembers');
            }

            $this->assertSame(
                $allowed
                    ? ['anonymous.example', 'main.example', 'alias.example']
                    : [],
                get_temporary_alias_domains(
                    $this->pdo,
                    $redis,
                    $target,
                    true
                )
            );
        }

        public function testStrictAnonymousReadFailure(): void
        {
            $this->expectException(RedisException::class);

            get_temporary_alias_domains(
                $this->pdo,
                $this->redis(false, []),
                'user@main.example',
                true
            );
        }

        public function testStrictDisabledReadFailure(): void
        {
            $this->expectException(RedisException::class);

            get_temporary_alias_domains(
                $this->pdo,
                $this->redis(['anonymous.example'], false),
                'user@main.example',
                true
            );
        }
    }
}
