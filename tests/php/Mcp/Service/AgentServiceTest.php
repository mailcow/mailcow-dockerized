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
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Service\AgentService;
use Mailcow\Tests\Support\FakeContext;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\Attributes\DataProvider;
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
        return new AgentService($this->clients, $this->audit, $context, $this->createMock(DovecotService::class), '198.51.100.7');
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

    public function testTheUserAclDecidesWhoMayUseAgents(): void
    {
        $this->clients->method('mayUseAgents')->with('user@example.org')->willReturnOnConsecutiveCalls(true, false);
        $this->assertTrue($this->service(FakeContext::user())->allowed());
        $this->assertFalse($this->service(FakeContext::user())->allowed());
        $this->assertFalse($this->service(FakeContext::admin())->allowed());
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
        (new AgentService($this->clients, $this->audit, FakeContext::user(), $dovecot))->disconnect('mcp-abc');
    }

    public function testAnAdminRemovesAnAgentFromAllItsMailboxes(): void
    {
        $users = ['a@example.org', 'b@example.org'];
        $this->clients->method('find')->willReturn(self::client());
        $this->clients->method('usersOf')->with('mcp-abc')->willReturn($users);
        $this->clients->expects($this->once())->method('delete')->with('mcp-abc');
        $logged = [];
        $this->audit->method('add')->willReturnCallback(function (AuditEntry $e) use (&$logged): void {
            $logged[] = [$e->event, $e->username, $e->clientName];
        });
        $dovecot = $this->createMock(DovecotService::class);
        $dovecot->expects($this->once())->method('flushAuthCache')->with($users);
        $removed = (new AgentService($this->clients, $this->audit, FakeContext::admin(), $dovecot))->disconnectAll('mcp-abc', true);
        $this->assertSame('Claude', $removed->clientName);
        $this->assertSame([['disconnect', 'a@example.org', 'Claude'], ['disconnect', 'b@example.org', 'Claude']], $logged);
    }

    public function testAnAdminEndsAllSessionsOfAnAgentButKeepsIt(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $this->clients->method('usersOf')->willReturn(['a@example.org']);
        $this->clients->expects($this->once())->method('revokeAll')->with('mcp-abc');
        $this->clients->expects($this->never())->method('delete');
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->event === 'disconnect' && $e->username === 'a@example.org'));
        $this->service(FakeContext::admin())->disconnectAll('mcp-abc');
    }

    public function testTheLogNamesTheAdminWhoPermittedAnAgentAsTheUser(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->username === 'user@example.org' && str_ends_with($e->summary, ', by admin, logged in as this mailbox')));
        $this->service(FakeContext::user())->recordConnect('mcp-abc', new Grant(), 'https://claude.ai/cb', 'admin');
    }

    public function testOnlyAdminsWithWriteAccessRemoveAgents(): void
    {
        $this->clients->expects($this->never())->method('delete');
        foreach ([FakeContext::user(), FakeContext::domainAdmin(), new Context('admin', 'API', [], false, 'ro')] as $context) {
            try {
                $this->service($context)->disconnectAll('mcp-abc', true);
                $this->fail('AccessDenied expected');
            } catch (AccessDenied) {
                $this->addToAssertionCount(1);
            }
        }
    }

    public function testRenamingAMailboxEndsItsAgents(): void
    {
        $this->clients->expects($this->once())->method('renameUser')->with('old@example.org', 'new@example.org');
        $this->service(FakeContext::admin())->onMailboxRenamed('old@example.org', 'new@example.org');
    }

    public function testConsentFlushesTheAuthCacheOfTheMailbox(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $dovecot = $this->createMock(DovecotService::class);
        $dovecot->expects($this->once())->method('flushAuthCache')->with(['user@example.org']);
        (new AgentService($this->clients, $this->audit, FakeContext::user(), $dovecot))
            ->recordConnect('mcp-abc', new Grant(true, false), 'https://claude.ai/api/mcp/auth_callback');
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
            $this->assertSame('Claude', (new AgentService($this->clients, $this->audit, FakeContext::user(), $dovecot))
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
            $e->event === 'connect' && str_contains($e->summary, 'claude.ai') && !str_contains($e->summary, 'claude.com')));
        $service = $this->service(FakeContext::user());
        $service->recordConnect('other-app', new Grant(), 'https://claude.ai/api/mcp/auth_callback');
        $service->recordConnect('mcp-abc', new Grant(), 'https://claude.ai/api/mcp/auth_callback');
    }

    public function testRecordConnectStoresAndLogsThePermissions(): void
    {
        $this->clients->method('find')->willReturnMap([['mcp-abc', self::client()], ['other-app', null]]);
        $this->clients->expects($this->once())->method('connect')->with('mcp-abc', 'user@example.org',
            $this->callback(fn(Grant $g): bool => !$g->modify && $g->send));
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            str_contains($e->summary, 'read, send')));
        $service = $this->service(FakeContext::user());
        $service->recordConnect('other-app', new Grant(true, true), 'https://claude.ai/api/mcp/auth_callback');
        $service->recordConnect('mcp-abc', new Grant(false, true), 'https://claude.ai/api/mcp/auth_callback');
    }

    public function testAdminsRecordNoGrant(): void
    {
        $this->clients->method('find')->willReturn(self::client());
        $this->clients->expects($this->never())->method('connect');
        $this->service(FakeContext::admin())->recordConnect('mcp-abc', new Grant(true, true), 'https://claude.ai/api/mcp/auth_callback');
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
        $this->audit->expects($this->never())->method('search');
        $this->assertSame([], $this->service(FakeContext::domainAdmin())->auditLog());
        $this->expectException(AccessDenied::class);
        $this->service(FakeContext::domainAdmin())->searchAuditLog([]);
    }

    public function testUsersSearchOnlyTheirOwnAuditLog(): void
    {
        $this->audit->expects($this->once())->method('search')->with('user@example.org', $this->anything())->willReturn(['data' => []]);
        $this->service(FakeContext::user())->searchAuditLog(['username' => 'other@example.org']);
    }

    public function testAdminsSearchAllAuditLogs(): void
    {
        $this->audit->expects($this->once())->method('search')->with(null, $this->anything())->willReturn(['data' => []]);
        $this->service(FakeContext::admin())->searchAuditLog([]);
    }

    #[DataProvider('pages')]
    public function testAPageOfTheAuditLogIsNeverTheWholeLog(array $request, int $start, int $length): void
    {
        $this->audit->expects($this->once())->method('search')->willReturnCallback(function (?string $username, array $request) use ($start, $length): array {
            $this->assertSame([$start, $length], [$request['start'], $request['length']]);
            return ['data' => []];
        });
        $this->service(FakeContext::user())->searchAuditLog($request);
    }

    public static function pages(): array
    {
        return [
            'second page' => [['start' => '25', 'length' => '25'], 25, 25],
            'nothing asked' => [[], 0, AgentService::AUDIT_LIMIT],
            'all' => [['start' => 0, 'length' => -1], 0, AgentService::AUDIT_LIMIT],
            'too many' => [['start' => -5, 'length' => 1000000], 0, AgentService::AUDIT_LIMIT],
        ];
    }
}
