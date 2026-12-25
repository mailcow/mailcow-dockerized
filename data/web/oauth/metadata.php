<?php
// OAuth 2.0 Authorization Server Metadata (RFC 8414) for MCP clients, served at /.well-known/oauth-authorization-server
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';

[$status, $body] = \Mailcow\Mcp\McpModule::fromGlobals(\Mailcow\Core\Context::system())->oauth->metadata();
http_response_code($status);
header('Content-Type: application/json');
header('Access-Control-Allow-Origin: *');
header('Cache-Control: public, max-age=3600');
// Caches may store and share this response: it must not carry the cookie of the session prerequisites.inc.php started
header_remove('Set-Cookie');
echo json_encode($body, JSON_UNESCAPED_SLASHES);
