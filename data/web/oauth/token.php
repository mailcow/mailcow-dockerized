<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';
$refuse = function(string $error, string $description, int $status = 400) {
  (new OAuth2\Response(['error' => $error, 'error_description' => $description], $status))->send();
  exit;
};
$request = OAuth2\Request::createFromGlobals();
if (\Mailcow\Mcp\Controller\McpAuthorizeController::hasMalformedParameters($request)) {
  $refuse('invalid_request', 'A parameter is not a string');
}
$mcp_module = \Mailcow\Mcp\McpModule::fromGlobals();
// The agent the code or refresh token was issued to, whichever client the request names; null for other apps
$owner = $mcp_module->agents->ownerOf((string)$request->request($request->request('grant_type') === 'authorization_code' ? 'code' : 'refresh_token'));
if ($owner === null) {
  $oauth2_server->handleTokenRequest($request)->send();
  exit;
}
if (!\Mailcow\Mcp\McpModule::isEnabled(getenv())) {
  // No tokens for agents while the MCP server is off. A temporary error: they keep their refresh token for when it is on
  $refuse('temporarily_unavailable', 'The MCP server is turned off', 503);
}
if (!$mcp_module->registration->redirectsAllowed($mcp_module->registration->describe($owner['client_id']))) {
  // MCP_ALLOWED_REDIRECT_HOSTS was set after the agent connected (TokenService refuses the tokens it already has)
  $refuse('unauthorized_client', 'This server does not allow agents that return to this address');
}
$response = $mcp_module->agents->issueTokens($owner, fn() => $oauth2_server->handleTokenRequest($request));
$response === null ? $refuse('invalid_grant', 'The agent is not connected to this mailbox') : $response->send();
