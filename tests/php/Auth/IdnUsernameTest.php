<?php

declare(strict_types=1);

namespace Mailcow\Tests\Auth;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../Support/legacy_auth_functions.php';
require_once __DIR__ . '/../../../data/web/inc/functions.auth.inc.php';

// Legacy idn_to_ascii_username(): a login name with an IDN domain becomes the punycode name of the mailbox
class IdnUsernameTest extends TestCase
{
    public static function names(): array
    {
        return [
            'IDN domain' => ['test@exümple.org', 'test@xn--exmple-4ya.org'],
            'IDN domain, upper case left by strtolower' => ['test@exÜmple.org', 'test@xn--exmple-4ya.org'],
            'IDN subdomain' => ['user@mail.bücher.de', 'user@mail.xn--bcher-kva.de'],
            'same mapping as adding the domain' => ['user@straße.de', 'user@strasse.de'],
            'punycode' => ['test@xn--exmple-4ya.org', 'test@xn--exmple-4ya.org'],
            'ASCII' => ['user@example.org', 'user@example.org'],
            'no domain' => ['admin', 'admin'],
            'non-ASCII local part' => ['tëst@example.org', 'tëst@example.org'],
            'empty label' => ['test@ex..ümple.org', 'test@ex..ümple.org'],
            'leading hyphen' => ['test@-ümple.org', 'test@-ümple.org'],
            'empty domain' => ['test@', 'test@'],
        ];
    }

    #[DataProvider('names')]
    public function testConvertsTheDomainPart(string $username, string $expected): void
    {
        $this->assertSame($expected, idn_to_ascii_username($username));
    }
}
