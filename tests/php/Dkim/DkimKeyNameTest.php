<?php

declare(strict_types=1);

namespace Mailcow\Tests\Dkim;

use LegacyDkimRedis;
use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../Support/legacy_acl_functions.php';
require_once __DIR__ . '/../Support/legacy_dkim_functions.php';
require_once __DIR__ . '/../../../data/web/inc/functions.dkim.inc.php';

// rspamd reads private keys from DKIM_PRIV_KEYS by "selector.domain", and selectors may contain dots:
// example.org with selector "dkim.sub" names the key of sub.example.org with selector "dkim"
class DkimKeyNameTest extends TestCase
{
    private const DOMAIN_ADMIN = ['mailcow_cc_username' => 'domainadmin', 'mailcow_cc_role' => 'domainadmin'];
    private const ADMIN = ['mailcow_cc_username' => 'admin', 'mailcow_cc_role' => 'admin'];

    private LegacyDkimRedis $redis;

    protected function setUp(): void
    {
        $this->redis = new LegacyDkimRedis();
        $this->redis->hashes = [
            'DKIM_PUB_KEYS' => ['sub.example.org' => 'PUB-SUB'],
            'DKIM_SELECTORS' => ['sub.example.org' => 'dkim'],
            'DKIM_PRIV_KEYS' => ['dkim.sub.example.org' => 'KEY-SUB'],
        ];
        $GLOBALS['redis'] = $this->redis;
        $GLOBALS['SPLIT_DKIM_255'] = false;
        $GLOBALS['SHOW_DKIM_PRIV_KEYS'] = false;
        $_SESSION = [];
    }

    protected function tearDown(): void
    {
        unset($GLOBALS['redis'], $GLOBALS['SPLIT_DKIM_255'], $GLOBALS['SHOW_DKIM_PRIV_KEYS']);
        $_SESSION = [];
    }

    public function testAddDoesNotReplaceTheKeyOfAnotherDomain(): void
    {
        $_SESSION = self::DOMAIN_ADMIN;

        dkim('add', ['domains' => 'example.org', 'dkim_selector' => 'dkim.sub', 'key_size' => 1024]);

        $this->assertSubKeyUnchanged();
        $this->assertFalse($this->redis->hGet('DKIM_PUB_KEYS', 'example.org'));
        $this->assertFalse($this->redis->hGet('DKIM_SELECTORS', 'example.org'));
        $this->assertSame(['dkim_domain_or_sel_exists', 'example.org'], end($_SESSION['return'])['msg']);
    }

    public function testAddWritesANewKey(): void
    {
        $_SESSION = self::DOMAIN_ADMIN;

        dkim('add', ['domains' => 'example.org', 'dkim_selector' => 'dkim', 'key_size' => 1024]);

        $this->assertSubKeyUnchanged();
        $this->assertSame('dkim', $this->redis->hGet('DKIM_SELECTORS', 'example.org'));
        $this->assertStringStartsWith('-----BEGIN PRIVATE KEY-----', $this->redis->hGet('DKIM_PRIV_KEYS', 'dkim.example.org'));
        $this->assertSame(['dkim_added', 'example.org'], end($_SESSION['return'])['msg']);
    }

    public function testImportDoesNotReplaceTheKeyOfAnotherDomain(): void
    {
        $_SESSION = self::ADMIN;

        $result = dkim('import', ['domain' => 'example.org', 'dkim_selector' => 'dkim.sub', 'private_key_file' => $this->privateKey(), 'overwrite_existing' => '1']);

        $this->assertFalse($result);
        $this->assertSubKeyUnchanged();
        $this->assertSame(['dkim_domain_or_sel_exists', 'example.org'], end($_SESSION['return'])['msg']);
    }

    public function testImportReplacesTheOwnKey(): void
    {
        $_SESSION = self::ADMIN;
        $this->redis->hashes['DKIM_PUB_KEYS']['example.org'] = 'PUB-OLD';
        $this->redis->hashes['DKIM_SELECTORS']['example.org'] = 'dkim';
        $this->redis->hashes['DKIM_PRIV_KEYS']['dkim.example.org'] = 'KEY-OLD';
        $key = $this->privateKey();

        $result = dkim('import', ['domain' => 'example.org', 'dkim_selector' => 'dkim', 'private_key_file' => $key, 'overwrite_existing' => '1']);

        $this->assertTrue($result);
        $this->assertSubKeyUnchanged();
        $this->assertSame($key, $this->redis->hGet('DKIM_PRIV_KEYS', 'dkim.example.org'));
    }

    public function testDuplicateDoesNotReplaceTheKeyOfAnotherDomain(): void
    {
        $_SESSION = self::ADMIN;
        $this->redis->hashes['DKIM_PUB_KEYS']['example.net'] = 'PUB-NET';
        $this->redis->hashes['DKIM_SELECTORS']['example.net'] = 'dkim.sub';
        $this->redis->hashes['DKIM_PRIV_KEYS']['dkim.sub.example.net'] = 'KEY-NET';

        dkim('duplicate', ['from_domain' => 'example.net', 'to_domain' => ['example.org']]);

        $this->assertSubKeyUnchanged();
        $this->assertFalse($this->redis->hGet('DKIM_PUB_KEYS', 'example.org'));
        $this->assertSame(['dkim_domain_or_sel_exists', 'example.org'], end($_SESSION['return'])['msg']);
    }

    private function assertSubKeyUnchanged(): void
    {
        $this->assertSame('KEY-SUB', $this->redis->hGet('DKIM_PRIV_KEYS', 'dkim.sub.example.org'));
        $this->assertSame('dkim', $this->redis->hGet('DKIM_SELECTORS', 'sub.example.org'));
    }

    private function privateKey(): string
    {
        openssl_pkey_export(openssl_pkey_new(['private_key_bits' => 1024, 'private_key_type' => OPENSSL_KEYTYPE_RSA]), $pem);
        // dkim('import') reports any queued OpenSSL message as an error of the imported key
        while (openssl_error_string() !== false);
        return trim($pem);
    }
}
