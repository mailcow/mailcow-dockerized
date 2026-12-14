<?php
// Dynamic client registration (RFC 7591) for MCP clients, see Mailcow\Mcp\Service\ClientRegistrationService
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';

header('Access-Control-Allow-Origin: *');
header('Cache-Control: no-store');
if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') {
  header('Access-Control-Allow-Methods: POST, OPTIONS');
  header('Access-Control-Allow-Headers: Content-Type');
  http_response_code(204);
  exit;
}
[$status, $body] = \Mailcow\Mcp\McpModule::fromGlobals(\Mailcow\Core\Context::system())
  ->oauth->register($_SERVER['REQUEST_METHOD'], (string)file_get_contents('php://input', false, null, 0, 65536),
    $_SERVER['REMOTE_ADDR'] ?? null);
http_response_code($status);
header('Content-Type: application/json');
echo json_encode($body, JSON_UNESCAPED_SLASHES);
