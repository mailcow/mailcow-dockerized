<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Service;

use Mailcow\Mcp\Model\McpClient;
use Mailcow\Mcp\RegistrationError;
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Service\ClientRegistrationService;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class ClientRegistrationServiceTest extends TestCase
{
    private McpClientRepository&MockObject $repo;

    protected function setUp(): void
    {
        $this->repo = $this->createMock(McpClientRepository::class);
    }

    private function service(int $max = 1000): ClientRegistrationService
    {
        return new ClientRegistrationService($this->repo, $max);
    }

    private function expectRegistrationError(string $error, array $metadata): void
    {
        $this->repo->expects($this->never())->method('insert');
        try {
            $this->service()->register($metadata);
            $this->fail("RegistrationError $error expected");
        } catch (RegistrationError $e) {
            $this->assertSame($error, $e->error);
        }
    }

    public function testRegistersAPublicClientLikeClaude(): void
    {
        $stored = null;
        $this->repo->expects($this->once())->method('deleteUnused')->with(ClientRegistrationService::UNUSED_HOURS);
        $this->repo->method('count')->willReturn(3);
        $this->repo->expects($this->once())->method('insert')->willReturnCallback(function (McpClient $c) use (&$stored): void {
            $stored = $c;
        });

        $client = $this->service()->register([
            'client_name' => 'Claude',
            'redirect_uris' => ['https://claude.ai/api/mcp/auth_callback'],
            'grant_types' => ['authorization_code', 'refresh_token'],
            'response_types' => ['code'],
            'token_endpoint_auth_method' => 'none',
            'scope' => 'profile',
        ]);

        $this->assertSame($client, $stored);
        $this->assertMatchesRegularExpression('/^mcp-[0-9a-f]{24}$/', $client->clientId);
        $this->assertNull($client->clientSecret);
        $this->assertTrue($client->isPublic());
        $this->assertSame('Claude', $client->clientName);
        $response = $client->toRegistrationResponse(1700000000);
        $this->assertSame('none', $response['token_endpoint_auth_method']);
        $this->assertArrayNotHasKey('client_secret', $response);
        $this->assertSame(['https://claude.ai/api/mcp/auth_callback'], $response['redirect_uris']);
    }

    public function testConfidentialClientGetsASecretOnlyInTheRegistrationResponse(): void
    {
        $this->repo->method('count')->willReturn(0);
        $client = $this->service()->register(['redirect_uris' => ['http://127.0.0.1:33418/callback']]);

        $this->assertSame(McpClient::AUTH_BASIC, $client->tokenEndpointAuthMethod);
        $this->assertMatchesRegularExpression('/^[0-9a-f]{48}$/', (string)$client->clientSecret);
        $this->assertSame('MCP client', $client->clientName);
        $this->assertSame($client->clientSecret, $client->toRegistrationResponse(1)['client_secret']);
        $this->assertSame(0, $client->toRegistrationResponse(1)['client_secret_expires_at']);
        $this->assertArrayNotHasKey('client_secret', $client->toArray());
    }

    public function testCleansTheNameAndIgnoresAClientUriWithoutHttp(): void
    {
        $this->repo->method('count')->willReturn(0);
        $client = $this->service()->register(['redirect_uris' => ['https://a.example/cb'],
            'client_name' => "  Evil\nAgent\x07 ", 'client_uri' => 'javascript:alert(1)']);
        $this->assertSame('Evil Agent', $client->clientName);
        $this->assertNull($client->clientUri);
    }

    public static function invalidRedirects(): array
    {
        return [
            'missing' => [null],
            'empty list' => [[]],
            'not a list' => [['a' => 'https://a.example/cb']],
            'string' => ['https://a.example/cb'],
            'plain http' => [['http://evil.example/cb']],
            'javascript' => [['javascript:alert(1)']],
            'data' => [['data:text/html,x']],
            'fragment' => [['https://a.example/cb#x']],
            'whitespace' => [['https://a.example/c b']],
            'relative' => [['/cb']],
            'userinfo' => [['https://user:pass@a.example/cb']],
            'no host' => [['https:///cb']],
            'too many' => [array_fill(0, 11, 'https://a.example/cb')],
            'not a string' => [[42]],
        ];
    }

    #[DataProvider('invalidRedirects')]
    public function testRejectsRedirectUris(mixed $uris): void
    {
        $this->expectRegistrationError('invalid_redirect_uri', ['redirect_uris' => $uris]);
    }

    public static function validRedirects(): array
    {
        return [
            ['https://claude.ai/api/mcp/auth_callback'],
            ['http://localhost:8080/callback'],
            ['http://127.0.0.1/cb'],
            ['http://[::1]:5000/cb'],
            ['cursor://anysphere.cursor-retrieval/oauth/callback'],
            ['com.example.app:/oauth2redirect'],
        ];
    }

    #[DataProvider('validRedirects')]
    public function testAcceptsRedirectUri(string $uri): void
    {
        $this->assertTrue(ClientRegistrationService::isValidRedirectUri($uri));
    }

    public static function invalidMetadata(): array
    {
        return [
            'implicit grant' => [['grant_types' => ['implicit']]],
            'password grant' => [['grant_types' => ['authorization_code', 'password']]],
            'refresh only' => [['grant_types' => ['refresh_token']]],
            'nested grant types' => [['grant_types' => [['authorization_code']]]],
            'token response' => [['response_types' => ['token']]],
            'private_key_jwt' => [['token_endpoint_auth_method' => 'private_key_jwt']],
        ];
    }

    #[DataProvider('invalidMetadata')]
    public function testRejectsMetadata(array $metadata): void
    {
        $this->expectRegistrationError('invalid_client_metadata', $metadata + ['redirect_uris' => ['https://a.example/cb']]);
    }

    public function testRefusesNewClientsAboveTheLimit(): void
    {
        $this->repo->method('count')->willReturn(5);
        $this->repo->expects($this->never())->method('insert');
        $this->expectException(RegistrationError::class);
        $this->service(5)->register(['redirect_uris' => ['https://a.example/cb']]);
    }
}
