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
    /** @var string[] */
    private array $warnings = [];

    protected function setUp(): void
    {
        $this->tokens = $this->createMock(TokenRepository::class);
        $this->audit = $this->createMock(AuditRepository::class);
        $this->logins = $this->createMock(MailLoginStore::class);
    }

    private function service(bool $apiKeys = true): TokenService
    {
        return new TokenService($this->tokens, $this->audit, $apiKeys, $this->logins, function (string $m): void {
            $this->warnings[] = $m;
        });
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
            'client_name' => 'Claude', 'name' => 'User', 'imap_access' => '1', 'smtp_access' => '1', 'can_modify' => 0, 'can_send' => 0];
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
        $this->tokens->method('apiKey')->willReturn(['id' => 1, 'access' => 'rw', 'description' => '', 'allow_from' => '', 'skip_ip_check' => '1']);
        $this->logins->expects($this->never())->method('put');
        $this->assertNull($this->service()->exchange(self::TOKEN));
        $this->assertNull($this->service()->exchange('ABCDEF-123456-ABCDEF-123456-ABCDEF'));
        $this->assertNull((new TokenService($this->tokens, $this->audit))->exchange(self::TOKEN));
    }

    public function testImapLoginNeedsALoginOfExactlyThisMailbox(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->with('user@example.org', 'mcp-abc')->willReturn(self::row());
        $service = $this->service();
        $this->assertTrue($service->mailLogin('user@example.org', self::LOGIN, 'imap'));
        $this->assertTrue($service->mailLogin('User@Example.org', self::LOGIN, 'IMAP'));
        $this->assertFalse($service->mailLogin('other@example.org', self::LOGIN, 'imap'));
        $this->assertFalse($service->mailLogin('user@example.org', str_repeat('f', 64), 'imap'));
    }

    public function testAccessTokensArePasswordsNowhere(): void
    {
        $this->logins->expects($this->never())->method('get');
        $this->tokens->expects($this->never())->method('mailboxClient');
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->assertFalse($this->service()->mailLogin('user@example.org', self::TOKEN, 'imap'));
        $this->assertFalse($this->service()->mailLogin('user@example.org', 'secret-password', 'imap'));
    }

    public function testDisconnectedAgentsLoginsStopWorking(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturn(null);
        $this->assertFalse($this->service()->mailLogin('user@example.org', self::LOGIN, 'imap'));
    }

    public function testSmtpLoginNeedsSendPermittedAndSmtpAccess(): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturnOnConsecutiveCalls(
            self::row(), self::row(['can_send' => 1]), self::row(['can_send' => 1, 'smtp_access' => '0']), self::row(['can_modify' => 1]));
        $service = $this->service();
        $this->assertFalse($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
        $this->assertTrue($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
        $this->assertFalse($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
        $this->assertFalse($service->mailLogin('user@example.org', self::LOGIN, 'smtp'));
    }

    #[DataProvider('otherServices')]
    public function testOtherServicesAreRefused(string $service): void
    {
        $this->issued();
        $this->tokens->method('mailboxClient')->willReturn(self::row(['can_send' => 1, 'can_modify' => 1]));
        $this->assertFalse($this->service()->mailLogin('user@example.org', self::LOGIN, $service));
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
        $this->assertFalse($this->service()->mailLogin('user@example.org', self::LOGIN, 'imap'));
        $this->assertNull($this->service()->introspect(self::TOKEN, null));
    }

    public function testIntrospectsMailboxTokens(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row(['can_modify' => '1']));
        $this->assertSame([
            'kind' => 'mailbox', 'username' => 'user@example.org', 'client_id' => 'mcp-abc', 'client_name' => 'Claude',
            'name' => 'User', 'expires' => 1900000000, 'imap_access' => true, 'smtp_access' => true,
            'permissions' => ['read' => true, 'modify' => true, 'send' => false],
        ], $this->service()->introspect(self::TOKEN, '198.51.100.7'));
    }

    public function testApiKeysAreCheckedAgainstTheirIpAllowList(): void
    {
        $this->tokens->method('apiKey')->willReturn(['id' => 3, 'access' => 'ro', 'description' => 'ops',
            'allow_from' => '198.51.100.0/24, 2001:db8::/32', 'skip_ip_check' => '0']);
        $service = $this->service();
        $this->assertSame(['kind' => 'api', 'id' => 3, 'access' => 'ro', 'client_name' => 'API key ops'],
            $service->introspect('ABCDEF-123456-ABCDEF-123456-ABCDEF', '198.51.100.7'));
        $this->assertNotNull($service->introspect('ABCDEF-123456-ABCDEF-123456-ABCDEF', '2001:db8::1'));
        $this->assertSame([], $this->warnings);
        $this->assertNull($service->introspect('ABCDEF-123456-ABCDEF-123456-ABCDEF', '203.0.113.9'));
        $this->assertNull($service->introspect('ABCDEF-123456-ABCDEF-123456-ABCDEF', null));
        $this->assertSame(['MCP: API key 3 refused from 203.0.113.9, not in its IP allow list',
            'MCP: API key 3 refused from an unknown address, not in its IP allow list'], $this->warnings);
    }

    public function testApiKeysCanBeDisabled(): void
    {
        $this->tokens->expects($this->never())->method('apiKey');
        $this->assertNull($this->service(false)->introspect('ABCDEF-123456-ABCDEF-123456-ABCDEF', '198.51.100.7'));
    }

    public function testAuditGoesToTheMailboxOfTheToken(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->username === 'user@example.org' && $e->clientId === 'mcp-abc' && $e->tool === 'read_email'
            && $e->status === 'denied' && $e->remoteIp === '198.51.100.7'));
        $this->assertTrue($this->service()->audit(self::TOKEN, '198.51.100.7', 'read_email', 'folder INBOX', 'denied', '198.51.100.7'));
    }

    public function testAuditNeedsAValidTokenAndSanitizes(): void
    {
        $this->tokens->method('mailboxToken')->willReturnOnConsecutiveCalls(null, self::row());
        $this->audit->expects($this->once())->method('add')->with($this->callback(fn(AuditEntry $e): bool =>
            $e->status === 'error' && $e->remoteIp === null && mb_strlen($e->summary) === 16000));
        $service = $this->service();
        $this->assertFalse($service->audit(self::TOKEN, null, 'x', 'y', 'success', null));
        $this->assertTrue($service->audit(self::TOKEN, null, 'x', str_repeat('a', 20000), 'bogus', 'not-an-ip'));
    }

    public function testAccountOnlyForMailboxTokens(): void
    {
        $this->tokens->method('mailboxToken')->willReturn(self::row());
        $this->tokens->expects($this->once())->method('account')->with('user@example.org')->willReturn(['address' => 'user@example.org']);
        $this->assertSame(['address' => 'user@example.org'], $this->service()->account(self::TOKEN));
        $this->assertNull($this->service()->account('ABCDEF-123456-ABCDEF-123456-ABCDEF'));
    }

    #[DataProvider('allowLists')]
    public function testIpAllowed(?string $ip, string $list, bool $expected): void
    {
        $this->assertSame($expected, TokenService::ipAllowed($ip, $list));
    }

    public static function allowLists(): array
    {
        return [
            ['198.51.100.7', '198.51.100.7', true],
            ['198.51.100.7', "10.0.0.0/8\n198.51.100.0/25", true],
            ['198.51.100.200', '198.51.100.0/25', false],
            ['198.51.100.7', '198.51.100.0/33', false],
            ['198.51.100.7', '0.0.0.0/0', true],
            ['2001:db8::5', '2001:db8::/125', true],
            ['2001:db8::5', '2001:db8::/126', false],
            ['198.51.100.7', '::/0', false],
            ['garbage', '0.0.0.0/0', false],
            [null, '0.0.0.0/0', false],
            ['198.51.100.7', '', false],
        ];
    }
}
