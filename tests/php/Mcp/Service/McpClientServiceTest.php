<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Service;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Service\ClientRegistrationService;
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

    private function service(Context $context): McpClientService
    {
        return new McpClientService($this->repo, $context, new ClientRegistrationService($this->repo));
    }

    public function testAdminsList(): void
    {
        $client = McpClient::fromRow(['client_id' => 'mcp-abc', 'client_name' => 'Claude']);
        $this->repo->method('all')->willReturn([$client]);
        $this->assertSame([$client], $this->service(FakeContext::admin())->all());
    }

    public function testOthersSeeNothing(): void
    {
        $this->repo->expects($this->never())->method('all');
        $this->assertSame([], ($this->service(FakeContext::user()))->all());
        $this->assertSame([], $this->service(FakeContext::domainAdmin())->all());
    }

    public function testAdminsAddAClient(): void
    {
        $service = $this->service(FakeContext::admin());
        $this->repo->expects($this->once())->method('insert');
        $this->assertSame('Gemini', $service->add('Gemini', ['https://vertexaisearch.cloud.google.com/oauth-redirect'])->clientName);
        try {
            $service->add('Gemini', ['javascript:alert(1)//<b>']);
            $this->fail('UserError expected');
        } catch (UserError $e) {
            $this->assertSame('mcp_client_invalid', $e->key);
            $this->assertStringNotContainsString('<', $e->args[0]);
        }
    }

    public function testOnlyAdminsWithWriteAccessAddClients(): void
    {
        $this->repo->expects($this->never())->method('insert');
        foreach ([FakeContext::user(), FakeContext::domainAdmin(), new Context('admin', 'API', [], false, 'ro')] as $context) {
            try {
                ($this->service($context))->add('x', ['https://a.example/cb']);
                $this->fail('AccessDenied expected');
            } catch (AccessDenied) {
                $this->addToAssertionCount(1);
            }
        }
    }
}
