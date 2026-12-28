<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Service;

use Mailcow\Mcp\Model\AuditEntry;
use Mailcow\Mcp\Repository\AuditRepository;
use Mailcow\Mcp\Repository\MailLoginStore;
use Mailcow\Mcp\Repository\TokenRepository;
use Mailcow\Mcp\Service\TokenService;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class TokenServiceTest extends TestCase
{
    private const TOKEN = '0123456789abcdef0123456789abcdef01234567';
    private const LOGIN = '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef';

    private TokenRepository&MockObject $tokens;
    private AuditRepository&MockObject $audit;
    private MailLoginStore&MockObject $logins;

    protected function setUp(): void
    {
        $this->tokens = $this->createMock(TokenRepository::class);
        $this->audit = $this->createMock(AuditRepository::class);
        $this->logins = $this->createMock(MailLoginStore::class);
    }

    private function service(?array $allowedRedirectHosts = null): TokenService
    {
        return new TokenService($this->tokens, $this->audit, $this->logins, $allowedRedirectHosts);
    }

    /** A mail login issued for user@example.org and mcp-abc */
    private function issued(): void
    {
        $this->logins->method('get')->willReturnCallback(fn(string $secret): ?array =>
            $secret === self::LOGIN ? ['username' => 'user@example.org', 'client_id' => 'mcp-abc'] : null);
    }

    private static function row(array $override = []): array
    {
        return $override + ['user_id' => 'user@example.org', 'client_id' => 'mcp-abc', 'expires_ts' => '1900000000',
            'client_name' => 'Claude', 'redirect_uri' => 'https://claude.ai/cb https://claude.com/cb', 'name' => 'User', 'imap_access' => '1', 'smtp_access' => '1', 'can_modify' => 0, 'can_send' => 0];
    }

    public function testExchangeIssuesAMailLoginForTheTokensMailbox(): void
    {
        $this->tokens->method('mailboxToken')->with(self::TOKEN)->willReturn(self::row());
        $stored = [];
        $this->logins->expects($this->once())->method('put')->willReturnCallback(
            function (string $secret, string $username, string $clientId, int $ttl) use (&$stored): void {
                $stored = [$secret, $username, $clientId, $ttl];
            });
        $login = $this->service()->exchange(self::TOKEN);
        $this->assertMatchesRegularExpression('/^[0-9a-f]{64}$/', $login['login']);
        $this->assertNotSame(self::TOKEN, $login['login']);
        $this->assertSame(['user@example.org', 300], [$login['username'], $login['expires_in']]);
        $this->assertSame([$login['login'], 'user@example.org', 'mcp-abc', 300], $stored);
    }

    public function testExchangeNeedsAValidMailboxToken(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(null);
        $this->logins->expects($this->never())->method('put');
        $this->assertNull($this->service()->exchange(self::TOKEN));
        $this->assertNull($this->service()->exchange('ABCDEF-123456-ABCDEF-123456-ABCDEF'));
    }

    public function testImapLoginNeedsALoginOfExactlyThisMailbox(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->with('user@example.org', 'mcp-abc')->willReturn(self::row());
        $service = $this->service();
        $this->assertNotNull($service->mailLogin('user@example.org', self::LOGIN, 'imap'));
        $this->assertNotNull($service->mailLogin('User@Example.org', self::LOGIN, 'IMAP'));
        $this->assertNull($service->mailLogin('other@example.org', self::LOGIN, 'imap'));
        $this->assertNull($service->mailLogin('user@example.org', str_repeat('f', 64), 'imap'));
    }

    public function testAccessTokensArePasswordsNowhere(): void
    {
        $this->logins->expects($this->never())->method('get');
        $this->tokens->expects($this->never())->method('mailboxClient');
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->assertNull($this->service()->mailLogin('user@example.org', self::TOKEN, 'imap'));
        $this->assertNull($this->service()->mailLogin('user@example.org', 'secret-password', 'imap'));
    }

    public function testDisconnectedAgentsLoginsStopWorking(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturn(null);
        $this->assertNull($this->service()->mailLogin('user@example.org', self::LOGIN, 'imap'));
    }

    public function testSmtpLoginNeedsSendPermittedAndSmtpAccess(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturnOnConsecutiveCalls(
            self::row(), self::row(['can_send' => 1]), self::row(['can_send' => 1, 'smtp_access' => '0']), self::row(['can_modify' => 1]));
        $service = $this->service();
        $this->assertNull($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
        $this->assertNotNull($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
        $this->assertNull($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
        $this->assertNull($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
    }

    public function testAShorterAllowListEndsTheAccessOfConnectedAgents(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturn(self::row(['can_send' => 1]));
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $allowed = $this->service(['claude.ai', 'claude.com']);
        $this->assertNotNull($allowed->introspect(self::TOKEN));
        $this->assertNotNull($allowed->mailLogin('user@example.org', self::LOGIN, 'imap'));
        $this->logins->expects($this->never())->method('put');
        $refused = $this->service(['claude.ai']);
        $this->assertNull($refused->introspect(self::TOKEN));
        $this->assertNull($refused->exchange(self::TOKEN));
        $this->assertNull($refused->mailLogin('user@example.org', self::LOGIN, 'imap'));
        $this->assertNull($refused->mailLogin('user@example.org', self::LOGIN, 'smtp'));
    }

    #[DataProvider('otherServices')]
    public function testOtherServicesAreRefused(string $service): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturn(self::row(['can_send' => 1, 'can_modify' => 1]));
        $this->assertNull($this->service()->mailLogin('user@example.org', self::LOGIN, $service));
    }

    public static function otherServices(): array
    {
        return [['pop3'], ['sieve'], ['submission'], ['lmtp'], ['doveadm'], ['NONE'], ['']];
    }

    public function testImapLoginNeedsImapAccess(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturn(self::row(['imap_access' => '0']));
        $this->tokens->method('mailboxToken')->willReturn(self::row(['imap_access' => '0']));
        $this->assertNull($this->service()->mailLogin('user@example.org', self::LOGIN, 'imap'));
        $this->assertNull($this->service()->introspect(self::TOKEN));
    }

    public function testIntrospectsMailboxTokens(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row(['can_modify' => '1']));
        $this->assertSame([
            'username' => 'user@example.org', 'client_id' => 'mcp-abc', 'client_name' => 'Claude',
            'name' => 'User', 'expires' => 1900000000, 'smtp_access' => true,
            'permissions' => ['read' => true, 'modify' => true, 'send' => false],
        ], $this->service()->introspect(self::TOKEN));
    }

    public function testAuditGoesToTheMailboxOfTheToken(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->username === 'user@example.org' && $e->clientId === 'mcp-abc' && $e->tool === 'read_email'
            && $e->status === 'denied' && $e->remoteIp === '198.51.100.7'));
        $this->assertNotNull($this->service()->audit(self::TOKEN, 'read_email', 'folder INBOX', 'denied', '198.51.100.7'));
    }

    public function testAStartedCallIsAnErrorUntilItsResultArrives(): void
    {
        $this->tokens->expects($this->once())->method('mailboxToken')->willReturn(self::row());
        $this->audit->method('add')->willReturnCallback(function (AuditEntry $e): void {
            $this->assertSame(['error', 'uid 5; no result reported'], [$e->status, $e->summary]);
            $e->id = 42;
        });
        $this->logins->expects($this->once())->method('putReceipt')->with($this->matchesRegularExpression('/^[0-9a-f]{64}$/'), 42);
        $this->assertNotNull($this->service()->audit(self::TOKEN, 'read_email', 'uid 5', 'started', ''));

        // needs no token: it may have expired since
        $this->logins->method('takeReceipt')->willReturnMap([['good', 42], ['used', null]]);
        $this->audit->expects($this->once())->method('finish')->with(42, 'uid 5; done', 'success');
        $this->assertTrue($this->service()->auditResult('good', 'uid 5; done', 'success'));
        $this->assertFalse($this->service()->auditResult('used', 'x', 'success'));
    }

    public function testAuditNeedsAValidTokenAndSanitizes(): void
    {
        $this->tokens->method('mailboxToken')->willReturnOnConsecutiveCalls(null, self::row());
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->status === 'error' && $e->remoteIp === null));
        $service = $this->service();
        $this->assertNull($service->audit(self::TOKEN, 'x', 'y', 'success', ''));
        $this->assertNotNull($service->audit(self::TOKEN, 'x', 'y', 'bogus', 'not-an-ip'));
    }

    public function testAccountOnlyForMailboxTokens(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->tokens->expects($this->once())->method('account')->with('user@example.org')->willReturn(['address' => 'user@example.org']);
        $this->assertSame(['address' => 'user@example.org'], $this->service()->account(self::TOKEN));
        $this->assertNull($this->service()->account('ABCDEF-123456-ABCDEF-123456-ABCDEF'));
        $this->assertNull($this->service()->introspect('ABCDEF-123456-ABCDEF-123456-ABCDEF'));
    }

    public function testContactsOnlyOfTheTokensMailbox(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->tokens->expects($this->once())->method('contacts')->with('user@example.org', ['Müller', 'Anna'], 50)->willReturn([['name' => 'x']]);
        $this->assertSame([['name' => 'x']], $this->service()->contacts(self::TOKEN, ' Müller,  Anna '));
        $this->assertSame([], $this->service()->contacts(self::TOKEN, " , \n"));
        $this->assertNull($this->service()->contacts('not-a-token', 'Anna'));
    }

    public function testContactsMustMatchEveryWord(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $words = ['one', 'two', 'three', 'four', 'five', 'six', 'seven'];
        $this->tokens->expects($this->once())->method('contacts')->with('user@example.org', $words, 50)->willReturn([]);
        $this->service()->contacts(self::TOKEN, implode(' ', $words));
    }
}
