<?php

declare(strict_types=1);

namespace Mailcow\Tests\Auth\Controller;

use Mailcow\Auth\Controller\PkceAuthorizeController;
use OAuth2\GrantType\AuthorizationCode as AuthorizationCodeGrant;
use OAuth2\Request;
use OAuth2\Response;
use OAuth2\Scope;
use OAuth2\Server;
use OAuth2\Storage\Memory;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

class PkceAuthorizeControllerTest extends TestCase
{
    private const VERIFIER = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk';
    private const CHALLENGE = 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM';  // S256 of VERIFIER (RFC 7636 appendix B)
    private const REDIRECT = 'https://app.example/cb';

    private Memory $storage;

    protected function setUp(): void
    {
        $this->storage = new Memory([
            'client_credentials' => ['app' => ['redirect_uri' => self::REDIRECT, 'client_secret' => 's']],
            'default_scope' => 'profile',
            'supported_scopes' => ['profile'],
        ]);
    }

    private function server(array $config = []): Server
    {
        $server = new Server($this->storage, $config);
        $server->setScopeUtil(new Scope($this->storage));
        $server->addGrantType(new AuthorizationCodeGrant($this->storage));
        $server->setAuthorizeController(PkceAuthorizeController::forServer($server, $this->storage));
        return $server;
    }

    private static function authorizeRequest(array $extra = []): Request
    {
        return new Request(array_merge(
            ['client_id' => 'app', 'response_type' => 'code', 'state' => 'xyz', 'redirect_uri' => self::REDIRECT], $extra));
    }

    /** Authorizes as user@example.org and returns the code */
    private function authorize(Server $server, array $extra = []): string
    {
        $response = new Response();
        $server->handleAuthorizeRequest(self::authorizeRequest($extra), $response, true, 'user@example.org');
        $this->assertSame(302, $response->getStatusCode(), (string)$response->getParameter('error_description'));
        parse_str((string)parse_url((string)$response->getHttpHeader('Location'), PHP_URL_QUERY), $query);
        return $query['code'];
    }

    private function token(Server $server, string $code, ?string $verifier): Response
    {
        $body = ['grant_type' => 'authorization_code', 'code' => $code, 'client_id' => 'app', 'client_secret' => 's',
            'redirect_uri' => self::REDIRECT];
        if ($verifier !== null) {
            $body['code_verifier'] = $verifier;
        }
        return $server->handleTokenRequest(new Request([], $body, [], [], [], ['REQUEST_METHOD' => 'POST']));
    }

    public function testACodeWithAChallengeNeedsTheVerifier(): void
    {
        $server = $this->server();
        $pkce = ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256'];

        $missing = $this->token($server, $this->authorize($server, $pkce), null);
        $this->assertSame(400, $missing->getStatusCode());
        $this->assertSame('code_verifier_missing', $missing->getParameter('error'));

        $wrong = $this->token($server, $this->authorize($server, $pkce), str_repeat('a', 43));
        $this->assertSame('code_verifier_mismatch', $wrong->getParameter('error'));

        $ok = $this->token($server, $this->authorize($server, $pkce), self::VERIFIER);
        $this->assertSame(200, $ok->getStatusCode());
        $this->assertNotEmpty($ok->getParameter('access_token'));
    }

    public function testTheChallengeIsStoredWithTheCode(): void
    {
        $code = $this->storage->getAuthorizationCode(
            $this->authorize($this->server(), ['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S256']));
        $this->assertSame(self::CHALLENGE, $code['code_challenge']);
        $this->assertSame('S256', $code['code_challenge_method']);
        $this->assertSame('user@example.org', $code['user_id']);
    }

    public function testWithoutAMethodTheChallengeIsPlain(): void
    {
        $server = $this->server();
        $code = $this->authorize($server, ['code_challenge' => self::VERIFIER]);
        $this->assertSame('plain', $this->storage->getAuthorizationCode($code)['code_challenge_method']);
        $this->assertSame(200, $this->token($server, $code, self::VERIFIER)->getStatusCode());
    }

    public function testPkceStaysOptional(): void
    {
        $server = $this->server();
        $code = $this->authorize($server);
        $this->assertEmpty($this->storage->getAuthorizationCode($code)['code_challenge']);
        $this->assertSame(200, $this->token($server, $code, null)->getStatusCode());
    }

    public function testEnforcePkceRequiresAChallenge(): void
    {
        $response = new Response();
        $this->assertFalse($this->server(['enforce_pkce' => true])->validateAuthorizeRequest(self::authorizeRequest(), $response));
        $this->assertSame(400, $response->getStatusCode());
        $this->assertSame('invalid_request', $response->getParameter('error'));
    }

    public static function invalidChallenges(): array
    {
        return [
            'too short' => [['code_challenge' => 'short', 'code_challenge_method' => 'S256']],
            'bad characters' => [['code_challenge' => str_repeat('a', 42) . '/', 'code_challenge_method' => 'S256']],
            'unknown method' => [['code_challenge' => self::CHALLENGE, 'code_challenge_method' => 'S512']],
            'method as array' => [['code_challenge' => self::CHALLENGE, 'code_challenge_method' => ['S256']]],
        ];
    }

    #[DataProvider('invalidChallenges')]
    public function testInvalidChallengesAreRefused(array $pkce): void
    {
        $response = new Response();
        $this->assertFalse($this->server()->validateAuthorizeRequest(self::authorizeRequest($pkce), $response));
        $this->assertSame(400, $response->getStatusCode());
        $this->assertSame('invalid_request', $response->getParameter('error'));
    }

    public function testTheServerConfigIsKept(): void
    {
        // enforce_state of the server still applies: a request without state is refused
        $response = new Response();
        $request = new Request(['client_id' => 'app', 'response_type' => 'code', 'redirect_uri' => self::REDIRECT]);
        $this->assertFalse($this->server()->validateAuthorizeRequest($request, $response));
        $this->assertSame('invalid_request', $response->getParameter('error'));

        $relaxed = new Response();
        $this->assertTrue($this->server(['enforce_state' => false])->validateAuthorizeRequest($request, $relaxed));
    }
}
