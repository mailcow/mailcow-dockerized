<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mailbox;

use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
use PHPUnit\Framework\Attributes\PreserveGlobalState;
use PHPUnit\Framework\TestCase;


#[RunTestsInSeparateProcesses]
#[PreserveGlobalState(false)]
class SpamAliasLocalPartTest extends TestCase
{
    protected function setUp(): void
    {
        require_once __DIR__ . '/../../../data/web/inc/functions.inc.php';
    }

    public static function localParts(): array
    {
        return [
            'plain' => ['shop', true],
            'single character' => ['a', true],
            'numeric' => ['123', true],
            'upper case' => ['Shop', true],
            'hyphen' => ['shop-order', true],
            'dot' => ['shop.order', true],
            'underscore' => ['shop_order', true],
            'maximum length' => [str_repeat('a', 64), true],
            'excessive length' => [str_repeat('a', 65), false],
            'consecutive dots' => ['a..b', false],
            'leading dot' => ['.shop', false],
            'trailing dot' => ['shop.', false],
            'leading hyphen' => ['-shop', false],
            'trailing hyphen' => ['shop-', false],
            'leading underscore' => ['_shop', false],
            'trailing underscore' => ['shop_', false],
            'plus sign' => ['shop+order', false],
            'at sign' => ['shop@example.org', false],
            'space' => ['shop order', false],
            'trailing newline' => ["a\n", false],
            'embedded newline' => ["a\nb", false],
            'carriage return' => ["a\r", false],
            'CRLF' => ["a\r\n", false],
            'null byte' => ["a\0b", false],
            'non-ASCII' => ['müller', false],
            'empty' => ['', false],
            'null' => [null, false],
            'array' => [['shop'], false],
            'integer' => [123, false],
            'boolean' => [true, false],
        ];
    }

    #[DataProvider('localParts')]
    public function testLocalPart(mixed $localPart, bool $valid): void
    {
        $this->assertSame(
            $valid,
            spam_alias_local_part_valid($localPart)
        );
    }
}
