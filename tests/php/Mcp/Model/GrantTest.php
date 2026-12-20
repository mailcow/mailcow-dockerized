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

    public function testRowAndDescriptions(): void
    {
        $this->assertEquals(new Grant(false, true), Grant::fromRow(['can_modify' => '0', 'can_send' => '1']));
        $this->assertSame('read', (new Grant())->describe());
        $this->assertSame('read, change, send', (new Grant(true, true))->describe());
        $this->assertSame(['read' => true, 'modify' => true, 'send' => false], (new Grant(true))->toArray());
    }
}
