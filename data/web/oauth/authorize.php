<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';

if (!isset($_SESSION['mailcow_cc_role'])) {
  $_SESSION['oauth2_request'] = $_SERVER['REQUEST_URI'];
  header('Location: /?oauth');
  exit;
}

$request = OAuth2\Request::createFromGlobals();
$response = new OAuth2\Response();

if (!$oauth2_server->validateAuthorizeRequest($request, $response)) {
  $response->send();
  exit;
}

// Clients of the MCP server get mailbox access, the consent page names them and says so
$mcp_client = \Mailcow\Mcp\McpModule::fromGlobals()->registration->describe((string)$request->query('client_id', $request->request('client_id')));
// MCP_DENY_IMPERSONATED_CONSENT=y: an admin logged in as this mailbox may not connect an MCP agent to it
$consent_denied = \Mailcow\Mcp\McpModule::impersonatedConsentDenied(getenv(), $_SESSION, $mcp_client !== null);

if (!isset($_POST['authorized'])) {
  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/header.inc.php';

  $template = 'oauth/authorize.twig';
  $template_data = [
    'mcp_client' => ($mcp_client === null) ? null : [
      'name' => $mcp_client->clientName,
      'uri' => $mcp_client->clientUri,
      'redirect_hosts' => $mcp_client->redirectHosts(),
    ],
    'consent_denied' => $consent_denied,
  ];

  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/footer.inc.php';
  exit;
}

if (empty($_SESSION['mailcow_cc_username'])) {
  header('Location: /?oauth');
  exit;
}

if ($consent_denied) {
  // No code and no audit entry: the client gets access_denied
  $oauth2_server->handleAuthorizeRequest($request, $response, false, $_SESSION['mailcow_cc_username']);
  $response->send();
  exit;
}

// print the authorization code if the user has authorized your client
$is_authorized = ($_POST['authorized'] == '1');
$oauth2_server->handleAuthorizeRequest($request, $response, $is_authorized, $_SESSION['mailcow_cc_username']);
if ($is_authorized) {
  if ($mcp_client !== null && $response->getStatusCode() == 302) {
    \Mailcow\Mcp\McpModule::fromGlobals()->agents->recordConnect($mcp_client->clientId);
  }
  unset($_SESSION['oauth2_request']);
  if ($GLOBALS['OAUTH2_FORGET_SESSION_AFTER_LOGIN'] === true) {
    session_unset();
    session_destroy();
  }
  header('Location: ' . $response->getHttpHeader('Location'));
  exit;
}
