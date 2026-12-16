<?php

declare(strict_types=1);

namespace Mailcow\Tests\Auth;

use PDO;
use Pdo\Sqlite;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../Support/legacy_auth_functions.php';
require_once __DIR__ . '/../../../data/web/inc/functions.auth.inc.php';

// Legacy fido2_login_allowed(): the account checks of the password logins for a verified FIDO2 credential
class Fido2LoginTest extends TestCase
{
    private Sqlite $pdo;

    protected function setUp(): void
    {
        $this->pdo = new Sqlite('sqlite::memory:');
        $this->pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
        $this->pdo->createFunction('regexp', fn ($pattern, $value) => preg_match('/' . $pattern . '/', (string)$value) === 1, 2);
        $this->pdo->exec("CREATE TABLE `admin` (`username` TEXT PRIMARY KEY, `superadmin` INTEGER NOT NULL DEFAULT 0,
            `active` INTEGER NOT NULL DEFAULT 1, `attributes` TEXT)");
        $this->pdo->exec("CREATE TABLE `domain` (`domain` TEXT PRIMARY KEY, `active` INTEGER NOT NULL DEFAULT 1)");
        $this->pdo->exec("CREATE TABLE `mailbox` (`username` TEXT PRIMARY KEY, `domain` TEXT, `kind` TEXT NOT NULL DEFAULT '',
            `active` INTEGER NOT NULL DEFAULT 1, `attributes` TEXT)");
        $GLOBALS['pdo'] = $this->pdo;
        $_SESSION = [];
    }

    protected function tearDown(): void
    {
        unset($GLOBALS['pdo']);
        $_SESSION = [];
    }

    public static function accounts(): array
    {
        return [
            // [admin row, mailbox row, domain active, login as, role, allowed]
            'admin' => [['superadmin' => 1], null, 1, 'admin', 'admin', true],
            'admin inactive' => [['superadmin' => 1, 'active' => 0], null, 1, 'admin', 'admin', false],
            'admin on the domain admin login' => [['superadmin' => 1], null, 1, 'admin', 'domainadmin', false],
            'domain admin' => [['superadmin' => 0], null, 1, 'domainadmin', 'domainadmin', true],
            'domain admin inactive' => [['superadmin' => 0, 'active' => 0], null, 1, 'domainadmin', 'domainadmin', false],
            'domain admin on the admin login' => [['superadmin' => 0], null, 1, 'domainadmin', 'admin', false],
            'mailbox' => [null, [], 1, 'user@example.org', 'user', true],
            'mailbox inactive' => [null, ['active' => 0], 1, 'user@example.org', 'user', false],
            'mailbox login disabled' => [null, ['active' => 2], 1, 'user@example.org', 'user', false],
            'domain inactive' => [null, [], 0, 'user@example.org', 'user', false],
            'shared mailbox' => [null, ['attributes' => ['shared' => '1']], 1, 'user@example.org', 'user', false],
            'resource mailbox' => [null, ['kind' => 'location'], 1, 'user@example.org', 'user', false],
            'unknown mailbox' => [null, null, 1, 'user@example.org', 'user', false],
            'unknown role' => [['superadmin' => 1], null, 1, 'admin', 'api', false],
        ];
    }

    #[DataProvider('accounts')]
    public function testAccountState(?array $admin, ?array $mailbox, int $domainActive, string $user, string $role, bool $allowed): void
    {
        if ($admin !== null) {
            $this->addAdmin($user, $admin);
        }
        if ($mailbox !== null) {
            $this->addMailbox($user, $mailbox, $domainActive);
        }

        $this->assertSame($allowed, fido2_login_allowed($user, $role));
        $this->assertArrayNotHasKey('pending_pw_update', $_SESSION);
    }

    public function testForcedPasswordUpdateOfAMailboxIsPending(): void
    {
        $this->addMailbox('user@example.org', ['attributes' => ['force_pw_update' => '1']], 1);

        $this->assertTrue(fido2_login_allowed('user@example.org', 'user'));
        $this->assertTrue($_SESSION['pending_pw_update']);
    }

    public function testForcedPasswordUpdateOfAnAdminIsPending(): void
    {
        $this->addAdmin('admin', ['superadmin' => 1, 'attributes' => ['force_pw_update' => 1]]);

        $this->assertTrue(fido2_login_allowed('admin', 'admin'));
        $this->assertTrue($_SESSION['pending_pw_update']);
    }

    // A FIDO2 key counts as the second factor that force_tfa asks for (registering one releases the setup hold)
    public function testForcedTfaIsSatisfiedByTheFido2Key(): void
    {
        $this->addMailbox('user@example.org', ['attributes' => ['force_tfa' => '1']], 1);

        $this->assertTrue(fido2_login_allowed('user@example.org', 'user'));
        $this->assertArrayNotHasKey('pending_tfa_setup', $_SESSION);
    }

    private function addAdmin(string $username, array $row): void
    {
        $stmt = $this->pdo->prepare("INSERT INTO `admin` (`username`, `superadmin`, `active`, `attributes`) VALUES (?, ?, ?, ?)");
        $stmt->execute([$username, $row['superadmin'], $row['active'] ?? 1, json_encode($row['attributes'] ?? [])]);
    }

    private function addMailbox(string $username, array $row, int $domainActive): void
    {
        $domain = substr(strrchr($username, '@'), 1);
        $this->pdo->prepare("INSERT INTO `domain` (`domain`, `active`) VALUES (?, ?)")->execute([$domain, $domainActive]);
        $stmt = $this->pdo->prepare("INSERT INTO `mailbox` (`username`, `domain`, `kind`, `active`, `attributes`) VALUES (?, ?, ?, ?, ?)");
        $stmt->execute([$username, $domain, $row['kind'] ?? '', $row['active'] ?? 1, json_encode($row['attributes'] ?? [])]);
    }
}
