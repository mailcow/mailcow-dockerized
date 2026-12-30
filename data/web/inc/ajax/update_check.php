<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';

header('Content-Type: application/json');

// Admins only
if (!isset($_SESSION['mailcow_cc_role']) || $_SESSION['mailcow_cc_role'] !== 'admin') {
  http_response_code(403);
  echo json_encode(array('status' => 'error', 'message' => 'access denied'));
  exit;
}

$owner   = $GLOBALS['MAILCOW_GIT_OWNER'];
$repo    = $GLOBALS['MAILCOW_GIT_REPO'];
$current = $GLOBALS['MAILCOW_GIT_VERSION'];

// Cache key is bound to the running version, so an update invalidates it naturally
$cache_key = 'MAILCOW_UPDATE_CHECK/' . $current;

// Serve cached result if present (one GitHub call per TTL, not one per page load)
$cached = $redis->get($cache_key);
if ($cached !== false) {
  echo $cached;
  exit;
}

// GitHub requires a User-Agent and rate-limits unauthenticated requests to 60/h per IP
function github_get($url) {
  $ch = curl_init($url);
  curl_setopt_array($ch, array(
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_USERAGENT      => 'mailcow-update-check',
    CURLOPT_TIMEOUT        => 10,
    CURLOPT_HTTPHEADER     => array('Accept: application/vnd.github+json'),
  ));
  $body = curl_exec($ch);
  $code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
  if ($body === false || $code !== 200) return false;
  $json = json_decode($body, true);
  return is_array($json) ? $json : false;
}

if ($GLOBALS['MAILCOW_BRANCH'] === 'legacy') {
  // The legacy branch has no releases, every new commit is an update
  $range   = $GLOBALS['MAILCOW_GIT_COMMIT'] . '...legacy';
  $compare = github_get("https://api.github.com/repos/{$owner}/{$repo}/compare/{$range}");
  $checked = isset($compare['ahead_by']);
  $update  = $checked && $compare['ahead_by'] > 0;
  $details = array('latest_tag' => 'legacy', 'url' => $GLOBALS['MAILCOW_GIT_URL'] . '/compare/' . $range);
} else {
  $latest  = github_get("https://api.github.com/repos/{$owner}/{$repo}/releases/latest");
  $release = github_get("https://api.github.com/repos/{$owner}/{$repo}/releases/tags/{$current}");
  $checked = !empty($latest['tag_name']) && !empty($latest['created_at']) && !empty($release['created_at']);
  $update  = $checked && strtotime($latest['created_at']) > strtotime($release['created_at']);
  $details = $checked ? array('latest_tag' => $latest['tag_name']) : array();
}

// Any failure (rate limit, offline, unexpected payload) -> honest error, cached briefly
if (!$checked) {
  $result = json_encode(array('status' => 'error', 'message' => 'could not reach GitHub API'));
  $redis->setex($cache_key, 300, $result);
  echo $result;
  exit;
}

$result = json_encode($update ? array('status' => 'update_available') + $details : array('status' => 'no_update'));

// Cache the positive result for an hour
$redis->setex($cache_key, 3600, $result);
echo $result;
