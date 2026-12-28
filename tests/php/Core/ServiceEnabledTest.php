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
        ];
    }

    #[DataProvider('cases')]
    public function testServiceEnabled(?string $profiles, string $service, bool $expected): void
    {
        putenv($profiles === null ? 'COMPOSE_PROFILES' : 'COMPOSE_PROFILES=' . $profiles);
        require_once __DIR__ . '/../../../data/web/inc/functions.inc.php';

        $this->assertSame($expected, service_enabled($service));
    }
}
