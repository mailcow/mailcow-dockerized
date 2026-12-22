<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Service;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\Dovecot\Service\DovecotService;
use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Model\Grant;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\Repository\AuditRepository;
use Mailcow\Mcp\Repository\GrantRepository;
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Service\AgentService;
use Mailcow\Tests\Support\FakeContext;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class AgentServiceTest extends TestCase
{
    private McpClientRepository&MockObject $clients;
    private AuditRepository&MockObject $audit;

    protected function setUp(): void
    {
        $this->clients = $this->createMock(McpClientRepository::class);
        $this->audit = $this->createMock(AuditRepository::class);
    }

    private function service(Context $context): AgentService
    {
        return new AgentService($this->clients, $this->audit, $context, '198.51.100.7');
    }

    private static function client(): McpClient
    {
        return McpClient::fromRow(['client_id' => 'mcp-abc', 'client_name' => 'Claude',
            'redirect_uri' => 'https://claude.ai/api/mcp/auth_callback https://claude.com/api/mcp/auth_callback']);
    }

    public function testListsTheAgentsOfTheOwnMailbox(): void
    {
        $this->clients->expects($this->once())->method('connectedForUser')->with('user@example.org')->willReturn([self::client()]);
        $agents = $this->service(FakeContext::user())->connected();
        $this->assertSame(['claude.ai', 'claude.com'], $agents[0]->toAgentArray()['redirect_hosts']);
    }

    public function testOtherRolesHaveNoAgents(): void
    {
        $this->clients->expects($this->never())->method('connectedForUser');
        $this->assertSame([], $this->service(FakeContext::admin())->connected());
        $this->assertSame([], $this->service(FakeContext::domainAdmin())->connected());
    }

    public function testDisconnectRevokesOnlyTheOwnTokensAndLogsIt(): void
    {
        $this->clients->method('find')->with('mcp-abc')->willReturn(self::client());
        $this->clients->expects($this->once())->method('revokeUser')->with('mcp-abc', 'user@example.org');
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->event === 'disconnect' && $e->username === 'user@example.org' && $e->clientName === 'Claude' && $e->remoteIp === '198.51.100.7'));

        $this->assertSame('Claude', $this->service(FakeContext::user())->disconnect('mcp-abc')->clientName);
    }

    public function testDisconnectFlushesTheAuthCacheOfTheMailbox(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $dovecot = $this->createMock(DovecotService::class);
        $dovecot->expects($this->once())->method('flushAuthCache')->with(['user@example.org']);
        (new AgentService($this->clients, $this->audit, FakeContext::user(), null, null, $dovecot))->disconnect('mcp-abc');
    }

    public function testRenamingAMailboxEndsItsAgents(): void
    {
        $this->clients->expects($this->once())->method('renameUser')->with('old@example.org', 'new@example.org');
        $this->service(FakeContext::admin())->onMailboxRenamed('old@example.org', 'new@example.org');
    }

    public function testAConnectedClientIsKept(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $this->clients->expects($this->once())->method('keep')->with('mcp-abc');
        $this->service(FakeContext::user())->recordConnect('mcp-abc');
    }

    public function testConsentFlushesTheAuthCacheOfTheMailbox(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $dovecot = $this->createMock(DovecotService::class);
        $dovecot->expects($this->once())->method('flushAuthCache')->with(['user@example.org']);
        (new AgentService($this->clients, $this->audit, FakeContext::user(), null, $this->createMock(GrantRepository::class), $dovecot))
            ->recordConnect('mcp-abc', new Grant(true, false));
    }

    public function testDisconnectSucceedsWhenTheCacheCannotBeFlushed(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $this->clients->expects($this->once())->method('revokeUser');
        $this->audit->expects($this->once())->method('add');
        $dovecot = $this->createMock(DovecotService::class);
        $dovecot->method('flushAuthCache')->willThrowException(new \RuntimeException('dockerapi down'));
        $log = ini_set('error_log', '/dev/null');
        try {
            $this->assertSame('Claude', (new AgentService($this->clients, $this->audit, FakeContext::user(), null, null, $dovecot))
                ->disconnect('mcp-abc')->clientName);
        } finally {
            ini_set('error_log', (string)$log);
        }
    }

    public function testDisconnectOfAnUnknownClient(): void
    {
        $this->clients->method('find')->willReturn(null);
        $this->clients->expects($this->never())->method('revokeUser');
        try {
            $this->service(FakeContext::user())->disconnect('mcp-nope');
            $this->fail('UserError expected');
        } catch (UserError $e) {
            $this->assertSame(['mcp_client_unknown', 'mcp-nope'], $e->msg());
        }
    }

    public function testAdminsCannotDisconnectInTheNameOfAMailbox(): void
    {
        $this->clients->expects($this->never())->method('revokeUser');
        $this->expectException(AccessDenied::class);
        $this->service(FakeContext::admin())->disconnect('mcp-abc');
    }

    public function testRecordConnectOnlyForMcpClients(): void
    {
        $this->clients->method('find')->willReturnMap([['mcp-abc', self::client()], ['other-app', null]]);
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->event === 'connect' && str_contains($e->summary, 'claude.ai')));
        $service = $this->service(FakeContext::user());
        $service->recordConnect('other-app');
        $service->recordConnect('mcp-abc');
    }

    public function testRecordConnectStoresAndLogsThePermissions(): void
    {
        $grants = $this->createMock(GrantRepository::class);
        $this->clients->method('find')->willReturnMap([['mcp-abc', self::client()], ['other-app', null]]);
        $grants->expects($this->once())->method('save')->with('user@example.org', 'mcp-abc',
            $this->callback(fn(Grant $g): bool => !$g->modify && $g->send));
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            str_contains($e->summary, 'read, send')));
        $service = new AgentService($this->clients, $this->audit, FakeContext::user(), null, $grants);
        $service->recordConnect('other-app', new Grant(true, true));
        $service->recordConnect('mcp-abc', new Grant(false, true));
    }

    public function testRecordConnectWithoutChoiceIsReadOnly(): void
    {
        $grants = $this->createMock(GrantRepository::class);
        $this->clients->method('find')->willReturn(self::client());
        $grants->expects($this->once())->method('save')->with('user@example.org', 'mcp-abc',
            $this->callback(fn(Grant $g): bool => !$g->modify && !$g->send));
        (new AgentService($this->clients, $this->audit, FakeContext::user(), null, $grants))->recordConnect('mcp-abc');
    }

    public function testAdminsRecordNoGrant(): void
    {
        $grants = $this->createMock(GrantRepository::class);
        $this->clients->method('find')->willReturn(self::client());
        $grants->expects($this->never())->method('save');
        (new AgentService($this->clients, $this->audit, FakeContext::admin(), null, $grants))->recordConnect('mcp-abc', new Grant(true, true));
    }

    public function testUsersReadOnlyTheirOwnAuditLog(): void
    {
        $this->audit->expects($this->exactly(2))->method('latest')->with('user@example.org', AgentService::AUDIT_LIMIT)->willReturn([]);
        $service = $this->service(FakeContext::user());
        $service->auditLog();
        $service->auditLog('user@example.org');
        $this->assertSame([], $service->auditLog('other@example.org'));
    }

    public function testAdminsReadAllAuditLogs(): void
    {
        $this->audit->expects($this->exactly(2))->method('latest')
            ->willReturnCallback(fn(?string $username, int $limit): array => []);
        $service = $this->service(FakeContext::admin());
        $service->auditLog();
        $service->auditLog('other@example.org');
    }

    public function testDomainAdminsReadNoAuditLog(): void
    {
        $this->audit->expects($this->never())->method('latest');
        $this->assertSame([], $this->service(FakeContext::domainAdmin())->auditLog());
    }
}
