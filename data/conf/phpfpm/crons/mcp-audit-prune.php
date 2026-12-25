<?php
// Daily: deletes entries of the MCP audit log older than MCP_AUDIT_RETENTION_DAYS, whether or not the MCP server is on

require_once(__DIR__ . '/../web/inc/vars.inc.php');
if (file_exists(__DIR__ . '/../web/inc/vars.local.inc.php')) {
  include_once(__DIR__ . '/../web/inc/vars.local.inc.php');
}
require_once __DIR__ . '/../web/inc/lib/vendor/autoload.php';

use Mailcow\Mcp\McpModule;
use Mailcow\Mcp\Repository\AuditRepository;

try {
  $pdo = new PDO($database_type . ':unix_socket=' . $database_sock . ';dbname=' . $database_name, $database_user, $database_pass, [
    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
  ]);
  (new AuditRepository($pdo))->prune(McpModule::auditRetentionDays(getenv()));
}
catch (PDOException $e) {
  fwrite(STDERR, 'MCP audit log could not be pruned: ' . $e->getMessage() . "\n");
  exit(1);
}
