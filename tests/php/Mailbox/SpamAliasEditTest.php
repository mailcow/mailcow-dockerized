<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use PDO;
use Pdo\Sqlite;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../Support/legacy_acl_functions.php';
require_once __DIR__ . '/../../../data/web/inc/functions.mailbox.inc.php';

class SpamAliasEditTest extends TestCase
{
    private Sqlite $pdo;

    protected function setUp(): void
    {
        $this->pdo = $GLOBALS['pdo'] = new Sqlite('sqlite::memory:');
        $this->pdo->exec('CREATE TABLE spamalias (address TEXT PRIMARY KEY, "goto" TEXT,
            description TEXT NOT NULL, validity INTEGER, permanent INTEGER NOT NULL)');
        $this->pdo->exec("INSERT INTO spamalias VALUES
            ('shop@example.org', 'allowed@example.org', 'shop', 1900000000, 0),
            ('other@example.org', 'other@example.org', 'other', 0, 1)");
        $_SESSION = ['mailcow_cc_username' => 'allowed@example.org', 'mailcow_cc_role' => 'user', 'acl' => ['spam_alias' => '1']];
    }

    protected function tearDown(): void
    {
        unset($GLOBALS['pdo']);
        $_SESSION = [];
    }

    private function alias(): array
    {
        return $this->pdo->query("SELECT description, validity, permanent FROM spamalias
            WHERE address = 'shop@example.org'")->fetch(PDO::FETCH_NUM);
    }

    public static function falseValues(): array
    {
        return [[false], ['false'], [0], ['0']];
    }

    #[DataProvider('falseValues')]
    public function testClearingDescriptionPreservesExpiry(mixed $value): void
    {
        mailbox('edit', 'time_limited_alias', ['address' => 'shop@example.org', 'description' => '', 'permanent' => $value]);

        $this->assertSame(['', 1900000000, 0], $this->alias());
        $this->assertSame(['alias_modified', 'shop@example.org'], $_SESSION['return'][0]['msg']);
    }

    public static function invalidEdits(): array
    {
        return [
            [['validity' => 'not-numeric']], [['validity' => 0]], [['validity' => 87601]],
            [['permanent' => 'maybe']], [['description' => []]],
        ];
    }

    #[DataProvider('invalidEdits')]
    public function testInvalidEditLeavesAllFieldsUnchanged(array $invalid): void
    {
        $result = mailbox('edit', 'time_limited_alias', $invalid + ['address' => 'shop@example.org', 'description' => 'changed']);

        $this->assertSame(['shop', 1900000000, 0], $this->alias());
        $this->assertFalse($result);
        $this->assertSame('danger', $_SESSION['return'][0]['type']);
    }

    public function testPermanentWinsAndCanBeReplacedByAnExpiry(): void
    {
        mailbox('edit', 'time_limited_alias', ['address' => 'shop@example.org', 'permanent' => 'true', 'validity' => 24]);
        $this->assertSame(['shop', 0, 1], $this->alias());

        $start = time();
        mailbox('edit', 'time_limited_alias', ['address' => ['shop@example.org', 'other@example.org'],
            'description' => 'new', 'validity' => '24', 'permanent' => 'false']);

        [$description, $validity, $permanent] = $this->alias();
        $this->assertSame('new', $description);
        $this->assertSame(0, $permanent);
        $this->assertGreaterThanOrEqual($start + 86400, $validity);
        $this->assertLessThanOrEqual(time() + 86400, $validity);
        $this->assertSame('access_denied', end($_SESSION['return'])['msg']);
        $this->assertSame('other', $this->pdo->query("SELECT description FROM spamalias WHERE address = 'other@example.org'")->fetchColumn());
    }
}
