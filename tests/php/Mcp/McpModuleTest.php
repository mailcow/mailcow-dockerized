<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp;

use Mailcow\Mcp\McpModule;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/** MCP_DENY_IMPERSONATED_CONSENT: the consent page of oauth/authorize.php asks McpModule::impersonatedConsentDenied() */
class McpModuleTest extends TestCase
{
    private const ON = ['MCP_DENY_IMPERSONATED_CONSENT' => 'y'];
    private const OFF = ['MCP_DENY_IMPERSONATED_CONSENT' => 'n'];

    /** An admin logged in as alice@example.org (sogo-auth.php / "login as" set dual-login) */
    private const IMPERSONATED = [
        'mailcow_cc_username' => 'alice@example.org',
        'mailcow_cc_role' => 'user',
        'dual-login' => ['username' => 'admin', 'role' => 'admin'],
    ];
    private const MAILBOX_LOGIN = ['mailcow_cc_username' => 'alice@example.org', 'mailcow_cc_role' => 'user'];

    public static function envValues(): array
    {
        return [
            'y' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'y'], true],
            'yes' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'yes'], true],
            'Y' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'Y'], true],
            'YES' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'YES'], true],
            'n' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'n'], false],
            'no' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'no'], false],
            'empty' => [['MCP_DENY_IMPERSONATED_CONSENT' => ''], false],
            'unset' => [[], false],
            'other text' => [['MCP_DENY_IMPERSONATED_CONSENT' => 'yesterday'], false],
        ];
    }

    #[DataProvider('envValues')]
    public function testEnvParsing(array $env, bool $expected): void
    {
        $this->assertSame($expected, McpModule::denyImpersonatedConsent($env));
    }

    public function testOptionOffKeepsTheConsentOfAnImpersonatedMailbox(): void
    {
        $this->assertFalse(McpModule::impersonatedConsentDenied(self::OFF, self::IMPERSONATED, true));
        $this->assertFalse(McpModule::impersonatedConsentDenied([], self::IMPERSONATED, true));
    }

    public function testOptionOnRefusesAnMcpClientForAnAdminLoggedInAsMailbox(): void
    {
        $this->assertTrue(McpModule::impersonatedConsentDenied(self::ON, self::IMPERSONATED, true));
    }

    public function testOptionOnKeepsOtherOAuth2AppsForAnAdminLoggedInAsMailbox(): void
    {
        $this->assertFalse(McpModule::impersonatedConsentDenied(self::ON, self::IMPERSONATED, false));
    }

    public function testOptionOnAllowsANormalMailboxLogin(): void
    {
        $this->assertFalse(McpModule::impersonatedConsentDenied(self::ON, self::MAILBOX_LOGIN, true));
        // dual-login is unset on logout of the impersonation (sessions.inc.php), an empty value counts as none
        $this->assertFalse(McpModule::impersonatedConsentDenied(self::ON, self::MAILBOX_LOGIN + ['dual-login' => ['username' => '']], true));
    }

    public function testConfigFromEnvReadsTheRedirectAllowList(): void
    {
        $this->assertNull(McpModule::configFromEnv([])['allowed_redirect_hosts']);
        $this->assertSame(['claude.ai', 'localhost'],
            McpModule::configFromEnv(['MCP_ALLOWED_REDIRECT_HOSTS' => 'claude.ai,localhost'])['allowed_redirect_hosts']);
    }

    public function testMailLoginsOnlyThroughTheMcpDoors(): void
    {
        // Dovecot's MCP port, and Postfix port 592 (SASL service mcp-smtp, which has no port for Dovecot)
        $this->assertSame('imap', McpModule::mailLoginService('imap', '11993'));
        $this->assertSame('smtp', McpModule::mailLoginService('mcp-smtp', '0'));
        $this->assertSame('smtp', McpModule::mailLoginService('mcp-smtp', '993'));
        // Every other port and service: public IMAP, submission, POP3, Sieve, IMAP through the HAProxy ports
        $this->assertNull(McpModule::mailLoginService('imap', '993'));
        $this->assertNull(McpModule::mailLoginService('imap', '143'));
        $this->assertNull(McpModule::mailLoginService('imap', '10993'));
        $this->assertNull(McpModule::mailLoginService('imap', ''));
        $this->assertNull(McpModule::mailLoginService('smtp', '0'));
        $this->assertNull(McpModule::mailLoginService('smtp', '11993'));
        $this->assertNull(McpModule::mailLoginService('pop3', '11993'));
        $this->assertNull(McpModule::mailLoginService('sieve', '11993'));
        $this->assertNull(McpModule::mailLoginService('IMAP', '11993'));
        $this->assertNull(McpModule::mailLoginService('MCP-SMTP', ''));
    }

    public function testApiKeyAndRetentionOptions(): void
    {
        $this->assertTrue(McpModule::apiKeysAllowed([]));
        $this->assertFalse(McpModule::apiKeysAllowed(['MCP_DISABLE_API_KEYS' => 'Y']));
        $this->assertSame(90, McpModule::auditRetentionDays([]));
        $this->assertSame(90, McpModule::auditRetentionDays(['MCP_AUDIT_RETENTION_DAYS' => '0']));
        $this->assertSame(30, McpModule::auditRetentionDays(['MCP_AUDIT_RETENTION_DAYS' => '30']));
    }
}
