<?php

declare(strict_types=1);

namespace Mailcow\Auth\Controller;

use OAuth2\Controller\AuthorizeController;
use OAuth2\RequestInterface;
use OAuth2\ResponseInterface;
use OAuth2\ResponseType\AuthorizationCode;
use OAuth2\Server;
use OAuth2\Storage\AuthorizationCodeInterface;
use OAuth2\Storage\ClientInterface;

/**
 * Authorize controller of the mailcow OAuth2 server with PKCE (RFC 7636).
 *
 * The AuthorizeController of bshaffer/oauth2-server-php never reads code_challenge, so the authorization code was
 * stored without it and the token endpoint, which checks the code_verifier only when the code has a challenge,
 * accepted the code without a verifier: a client that sent a challenge was not protected by it. This controller
 * validates the challenge and stores it with the code; PkceAuthorizationCodeGrant is the token endpoint side.
 *
 * PKCE stays optional (unless the server config sets enforce_pkce), so existing OAuth2 apps keep working.
 * Subclasses can require it, or restrict the methods, per client.
 */
class PkceAuthorizeController extends AuthorizeController
{
    private ?string $codeChallenge = null;
    private ?string $codeChallengeMethod = null;

    /** Replaces the default authorize controller of $server, with the same response types and config */
    public static function forServer(Server $server, AuthorizationCodeInterface&ClientInterface $storage): static
    {
        return new static($storage, static::responseTypesOf($server, $storage), static::configOf($server), $server->getScopeUtil());
    }

    /** The response types OAuth2\Server gives its default authorize controller (code only, no implicit grant) */
    protected static function responseTypesOf(Server $server, AuthorizationCodeInterface $storage): array
    {
        return ['code' => new AuthorizationCode($storage, [
            'enforce_redirect' => (bool)$server->getConfig('enforce_redirect', false),
            'auth_code_lifetime' => (int)$server->getConfig('auth_code_lifetime', 30),
        ])];
    }

    protected static function configOf(Server $server): array
    {
        $config = [];
        foreach (['allow_implicit', 'enforce_state', 'require_exact_redirect_uri', 'enforce_pkce'] as $key) {
            if ($server->getConfig($key) !== null) {
                $config[$key] = $server->getConfig($key);
            }
        }
        return $config;
    }

    public function validateAuthorizeRequest(RequestInterface $request, ResponseInterface $response)
    {
        $this->codeChallenge = null;
        $this->codeChallengeMethod = null;
        if (!parent::validateAuthorizeRequest($request, $response)) {
            return false;
        }
        $clientId = (string)$this->getClientId();
        $challenge = $request->query('code_challenge', $request->request('code_challenge'));
        $method = $request->query('code_challenge_method', $request->request('code_challenge_method'));

        if ($challenge === null || $challenge === '') {
            return $this->pkceRequired($clientId) ? $this->refuse($response, 'This client must send a PKCE code challenge') : true;
        }
        // RFC 7636 4.2: 43-128 unreserved characters (\z: a trailing newline does not count as the end)
        if (!is_string($challenge) || preg_match('/^[A-Za-z0-9\-._~]{43,128}\z/', $challenge) !== 1) {
            return $this->refuse($response, 'The PKCE code challenge is invalid');
        }
        // RFC 7636 4.3: without a method the challenge is "plain"
        $method = ($method === null || $method === '') ? 'plain' : $method;
        if (!in_array($method, $this->challengeMethods($clientId), true)) {
            return $this->refuse($response, 'Unsupported PKCE code challenge method');
        }
        $this->codeChallenge = $challenge;
        $this->codeChallengeMethod = $method;
        return true;
    }

    /**
     * The authorization error response (RFC 7636 4.4.1): a redirect to the client with error=invalid_request. The
     * parent has validated the client and its redirect URI; without a supplied one, the client has exactly one.
     */
    private function refuse(ResponseInterface $response, string $description): bool
    {
        $redirectUri = $this->getRedirectUri();
        if (empty($redirectUri)) {
            $redirectUri = $this->clientStorage->getClientDetails($this->getClientId())['redirect_uri'];
        }
        $response->setRedirect($this->config['redirect_status_code'], $redirectUri, $this->getState(), 'invalid_request', $description);
        return false;
    }

    /** Whether the client must send a code challenge */
    protected function pkceRequired(string $clientId): bool
    {
        return (bool)$this->config['enforce_pkce'];
    }

    /** The code challenge methods the client may use (the token endpoint supports both) */
    protected function challengeMethods(string $clientId): array
    {
        return ['S256', 'plain'];
    }

    protected function buildAuthorizeParameters($request, $response, $user_id)
    {
        $params = parent::buildAuthorizeParameters($request, $response, $user_id);
        $params['code_challenge'] = $this->codeChallenge;
        $params['code_challenge_method'] = $this->codeChallengeMethod;
        return $params;
    }
}
