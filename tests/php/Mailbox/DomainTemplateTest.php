<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use PDO;
use PHPUnit\Framework\Attributes\PreserveGlobalState;
use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
use PHPUnit\Framework\TestCase;

// Load the real legacy ACL functions without colliding with other suites' stand-ins.
#[RunTestsInSeparateProcesses]
#[PreserveGlobalState(false)]
final class DomainTemplateTest extends TestCase
{
    protected function setUp(): void
    {
        global $pdo, $redis;
        require_once __DIR__ . '/../../../data/web/inc/functions.inc.php';
        require_once __DIR__ . '/../../../data/web/inc/functions.mailbox.inc.php';
        $_SESSION = ['mailcow_cc_username' => 'admin', 'mailcow_cc_role' => 'admin'];
        $pdo = new PDO('sqlite::memory:');
        $pdo->exec('CREATE TABLE templates (id INTEGER PRIMARY KEY, type, template, attributes);
            CREATE TABLE domain (domain PRIMARY KEY, description, aliases, mailboxes, defquota, maxquota,
                quota, backupmx, gal, active, relay_unknown_only, relay_all_recipients);
            CREATE TABLE alias_domain (alias_domain);
            CREATE TABLE sender_acl (external, send_as);
            CREATE TABLE mta_sts (domain PRIMARY KEY, id, version, mode, mx, max_age, active)');
        $redis = new class {
            public array $domains = [];
            public function hSet($map, $domain, $value): void
            {
                $this->domains[] = $domain;
            }
        };
        self::assertTrue(mailbox('add', 'domain_templates', ['template' => 'Custom', 'key_size' => 0,
            'mta_sts' => '1', 'mta_sts_mx' => 'mx.example.org, *.example.net']));
        self::assertTrue(mailbox('add', 'domain_templates', ['template' => 'Default', 'key_size' => 0]));
    }

    public function testAddDomainFormSubmitsSelectedTemplate(): void
    {
        $web = __DIR__ . '/../../../data/web';
        $twig = new \Twig\Environment(new \Twig\Loader\FilesystemLoader($web . '/templates'));
        $html = $twig->render('modals/mailbox.twig', [
            'mailcow_cc_role' => 'admin',
            'lang' => json_decode(file_get_contents($web . '/lang/lang.en-gb.json'), true),
        ]);
        $document = new \DOMDocument();
        $document->loadHTML($html, LIBXML_NOERROR | LIBXML_NOWARNING);
        $xpath = new \DOMXPath($document);
        self::assertSame('template', $xpath->evaluate(
            'string(//form[@data-id="add_domain"]//select[@id="domain_templates"]/@name)'
        ));
        self::assertSame(1, $xpath->query('//form[@data-id="adddomain_template"]//*[@name="mta_sts"]')->length);
    }

    public function testSelectedTemplateAndPartialEdits(): void
    {
        self::assertTrue(mailbox('add', 'domain', ['domain' => 'default.example']));
        self::assertSame([], mailbox('get', 'mta_sts', 'default.example'));
        self::assertTrue(mailbox('edit', 'domain_templates', ['ids' => [1], 'mta_sts_mode' => 'enforce']));
        $settings = mailbox('get', 'domain_templates', 1)['attributes'];
        self::assertSame(3072 * 1048576, $settings['def_quota_for_mbox']);
        self::assertSame(1, $settings['mta_sts']);
        self::assertTrue(mailbox('add', 'domain', ['domain' => 'first.example', 'template' => '1']));
        self::assertTrue(mailbox('edit', 'domain_templates', ['ids' => 1, 'mta_sts' => '0']));
        self::assertTrue(mailbox('add', 'domain', ['domain' => 'second.example', 'template' => 1]));
        self::assertSame([], mailbox('get', 'mta_sts', 'second.example'));
        $policy = mailbox('get', 'mta_sts', 'first.example');
        self::assertSame('STSv1', $policy['version']);
        self::assertSame('enforce', $policy['mode']);
        self::assertSame(['mx.example.org', '*.example.net'], $policy['mx']);
        self::assertSame(604800, (int)$policy['max_age']);
    }

    public function testInvalidEditsLeaveTemplateUnchanged(): void
    {
        $before = mailbox('get', 'domain_templates', 1);
        foreach ([
            ['mta_sts' => ['0', '1']], ['mta_sts_version' => 'STSv2'], ['mta_sts_mode' => 'bad'],
            ['mta_sts_max_age' => 0], ['mta_sts_max_age' => '1s'], ['mta_sts_max_age' => 31536001],
            ['mta_sts_mx' => ''], ['mta_sts_mx' => 'a.example,'], ['mta_sts_mx' => 'a.*.example'],
            ['mta_sts_mx' => str_repeat('mx.example,', 25) . 'end.example'],
        ] as $invalid) {
            self::assertFalse(mailbox('edit', 'domain_templates', ['ids' => 1] + $invalid));
            self::assertSame($before, mailbox('get', 'domain_templates', 1));
        }
    }

    public function testPolicyFailureRollsBackDomainAndAcl(): void
    {
        global $pdo, $redis;
        $pdo->exec("INSERT INTO mta_sts (domain) VALUES ('taken.example');
            INSERT INTO sender_acl VALUES (1, 'user@taken.example')");
        self::assertFalse(mailbox('add', 'domain', ['domain' => 'taken.example', 'template' => 1]));
        self::assertFalse($pdo->inTransaction());
        self::assertSame(0, $pdo->query('SELECT COUNT(*) FROM domain')->fetchColumn());
        self::assertSame(1, $pdo->query('SELECT COUNT(*) FROM sender_acl')->fetchColumn());
        self::assertSame([], $redis->domains);
    }
}
