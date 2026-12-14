<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Service;

use Mailcow\Mcp\McpModule;
use Mailcow\Mcp\Service\MetadataService;
use PHPUnit\Framework\TestCase;

class MetadataServiceTest extends TestCase
{
    public function testIssuerFromEnv(): void
    {
        $this->assertSame('https://mail.example.org', MetadataService::issuerFromEnv(['MAILCOW_HOSTNAME' => 'Mail.Example.org', 'HTTPS_PORT' => '443']));
        $this->assertSame('https://mail.example.org:8443', MetadataService::issuerFromEnv(['MAILCOW_HOSTNAME' => 'mail.example.org', 'HTTPS_PORT' => '8443']));
        $this->assertSame('https://proxy.example.org', MetadataService::issuerFromEnv(['MCP_BASE_URL' => 'https://proxy.example.org/', 'MAILCOW_HOSTNAME' => 'x']));
    }

    public function testAuthorizationServerMetadata(): void
    {
        $meta = (new MetadataService('https://mail.example.org'))->authorizationServer();
        $this->assertSame('https://mail.example.org', $meta['issuer']);
        $this->assertSame('https://mail.example.org/oauth/authorize', $meta['authorization_endpoint']);
        $this->assertSame('https://mail.example.org/oauth/token', $meta['token_endpoint']);
        $this->assertSame('https://mail.example.org/oauth/register', $meta['registration_endpoint']);
        $this->assertSame(['S256'], $meta['code_challenge_methods_supported']);
        $this->assertContains('none', $meta['token_endpoint_auth_methods_supported']);
    }

    public function testTheMcpServerIsOptIn(): void
    {
        $this->assertFalse(McpModule::isEnabled([]));
        $this->assertFalse(McpModule::isEnabled(['SKIP_MCP' => 'y']));
        $this->assertFalse(McpModule::isEnabled(['SKIP_MCP' => 'yes']));
        $this->assertTrue(McpModule::isEnabled(['SKIP_MCP' => 'n']));
    }
}
