<?php

declare(strict_types=1);

namespace Mailcow\Mcp;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\Context;
use Mailcow\Mcp\Controller\AgentApiController;
use Mailcow\Mcp\Controller\McpClientApiController;
use Mailcow\Mcp\Controller\McpOAuthController;
use Mailcow\Mcp\Controller\McpAuthorizeController;
use Mailcow\Mcp\Repository\AuditRepository;
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Service\AgentService;
use Mailcow\Mcp\Service\ClientRegistrationService;
use Mailcow\Mcp\Service\McpClientService;
use Mailcow\Mcp\Service\MetadataService;
use OAuth2\Server;
use OAuth2\Storage\Pdo as OAuth2Pdo;
use PDO;

/**
 * Composition root of the MCP module: the authorization server side of the MCP server (mcp-mailcow).
 *
 *   McpModule::fromGlobals()->oauth->register($method, $body);                       // oauth/register.php
 *   process_get_return(McpModule::fromGlobals()->api->getClients());                  // json_api.php (admins)
 *   process_get_return(McpModule::fromGlobals()->agentApi->getAgents());              // json_api.php (mailbox user)
 *   $oauth2_server->setAuthorizeController(McpModule::authorizeController(...));      // prerequisites.inc.php
 *
 * $config: enabled (SKIP_MCP is not y), issuer (public base URL), max_clients, allowed_redirect_hosts
 * (MCP_ALLOWED_REDIRECT_HOSTS), remote_ip (for the audit log).
 */
class McpModule
{
    public function __construct(
        public readonly ClientRegistrationService $registration,
        public readonly McpClientService $clients,
        public readonly AgentService $agents,
        public readonly McpOAuthController $oauth,
        public readonly McpClientApiController $api,
        public readonly AgentApiController $agentApi
    ) {
    }

    public static function create(PDO $pdo, Context $context, array $config): self
    {
        $repo = new McpClientRepository($pdo);
        $registration = new ClientRegistrationService($repo, (int)($config['max_clients'] ?? 1000), $config['allowed_redirect_hosts'] ?? null);
        $clients = new McpClientService($repo, $context);
        $agents = new AgentService($repo, new AuditRepository($pdo), $context, $config['remote_ip'] ?? null);
        $oauth = new McpOAuthController($registration, new MetadataService((string)$config['issuer']), (bool)$config['enabled']);
        return new self($registration, $clients, $agents, $oauth, new McpClientApiController($clients, new ApiResponse()),
            new AgentApiController($agents, new ApiResponse()));
    }

    /** Legacy entry point: reads $pdo, $_SESSION and the container environment */
    public static function fromGlobals(?Context $context = null): self
    {
        $config = self::configFromEnv(getenv());
        $config['remote_ip'] = function_exists('get_remote_ip') ? (get_remote_ip(false) ?: null) : null;
        return self::create($GLOBALS['pdo'], $context ?? Context::fromSession($_SESSION ?? []), $config);
    }

    public static function configFromEnv(array $env): array
    {
        return [
            'enabled' => self::isEnabled($env),
            'issuer' => MetadataService::issuerFromEnv($env),
            'max_clients' => 1000,
            'allowed_redirect_hosts' => ClientRegistrationService::allowedRedirectHostsFromEnv($env),
        ];
    }

    /** The MCP server runs unless SKIP_MCP=y (mailcow.conf); unset means skipped, the feature is opt-in */
    public static function isEnabled(array $env): bool
    {
        return !preg_match('/^([yY][eE][sS]|[yY])+$/', (string)($env['SKIP_MCP'] ?? 'y'));
    }

    /**
     * MCP_DENY_IMPERSONATED_CONSENT=y (mailcow.conf, default n): an admin or domain admin logged in as a mailbox
     * may not connect MCP agents to it. Other OAuth2 apps are not affected.
     */
    public static function denyImpersonatedConsent(array $env): bool
    {
        return (bool)preg_match('/^(y|yes)$/i', trim((string)($env['MCP_DENY_IMPERSONATED_CONSENT'] ?? 'n')));
    }

    /** The session belongs to an admin or domain admin logged in as a mailbox ("dual login") */
    public static function isImpersonated(array $session): bool
    {
        return !empty($session['dual-login']['username']);
    }

    /** The consent page refuses to connect the client: an MCP client, an impersonated mailbox and the option is on */
    public static function impersonatedConsentDenied(array $env, array $session, bool $isMcpClient): bool
    {
        return $isMcpClient && self::denyImpersonatedConsent($env) && self::isImpersonated($session);
    }

    /** The authorize controller of the mailcow OAuth2 server: PKCE, required (S256) for MCP clients */
    public static function authorizeController(Server $server, OAuth2Pdo $storage, PDO $pdo): McpAuthorizeController
    {
        return McpAuthorizeController::forMcpServer($server, $storage, new ClientRegistrationService(new McpClientRepository($pdo)));
    }
}
