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
 *
 * The parent answers PKCE errors with codes of its own, which clients do not know: they become the standard ones.
 */
class PkceAuthorizationCodeGrant extends AuthorizationCode
{
    /** RFC 7636 4.6: a verifier that does not match; RFC 6749 5.2: a missing or malformed parameter */
    private const ERRORS = [
        'code_verifier_mismatch' => 'invalid_grant',
        'code_verifier_missing' => 'invalid_request',
        'code_verifier_invalid' => 'invalid_request',
    ];

    public function validateRequest(RequestInterface $request, ResponseInterface $response)
    {
        // code_verifier[]=... is an array, which the parent would pass to preg_match()
        $verifier = $request->request('code_verifier');
        if ($verifier !== null && !is_string($verifier)) {
            $response->setError(400, 'invalid_request', 'The PKCE code verifier parameter is invalid.');
            return false;
        }
        if (!parent::validateRequest($request, $response)) {
            $error = self::ERRORS[$response->getParameter('error')] ?? null;
            if ($error !== null) {
                $response->setError(400, $error, $response->getParameter('error_description'));
            }
            return false;
        }
        if (empty($this->authCode['code_challenge']) && $verifier !== null) {
            $response->setError(400, 'invalid_grant', 'The authorization code was issued without a PKCE code challenge');
            return false;
        }
        return true;
    }
}
