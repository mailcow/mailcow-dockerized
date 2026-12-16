<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

require_once __DIR__ . '/../../../data/web/inc/functions.mailbox.inc.php';

// Local parts of mailboxes and aliases: the characters of the UI form pattern only.
// FILTER_VALIDATE_EMAIL alone also accepts quoted local parts with markup such as "<b>x</b>"@example.org.
class LocalPartTest extends TestCase
{
    public static function localParts(): array
    {
        return [
            'plain' => ['user', true],
            'dots' => ['first.last', true],
            'sub-address' => ['user+tag', true],
            'apostrophe' => ["o'neil", true],
            'special characters of the form' => ['a!#$%&*/=?^_`{|}~-z', true],
            'upper case' => ['User', true],
            'quoted' => ['"user"', false],
            'quoted with markup' => ['"<b>x</b>"', false],
            'angle brackets' => ['<b>', false],
            'space' => ['a b', false],
            'backslash' => ['a\\b', false],
            'non-ASCII' => ['müller', false],
            'empty' => ['', false],
        ];
    }

    #[DataProvider('localParts')]
    public function testLocalPart(string $localPart, bool $valid): void
    {
        $this->assertSame($valid, is_valid_local_part($localPart));
    }

    public function testNoString(): void
    {
        $this->assertFalse(is_valid_local_part(null));
        $this->assertFalse(is_valid_local_part(['user']));
    }
}
