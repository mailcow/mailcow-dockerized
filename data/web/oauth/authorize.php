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
$mcp_module = \Mailcow\Mcp\McpModule::fromGlobals();
$mcp_client = $mcp_module->registration->describe((string)$request->query('client_id', $request->request('client_id')));
$mcp_redirect_uri = $oauth2_server->getAuthorizeController()->effectiveRedirectUri();
// Reasons to refuse an MCP client on the consent page (language key of the message), null to ask the user
$consent_denied = null;
if ($mcp_client !== null && !\Mailcow\Mcp\McpModule::isEnabled(getenv())) {
  $consent_denied = 'mcp_disabled';
}
elseif ($mcp_client !== null && !$mcp_module->registration->redirectsAllowed($mcp_client)) {
  // MCP_ALLOWED_REDIRECT_HOSTS was set after the client registered
  $consent_denied = 'mcp_redirect_not_allowed';
}
elseif (\Mailcow\Mcp\McpModule::impersonatedConsentDenied(getenv(), $_SESSION, $mcp_client !== null)) {
  // MCP_DENY_IMPERSONATED_CONSENT=y: an admin logged in as this mailbox may not connect an MCP agent to it
  $consent_denied = 'mcp_impersonated_denied';
}

if (!isset($_POST['authorized'])) {
  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/header.inc.php';

  $template = 'oauth/authorize.twig';
  $template_data = [
    'mcp_client' => ($mcp_client === null) ? null : [
      'name' => $mcp_client->clientName,
      // Where this request returns to, not every address the client registered
      'returns_to' => \Mailcow\Mcp\Model\McpClient::returnsTo($mcp_redirect_uri),
      'name_non_ascii' => $mcp_client->nameHasNonAscii(),
      // Mailboxes shared with the user through mailbox groups: address => rights
      'shared_mailboxes' => $mcp_module->agents->sharedMailboxes(),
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
    // What the agent may do beyond reading: the unticked-by-default checkboxes of the consent page
    $mcp_module->agents->recordConnect($mcp_client->clientId, \Mailcow\Mcp\Model\Grant::fromConsent($_POST, array_keys($mcp_module->agents->sharedMailboxes())), $mcp_redirect_uri);
  }
  unset($_SESSION['oauth2_request']);
  if ($GLOBALS['OAUTH2_FORGET_SESSION_AFTER_LOGIN'] === true) {
    session_unset();
    session_destroy();
  }
  header('Location: ' . $response->getHttpHeader('Location'));
  exit;
}
