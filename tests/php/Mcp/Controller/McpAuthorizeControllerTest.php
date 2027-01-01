<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Controller;

use Mailcow\Mcp\Controller\McpAuthorizeController;
use Mailcow\Mcp\Repository\McpClientRepository;
use OAuth2\Request;
use OAuth2\Response;
use OAuth2\Scope;
use OAuth2\Server;
use OAuth2\Storage\Memory;
use PHPUnit\Framework\Attributes\DataProvider;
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
            'mcp-many' => ['redirect_uri' => 'https://claude.ai/cb https://other.example/cb com.example.app:/oauth2redirect http://localhost:3000/cb'],
            'legacy' => ['redirect_uri' => 'https://app.example/cb', 'client_secret' => 's'],
        ], 'default_scope' => 'profile', 'supported_scopes' => ['profile']]);
        $server = new Server($storage);
        $server->setScopeUtil(new Scope($storage));
        $mcp = $this->createMock(McpClientRepository::class);
        $mcp->method('isMcpClient')->willReturnCallback(fn(string $id): bool => str_starts_with($id, 'mcp-'));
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

    /** No redirect: anyone can register an MCP client, and the user has not permitted it yet (RFC 9700 4.11.2) */
    private function assertRefused(Response $response, string $error = 'invalid_request'): void
    {
        $this->assertSame(400, $response->getStatusCode());
        $this->assertNull($response->getHttpHeader('Location'));
        $this->assertSame($error, $response->getParameter('error'));
        $this->assertNotEmpty($response->getParameter('error_description'));
    }

    public function testNoInvalidRequestOfAnMcpClientRedirects(): void
    {
        $pkce = ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256'];
        $this->assertRefused($this->validate('mcp-abc', ['response_type' => 'nonsense'] + $pkce));
        $this->assertRefused($this->validate('mcp-abc', ['response_type' => 'token'] + $pkce), 'unsupported_response_type');
        $this->assertRefused($this->validate('mcp-abc', ['scope' => 'admin'] + $pkce), 'invalid_scope');
        $this->assertRefused($this->validate('mcp-abc', ['code_challenge' => 'short', 'code_challenge_method' => 'S256']));
    }

    public function testOtherAppsStillGetTheirErrors(): void
    {
        $response = $this->validate('legacy', ['scope' => 'admin']);
        $this->assertSame(302, $response->getStatusCode());
        $this->assertStringStartsWith('https://app.example/cb?', (string)$response->getHttpHeader('Location'));
    }

    public function testMcpClientsMustSendS256(): void
    {
        $this->assertRefused($this->validate('mcp-abc'));
        $this->assertRefused($this->validate('mcp-abc', ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'plain']));
        $this->assertRefused($this->validate('mcp-abc', ['code_challenge' => self::CHALLENGE]));
        $this->assertSame(200, $this->validate('mcp-abc', ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256'])->getStatusCode());
    }

    #[DataProvider('redirectUris')]
    public function testReturnsToTheRequestedAddressUnchanged(string $uri): void
    {
        $request = new Request(['client_id' => 'mcp-many', 'response_type' => 'code', 'state' => 'xyz', 'redirect_uri' => $uri,
            'code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256']);
        foreach ([true, false] as $permitted) {
            $response = new Response();
            $this->controller->handleAuthorizeRequest($request, $response, $permitted, 'user@example.org');
            $this->assertSame($uri, $this->controller->effectiveRedirectUri());
            $location = (string)$response->getHttpHeader('Location');
            $this->assertStringStartsWith($uri . ($permitted ? '?code=' : '?'), $location);
            parse_str((string)substr($location, strlen($uri) + 1), $query);
            $this->assertSame('xyz', $query['state']);
            $this->assertSame($permitted ? null : 'access_denied', $query['error'] ?? null);
        }
    }

    public static function redirectUris(): array
    {
        return [['https://claude.ai/cb'], ['https://other.example/cb'], ['com.example.app:/oauth2redirect'], ['http://localhost:3000/cb']];
    }

    public function testWithoutARedirectUriTheOnlyRegisteredOneCounts(): void
    {
        $this->controller->validateAuthorizeRequest(new Request(['client_id' => 'mcp-abc', 'response_type' => 'code', 'state' => 'xyz',
            'code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256']), new Response());
        $this->assertSame('https://claude.ai/cb', $this->controller->effectiveRedirectUri());
    }

    public function testInvalidRequestsAreNotRedirected(): void
    {
        foreach (['https://evil.example/cb', 'com.evil.app:/x'] as $uri) {
            $response = new Response();
            $this->controller->handleAuthorizeRequest(new Request(['client_id' => 'mcp-many', 'response_type' => 'code', 'state' => 'xyz',
                'redirect_uri' => $uri]), $response, true, 'user@example.org');
            $this->assertSame(400, $response->getStatusCode());
            $this->assertNull($response->getHttpHeader('Location'));
        }
    }

    public function testParametersMustBeText(): void
    {
        $this->assertFalse(McpAuthorizeController::hasMalformedParameters(new Request(['client_id' => 'legacy', 'other' => ['x']],
            ['grant_type' => 'refresh_token', 'client_secret' => null, 'expires' => 1])));
        foreach (['redirect_uri', 'response_type', 'scope', 'state', 'code_challenge'] as $name) {
            $this->assertTrue(McpAuthorizeController::hasMalformedParameters(new Request([$name => ['x']])), $name);
        }
        foreach (['grant_type', 'client_id', 'client_secret', 'code', 'code_verifier', 'refresh_token'] as $name) {
            $this->assertTrue(McpAuthorizeController::hasMalformedParameters(new Request([], [$name => ['x']])), $name);
            $this->assertTrue(McpAuthorizeController::hasMalformedParameters(new Request([], [$name => 1])), $name);
        }
    }

    public function testOtherAppsKeepOptionalPkce(): void
    {
        $this->assertSame(200, $this->validate('legacy')->getStatusCode());
        $this->assertSame(200, $this->validate('legacy', ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'plain'])->getStatusCode());
    }
}
