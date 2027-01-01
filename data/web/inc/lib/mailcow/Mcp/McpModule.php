<?php

declare(strict_types=1);

namespace Mailcow\Mcp;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\Context;
use Mailcow\Dovecot\Service\DovecotService;
use Mailcow\Mcp\Controller\InternalApiController;
use Mailcow\Mcp\Controller\McpApiController;
use Mailcow\Mcp\Controller\McpOAuthController;
use Mailcow\Mcp\Controller\McpAuthorizeController;
use Mailcow\Mcp\Repository\AuditRepository;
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
 *   process_get_return(McpModule::fromGlobals()->api->getClients());                  // json_api.php
 *   $oauth2_server->setAuthorizeController(McpModule::authorizeController(...));      // prerequisites.inc.php
 *   McpModule::tokenService($pdo, $redis)->mailLogin(...);                           // mailcowauth.php
 *   McpModule::internalApi($pdo, $redis)->handle($body);                             // mcp-internal/index.php
 *
 * $config: enabled (SKIP_MCP=n), issuer (public base URL), allowed_redirect_hosts
 * (MCP_ALLOWED_REDIRECT_HOSTS), remote_ip (for the audit log).
 */
class McpModule
{
    public function __construct(
        public readonly ClientRegistrationService $registration,
        public readonly McpClientService $clients,
        public readonly AgentService $agents,
        public readonly McpOAuthController $oauth,
        public readonly McpApiController $api
    ) {
    }

    public static function create(PDO $pdo, Context $context, array $config): self
    {
        $repo = new McpClientRepository($pdo);
        $registration = new ClientRegistrationService($repo, allowedRedirectHosts: $config['allowed_redirect_hosts'] ?? null);
        $clients = new McpClientService($repo, $context, $registration);
        $agents = new AgentService($repo, new AuditRepository($pdo), $context, new DovecotService(), $config['remote_ip'] ?? null);
        $oauth = new McpOAuthController($registration, new MetadataService((string)$config['issuer']), (bool)$config['enabled']);
        return new self($registration, $clients, $agents, $oauth, new McpApiController($clients, $agents, new ApiResponse()));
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
            'allowed_redirect_hosts' => ClientRegistrationService::allowedRedirectHostsFromEnv($env),
        ];
    }

    /** The feature is opt-in: the MCP server runs only with SKIP_MCP=n (mailcow.conf) */
    public static function isEnabled(array $env): bool
    {
        return in_array(strtolower(trim((string)($env['SKIP_MCP'] ?? ''))), ['n', 'no'], true);
    }

    /**
     * What the form of the consent page has to send back. It is bound to the session, to the user and to the request that
     * the page showed, so a consent counts only if it was given there. $session is $_SESSION.
     */
    public static function consentToken(array &$session, string $clientId, string $redirectUri): string
    {
        $session['oauth2_consent_key'] ??= bin2hex(random_bytes(32));
        return hash_hmac('sha256', implode("\0", [(string)($session['mailcow_cc_username'] ?? ''), $clientId, $redirectUri]),
            $session['oauth2_consent_key']);
    }

    /**
     * MCP_DENY_IMPERSONATED_CONSENT (mailcow.conf): an admin or domain admin logged in as a mailbox may not connect MCP
     * agents to it, unless it is n. Other OAuth2 apps are not affected.
     */
    public static function denyImpersonatedConsent(array $env): bool
    {
        return !in_array(strtolower(trim((string)($env['MCP_DENY_IMPERSONATED_CONSENT'] ?? ''))), ['n', 'no'], true);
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

    /** Dovecot's IMAPS port for mcp-mailcow (dovecot.conf, imaps_mcp), reached through nginx only. Not published. */
    public const MAIL_IMAP_PORT = 11993;

    /** SASL service name Postfix sends to Dovecot for its port 592, the SMTP port of mcp-mailcow (master.cf) */
    public const MAIL_SMTP_SERVICE = 'mcp-smtp';

    /**
     * Whether a login came in through a door of mcp-mailcow: Dovecot's MCP port, or Postfix port 592. Returns the
     * service for TokenService::mailLogin ('imap' or 'smtp'), null for every other login. $localPort is the port
     * the client connected to on Dovecot.
     */
    public static function mailLoginService(string $service, string $localPort): ?string
    {
        if ($service === 'imap' && $localPort === (string)self::MAIL_IMAP_PORT) {
            return 'imap';
        }
        return $service === self::MAIL_SMTP_SERVICE ? 'smtp' : null;
    }

    /** Days the audit log is kept (MCP_AUDIT_RETENTION_DAYS, mailcow.conf) */
    public static function auditRetentionDays(array $env): int
    {
        $days = (int)($env['MCP_AUDIT_RETENTION_DAYS'] ?? 90);
        return $days >= 1 ? $days : 90;
    }

    /** Token checks for mailcowauth.php and the internal endpoint of mcp-mailcow; $redis (\Redis) holds the mail logins */
    public static function tokenService(PDO $pdo, object $redis): TokenService
    {
        return new TokenService(new TokenRepository($pdo), new AuditRepository($pdo), new MailLoginStore($redis),
            ClientRegistrationService::allowedRedirectHostsFromEnv(getenv()));
    }

    public static function internalApi(PDO $pdo, object $redis): InternalApiController
    {
        return new InternalApiController(self::tokenService($pdo, $redis));
    }

    /** The authorize controller of the mailcow OAuth2 server: PKCE, required (S256) for MCP clients */
    public static function authorizeController(Server $server, OAuth2Pdo $storage, PDO $pdo): McpAuthorizeController
    {
        return McpAuthorizeController::forMcpServer($server, $storage, new McpClientRepository($pdo));
    }
}
