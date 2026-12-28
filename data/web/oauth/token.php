<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';
$request = OAuth2\Request::createFromGlobals();
$client_id = $request->headers('PHP_AUTH_USER', $request->request('client_id'));
$mcp_registration = \Mailcow\Mcp\McpModule::fromGlobals()->registration;
$mcp_client = is_string($client_id) ? $mcp_registration->describe($client_id) : null;
if ($mcp_client !== null && !\Mailcow\Mcp\McpModule::isEnabled(getenv())) {
  // No tokens for agents while the MCP server is off. A temporary error: they keep their refresh token for when it is on
  (new OAuth2\Response(['error' => 'temporarily_unavailable', 'error_description' => 'The MCP server is turned off'], 503))->send();
  exit;
}
if ($mcp_client !== null && !$mcp_registration->redirectsAllowed($mcp_client)) {
  // MCP_ALLOWED_REDIRECT_HOSTS was set after the agent connected (TokenService refuses the tokens it already has)
  (new OAuth2\Response(['error' => 'unauthorized_client', 'error_description' => 'This server does not allow agents that return to this address'], 400))->send();
  exit;
}
$credential = $request->request($request->request('grant_type') === 'authorization_code' ? 'code' : 'refresh_token');
\Mailcow\Mcp\McpModule::fromGlobals()->agents->issueTokens(is_string($credential) ? $credential : '',
  fn() => $oauth2_server->handleTokenRequest($request))->send();
