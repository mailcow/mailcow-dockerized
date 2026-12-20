<?php

declare(strict_types=1);

namespace Mailcow\Mcp;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\Context;
use Mailcow\Dovecot\Service\DovecotService;
use Mailcow\Mcp\Controller\AgentApiController;
use Mailcow\Mcp\Controller\InternalApiController;
use Mailcow\Mcp\Controller\McpClientApiController;
use Mailcow\Mcp\Controller\McpOAuthController;
use Mailcow\Mcp\Controller\McpAuthorizeController;
use Mailcow\Mcp\Repository\AuditRepository;
use Mailcow\Mcp\Repository\GrantRepository;
use Mailcow\Mcp\Repository\MailLoginStore;
use Mailcow\Mcp\Repository\McpClientRepository;
use Mailcow\Mcp\Repository\TokenRepository;
use Mailcow\Mcp\Service\AgentService;
use Mailcow\Mcp\Service\ClientRegistrationService;
use Mailcow\Mcp\Service\McpClientService;
use Mailcow\Mcp\Service\MetadataService;
use Mailcow\Mcp\Service\TokenService;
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
 *   McpModule::tokenService($pdo, getenv(), $redis)->mailLogin(...);                 // mailcowauth.php
 *   McpModule::internalApi($pdo, getenv(), $redis)->handle($body);                   // mcp-internal/index.php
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
        $dovecot = new DovecotService();
        $clients = new McpClientService($repo, $context, $dovecot);
        $agents = new AgentService($repo, new AuditRepository($pdo), $context, $config['remote_ip'] ?? null, new GrantRepository($pdo),
            $dovecot);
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

    /**
     * The fixed address of nginx on the mailcow network (docker-compose.yml). mcp-mailcow is not on that network:
     * nginx forwards its IMAP and SMTP connections, so Dovecot and Postfix see this address. Only from this address
     * does mailcowauth.php accept MCP mail logins.
     */
    public static function serverAddress(array $env): string
    {
        return ((string)($env['IPV4_NETWORK'] ?? '') ?: '172.22.1') . '.247';
    }

    /**
     * Whether the caller of the internal endpoint can be mcp-mailcow: an IPv4 address outside the mailcow network.
     * mcp-mailcow reaches nginx on a network of its own (mcp-network); containers on the mailcow network are refused.
     * The Docker host also passes this check through the mcp-network bridge. That gives it nothing: every call needs a
     * valid token, and the host controls all containers anyway.
     */
    public static function isInternalCaller(array $env, string $remoteAddr): bool
    {
        if (filter_var($remoteAddr, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4) === false) {
            return false;
        }
        $network = ((string)($env['IPV4_NETWORK'] ?? '') ?: '172.22.1') . '.';
        return !str_starts_with($remoteAddr, $network) && !str_starts_with($remoteAddr, '127.');
    }

    /** Whether MCP_DISABLE_API_KEYS (mailcow.conf) allows mailcow API keys at /mcp */
    public static function apiKeysAllowed(array $env): bool
    {
        return !preg_match('/^(y|yes)$/i', trim((string)($env['MCP_DISABLE_API_KEYS'] ?? 'n')));
    }

    /** Days the audit log is kept (MCP_AUDIT_RETENTION_DAYS, mailcow.conf) */
    public static function auditRetentionDays(array $env): int
    {
        $days = (int)($env['MCP_AUDIT_RETENTION_DAYS'] ?? 90);
        return $days >= 1 ? $days : 90;
    }

    /** Token checks for mailcowauth.php and the internal endpoint of mcp-mailcow; $redis (\Redis) holds the mail logins */
    public static function tokenService(PDO $pdo, array $env, ?object $redis = null): TokenService
    {
        return new TokenService(new TokenRepository($pdo), new AuditRepository($pdo), self::apiKeysAllowed($env),
            $redis === null ? null : new MailLoginStore($redis));
    }

    public static function internalApi(PDO $pdo, array $env, ?object $redis = null): InternalApiController
    {
        return new InternalApiController(self::tokenService($pdo, $env, $redis));
    }

    /** The authorize controller of the mailcow OAuth2 server: PKCE, required (S256) for MCP clients */
    public static function authorizeController(Server $server, OAuth2Pdo $storage, PDO $pdo): McpAuthorizeController
    {
        return McpAuthorizeController::forMcpServer($server, $storage, new ClientRegistrationService(new McpClientRepository($pdo)));
    }
}
