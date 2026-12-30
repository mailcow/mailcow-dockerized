<?php

declare(strict_types=1);

namespace Mailcow\Tests\Core;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\Attributes\PreserveGlobalState;
use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
use PHPUnit\Framework\TestCase;

/** service_enabled() of functions.inc.php: the Compose profiles in COMPOSE_PROFILES */
#[RunTestsInSeparateProcesses]
#[PreserveGlobalState(false)]
class ServiceEnabledTest extends TestCase
{
    public static function cases(): array
    {
        return [
            'profile active' => ['sogo,clamd', 'sogo', true],
            'profile missing' => ['clamd,olefy,acme', 'sogo', false],
            'spaces around profiles' => ['clamd , sogo', 'sogo', true],
            'all profiles' => ['*', 'acme', true],
            'no profiles' => ['', 'clamd', false],
            'similar name' => ['clamdx', 'clamd', false],
            'no COMPOSE_PROFILES at all' => [null, 'sogo', true],
            'CLAMD_HOST without profile' => ['sogo', 'clamd', true, ['CLAMD_HOST' => 'av.example.org']],
            'CLAMD_HOST does not enable Olefy' => ['', 'olefy', false, ['CLAMD_HOST' => 'av.example.org']],
        ];
    }

    #[DataProvider('cases')]
    public function testServiceEnabled(?string $profiles, string $service, bool $expected, array $env = []): void
    {
        putenv($profiles === null ? 'COMPOSE_PROFILES' : 'COMPOSE_PROFILES=' . $profiles);
        foreach ($env as $name => $value) {
            putenv($name . '=' . $value);
        }
        require_once __DIR__ . '/../../../data/web/inc/functions.inc.php';

        $this->assertSame($expected, service_enabled($service));
    }
}
