<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Model;

use Mailcow\Mcp\Model\McpClient;
use PHPUnit\Framework\TestCase;

class McpClientTest extends TestCase
{
    public function testRedirectHostsShowTheSchemeOfAllButHttps(): void
    {
        $client = new McpClient();
        $client->redirectUris = [
            'https://claude.ai/api/mcp/auth_callback',
            'https://claude.ai/other',
            'https://a.example:8443/cb',
            'cursor://claude.ai/oauth',
            'http://127.0.0.1:33418/cb',
            'com.example.app:/oauth2redirect',
        ];
        $this->assertSame(
            ['claude.ai', 'a.example:8443', 'cursor://claude.ai', 'http://127.0.0.1:33418', 'com.example.app:'],
            $client->redirectHosts()
        );
    }
}
