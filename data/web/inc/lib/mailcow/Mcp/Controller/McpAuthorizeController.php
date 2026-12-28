<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Auth\Controller\PkceAuthorizeController;
use Mailcow\Mcp\Repository\McpClientRepository;
use OAuth2\RequestInterface;
use OAuth2\ResponseInterface;
use OAuth2\ScopeInterface;
use OAuth2\Server;
use OAuth2\Storage\AuthorizationCodeInterface;
use OAuth2\Storage\ClientInterface;

/**
 * The authorize controller of the mailcow OAuth2 server when the MCP server is enabled: clients of the MCP server
 * must send an S256 code challenge, as the MCP authorization spec requires. Other OAuth2 apps are unchanged.
 */
class McpAuthorizeController extends PkceAuthorizeController
{
    private const PARAMETERS = ['client_id', 'client_secret', 'code', 'code_challenge', 'code_challenge_method', 'code_verifier',
        'grant_type', 'password', 'redirect_uri', 'refresh_token', 'response_type', 'scope', 'state', 'username'];

    public function __construct(ClientInterface $clientStorage, array $responseTypes, array $config, ScopeInterface $scopeUtil,
        private McpClientRepository $mcpClients)
    {
        parent::__construct($clientStorage, $responseTypes, $config, $scopeUtil);
    }

    public static function forMcpServer(Server $server, AuthorizationCodeInterface&ClientInterface $storage,
        McpClientRepository $mcpClients): self
    {
        return new self($storage, self::responseTypesOf($server, $storage), self::configOf($server), $server->getScopeUtil(), $mcpClients);
    }

    /**
     * An invalid request of an MCP client ends here, not with a redirect to the client: anyone can register one, and
     * nobody has permitted it yet, so /oauth/authorize would send users on to any address (RFC 9700 4.11.2).
     */
    public function validateAuthorizeRequest(RequestInterface $request, ResponseInterface $response)
    {
        if (parent::validateAuthorizeRequest($request, $response)) {
            return true;
        }
        $clientId = $request->query('client_id', $request->request('client_id'));
        if ($response->getHttpHeader('Location') !== null && $this->mcpClients->isMcpClient((string)$clientId)) {
            $response->setHttpHeaders(['Cache-Control' => 'no-store']);
            $response->setStatusCode(400);
        }
        return false;
    }

    /** A parameter of the OAuth2 endpoints is no text (redirect_uri[]=..., a JSON number): the library fails on it */
    public static function hasMalformedParameters(RequestInterface $request): bool
    {
        foreach (self::PARAMETERS as $name) {
            foreach ([$request->query($name), $request->request($name)] as $value) {
                if ($value !== null && !is_string($value)) {
                    return true;
                }
            }
        }
        return false;
    }

    /** Where this (validated) request returns to; without a redirect_uri parameter the client has exactly one */
    public function effectiveRedirectUri(): string
    {
        return (string)($this->getRedirectUri() ?: ($this->clientStorage->getClientDetails($this->getClientId())['redirect_uri'] ?? ''));
    }

    /**
     * The library rebuilds the redirect URI as scheme://..., which breaks the URIs of native apps that have no
     * authority (RFC 8252 7.1): com.example.app:/callback became com.example.app:///callback.
     */
    public function handleAuthorizeRequest(RequestInterface $request, ResponseInterface $response, $is_authorized, $user_id = null)
    {
        parent::handleAuthorizeRequest($request, $response, $is_authorized, $user_id);
        $location = (string)$response->getHttpHeader('Location');
        $redirectUri = $this->effectiveRedirectUri();
        if ($location !== '' && $redirectUri !== '' && !preg_match('#^[^:]+://#', $redirectUri)) {
            $response->setHttpHeader('Location', preg_replace('#^([^:/?]+:)//#', '$1', $location));
        }
    }

    protected function pkceRequired(string $clientId): bool
    {
        return $this->mcpClients->isMcpClient($clientId) || parent::pkceRequired($clientId);
    }

    protected function challengeMethods(string $clientId): array
    {
        return $this->mcpClients->isMcpClient($clientId) ? ['S256'] : parent::challengeMethods($clientId);
    }
}
