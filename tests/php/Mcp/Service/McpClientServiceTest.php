<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Service;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Dovecot\Service\DovecotService;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Service\McpClientService;
use Mailcow\Tests\Support\FakeContext;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class McpClientServiceTest extends TestCase
{
    private McpClientRepository&MockObject $repo;

    protected function setUp(): void
    {
        $this->repo = $this->createMock(McpClientRepository::class);
    }

    public function testAdminsListAndDelete(): void
    {
        $client = McpClient::fromRow(['client_id' => 'mcp-abc', 'client_name' => 'Claude']);
        $this->repo->method('all')->willReturn([$client]);
        $this->repo->method('find')->willReturn($client);
        $this->repo->expects($this->once())->method('delete')->with('mcp-abc');
        $service = new McpClientService($this->repo, FakeContext::admin());
        $this->assertSame([$client], $service->all());
        $this->assertSame($client, $service->delete('mcp-abc'));
    }

    public function testDeleteFlushesTheAuthCacheOfItsMailboxes(): void
    {
        $this->repo->method('find')->willReturn(McpClient::fromRow(['client_id' => 'mcp-abc', 'client_name' => 'Claude']));
        $this->repo->method('usersOf')->with('mcp-abc')->willReturn(['a@example.org', 'b@example.org']);
        $this->repo->expects($this->once())->method('delete')->with('mcp-abc');
        $dovecot = $this->createMock(DovecotService::class);
        $dovecot->expects($this->once())->method('flushAuthCache')->with(['a@example.org', 'b@example.org']);
        (new McpClientService($this->repo, FakeContext::admin(), $dovecot))->delete('mcp-abc');
    }

    public function testOthersSeeNothing(): void
    {
        $this->repo->expects($this->never())->method('all');
        $this->assertSame([], (new McpClientService($this->repo, FakeContext::user()))->all());
        $this->assertNull((new McpClientService($this->repo, FakeContext::domainAdmin()))->get('mcp-abc'));
    }

    public function testReadOnlyApiKeyMayNotDelete(): void
    {
        $this->repo->expects($this->never())->method('delete');
        $this->expectException(AccessDenied::class);
        (new McpClientService($this->repo, new Context('admin', 'API', [], false, 'ro')))->delete('mcp-abc');
    }
}
