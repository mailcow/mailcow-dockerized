<?php

declare(strict_types=1);

namespace Mailcow\Auth\Controller;

use OAuth2\GrantType\AuthorizationCode;
use OAuth2\RequestInterface;
use OAuth2\ResponseInterface;

/**
 * Authorization code grant of the mailcow OAuth2 server, the token endpoint side of PkceAuthorizeController.
 *
 * The parent checks the code_verifier against the challenge stored with the code. It ignores a code_verifier when
 * the code has no challenge, which allows a PKCE downgrade (RFC 9700 4.8.2): an attacker removes code_challenge from
 * the authorization request, or injects a code issued without one, and the client's verifier is accepted anyway.
 * A token request with a code_verifier for a code without a challenge is therefore refused.
 */
class PkceAuthorizationCodeGrant extends AuthorizationCode
{
    public function validateRequest(RequestInterface $request, ResponseInterface $response)
    {
        if (!parent::validateRequest($request, $response)) {
            return false;
        }
        if (empty($this->authCode['code_challenge']) && $request->request('code_verifier') !== null) {
            $response->setError(400, 'invalid_grant', 'The authorization code was issued without a PKCE code challenge');
            return false;
        }
        return true;
    }
}
