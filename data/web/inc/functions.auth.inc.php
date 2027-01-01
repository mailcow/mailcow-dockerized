<?php
function check_login($user, $pass, $extra = null) {
  global $pdo;
  global $redis;

  $is_internal = $extra['is_internal'];
  $role = $extra['role'];
  $extra['service'] = !isset($extra['service']) ? 'NONE' : $extra['service'];
  // set when the password is right, but the account does not allow this login
  $denied = false;

  // Try validate admin
  if (!isset($role) || $role == "admin") {
    $result = admin_login($user, $pass);
    if ($result !== false){
      return $result;
    }
  }

  // Try validate domain admin
  if (!isset($role) || $role == "domain_admin") {
    $result = domainadmin_login($user, $pass);
    if ($result !== false) {
      return $result;
    }
  }


  // Try validate app password
  if (!isset($role) || $role == "app") {
    $result = apppass_login($user, $pass, $extra, $denied);
    if ($result !== false) {
      $real_rip = ($_SERVER['HTTP_X_REAL_IP'] ?? $_SERVER['REMOTE_ADDR']);
      set_sasl_log($user, $real_rip, $extra['service'], $pass);
      return $result;
    }
  }

  // Try validate user
  if (!isset($role) || $role == "user") {
    try {
      $result = user_login($user, $pass, $extra, $denied);
    } catch (\Mailcow\Auth\IdpUnavailable $e) {
      // no failed login, netfilter must not count it
      error_log("mailcow UI: Identity provider unavailable for " . $user . " by " . $_SERVER['REMOTE_ADDR'] . ": " . $e->getMessage());
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*', $e->getMessage()),
        'msg' => 'iam_unavailable'
      );
      return false;
    }
    if ($result !== false) {
      $real_rip = ($_SERVER['HTTP_X_REAL_IP'] ?? $_SERVER['REMOTE_ADDR']);
      set_sasl_log($user, $real_rip, $extra['service']);
      return $result;
    }
  }
  // skip log and only return false if it's an internal request
  if ($is_internal == true) return false;

  // A denied login is logged, but not counted by netfilter (e.g. EAS/DAV clients of accounts without access)
  $msg = ($denied ? "mailcow UI: Login denied for " : "mailcow UI: Invalid password for ") . $user . " by " . $_SERVER['REMOTE_ADDR'];
  if (!isset($_SESSION['ldelay'])) {
    $_SESSION['ldelay'] = "0";
    if (!$denied) $redis->publish("F2B_CHANNEL", $msg);
    error_log($msg);
  }
  elseif (!isset($_SESSION['mailcow_cc_username'])) {
    $_SESSION['ldelay'] = $_SESSION['ldelay']+0.5;
    if (!$denied) $redis->publish("F2B_CHANNEL", $msg);
    error_log($msg);
  }
  $_SESSION['return'][] =  array(
    'type' => 'danger',
    'log' => array(__FUNCTION__, $user, '*'),
    'msg' => 'login_failed'
  );

  sleep($_SESSION['ldelay']);
  return false;
}

