<?php
session_start();
define('MAILCOW_QHANDLER_SKIP_LEGACY_QUICK_ACTIONS', true);

// The URL contains a bearer capability. Do not cache it or disclose it as a referrer.
header('Cache-Control: no-store, private');
header('Pragma: no-cache');
header('Referrer-Policy: no-referrer');
header('X-Robots-Tag: noindex, nofollow');

require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';

$review_hash = $_GET['hash'] ?? '';
$route_action = $_GET['action'] ?? '';
if (!in_array($route_action, array('review', 'release', 'delete'), true) ||
    !is_string($review_hash) || !preg_match('/^[a-f0-9]{64}$/', $review_hash)) {
  http_response_code(404);
  exit;
}

$review_details = null;
$review_nonces = array();
$review_pending_action = null;
$review_action_disabled = false;
$review_result = null;
$review_error = null;
$action = null;

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
  $posted_hash = $_POST['review_hash'] ?? '';
  $action = $_POST['review_action'] ?? '';
  $nonce = $_POST['review_nonce'] ?? '';
  $dispatch = quarantine_review_request_dispatch(
    'POST',
    $review_hash,
    $posted_hash,
    $action,
    $nonce
  );
  if ($dispatch['state'] !== 'execute') {
    http_response_code(400);
    $review_error = $lang['quarantine']['review_error_invalid_request'];
  }
  else {
    // The dispatcher consumed the action- and qhash-bound nonce before effects.
    $review_result = quarantine_review_action($review_hash, $action);
    if ($review_result['status'] === 'failed') {
      http_response_code(400);
      $error_key = 'review_error_action';
      switch ($review_result['code']) {
        case 'learning_failed':
          $error_key = 'review_error_learning';
          break;
        case 'invalid_envelope':
        case 'release_settings_unavailable':
        case 'postfix_unavailable':
        case 'release_prepare_failed':
        case 'release_delivery_failed':
          $error_key = 'review_error_delivery';
          break;
        case 'delivered_not_deleted':
          $error_key = 'review_error_delivered_delete';
          $review_action_disabled = true;
          break;
        case 'already_delivered':
          $error_key = 'review_error_delivered_delete';
          $review_action_disabled = true;
          break;
        case 'learned_not_deleted':
          $error_key = 'review_error_learned_delete';
          break;
        case 'not_available':
        case 'already_handled':
          $error_key = 'review_unavailable';
          break;
      }
      $review_error = $lang['quarantine'][$error_key];
    }
    elseif ($review_result['status'] === 'learning_not_performed') {
      $review_error = $lang['quarantine']['review_warning_learning_not_performed'];
    }
    elseif ($review_result['status'] === 'released_learning_not_performed') {
      $review_error = $lang['quarantine']['review_warning_released_learning_not_performed'];
    }
    elseif (in_array($review_result['status'], array('released_learning_failed'), true)) {
      $review_error = $lang['quarantine']['review_warning_ham_not_learned'];
    }
    elseif (!empty($review_result['fuzzy_warning'])) {
      $review_error = $lang['quarantine']['review_warning_fuzzy'];
    }
  }
  if ($review_result === null || in_array($review_result['status'], array('failed', 'learning_not_performed'), true)) {
    $review_details = quarantine_review_details($review_hash);
  }
}
else {
  $review_details = quarantine_review_details($review_hash);
  if ($review_details === false) {
    http_response_code(404);
  }
  elseif ($route_action === 'delete') {
    $review_pending_action = 'delete';
  }
  elseif ($route_action === 'release') {
    // Old quick-release links always meant release only; do not silently add learning.
    $review_pending_action = 'release_only';
  }
}

if (is_array($review_details)) {
  $review_details['subject'] = quarantine_review_subject(
    $review_details['subject'],
    $lang['quarantine']['review_subject_missing']
  );
  $review_details['sender'] = empty($review_details['sender'])
    ? '-'
    : mb_strimwidth((string)$review_details['sender'], 0, 254, '…', 'UTF-8');
  $review_details['score'] = number_format((float)$review_details['score'], 2, '.', '');
  $review_details['action_label'] = $lang['quarantine']['review_action_labels'][$review_details['action']] ?? $lang['quarantine']['review_action_other'];
  $review_details['is_rejected'] = $review_details['action'] === 'reject';
  $evidence = quarantine_review_evidence(
    json_decode($review_details['symbols'], true),
    $lang['quarantine']['review_symbols'],
    $lang['quarantine']['review_symbol_other']
  );
  $review_details['positive_symbols'] = $evidence['positive'];
  $review_details['negative_symbols'] = $evidence['negative'];
  $review_details['all_symbols'] = $evidence['all'];
  $review_score_thresholds = quarantine_review_score_thresholds($review_details['rcpt'] ?? '');

  if (!$review_action_disabled) {
    $nonce_actions = ($review_pending_action !== null)
      ? array($review_pending_action)
      : (($review_details['is_rejected'])
        ? array('ham_release', 'spam', 'delete')
        : array('copy_release', 'ham_learn', 'spam', 'delete'));
    foreach ($nonce_actions as $nonce_action) {
      $review_nonces[$nonce_action] = quarantine_review_nonce($review_hash, $nonce_action);
    }
  }
}

require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/header.inc.php';
$template = 'qhandler.twig';
$template_data = array(
  'review_details' => $review_details,
  'review_nonces' => $review_nonces,
  'review_pending_action' => $review_pending_action,
  'review_action_disabled' => $review_action_disabled,
  'review_result' => $review_result,
  'review_error' => $review_error,
  'review_score_thresholds' => $review_score_thresholds ?? false,
  'review_action' => $action,
  'review_hash' => $review_hash,
  'referrer_policy' => 'no-referrer'
);
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/footer.inc.php';
