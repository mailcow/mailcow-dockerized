<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Controller;

use Mailcow\Mcp\Controller\McpAuthorizeController;
use Mailcow\Mcp\Service\ClientRegistrationService;
use OAuth2\Request;
use OAuth2\Response;
use OAuth2\Scope;
use OAuth2\Server;
use OAuth2\Storage\Memory;
use PHPUnit\Framework\TestCase;

/** PKCE itself is tested in Tests\Auth\Controller\PkceAuthorizeControllerTest; this covers what MCP adds */
class McpAuthorizeControllerTest extends TestCase
{
    private const CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM';

    private McpAuthorizeController $controller;

    protected function setUp(): void
    {
        $storage = new Memory(['client_credentials' => [
            'mcp-abc' => ['redirect_uri' => 'https://claude.ai/cb'],
            'legacy' => ['redirect_uri' => 'https://app.example/cb', 'client_secret' => 's'],
        ], 'default_scope' => 'profile', 'supported_scopes' => ['profile']]);
        $server = new Server($storage);
        $server->setScopeUtil(new Scope($storage));
        $mcp = $this->createMock(ClientRegistrationService::class);
        $mcp->method('isMcpClient')->willReturnCallback(fn(string $id): bool => $id === 'mcp-abc');
        $this->controller = McpAuthorizeController::forMcpServer($server, $storage, $mcp);
    }

    private function validate(string $client, array $pkce = []): Response
    {
        $response = new Response();
        $request = new Request(array_merge(['client_id' => $client, 'response_type' => 'code', 'state' => 'xyz',
            'redirect_uri' => $client === 'mcp-abc' ? 'https://claude.ai/cb' : 'https://app.example/cb'], $pkce));
        $this->controller->validateAuthorizeRequest($request, $response);
        return $response;
    }

    /** Refusals are the authorization error response: a redirect to the client with error=invalid_request */
    private function assertRefused(Response $response): void
    {
        $this->assertSame(302, $response->getStatusCode());
        $this->assertStringStartsWith('https://claude.ai/cb?', (string)$response->getHttpHeader('Location'));
        $this->assertSame('invalid_request', $response->getParameter('error'));
    }

    public function testMcpClientsMustSendS256(): void
    {
        $this->assertRefused($this->validate('mcp-abc'));
        $this->assertRefused($this->validate('mcp-abc', ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'plain']));
        $this->assertRefused($this->validate('mcp-abc', ['code_challenge' => self::CHALLENGE]));
        $this->assertSame(200, $this->validate('mcp-abc', ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256'])->getStatusCode());
    }

    public function testOtherAppsKeepOptionalPkce(): void
    {
        $this->assertSame(200, $this->validate('legacy')->getStatusCode());
        $this->assertSame(200, $this->validate('legacy', ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'plain'])->getStatusCode());
    }
}
