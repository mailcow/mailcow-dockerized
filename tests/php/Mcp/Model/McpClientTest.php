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

    public function testReturnsTo(): void
    {
        $this->assertSame('claude.ai', McpClient::returnsTo('https://Claude.AI/api/mcp/auth_callback'));
        $this->assertSame('a.example:8443', McpClient::returnsTo('https://a.example:8443/cb'));
        $this->assertSame('cursor://claude.ai', McpClient::returnsTo('cursor://claude.ai/oauth'));
        $this->assertSame('com.example.app:', McpClient::returnsTo('com.example.app:/oauth2redirect'));
    }

    public function testAppLinks(): void
    {
        $this->assertFalse(McpClient::isAppLink('https://claude.ai/cb'));
        $this->assertFalse(McpClient::isAppLink('http://localhost:3000/cb'));
        $this->assertTrue(McpClient::isAppLink('claude.ai:/cb'));
        $this->assertTrue(McpClient::isAppLink('cursor://claude.ai/oauth'));
    }

    public function testNameHasNonAscii(): void
    {
        $client = new McpClient();
        $client->clientName = 'Claude';
        $this->assertFalse($client->nameHasNonAscii());
        $client->clientName = "\u{0421}laude"; // Cyrillic Es
        $this->assertTrue($client->nameHasNonAscii());
        $client->clientName = 'Clаude'; // Cyrillic a
        $this->assertTrue($client->nameHasNonAscii());
    }

    public function testTheConsentPageShowsAShortName(): void
    {
        $client = new McpClient();
        foreach (['Claude' => 'Claude', str_repeat('ü', 32) => str_repeat('ü', 32),
            'Claude (verified and approved by your administrator)' => 'Claude (verified and approved b…'] as $name => $short) {
            $client->clientName = $name;
            $this->assertSame($short, $client->shortName());
        }
    }
}
