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
class SpamAliasDomainTest extends TestCase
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
            CREATE TABLE domain (
                domain TEXT PRIMARY KEY,
                active INTEGER NOT NULL
            );

            CREATE TABLE alias_domain (
                alias_domain TEXT PRIMARY KEY,
                target_domain TEXT NOT NULL,
                active INTEGER NOT NULL
            );

            INSERT INTO domain VALUES
                ('main.example', 1),
                ('anonymous.example', 1),
                ('inactive.example', 0);

            INSERT INTO alias_domain VALUES
                ('alias.example', 'main.example', 1),
                ('disabled-alias.example', 'main.example', 0),
                ('inactive-target.example', 'inactive.example', 1),
                ('missing-target.example', 'missing.example', 1);
        ");
    }

    public static function usableDomains(): array
    {
        return [
            'active domain' => ['main.example', true],
            'anonymous domain' => ['anonymous.example', true],
            'inactive domain' => ['inactive.example', false],
            'active alias domain' => ['alias.example', true],
            'inactive alias domain' => ['disabled-alias.example', false],
            'inactive target' => ['inactive-target.example', false],
            'missing target' => ['missing-target.example', false],
            'unknown domain' => ['unknown.example', false],
        ];
    }

    #[DataProvider('usableDomains')]
    public function testDomainUsable(string $domain, bool $expected): void
    {
        $this->assertSame(
            $expected,
            spam_alias_domain_usable($this->pdo, $domain)
        );
    }

    public static function regularDomains(): array
    {
        return [
            'active domain' => ['main.example', true],
            'inactive domain' => ['inactive.example', true],
            'alias domain' => ['alias.example', false],
            'unknown domain' => ['unknown.example', false],
        ];
    }

    #[DataProvider('regularDomains')]
    public function testRegularDomain(string $domain, bool $expected): void
    {
        $this->assertSame(
            $expected,
            spam_alias_is_regular_domain($this->pdo, $domain)
        );
    }

    public function testEffectiveRegularDomain(): void
    {
        $this->assertSame(
            ['main.example'],
            spam_alias_effective_domains($this->pdo, 'main.example')
        );
    }

    public function testEffectiveAliasDomain(): void
    {
        $this->assertSame(
            ['alias.example', 'main.example'],
            spam_alias_effective_domains($this->pdo, 'alias.example')
        );
    }

    public function testEffectiveInactiveAliasDomain(): void
    {
        $this->assertSame(
            ['disabled-alias.example', 'main.example'],
            spam_alias_effective_domains(
                $this->pdo,
                'disabled-alias.example'
            )
        );
    }
}
