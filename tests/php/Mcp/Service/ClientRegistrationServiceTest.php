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

    private function service(int $max = 1000, ?array $allowed = null): ClientRegistrationService
    {
        return new ClientRegistrationService($this->repo, $max, $allowed);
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
        $this->repo->method('countUnused')->willReturn(3);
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
        $this->repo->method('countUnused')->willReturn(0);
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
        $this->repo->method('countUnused')->willReturn(0);
        $client = $this->service()->register(['redirect_uris' => ['https://a.example/cb'],
            'client_name' => "  Evil\nAgent\x07 \u{202E}lla\u{200B} ", 'client_uri' => 'javascript:alert(1)']);
        $this->assertSame('Evil Agent lla', $client->clientName);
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
            'html in the path' => [['https://x.example/<img/src="x"/onerror=alert(1)>']],
            'quote' => [['https://x.example/cb"onmouseover=x']],
            'backslash host' => [['https://claude.ai\\@evil.example/cb']],
            'backtick' => [['https://x.example/`cb`']],
            'unicode host' => [['https://сlaude.ai/cb']],
            'percent in host' => [['https://claude%2eai/cb']],
            'host with underscore' => [['https://a_b.example/cb']],
            'bad percent escape' => [['https://a.example/%zz']],
            'userinfo on a private scheme' => [['cursor://claude.ai@evil/cb']],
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
            ['https://a.example:8443/cb?x=1&y=%20'],
            ['https://[2001:db8::1]/cb'],
            ['https://192.0.2.1/cb'],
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

    public function testRefusesTooManyUnusedClientsFromOneNetwork(): void
    {
        $this->repo->method('countUnused')->willReturn(0);
        $this->repo->expects($this->once())->method('countUnusedFrom')->with('2001:db8:1:2::/64')
            ->willReturn(ClientRegistrationService::MAX_UNUSED_PER_NETWORK);
        $this->repo->expects($this->never())->method('insert');
        $this->expectException(RegistrationError::class);
        $this->service()->register(['redirect_uris' => ['https://a.example/cb']], '2001:db8:1:2:aaaa::7');
    }

    public function testStoresTheNetworkOfTheClient(): void
    {
        $this->repo->method('countUnused')->willReturn(0);
        $this->repo->method('countUnusedFrom')->willReturn(ClientRegistrationService::MAX_UNUSED_PER_NETWORK - 1);
        $this->repo->expects($this->once())->method('insert')->with($this->isInstanceOf(McpClient::class), '192.0.2.7', '192.0.2.0/24');
        $this->service()->register(['redirect_uris' => ['https://a.example/cb']], '192.0.2.7');
    }

    public static function networks(): array
    {
        return [
            ['192.0.2.7', '192.0.2.7'],
            ['::ffff:192.0.2.7', '192.0.2.7'],
            ['2001:db8:1:2:3:4:5:6', '2001:db8:1:2::/64'],
            ['not an ip', null],
            [null, null],
        ];
    }

    #[DataProvider('networks')]
    public function testNetwork(?string $ip, ?string $expected): void
    {
        $this->assertSame($expected, ClientRegistrationService::network($ip));
    }

    public function testRefusesNewClientsAboveTheLimit(): void
    {
        $this->repo->method('countUnused')->willReturn(5);
        $this->repo->expects($this->never())->method('insert');
        $this->expectException(RegistrationError::class);
        $this->service(5)->register(['redirect_uris' => ['https://a.example/cb']]);
    }

    public function testRefusesTooManyUnusedClientsFromOneBlock(): void
    {
        $this->repo->method('countUnused')->willReturn(0);
        $this->repo->method('countUnusedFrom')->willReturn(0);
        $this->repo->expects($this->once())->method('countUnusedFromBlock')->with('2001:db8:1::/48')
            ->willReturn(ClientRegistrationService::MAX_UNUSED_PER_BLOCK);
        $this->repo->expects($this->never())->method('insert');
        $this->expectException(RegistrationError::class);
        $this->service()->register(['redirect_uris' => ['https://a.example/cb']], '2001:db8:1:ffff::7');
    }

    public function testTheLimitCountsOnlyUnusedClients(): void
    {
        $this->repo->method('countUnused')->willReturn(4);
        $this->repo->expects($this->once())->method('insert');
        $this->service(5)->register(['redirect_uris' => ['https://a.example/cb']]);
    }

    public function testAnAdminsClientHasASecretAndStays(): void
    {
        $this->repo->expects($this->never())->method('countUnused');
        $this->repo->expects($this->once())->method('insert')->with($this->callback(fn(McpClient $c): bool => $c->permanent), null, null);
        $client = $this->service()->addPermanent('Gemini', ['https://vertexaisearch.cloud.google.com/oauth-redirect']);
        $this->assertSame('Gemini', $client->clientName);
        $this->assertMatchesRegularExpression('/^[0-9a-f]{48}$/', (string)$client->clientSecret);
    }

    public function testASelfRegisteredClientIsNotPermanentYet(): void
    {
        $this->repo->expects($this->once())->method('insert')->with($this->callback(fn(McpClient $c): bool => !$c->permanent));
        $this->service()->register(['redirect_uris' => ['https://a.example/cb']]);
    }

    public static function blocks(): array
    {
        return [
            ['192.0.2.7', '192.0.2.0/24'],
            ['::ffff:198.51.100.200', '198.51.100.0/24'],
            ['2001:db8:1:2:3:4:5:6', '2001:db8:1::/48'],
            ['2001:db8:abcd:ffff::1', '2001:db8:abcd::/48'],
            ['not an ip', null],
            [null, null],
        ];
    }

    #[DataProvider('blocks')]
    public function testBlock(?string $ip, ?string $expected): void
    {
        $this->assertSame($expected, ClientRegistrationService::block($ip));
    }

    public static function allowLists(): array
    {
        return [
            'unset' => [[], null],
            'empty' => [['MCP_ALLOWED_REDIRECT_HOSTS' => ' '], null],
            'list' => [['MCP_ALLOWED_REDIRECT_HOSTS' => 'Claude.ai, https://chatgpt.com/;localhost  cursor://anysphere.cursor-retrieval'],
                ['claude.ai', 'chatgpt.com', 'localhost', 'cursor://anysphere.cursor-retrieval']],
            'duplicates' => [['MCP_ALLOWED_REDIRECT_HOSTS' => 'claude.ai,claude.ai'], ['claude.ai']],
        ];
    }

    #[DataProvider('allowLists')]
    public function testAllowedRedirectHostsFromEnv(array $env, ?array $expected): void
    {
        $this->assertSame($expected, ClientRegistrationService::allowedRedirectHostsFromEnv($env));
    }

    public static function allowedRedirects(): array
    {
        $list = ['claude.ai', 'a.example:8443', 'localhost', 'cursor://anysphere.cursor-retrieval'];
        return [
            'no list' => ['https://evil.example/cb', null, true],
            'host' => ['https://claude.ai/api/mcp/auth_callback', $list, true],
            'other host' => ['https://claude.ai.evil.example/cb', $list, false],
            'subdomain' => ['https://evil.claude.ai/cb', $list, false],
            'port' => ['https://a.example:8443/cb', $list, true],
            'other port' => ['https://a.example/cb', $list, false],
            'same host, other scheme' => ['cursor://claude.ai/cb', $list, false],
            'private scheme' => ['cursor://anysphere.cursor-retrieval/oauth/callback', $list, true],
            'loopback any port' => ['http://127.0.0.1:33418/cb', $list, true],
            'localhost' => ['http://localhost:8080/cb', $list, true],
            'ipv6 loopback' => ['http://[::1]:5000/cb', $list, true],
            'loopback without localhost' => ['http://127.0.0.1:33418/cb', ['claude.ai'], false],
            'https to localhost is not loopback http' => ['https://127.0.0.1/cb', $list, false],
            'https://localhost is not loopback http' => ['https://localhost/cb', $list, false],
            'https://localhost with a port' => ['https://localhost:8443/cb', $list, false],
            'https://localhost:8443 when listed' => ['https://localhost:8443/cb', ['localhost:8443'], true],
        ];
    }

    #[DataProvider('allowedRedirects')]
    public function testIsAllowedRedirect(string $uri, ?array $allowed, bool $expected): void
    {
        $this->assertSame($expected, ClientRegistrationService::isAllowedRedirect($uri, $allowed));
    }

    public function testRegistrationRefusesRedirectsOutsideTheAllowList(): void
    {
        $this->repo->expects($this->never())->method('insert');
        try {
            $this->service(1000, ['claude.ai'])->register(
                ['redirect_uris' => ['https://claude.ai/api/mcp/auth_callback', 'https://evil.example/cb']]);
            $this->fail('RegistrationError expected');
        } catch (RegistrationError $e) {
            $this->assertSame('invalid_redirect_uri', $e->error);
            $this->assertStringContainsString('claude.ai', $e->getMessage() . $e->description);
        }
    }

    public function testRegistrationAcceptsRedirectsOnTheAllowList(): void
    {
        $this->repo->method('countUnused')->willReturn(0);
        $this->repo->expects($this->once())->method('insert');
        $this->service(1000, ['claude.ai'])->register(['redirect_uris' => ['https://claude.ai/api/mcp/auth_callback']]);
    }

    public function testRedirectsAllowedChecksEveryUriOfAClient(): void
    {
        $client = new McpClient();
        $client->redirectUris = ['https://claude.ai/cb', 'https://evil.example/cb'];
        $this->assertTrue($this->service()->redirectsAllowed($client));
        $this->assertFalse($this->service(1000, ['claude.ai'])->redirectsAllowed($client));
        $client->redirectUris = ['https://claude.ai/cb'];
        $this->assertTrue($this->service(1000, ['claude.ai'])->redirectsAllowed($client));
    }
}
