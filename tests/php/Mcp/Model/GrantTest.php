<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Model;

use Mailcow\Mcp\Model\Grant;
use PHPUnit\Framework\TestCase;

class GrantTest extends TestCase
{
    public function testConsentBoxesAreOffUnlessTicked(): void
    {
        $this->assertEquals(new Grant(false, false), Grant::fromConsent([]));
        $this->assertEquals(new Grant(false, false), Grant::fromConsent(['mcp_modify' => 'on', 'mcp_send' => ['1']]));
        $this->assertEquals(new Grant(true, false), Grant::fromConsent(['mcp_modify' => '1']));
        $this->assertEquals(new Grant(true, true), Grant::fromConsent(['mcp_modify' => '1', 'mcp_send' => '1']));
    }

    public function testConsentTakesOnlyMailboxesSharedWithTheUser(): void
    {
        $post = ['mcp_shared' => ['info@example.org', 'boss@example.org', ['x']]];
        $this->assertSame(['info@example.org'], Grant::fromConsent($post, ['info@example.org', 'sales@example.org'])->shared);
        $this->assertSame([], Grant::fromConsent($post)->shared);
        $this->assertSame([], Grant::fromConsent([], ['info@example.org'])->shared);
        $this->assertSame([], Grant::fromConsent(['mcp_shared' => 'x'], ['info@example.org'])->shared);
    }

    public function testSharedMailboxesOfARow(): void
    {
        $grant = Grant::fromRow(['can_modify' => '1', 'shared_mailboxes' => '["info@example.org"]']);
        $this->assertSame(['info@example.org'], $grant->shared);
        $this->assertSame('read, change, shared mailboxes: info@example.org', $grant->describe());
        foreach ([null, '', 'x', '5'] as $broken) {
            $this->assertSame([], Grant::fromRow(['shared_mailboxes' => $broken])->shared);
        }
    }

    public function testRowAndDescriptions(): void
    {
        $this->assertEquals(new Grant(false, true), Grant::fromRow(['can_modify' => '0', 'can_send' => '1']));
        $this->assertSame('read', (new Grant())->describe());
        $this->assertSame('read, change, send', (new Grant(true, true))->describe());
        $this->assertSame(['read' => true, 'modify' => true, 'send' => false, 'shared' => []], (new Grant(true))->toArray());
    }
}
