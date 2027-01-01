<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';

if (!isset($_SESSION['mailcow_cc_role'])) {
  $_SESSION['oauth2_request'] = $_SERVER['REQUEST_URI'];
  header('Location: /?oauth');
  exit;
}
// No access for apps before a required 2FA setup or password change is done, / returns here after it
if (!empty($_SESSION['pending_tfa_setup']) || !empty($_SESSION['pending_pw_update'])) {
  $_SESSION['oauth2_request'] = '/oauth/authorize?' . $_SERVER['QUERY_STRING'];
}
protect_route();

$request = OAuth2\Request::createFromGlobals();
$response = new OAuth2\Response();
if (\Mailcow\Mcp\Controller\McpAuthorizeController::hasMalformedParameters($request)) {
  $response->setError(400, 'invalid_request', 'A parameter is not a string');
  $response->send();
  exit;
}

// Clients of the MCP server get mailbox access, the consent page names them and says so
$mcp_module = \Mailcow\Mcp\McpModule::fromGlobals();
$mcp_client = $mcp_module->registration->describe((string)$request->query('client_id', $request->request('client_id')));

if (!$oauth2_server->validateAuthorizeRequest($request, $response)) {
  if ($mcp_client === null) {
    $response->send();
    exit;
  }
  // Never back to the agent: anyone can register one, see McpAuthorizeController::validateAuthorizeRequest()
  http_response_code(400);
  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/header.inc.php';
  $template = 'oauth/authorize.twig';
  $template_data = ['request_error' => (string)$response->getParameter('error_description')];
  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/footer.inc.php';
  exit;
}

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
elseif ($mcp_client !== null && $_SESSION['mailcow_cc_role'] === 'user' && !$mcp_module->agents->allowed()) {
  $consent_denied = 'mcp_acl_denied';
}
elseif (\Mailcow\Mcp\McpModule::impersonatedConsentDenied(getenv(), $_SESSION, $mcp_client !== null)) {
  // Unless MCP_DENY_IMPERSONATED_CONSENT=n: an admin logged in as this mailbox may not connect an MCP agent to it
  $consent_denied = 'mcp_impersonated_denied';
}

$consent_token = \Mailcow\Mcp\McpModule::consentToken($_SESSION, (string)$request->query('client_id', $request->request('client_id')), $mcp_redirect_uri);
if (!isset($_POST['authorized']) || !is_string($_POST['consent_token'] ?? null) || !hash_equals($consent_token, $_POST['consent_token'])) {
  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/header.inc.php';

  $template = 'oauth/authorize.twig';
  $template_data = [
    'mcp_client' => ($mcp_client === null) ? null : [
      'name' => $mcp_client->shortName(),
      // Where this request returns to, not every address the client registered
      'returns_to' => \Mailcow\Mcp\Model\McpClient::returnsTo($mcp_redirect_uri),
      'returns_to_app' => \Mailcow\Mcp\Model\McpClient::isAppLink($mcp_redirect_uri),
      'name_non_ascii' => $mcp_client->nameHasNonAscii(),
    ],
    'consent_denied' => $consent_denied,
    'consent_token' => $consent_token,
  ];

  require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/footer.inc.php';
  exit;
}

if (empty($_SESSION['mailcow_cc_username'])) {
  header('Location: /?oauth');
  exit;
}

// print the authorization code if the user has authorized your client
$is_authorized = ($_POST['authorized'] == '1' && $consent_denied === null);
$oauth2_server->handleAuthorizeRequest($request, $response, $is_authorized, $_SESSION['mailcow_cc_username']);
if ($is_authorized) {
  if ($mcp_client !== null && $response->getStatusCode() == 302) {
    // What the agent may do beyond reading: the unticked-by-default checkboxes of the consent page
    $mcp_module->agents->recordConnect($mcp_client->clientId, \Mailcow\Mcp\Model\Grant::fromConsent($_POST), $mcp_redirect_uri,
      $_SESSION['dual-login']['username'] ?? null);
  }
  unset($_SESSION['oauth2_request']);
  if ($GLOBALS['OAUTH2_FORGET_SESSION_AFTER_LOGIN'] === true) {
    session_unset();
    session_destroy();
  }
  header('Location: ' . $response->getHttpHeader('Location'));
  exit;
}
// Denied: back to the app with error=access_denied and its state
unset($_SESSION['oauth2_request']);
$response->send();