function admin_login($user, $pass){
  global $pdo;

  if (!filter_var($user, FILTER_VALIDATE_EMAIL) && !ctype_alnum(str_replace(array('_', '.', '-'), '', $user))) {
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'malformed_username'
      );
    }
    return false;
  }

  $user = strtolower(trim($user));
  $stmt = $pdo->prepare("SELECT `password`, `attributes` FROM `admin`
      WHERE `superadmin` = '1'
      AND `active` = '1'
      AND `username` = :user");
  $stmt->execute(array(':user' => $user));
  $row = $stmt->fetch(PDO::FETCH_ASSOC);

  // verify password
  if (verify_hash($row['password'], $pass)) {
    $admin_attrs = json_decode($row['attributes'], true) ?? [];

    // Check force_pw_update
    if (intval($admin_attrs['force_pw_update'] ?? 0) == 1) {
      $_SESSION['pending_pw_update'] = true;
    }

    // check for tfa authenticators
    $authenticators = get_tfa($user);
    if (isset($authenticators['additional']) && is_array($authenticators['additional']) && count($authenticators['additional']) > 0) {
      // active tfa authenticators found, set pending user login
      $_SESSION['pending_mailcow_cc_username'] = $user;
      $_SESSION['pending_mailcow_cc_role'] = "admin";
      $_SESSION['pending_tfa_methods'] = $authenticators['additional'];
      unset($_SESSION['ldelay']);
      $_SESSION['return'][] =  array(
        'type' => 'info',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'awaiting_tfa_confirmation'
      );
      return "pending";
    } else {
      unset($_SESSION['ldelay']);
      // Reactivate TFA if it was set to "deactivate TFA for next login"
      $stmt = $pdo->prepare("UPDATE `tfa` SET `active`='1' WHERE `username` = :user");
      $stmt->execute(array(':user' => $user));
      // Check force_tfa: only force setup if NO TFA exists at all
      if (intval($admin_attrs['force_tfa'] ?? 0) == 1 && !tfa_exists($user)) {
        $_SESSION['pending_tfa_setup'] = true;
      }
      $_SESSION['return'][] =  array(
        'type' => 'success',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => array('logged_in_as', $user)
      );
      return "admin";
    }
  }

  return false;
}
function domainadmin_login($user, $pass){
  global $pdo;

  if (!filter_var($user, FILTER_VALIDATE_EMAIL) && !ctype_alnum(str_replace(array('_', '.', '-'), '', $user))) {
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'malformed_username'
      );
    }
    return false;
  }

  $stmt = $pdo->prepare("SELECT `password`, `attributes` FROM `admin`
      WHERE `superadmin` = '0'
      AND `active`='1'
      AND `username` = :user");
  $stmt->execute(array(':user' => $user));
  $row = $stmt->fetch(PDO::FETCH_ASSOC);

  // verify password
  if (verify_hash($row['password'], $pass) !== false) {
    $admin_attrs = json_decode($row['attributes'], true) ?? [];

    // Check force_pw_update
    if (intval($admin_attrs['force_pw_update'] ?? 0) == 1) {
      $_SESSION['pending_pw_update'] = true;
    }

    // check for tfa authenticators
    $authenticators = get_tfa($user);
    if (isset($authenticators['additional']) && is_array($authenticators['additional']) && count($authenticators['additional']) > 0) {
      $_SESSION['pending_mailcow_cc_username'] = $user;
      $_SESSION['pending_mailcow_cc_role'] = "domainadmin";
      $_SESSION['pending_tfa_methods'] = $authenticators['additional'];
      unset($_SESSION['ldelay']);
      $_SESSION['return'][] =  array(
        'type' => 'info',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'awaiting_tfa_confirmation'
      );
      return "pending";
    }
    else {
      unset($_SESSION['ldelay']);
      // Reactivate TFA if it was set to "deactivate TFA for next login"
      $stmt = $pdo->prepare("UPDATE `tfa` SET `active`='1' WHERE `username` = :user");
      $stmt->execute(array(':user' => $user));
      // Check force_tfa: only force setup if NO TFA exists at all
      if (intval($admin_attrs['force_tfa'] ?? 0) == 1 && !tfa_exists($user)) {
        $_SESSION['pending_tfa_setup'] = true;
      }
      $_SESSION['return'][] =  array(
        'type' => 'success',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => array('logged_in_as', $user)
      );
      return "domainadmin";
    }
  }

  return false;
}
function user_login($user, $pass, $extra = null, &$denied = false){
  global $pdo;
  global $iam_provider;
  global $iam_settings;

  $is_internal = $extra['is_internal'];
  $extra['service'] = !isset($extra['service']) ? 'NONE' : $extra['service'];

  if (!filter_var($user, FILTER_VALIDATE_EMAIL) && !ctype_alnum(str_replace(array('_', '.', '-'), '', $user))) {
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'malformed_username'
      );
    }
    return false;
  }

  $stmt = $pdo->prepare("SELECT
      mailbox.*,
      domain.active AS d_active
      FROM `mailbox`
      INNER JOIN domain on mailbox.domain = domain.domain
      WHERE `kind` NOT REGEXP 'location|thing|group'
        AND `username` = :user");
  $stmt->execute(array(':user' => $user));
  $row = $stmt->fetch(PDO::FETCH_ASSOC);

  // user does not exist, try call idp login and create user if possible via rest flow
  if (!$row){
    $result = false;
    if ($iam_settings['authsource'] == 'keycloak' && intval($iam_settings['mailpassword_flow']) == 1){
      $result = keycloak_mbox_login_rest($user, $pass, array('is_internal' => $is_internal, 'create' => true));
    } else if ($iam_settings['authsource'] == 'ldap') {
      $result = ldap_mbox_login($user, $pass, array('is_internal' => $is_internal, 'create' => true));
    }
    if ($result !== false){
      // double check if mailbox is active
      $stmt = $pdo->prepare("SELECT * FROM `mailbox`
      INNER JOIN domain on mailbox.domain = domain.domain
      WHERE `kind` NOT REGEXP 'location|thing|group'
        AND `mailbox`.`active`='1'
        AND `domain`.`active`='1'
        AND `username` = :user");
      $stmt->execute(array(':user' => $user));
      $row = $stmt->fetch(PDO::FETCH_ASSOC);

      if (!empty($row)) {
        // check if user has access to service (imap, smtp, pop3, sieve, dav, eas) if service is set
        $row['attributes'] = json_decode($row['attributes'], true);
        if ($extra['service'] != 'NONE') {
          $key = strtolower($extra['service']) . "_access";
          if (isset($row['attributes'][$key]) && $row['attributes'][$key] != '1') {
            $denied = true;
            return false;
          }
        }
        return true;
      }
      // the IdP accepted the password, the mailbox is inactive
      $denied = true;
    }
    clear_session();
    return false;
  }

  // check if user has access to service (imap, smtp, pop3, sieve) if service is set
  $row['attributes'] = json_decode($row['attributes'], true);
  $key = strtolower($extra['service']) . "_access";
  // Shared mailboxes have no login of their own, members open them through group shares.
  // Checked before asking an IdP (no template side effects).
  if (($row['attributes']['shared'] ?? '0') == '1'
    || ($extra['service'] != 'NONE' && isset($row['attributes'][$key]) && $row['attributes'][$key] != '1')
    || $row['active'] != '1' || $row['d_active'] != '1') {
    // Denied, not failed, unless the password is wrong; IdP passwords are not checked for that
    if ($row['authsource'] != 'mailcow' || verify_hash($row['password'], $pass) !== false) {
      $denied = true;
    }
    return false;
  }
  switch ($row['authsource']) {
    case 'keycloak':
      // user authsource is keycloak, try using via rest flow
      if (intval($iam_settings['mailpassword_flow']) == 1){
        $result = keycloak_mbox_login_rest($user, $pass, array('is_internal' => $is_internal));
        if ($result !== false) {
          // double check if mailbox and domain is active
          $stmt = $pdo->prepare("SELECT * FROM `mailbox`
          INNER JOIN domain on mailbox.domain = domain.domain
          WHERE `kind` NOT REGEXP 'location|thing|group'
            AND `mailbox`.`active`='1'
            AND `domain`.`active`='1'
            AND `username` = :user");
          $stmt->execute(array(':user' => $user));
          $row = $stmt->fetch(PDO::FETCH_ASSOC);
          if (empty($row)) {
            $denied = true;
            return false;
          }

          $row['attributes'] = json_decode($row['attributes'], true);

          // check for tfa authenticators
          $authenticators = get_tfa($user);
          if (isset($authenticators['additional']) && is_array($authenticators['additional']) && count($authenticators['additional']) > 0 && !$is_internal) {
            // authenticators found, init TFA flow
            $_SESSION['pending_mailcow_cc_username'] = $user;
            $_SESSION['pending_mailcow_cc_role'] = "user";
            $_SESSION['pending_tfa_methods'] = $authenticators['additional'];
            unset($_SESSION['ldelay']);
            $_SESSION['return'][] =  array(
              'type' => 'success',
              'log' => array(__FUNCTION__, $user, '*', 'Provider: Keycloak'),
              'msg' => array('logged_in_as', $user)
            );
            return "pending";
          } else if (!isset($authenticators['additional']) || !is_array($authenticators['additional']) || count($authenticators['additional']) == 0) {
            // no authenticators found, login successfull
            if (!$is_internal){
              unset($_SESSION['ldelay']);
              // Reactivate TFA if it was set to "deactivate TFA for next login"
              $stmt = $pdo->prepare("UPDATE `tfa` SET `active`='1' WHERE `username` = :user");
              $stmt->execute(array(':user' => $user));
              // Check force_tfa: only force setup if NO TFA exists at all
              if (intval($row['attributes']['force_tfa']) == 1 && !tfa_exists($user)) {
                $_SESSION['pending_tfa_setup'] = true;
              }
              $_SESSION['return'][] =  array(
                'type' => 'success',
                'log' => array(__FUNCTION__, $user, '*', 'Provider: Keycloak'),
                'msg' => array('logged_in_as', $user)
              );
            }
            return "user";
          }
        }
        return $result;
      } else {
        return false;
      }
    break;
    case 'ldap':
      // user authsource is ldap
      $result = ldap_mbox_login($user, $pass, array('is_internal' => $is_internal));
      if ($result !== false) {
        // double check if mailbox and domain is active
        $stmt = $pdo->prepare("SELECT * FROM `mailbox`
        INNER JOIN domain on mailbox.domain = domain.domain
        WHERE `kind` NOT REGEXP 'location|thing|group'
          AND `mailbox`.`active`='1'
          AND `domain`.`active`='1'
          AND `username` = :user");
        $stmt->execute(array(':user' => $user));
        $row = $stmt->fetch(PDO::FETCH_ASSOC);
        if (empty($row)) {
          $denied = true;
          return false;
        }

        $row['attributes'] = json_decode($row['attributes'], true);

        // check for tfa authenticators
        $authenticators = get_tfa($user);
        if (isset($authenticators['additional']) && is_array($authenticators['additional']) && count($authenticators['additional']) > 0 && !$is_internal) {
          // authenticators found, init TFA flow
          $_SESSION['pending_mailcow_cc_username'] = $user;
          $_SESSION['pending_mailcow_cc_role'] = "user";
          $_SESSION['pending_tfa_methods'] = $authenticators['additional'];
          unset($_SESSION['ldelay']);
          $_SESSION['return'][] =  array(
            'type' => 'success',
            'log' => array(__FUNCTION__, $user, '*', 'Provider: LDAP'),
            'msg' => array('logged_in_as', $user)
          );
          return "pending";
        } else if (!isset($authenticators['additional']) || !is_array($authenticators['additional']) || count($authenticators['additional']) == 0) {
          // no authenticators found, login successfull
          if (!$is_internal){
            unset($_SESSION['ldelay']);
            // Reactivate TFA if it was set to "deactivate TFA for next login"
            $stmt = $pdo->prepare("UPDATE `tfa` SET `active`='1' WHERE `username` = :user");
            $stmt->execute(array(':user' => $user));
            // Check force_tfa: only force setup if NO TFA exists at all
            if (intval($row['attributes']['force_tfa']) == 1 && !tfa_exists($user)) {
              $_SESSION['pending_tfa_setup'] = true;
            }
            $_SESSION['return'][] =  array(
              'type' => 'success',
              'log' => array(__FUNCTION__, $user, '*', 'Provider: LDAP'),
              'msg' => array('logged_in_as', $user)
            );
          }
          return "user";
        }
      }
      return $result;
    break;
    case 'mailcow':
      // verify password
      if (verify_hash($row['password'], $pass) !== false) {

        if (intval($row['attributes']['force_pw_update']) == 1) {
          $_SESSION['pending_pw_update'] = true;
        }

        // check for tfa authenticators
        $authenticators = get_tfa($user);
        if (isset($authenticators['additional']) && is_array($authenticators['additional']) && count($authenticators['additional']) > 0 && !$is_internal) {
          // authenticators found, init TFA flow
          $_SESSION['pending_mailcow_cc_username'] = $user;
          $_SESSION['pending_mailcow_cc_role'] = "user";
          $_SESSION['pending_tfa_methods'] = $authenticators['additional'];
          unset($_SESSION['ldelay']);
          $_SESSION['return'][] =  array(
            'type' => 'success',
            'log' => array(__FUNCTION__, $user, '*', 'Provider: mailcow'),
            'msg' => array('logged_in_as', $user)
          );
          return "pending";
        } else if (!isset($authenticators['additional']) || !is_array($authenticators['additional']) || count($authenticators['additional']) == 0) {
          // no authenticators found, login successfull
          if (!$is_internal){
            unset($_SESSION['ldelay']);
            // Reactivate TFA if it was set to "deactivate TFA for next login"
            $stmt = $pdo->prepare("UPDATE `tfa` SET `active`='1' WHERE `username` = :user");
            $stmt->execute(array(':user' => $user));
            // Check force_tfa: only force setup if NO TFA exists at all
            if (intval($row['attributes']['force_tfa']) == 1 && !tfa_exists($user)) {
              $_SESSION['pending_tfa_setup'] = true;
            }
            $_SESSION['return'][] =  array(
              'type' => 'success',
              'log' => array(__FUNCTION__, $user, '*', 'Provider: mailcow'),
              'msg' => array('logged_in_as', $user)
            );
          }
          return "user";
        }
        // TFA accounts use app passwords in mail clients
        $denied = true;
      }
    break;
  }

  return false;
}
function apppass_login($user, $pass, $extra = null, &$denied = false){
  global $pdo;

  $is_internal = $extra['is_internal'];

  if (!filter_var($user, FILTER_VALIDATE_EMAIL) && !ctype_alnum(str_replace(array('_', '.', '-'), '', $user))) {
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'malformed_username'
      );
    }
    return false;
  }

  $extra['service'] = !isset($extra['service']) ? 'NONE' : $extra['service'];
  if (!$is_internal && $extra['service'] == 'NONE') {
    return false;
  }

  // fetch app password data, inactive ones too: their right password is denied, not failed
  $stmt = $pdo->prepare("SELECT `app_passwd`.*, `app_passwd`.`password` as `password`, `app_passwd`.`id` as `app_passwd_id`,
    `mailbox`.`active` as `mailbox_active`, `domain`.`active` as `domain_active`, `mailbox`.`attributes` as `mailbox_attributes` FROM `app_passwd`
    INNER JOIN `mailbox` ON `mailbox`.`username` = `app_passwd`.`mailbox`
    INNER JOIN `domain` ON `mailbox`.`domain` = `domain`.`domain`
    WHERE `mailbox`.`kind` NOT REGEXP 'location|thing|group'
      AND `app_passwd`.`mailbox` = :user"
  );
  // fetch password data
  $stmt->execute(array(
    ':user' => $user,
  ));
  $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);

  foreach ($rows as $row) {
    // verify password
    if (verify_hash($row['password'], $pass) === false) {
      continue;
    }

    $key = strtolower($extra['service']) . '_access';
    $mailbox_attributes = json_decode($row['mailbox_attributes'], true);
    // the protocols of the mailbox only limit direct user access, app passwords have their own
    if ($row['active'] != '1' || $row['mailbox_active'] != '1' || $row['domain_active'] != '1'
      || ($mailbox_attributes['shared'] ?? '0') == '1'
      || ($extra['service'] != 'NONE' && $row[$key] != '1')) {
      // right password, but the app password does not allow this login
      $denied = true;
      continue;
    }

    $_SESSION['app_passwd_id'] = $row['app_passwd_id'];
    unset($_SESSION['ldelay']);
    return "user";
  }

  return false;
}
// Token sign-in (SASL OAUTHBEARER and XOAUTH2) for IMAP, POP3, Sieve and SMTP.
// The password slot carries an access token, which is one of two kinds, told apart by shape and each
// checked by its own verifier:
//   - a JWT from the OIDC issuer the mailbox's domain trusts (domain_token_issuer), or
//   - an opaque token from mailcow's own OAuth2 provider (oauth_access_tokens).
// A verified token must name this mailbox; both kinds then pass the same checks as a password login.
// Returns "user" on success. $denied is set when the token is valid, but the mailbox does not allow
// the login, which is not a failed login for netfilter.
function token_login($user, $token, $service, &$denied = false){
  $user = strtolower(trim((string)$user));
  if (!filter_var($user, FILTER_VALIDATE_EMAIL) || !is_string($token) || $token === '') {
    return false;
  }

  if (substr_count($token, '.') === 2) {
    // a JSON Web Token: header.payload.signature
    $verified = token_verify_oidc($user, $token);
  }
  elseif (preg_match('/^[A-Fa-f0-9]{40}$/', $token)) {
    // an opaque mailcow OAuth2 access token
    $verified = token_verify_mailcow($user, $token);
  }
  else {
    // not a token shape we issue sign-ins for
    return false;
  }
  if (!$verified) {
    return false;
  }

  return token_mailbox_access($user, $service, $denied);
}
// A JWT from the OpenID Connect issuer the mailbox's domain trusts. The issuer is per domain, so the
// IdP of one domain can never sign in to another domain's mailboxes, whatever addresses its tokens
// carry. Returns true when the token is valid and names $user, false otherwise.
function token_verify_oidc($user, $token){
  global $pdo;

  $domain = substr($user, strrpos($user, '@') + 1);
  $stmt = $pdo->prepare("SELECT `issuer`, `audiences`, `claim` FROM `domain_token_issuer` WHERE `domain` = :domain");
  $stmt->execute(array(':domain' => $domain));
  $trust = $stmt->fetch(PDO::FETCH_ASSOC);
  if (!$trust) {
    // no token sign-in for this domain
    return false;
  }

  $claims = token_verify($trust['issuer'], $token);
  // a token without an expiry would stay valid for good
  if ($claims === false || !isset($claims['exp']) || ($claims['iss'] ?? null) !== $trust['issuer']) {
    return false;
  }
  $audiences = json_decode($trust['audiences'], true);
  if (!empty($audiences)) {
    $aud = isset($claims['aud']) ? (array)$claims['aud'] : array();
    if (isset($claims['azp'])) {
      $aud[] = $claims['azp'];
    }
    if (empty(array_intersect($audiences, $aud))) {
      return false;
    }
  }
  $address = $claims[$trust['claim']] ?? null;
  if (!is_string($address) || strtolower(trim($address)) !== $user) {
    return false;
  }
  // an address the IdP itself has not verified does not prove the mailbox is the user's
  if ($trust['claim'] == 'email' && ($claims['email_verified'] ?? true) === false) {
    return false;
  }
  return true;
}
// An opaque access token from mailcow's own OAuth2 provider (a row in oauth_access_tokens). mailcow
// is the single issuer, so there is no per-domain trust here: the gate is that the token's client is
// allowed to sign in to mail at all (oauth_clients.allow_mailbox_login), the token is a live
// profile-scoped token, and it names $user. Returns true or false. Off for every client by default.
function token_verify_mailcow($user, $token){
  global $pdo;

  $stmt = $pdo->prepare("SELECT `t`.`user_id`, `t`.`scope`, `t`.`expires`, `c`.`allow_mailbox_login`
    FROM `oauth_access_tokens` `t`
    INNER JOIN `oauth_clients` `c` ON `c`.`client_id` = `t`.`client_id`
    WHERE `t`.`access_token` = :token");
  $stmt->execute(array(':token' => $token));
  $row = $stmt->fetch(PDO::FETCH_ASSOC);
  if (!$row || intval($row['allow_mailbox_login']) !== 1) {
    // unknown token, or a client that may not sign in to mail
    return false;
  }
  // a token without an expiry, or past it, does not sign in
  if (empty($row['expires']) || strtotime((string)$row['expires']) <= time()) {
    return false;
  }
  $scopes = preg_split('/\s+/', trim((string)$row['scope']), -1, PREG_SPLIT_NO_EMPTY);
  if (!in_array('profile', $scopes, true)) {
    return false;
  }
  return is_string($row['user_id']) && strtolower(trim($row['user_id'])) === $user;
}
// The mailbox checks a token login shares with a password login: the mailbox and its domain are
// active, it is not a shared mailbox, and it allows this protocol. Returns "user" when the login is
// allowed. $denied is set when the mailbox exists but does not allow the login, which is not a failed
// login for netfilter.
function token_mailbox_access($user, $service, &$denied = false){
  global $pdo;

  $stmt = $pdo->prepare("SELECT `mailbox`.`active`, `mailbox`.`attributes`, `domain`.`active` AS `d_active`
    FROM `mailbox`
    INNER JOIN `domain` ON `mailbox`.`domain` = `domain`.`domain`
    WHERE `kind` NOT REGEXP 'location|thing|group'
      AND `username` = :user");
  $stmt->execute(array(':user' => $user));
  $row = $stmt->fetch(PDO::FETCH_ASSOC);
  if (!$row) {
    return false;
  }
  $attributes = json_decode($row['attributes'], true);
  $service = !empty($service) ? $service : 'NONE';
  $key = strtolower($service) . '_access';
  if ($row['active'] != '1' || $row['d_active'] != '1'
    || ($attributes['shared'] ?? '0') == '1'
    || ($service != 'NONE' && isset($attributes[$key]) && $attributes[$key] != '1')) {
    $denied = true;
    return false;
  }
  return "user";
}
// Verifies a JWT access token with the signing keys of $issuer and returns its claims, or false.
// Signature, expiry and not-before are checked here, the claims by the caller.
function token_verify($issuer, $token){
  \Firebase\JWT\JWT::$leeway = 30;
  foreach (array(false, true) as $refresh) {
    $keys = token_issuer_keys($issuer, $refresh);
    try {
      // the algorithm is bound to each key, a token cannot choose another one
      $keyset = \Firebase\JWT\JWK::parseKeySet(array('keys' => $keys), 'RS256');
      return json_decode(json_encode(\Firebase\JWT\JWT::decode($token, $keyset)), true);
    }
    catch (\UnexpectedValueException $e) {
      // a key id that is not in the cache: the issuer may have rotated its keys, fetch them once more
      if (!$refresh && str_contains($e->getMessage(), '"kid"')) {
        continue;
      }
      return false;
    }
    catch (\Throwable $e) {
      // malformed token, unsupported algorithm
      return false;
    }
  }
  return false;
}
// The signing keys of a token issuer, found through its OIDC discovery document and cached in Redis
// for an hour. $refresh skips the cache, for a key id not in it, at most once a minute per issuer,
// so tokens with made-up key ids cannot make mailcow hammer the IdP. If the IdP cannot be reached,
// cached keys are used even when older.
function token_issuer_keys($issuer, $refresh = false){
  global $redis;

  $cached = null;
  try {
    $cached = json_decode((string)$redis->hGet('TOKEN_ISSUER_KEYS', $issuer), true);
  }
  catch (RedisException $e) {
  }
  $now = time();
  $has_cache = is_array($cached) && isset($cached['fetched'], $cached['keys']);
  if ($has_cache) {
    $age = $now - intval($cached['fetched']);
    if ($age < ($refresh ? 60 : 3600)) {
      return $cached['keys'];
    }
  }

  try {
    $discovery = token_issuer_fetch(rtrim($issuer, '/') . '/.well-known/openid-configuration');
    if (($discovery['issuer'] ?? null) !== $issuer || !is_string($discovery['jwks_uri'] ?? null)) {
      throw new \Mailcow\Auth\IdpUnavailable('The discovery document names another issuer or no jwks_uri');
    }
    $jwks = token_issuer_fetch($discovery['jwks_uri']);
    $keys = array();
    foreach (($jwks['keys'] ?? array()) as $jwk) {
      // signing keys only, an IdP publishes its encryption keys in the same set
      if (is_array($jwk) && ($jwk['use'] ?? 'sig') === 'sig') {
        $keys[] = $jwk;
      }
    }
    if (empty($keys)) {
      throw new \Mailcow\Auth\IdpUnavailable('The issuer publishes no signing keys');
    }
  }
  catch (\Mailcow\Auth\IdpUnavailable $e) {
    if ($has_cache) {
      return $cached['keys'];
    }
    throw $e;
  }

  try {
    $redis->hSet('TOKEN_ISSUER_KEYS', $issuer, json_encode(array('fetched' => $now, 'keys' => $keys)));
  }
  catch (RedisException $e) {
  }
  return $keys;
}
function token_issuer_fetch($url){
  $curl = curl_init($url);
  curl_setopt($curl, CURLOPT_RETURNTRANSFER, true);
  curl_setopt($curl, CURLOPT_CONNECTTIMEOUT, 5);
  curl_setopt($curl, CURLOPT_TIMEOUT, 10);
  curl_setopt($curl, CURLOPT_PROTOCOLS, CURLPROTO_HTTP | CURLPROTO_HTTPS);
  curl_setopt($curl, CURLOPT_FOLLOWLOCATION, false);
  curl_setopt($curl, CURLOPT_USERAGENT, 'mailcow');
  $response = curl_exec($curl);
  $code = curl_getinfo($curl, CURLINFO_RESPONSE_CODE);
  $error = curl_error($curl);
  curl_close($curl);
  if ($response === false || $code != 200) {
    throw new \Mailcow\Auth\IdpUnavailable('GET ' . $url . ' failed: ' . ($error !== '' ? $error : 'HTTP ' . $code));
  }
  $json = json_decode($response, true);
  if (!is_array($json)) {
    throw new \Mailcow\Auth\IdpUnavailable('GET ' . $url . ' returned no JSON');
  }
  return $json;
}
// Keycloak REST Api Flow - auth user by mailcow_password attribute
// This password will be used for direct UI, IMAP and SMTP Auth
// To use direct user credentials, only Authorization Code Flow is valid
function keycloak_mbox_login_rest($user, $pass, $extra = null){
  global $pdo;
  global $iam_provider;
  global $iam_settings;

  $is_internal = $extra['is_internal'];
  $create = $extra['create'];

  if (!filter_var($user, FILTER_VALIDATE_EMAIL) && !ctype_alnum(str_replace(array('_', '.', '-'), '', $user))) {
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'malformed_username'
      );
    }
    return false;
  }
  if (!$iam_provider) {
    throw new \Mailcow\Auth\IdpUnavailable('Keycloak is not configured completely');
  }

  // get access_token for service account of mailcow client
  $admin_token = identity_provider("get-keycloak-admin-token");
  if (!$admin_token) {
    throw new \Mailcow\Auth\IdpUnavailable('Could not get an admin token from Keycloak');
  }

  // get the mailcow_password attribute from keycloak user
  $url = "{$iam_settings['server_url']}/admin/realms/{$iam_settings['realm']}/users";
  // as string, http_build_query() would send exact=1 and Keycloak would search for substrings
  $queryParams = array('email' => $user, 'exact' => 'true');
  $queryString = http_build_query($queryParams);
  $curl = curl_init();
  curl_setopt($curl, CURLOPT_TIMEOUT, 7);
  curl_setopt($curl, CURLOPT_URL, $url . '?' . $queryString);
  curl_setopt($curl, CURLOPT_RETURNTRANSFER, true);
  curl_setopt($curl, CURLOPT_HTTPHEADER, array(
      'Authorization: Bearer ' . $admin_token,
      'Content-Type: application/json'
  ));
  if (intval($iam_settings['ignore_ssl_error']) == 1) {
    curl_setopt($curl, CURLOPT_SSL_VERIFYPEER, false);
    curl_setopt($curl, CURLOPT_SSL_VERIFYHOST, 0);
  }
  $users = json_decode(curl_exec($curl), true);
  $code = curl_getinfo($curl, CURLINFO_HTTP_CODE);
  curl_close($curl);
  // the password is checked below, a failed request is never a wrong password
  if ($code != 200) {
    throw new \Mailcow\Auth\IdpUnavailable('Keycloak returned HTTP ' . $code);
  }
  // exact=true can still return several users with that email, only the exact address counts
  if (is_array($users)) {
    $users = array_values(array_filter($users, fn($u) => is_array($u) && strcasecmp((string)($u['email'] ?? ''), $user) === 0));
  }
  if (!is_array($users) || count($users) != 1) {
    return false;
  }
  $user_res = $users[0];
  if (empty($user_res['enabled'])) {
    return false;
  }
  if (!isset($user_res['attributes']['mailcow_password']) || !is_array($user_res['attributes']['mailcow_password'])){
    $_SESSION['return'][] =  array(
      'type' => 'danger',
      'log' => array(__FUNCTION__, $user, '*', 'User has no mailcow_password attribute'),
      'msg' => 'generic_server_error'
    );
    return false;
  }
  if (empty($user_res['attributes']['mailcow_password'][0])){
    $_SESSION['return'][] =  array(
      'type' => 'danger',
      'log' => array(__FUNCTION__, $user, '*', "User's mailcow_password attribute is empty"),
      'msg' => 'generic_server_error'
    );
    return false;
  }

  // validate mailcow_password
  $mailcow_password = $user_res['attributes']['mailcow_password'][0];
  // Keycloak returns binary LDAP attributes like userPassword Base64 encoded
  if (substr($mailcow_password, 0, 1) != '{') {
    $decoded_password = base64_decode($mailcow_password, true);
    if ($decoded_password !== false && substr($decoded_password, 0, 1) == '{') {
      $mailcow_password = $decoded_password;
    }
  }
  if (!verify_hash($mailcow_password, $pass)) {
    return false;
  }

  // get mapped template
  $name = trim(($user_res['firstName'] ?? '') . ' ' . ($user_res['lastName'] ?? ''));
  $idp_login = \Mailcow\Auth\AuthModule::fromGlobals()->idp;
  $mapped_template = $idp_login->mappedTemplate($user_res['attributes']['mailcow_template'] ?? array());

  if (!$create) {
    if (!$idp_login->verifyLink('keycloak', $user, (string)($user_res['id'] ?? ''))) {
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*', 'The mailbox is linked to another IdP user'),
        'msg' => 'generic_server_error'
      );
      return false;
    }
    // login success
    $update_template = $idp_login->templateFor($user, $mapped_template);
    if ($update_template !== null) {
      // update user
      $_SESSION['access_all_exception'] = '1';
      mailbox('edit', 'mailbox_from_template', array(
        'username' => $user,
        'name' => $name,
        'template' => $update_template
      ));
      $_SESSION['access_all_exception'] = '0';
    }
    return 'user';
  }

  // check if login provisioning is enabled before creating user
  if (!$iam_settings['login_provisioning']){
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, "Auto-create users on login is deactivated"),
        'msg' => 'login_failed'
      );
    }
    return false;
  }
  // check if matching attribute exist
  if ($mapped_template === null) {
    if (!empty($iam_settings['default_template'])) {
      $mbox_template = $iam_settings['default_template'];
    } else {
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*', 'No matching attribute mapping was found'),
        'msg' => 'generic_server_error'
      );
      return false;
    }
  } else {
    $mbox_template = $mapped_template;
  }

  if (!$idp_login->mayCreate('keycloak', $user, (string)($user_res['id'] ?? ''))) {
    $_SESSION['return'][] =  array(
      'type' => 'danger',
      'log' => array(__FUNCTION__, $user, '*', 'The IdP user is linked to another mailbox'),
      'msg' => 'generic_server_error'
    );
    return false;
  }

  // create mailbox
  $_SESSION['access_all_exception'] = '1';
  $create_res = mailbox('add', 'mailbox_from_template', array(
    'domain' => explode('@', $user)[1],
    'local_part' => explode('@', $user)[0],
    'name' => $name,
    'authsource' => 'keycloak',
    'template' => $mbox_template
  ));
  $_SESSION['access_all_exception'] = '0';
  if (!$create_res){
    clear_session();
    $_SESSION['return'][] =  array(
      'type' => 'danger',
      'log' => array(__FUNCTION__, $user, '*', 'Could not create mailbox on login'),
      'msg' => 'generic_server_error'
    );
    return false;
  }
  $idp_login->storeLink('keycloak', $user, (string)($user_res['id'] ?? ''));

  return 'user';
}
function ldap_mbox_login($user, $pass, $extra = null){
  global $pdo;
  global $iam_provider;
  global $iam_settings;

  $is_internal = $extra['is_internal'];
  $create = $extra['create'];

  if (!filter_var($user, FILTER_VALIDATE_EMAIL) && !ctype_alnum(str_replace(array('_', '.', '-'), '', $user))) {
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*'),
        'msg' => 'malformed_username'
      );
    }
    return false;
  }
  if (!$iam_provider) {
    // identity_provider('init') could not connect
    throw new \Mailcow\Auth\IdpUnavailable('No connection to the LDAP server');
  }

  try {
    $ldap_query = $iam_provider->query();
    if (!empty($iam_settings['filter'])) {
      $ldap_query = $ldap_query->rawFilter($iam_settings['filter']);
    }
    $ldap_query = $ldap_query->where($iam_settings['username_field'], '=', $user)
      ->select(array_values(array_filter(array_merge([$iam_settings['username_field'], $iam_settings['attribute_field'], 'displayname', 'distinguishedname', 'dn'],
        \Mailcow\Identity\Directory\LdapDirectory::idAttributes($iam_settings['id_attribute'] ?? '')))));

    $entries = $ldap_query->get();
  } catch (Exception $e) {
    throw new \Mailcow\Auth\IdpUnavailable('LDAP search failed: ' . $e->getMessage(), 0, $e);
  }
  // the login name must identify exactly one entry, several matches are ambiguous
  if (!is_array($entries) || count($entries) != 1) {
    return false;
  }
  $user_res = reset($entries);
  $idp_login = \Mailcow\Auth\AuthModule::fromGlobals()->idp;
  if (!$idp_login->verifyLdapPassword($iam_provider, (string)$user_res['dn'], (string)$pass)) {
    return false;
  }

  // get mapped template
  $mapped_template = $idp_login->mappedTemplate($user_res[$iam_settings['attribute_field']] ?? array());
  $external_id = \Mailcow\Identity\Directory\LdapDirectory::entryId($user_res, $iam_settings['id_attribute'] ?? '');

  if (!$create) {
    if (!$idp_login->verifyLink('ldap', $user, $external_id)) {
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*', 'The mailbox is linked to another IdP user'),
        'msg' => 'generic_server_error'
      );
      return false;
    }
    // login success
    $update_template = $idp_login->templateFor($user, $mapped_template);
    if ($update_template !== null) {
      // update user
      $_SESSION['access_all_exception'] = '1';
      mailbox('edit', 'mailbox_from_template', array(
        'username' => $user,
        'name' => $user_res['displayname'][0],
        'template' => $update_template
      ));
      $_SESSION['access_all_exception'] = '0';
    }
    return 'user';
  }

  // check if login provisioning is enabled before creating user
  if (!$iam_settings['login_provisioning']){
    if (!$is_internal){
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, "Auto-create users on login is deactivated"),
        'msg' => 'login_failed'
      );
    }
    return false;
  }
  // check if matching attribute exist
  if ($mapped_template === null) {
    if (!empty($iam_settings['default_template'])) {
      $mbox_template = $iam_settings['default_template'];
    } else {
      $_SESSION['return'][] =  array(
        'type' => 'danger',
        'log' => array(__FUNCTION__, $user, '*', 'No matching attribute mapping was found'),
        'msg' => 'generic_server_error'
      );
      return false;
    }
  } else {
    $mbox_template = $mapped_template;
  }

  if (!$idp_login->mayCreate('ldap', $user, $external_id)) {
    $_SESSION['return'][] =  array(
      'type' => 'danger',
      'log' => array(__FUNCTION__, $user, '*', 'The IdP user is linked to another mailbox'),
      'msg' => 'generic_server_error'
    );
    return false;
  }

  // create mailbox
  $_SESSION['access_all_exception'] = '1';
  $create_res = mailbox('add', 'mailbox_from_template', array(
    'domain' => explode('@', $user)[1],
    'local_part' => explode('@', $user)[0],
    'name' => $user_res['displayname'][0],
    'authsource' => 'ldap',
    'template' => $mbox_template
  ));
  $_SESSION['access_all_exception'] = '0';
  if (!$create_res){
    clear_session();
    $_SESSION['return'][] =  array(
      'type' => 'danger',
      'log' => array(__FUNCTION__, $user, '*', 'Could not create mailbox on login'),
      'msg' => 'generic_server_error'
    );
    return false;
  }
  $idp_login->storeLink('ldap', $user, $external_id);

  return 'user';
}
