<?php
// Internal endpoint of mcp-mailcow (nginx port 9083), see Mailcow\Mcp\Controller\InternalApiController.
// mcp-mailcow has no database access: it checks tokens, exchanges them for mail logins, writes its audit log and
// reads the account details of a token's mailbox here, always by the token it was called with. mcp-mailcow calls it
// over its own network (mcp-network); containers on the mailcow network are refused, here and by nginx.
ini_set('error_reporting', 0);
header('Content-Type: application/json');

require_once '/web/inc/vars.inc.php';
if (file_exists('/web/inc/vars.local.inc.php')) {
  include_once '/web/inc/vars.local.inc.php';
}
require_once '/web/inc/lib/vendor/autoload.php';

use Mailcow\Mcp\McpModule;

function respond(int $status, array $body): void {
  http_response_code($status);
  echo json_encode($body);
  exit;
}

$env = getenv();
if (!McpModule::isEnabled($env) || !McpModule::isInternalCaller($env, (string)($_SERVER['REMOTE_ADDR'] ?? ''))) {
  respond(403, ['error' => 'forbidden']);
}
if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
  respond(405, ['error' => 'method_not_allowed']);
}
$raw = file_get_contents('php://input', false, null, 0, 65536);
$body = json_decode((string)$raw, true);

try {
  // Mail logins of mcp-mailcow (TokenService::exchange) live in Redis, mailcowauth.php reads them there
  $redis = new Redis();
  if (!empty(getenv('REDIS_SLAVEOF_IP'))) {
    $redis->connect(getenv('REDIS_SLAVEOF_IP'), (int)getenv('REDIS_SLAVEOF_PORT'));
  }
  else {
    $redis->connect('redis-mailcow', 6379);
  }
  $redis->auth(getenv('REDISPASS'));
  $pdo = new PDO($database_type . ':unix_socket=' . $database_sock . ';dbname=' . $database_name, $database_user, $database_pass, [
    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
    PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
    PDO::ATTR_EMULATE_PREPARES => false,
  ]);
  [$status, $response] = McpModule::internalApi($pdo, $env, $redis)->handle($body);

  // Prune the audit log at most once an hour (MCP_AUDIT_RETENTION_DAYS)
  $stamp = sys_get_temp_dir() . '/mcp-audit-pruned';
  if ($status === 200 && is_array($body) && ($body['action'] ?? null) === 'audit' && (!is_file($stamp) || filemtime($stamp) < time() - 3600)) {
    touch($stamp);
    $deleted = McpModule::tokenService($pdo, $env)->pruneAudit(McpModule::auditRetentionDays($env));
    if ($deleted > 0) {
      error_log('MCP: pruned ' . $deleted . ' audit log entries older than ' . McpModule::auditRetentionDays($env) . ' days');
    }
  }
  respond($status, $response);
}
catch (Throwable $e) {
  error_log('MCP: internal endpoint failed: ' . $e->getMessage());
  respond(500, ['error' => 'internal_error']);
}
