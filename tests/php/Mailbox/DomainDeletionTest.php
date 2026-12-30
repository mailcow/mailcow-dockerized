<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use LegacyDkimRedis;
use Pdo\Sqlite;
use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../Support/legacy_dkim_functions.php';
require_once __DIR__ . '/../Support/legacy_mailbox_functions.php';
require_once __DIR__ . '/../../../data/web/inc/functions.dkim.inc.php';
require_once __DIR__ . '/../../../data/web/inc/functions.mailbox.inc.php';

class DomainDeletionTest extends TestCase
{
    protected function setUp(): void
    {
        $pdo = $GLOBALS['pdo'] = new Sqlite('sqlite::memory:');
        $pdo->exec('CREATE TABLE domain (domain TEXT PRIMARY KEY)');
        $pdo->exec('CREATE TABLE mailbox (username TEXT PRIMARY KEY, domain TEXT)');
        $pdo->exec('CREATE TABLE alias_domain (alias_domain TEXT PRIMARY KEY, target_domain TEXT)');
        $pdo->exec("INSERT INTO domain VALUES ('example.org')");
        // Empty tables touched by a successful deletion and the mailbox group hook.
        foreach (['imapsync_source_domain', 'alias', 'bcc_maps', 'mta_sts'] as $table) {
            $pdo->exec("CREATE TABLE `$table` (domain TEXT)");
        }
        foreach (['quota2', 'quota2replica', 'pushover', 'da_acl'] as $table) {
            $pdo->exec("CREATE TABLE `$table` (username TEXT)");
        }
        $pdo->exec('CREATE TABLE admin (username TEXT, superadmin INTEGER)');
        $pdo->exec('CREATE TABLE domain_admins (domain TEXT, username TEXT)');
        $pdo->exec('CREATE TABLE sender_acl (logged_in_as TEXT)');
        $pdo->exec('CREATE TABLE spamalias (address TEXT)');
        $pdo->exec('CREATE TABLE filterconf (object TEXT)');
        $pdo->exec('CREATE TABLE mailbox_group_send_as (group_id INTEGER, address TEXT)');
        $pdo->exec('CREATE TABLE mailbox_group_sogo_acl (acl_id INTEGER, grant_id INTEGER)');
        $pdo->exec('CREATE TABLE mailbox_group_sogo_grant (id INTEGER)');
        $pdo->createFunction('SUBSTRING_INDEX', fn () => '', 3);
        $GLOBALS['redis'] = new LegacyDkimRedis();
        $GLOBALS['maildirCleanups'] = [];
        $_SESSION = ['mailcow_cc_role' => 'admin', 'mailcow_cc_username' => 'admin'];
    }

    protected function tearDown(): void
    {
        unset($GLOBALS['pdo'], $GLOBALS['redis'], $GLOBALS['maildirCleanups']);
        $_SESSION = [];
    }

    public function testAliasAndStagedKeySurvivePrimaryDomainDeletionRequest(): void
    {
        $GLOBALS['pdo']->exec("INSERT INTO alias_domain VALUES ('alias.org', 'example.org')");
        $GLOBALS['pdo']->exec("INSERT INTO mailbox VALUES ('user@example.org', 'example.org')");
        $redis = $GLOBALS['redis'];
        foreach (['alias.org', 'future.org', 'example.org'] as $domain) {
            $redis->hSet('DKIM_PUB_KEYS', $domain, 'public');
            $redis->hSet('DKIM_SELECTORS', $domain, 'dkim');
            $redis->hSet('DKIM_PRIV_KEYS', 'dkim.' . $domain, 'private');
            $redis->hSet('DOMAIN_MAP', $domain, '1');
            $redis->hSet('RL_VALUE', $domain, '5/s');
        }
        $before = $redis->hashes;

        mailbox('delete', 'domain', ['domain' => ['ALIAS.org', 'future.org', 'example.org']]);

        $this->assertSame([
            ['domain_not_found', 'alias.org'],
            ['domain_not_found', 'future.org'],
            ['domain_not_empty', 'example.org'],
        ], array_column($_SESSION['return'], 'msg'));
        $this->assertSame([], $GLOBALS['maildirCleanups']);
        $this->assertSame($before, $redis->hashes);
        $this->assertSame('alias.org', $GLOBALS['pdo']->query('SELECT alias_domain FROM alias_domain')->fetchColumn());
    }

    public function testOnlyTheFirstDeleteRemovesTheKey(): void
    {
        $GLOBALS['redis']->hSet('DKIM_PUB_KEYS', 'example.org', 'public');

        mailbox('delete', 'domain', ['domain' => ['example.org', 'example.org']]);

        $this->assertSame([
            ['domain_removed', 'example.org'],
            ['dkim_removed', 'example.org'],
            ['domain_not_found', 'example.org'],
        ], array_column($_SESSION['return'], 'msg'));
        $this->assertSame(['example.org'], $GLOBALS['maildirCleanups']);
        $this->assertFalse($GLOBALS['redis']->hGet('DKIM_PUB_KEYS', 'example.org'));
    }

    public function testDeleteAffectingNoRowsSkipsKeyCleanup(): void
    {
        $GLOBALS['pdo']->exec('CREATE TRIGGER skip_delete BEFORE DELETE ON domain BEGIN SELECT RAISE(IGNORE); END');
        $GLOBALS['redis']->hSet('DKIM_PUB_KEYS', 'example.org', 'public');

        mailbox('delete', 'domain', ['domain' => 'example.org']);

        $this->assertSame([['domain_not_found', 'example.org']], array_column($_SESSION['return'], 'msg'));
        $this->assertSame('public', $GLOBALS['redis']->hGet('DKIM_PUB_KEYS', 'example.org'));
    }
}
