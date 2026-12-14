<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Controller;

use Mailcow\Mcp\Controller\McpOAuthController;
use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\RegistrationError;
use Mailcow\Mcp\Service\ClientRegistrationService;
use Mailcow\Mcp\Service\MetadataService;
use PHPUnit\Framework\TestCase;

class McpOAuthControllerTest extends TestCase
{
    public function testDisabledAnswers404(): void
    {
        $registration = $this->createMock(ClientRegistrationService::class);
        $registration->expects($this->never())->method('register');
        $controller = new McpOAuthController($registration, new MetadataService('https://m.example'), false);
        $this->assertSame(404, $controller->metadata()[0]);
        $this->assertSame(404, $controller->register('POST', '{}')[0]);
    }

    public function testRegister(): void
    {
        $client = McpClient::fromRow(['client_id' => 'mcp-abc', 'client_name' => 'Claude', 'redirect_uri' => 'https://claude.ai/cb',
            'token_endpoint_auth_method' => 'none']);
        $registration = $this->createMock(ClientRegistrationService::class);
        $registration->method('register')->willReturnCallback(fn(array $m): McpClient =>
            ($m['client_name'] ?? '') === 'bad' ? throw new RegistrationError('invalid_client_metadata', 'nope') : $client);
        $controller = new McpOAuthController($registration, new MetadataService('https://m.example'), true);

        [$status, $body] = $controller->register('POST', '{"client_name":"Claude","redirect_uris":["https://claude.ai/cb"]}');
        $this->assertSame(201, $status);
        $this->assertSame('mcp-abc', $body['client_id']);

        $this->assertSame([400, ['error' => 'invalid_client_metadata', 'error_description' => 'nope']],
            $controller->register('POST', '{"client_name":"bad"}'));
        $this->assertSame(400, $controller->register('POST', 'not json')[0]);
        $this->assertSame(400, $controller->register('POST', '[1,2]')[0]);
        $this->assertSame(405, $controller->register('GET', '')[0]);
        $this->assertSame(200, $controller->metadata()[0]);
    }
}
