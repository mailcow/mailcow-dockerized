<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use PDO;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\Attributes\PreserveGlobalState;
use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
use PHPUnit\Framework\TestCase;

#[RunTestsInSeparateProcesses]
#[PreserveGlobalState(false)]
class SpamAliasPermissionTest extends TestCase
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
        $_SESSION = [];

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

            CREATE TABLE domain_admins (
                username TEXT NOT NULL,
                domain TEXT NOT NULL,
                active INTEGER NOT NULL
            );

            INSERT INTO domain VALUES
                ('main.example', 1),
                ('other.example', 1),
                ('inactive.example', 0);

            INSERT INTO alias_domain VALUES
                ('alias.example', 'main.example', 1);

            INSERT INTO domain_admins VALUES
                ('manager', 'main.example', 1),
                ('disabled', 'main.example', 0);
        ");
    }

    public static function permissionCases(): array
    {
        return [
            'admin enables anonymous domain' => [
                'admin', 'admin', 'main.example',
                ['spam_domain' => 1], null
            ],
            'admin disables anonymous domain' => [
                'admin', 'admin', 'main.example',
                ['spam_domain' => 0], null
            ],
            'admin disables own domain' => [
                'admin', 'admin', 'main.example',
                ['own_spam_domain_disabled' => 1], null
            ],
            'admin enables own domain' => [
                'admin', 'admin', 'main.example',
                ['own_spam_domain_disabled' => 0], null
            ],
            'admin changes both flags' => [
                'admin', 'admin', 'main.example',
                ['spam_domain' => 1, 'own_spam_domain_disabled' => 1],
                null
            ],
            'domain admin cannot enable anonymous domain' => [
                'manager', 'domainadmin', 'main.example',
                ['spam_domain' => 1], 'access_denied'
            ],
            'domain admin cannot disable anonymous domain' => [
                'manager', 'domainadmin', 'main.example',
                ['spam_domain' => 0], 'access_denied'
            ],
            'domain admin disables own domain' => [
                'manager', 'domainadmin', 'main.example',
                ['own_spam_domain_disabled' => 1], null
            ],
            'domain admin enables own domain' => [
                'manager', 'domainadmin', 'main.example',
                ['own_spam_domain_disabled' => 0], null
            ],
            'domain admin cannot change foreign domain' => [
                'manager', 'domainadmin', 'other.example',
                ['own_spam_domain_disabled' => 1], 'access_denied'
            ],
            'disabled domain admin' => [
                'disabled', 'domainadmin', 'main.example',
                ['own_spam_domain_disabled' => 1], 'access_denied'
            ],
            'domain admin without assignment' => [
                'unknown', 'domainadmin', 'main.example',
                ['own_spam_domain_disabled' => 1], 'access_denied'
            ],
            'domain admin cannot change both flags' => [
                'manager', 'domainadmin', 'main.example',
                ['spam_domain' => 1, 'own_spam_domain_disabled' => 1],
                'access_denied'
            ],
            'mailbox user cannot change anonymous flag' => [
                'user@main.example', 'user', 'main.example',
                ['spam_domain' => 1], 'access_denied'
            ],
            'mailbox user cannot change own flag' => [
                'user@main.example', 'user', 'main.example',
                ['own_spam_domain_disabled' => 1], 'access_denied'
            ],
            'admin cannot enable anonymous alias domain' => [
                'admin', 'admin', 'alias.example',
                ['spam_domain' => 1],
                ['spam_alias_domain_not_regular', 'alias.example']
            ],
            'admin cannot disable own alias domain directly' => [
                'admin', 'admin', 'alias.example',
                ['own_spam_domain_disabled' => 1],
                ['spam_alias_domain_not_regular', 'alias.example']
            ],
            'domain admin cannot disable alias domain directly' => [
                'manager', 'domainadmin', 'alias.example',
                ['own_spam_domain_disabled' => 1],
                ['spam_alias_domain_not_regular', 'alias.example']
            ],
            'unknown anonymous domain' => [
                'admin', 'admin', 'unknown.example',
                ['spam_domain' => 1],
                ['spam_alias_domain_not_regular', 'unknown.example']
            ],
            'unknown own domain' => [
                'admin', 'admin', 'unknown.example',
                ['own_spam_domain_disabled' => 1],
                ['spam_alias_domain_not_regular', 'unknown.example']
            ],
            'inactive regular domain' => [
                'admin', 'admin', 'inactive.example',
                ['spam_domain' => 1], null
            ],
            'no flags supplied' => [
                'manager', 'domainadmin', 'main.example',
                [], null
            ],
        ];
    }

    #[DataProvider('permissionCases')]
    public function testPermissions(
        string $username,
        string $role,
        string $domain,
        array $flags,
        string|array|null $expected
    ): void {
        $result = spam_alias_validate_flags(
            $this->pdo,
            $domain,
            $flags,
            $username,
            $role
        );

        $this->assertSame(
            $expected === null
                ? null
                : ['type' => 'danger', 'msg' => $expected],
            $result
        );
    }
}
