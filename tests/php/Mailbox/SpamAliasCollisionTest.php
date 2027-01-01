<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use PDO;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
use PHPUnit\Framework\Attributes\PreserveGlobalState;
use PHPUnit\Framework\TestCase;


#[RunTestsInSeparateProcesses]
#[PreserveGlobalState(false)]
class SpamAliasCollisionTest extends TestCase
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

        $this->pdo->exec("
            CREATE TABLE alias_domain (
                alias_domain TEXT PRIMARY KEY,
                target_domain TEXT NOT NULL,
                active INTEGER NOT NULL
            );

            CREATE TABLE mailbox (
                username TEXT PRIMARY KEY
            );

            CREATE TABLE alias (
                address TEXT PRIMARY KEY
            );

            CREATE TABLE spamalias (
                address TEXT PRIMARY KEY
            );

            INSERT INTO alias_domain VALUES
                ('alias.example', 'main.example', 1),
                ('inactive.example', 'main.example', 0);

            INSERT INTO mailbox VALUES
                ('user@main.example');

            INSERT INTO alias VALUES
                ('sales@main.example'),
                ('support@alias.example'),
                ('info@inactive.example');

            INSERT INTO spamalias VALUES
                ('shop@main.example'),
                ('order@alias.example'),
                ('test@inactive.example');
        ");
    }

    public static function creationCases(): array
    {
        return [
            'free address' => [
                'free', 'main.example', null
            ],
            'existing temporary alias' => [
                'shop', 'main.example',
                ['type' => 'exists', 'address' => 'shop@main.example']
            ],
            'case insensitive temporary alias' => [
                'SHOP', 'main.example',
                ['type' => 'exists', 'address' => 'SHOP@main.example']
            ],
            'same name on another domain' => [
                'shop', 'alias.example', null
            ],
            'temporary alias on attached domain' => [
                'order', 'alias.example',
                ['type' => 'exists', 'address' => 'order@alias.example']
            ],
            'existing mailbox' => [
                'user', 'main.example',
                ['type' => 'conflict', 'address' => 'user@main.example']
            ],
            'mailbox through alias domain' => [
                'user', 'alias.example',
                ['type' => 'conflict', 'address' => 'user@main.example']
            ],
            'case insensitive mailbox' => [
                'USER', 'alias.example',
                ['type' => 'conflict', 'address' => 'USER@main.example']
            ],
            'regular alias' => [
                'sales', 'main.example',
                ['type' => 'conflict', 'address' => 'sales@main.example']
            ],
            'regular alias through alias domain' => [
                'sales', 'alias.example',
                ['type' => 'conflict', 'address' => 'sales@main.example']
            ],
            'regular alias on attached domain' => [
                'support', 'alias.example',
                ['type' => 'conflict', 'address' => 'support@alias.example']
            ],
            'unrelated domain' => [
                'user', 'other.example', null
            ],
        ];
    }

    #[DataProvider('creationCases')]
    public function testCreationCollision(
        string $local,
        string $domain,
        ?array $expected
    ): void {
        $this->assertSame(
            $expected,
            spam_alias_create_collision($this->pdo, $local, $domain)
        );
    }

    public static function mailboxCases(): array
    {
        return [
            'free address' => ['free', 'main.example', null],
            'temporary alias' => [
                'shop', 'main.example', 'shop@main.example'
            ],
            'case insensitive temporary alias' => [
                'SHOP', 'main.example', 'SHOP@main.example'
            ],
            'temporary alias on attached domain' => [
                'order', 'main.example', 'order@alias.example'
            ],
            'temporary alias on inactive domain' => [
                'test', 'main.example', 'test@inactive.example'
            ],
            'regular alias' => [
                'sales', 'main.example', 'sales@main.example'
            ],
            'regular alias on attached domain' => [
                'support', 'main.example', 'support@alias.example'
            ],
            'regular alias on inactive domain' => [
                'info', 'main.example', 'info@inactive.example'
            ],
            'unrelated domain' => [
                'shop', 'other.example', null
            ],
        ];
    }

    #[DataProvider('mailboxCases')]
    public function testMailboxCollision(
        string $local,
        string $domain,
        ?string $expected
    ): void {
        $this->assertSame(
            $expected,
            spam_alias_mailbox_collision($this->pdo, $local, $domain)
        );
    }
}
