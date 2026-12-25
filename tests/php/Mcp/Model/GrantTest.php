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

    public function testDovecotTakesAwayWhatIsNotPermitted(): void
    {
        foreach (['mcp-read' => new Grant(), 'mcp-read-send' => new Grant(false, true)] as $acl => $grant) {
            $this->assertSame($acl, $grant->dovecotAcl());
            // every right to change something (RFC 4314): write, write-deleted, write-seen, insert, expunge, create, delete, admin
            $this->assertStringContainsString("\n* -anyone " . ($grant->send ? 'wtsekxap' : 'wtsiekxap') . "\n",
                file_get_contents(__DIR__ . "/../../../../data/conf/dovecot/auth/$acl.acl"));
        }
        $this->assertNull((new Grant(true))->dovecotAcl());
        $this->assertNull((new Grant(true, true))->dovecotAcl());
    }

    public function testRowAndDescriptions(): void
    {
        $this->assertEquals(new Grant(false, true), Grant::fromRow(['can_modify' => '0', 'can_send' => '1']));
        $this->assertSame('read', (new Grant())->describe());
        $this->assertSame('read, change, send', (new Grant(true, true))->describe());
        $this->assertSame(['read' => true, 'modify' => true, 'send' => false], (new Grant(true))->toArray());
    }
}
