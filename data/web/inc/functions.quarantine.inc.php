<?php
use PHPMailer\PHPMailer\PHPMailer;
use PHPMailer\PHPMailer\SMTP;
use PHPMailer\PHPMailer\Exception;
function quarantine($_action, $_data = null) {
	global $pdo;
	global $redis;
	global $lang;
	$_data_log = $_data;
  switch ($_action) {
    case 'quick_delete':
      // Dont return results, just log
      $hash = trim($_data);
      if (preg_match("/^([a-f0-9]{64})$/", $hash) === false) {
        logger(array('return' => array(
          array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          )
        )));
        return false;
      }
      $stmt = $pdo->prepare('SELECT `id` FROM `quarantine` LEFT OUTER JOIN `user_acl` ON `user_acl`.`username` = `rcpt`
        WHERE `qhash` = :hash
          AND user_acl.quarantine = 1
          AND rcpt IN (SELECT username FROM mailbox)');
      $stmt->execute(array(':hash' => $hash));
      $row = $stmt->fetch(PDO::FETCH_ASSOC);
      if (empty($row['id']) || !is_numeric($row['id'])) {
        logger(array('return' => array(
          array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          )
        )));
        return false;
      }
      else {
        $stmt = $pdo->prepare("DELETE FROM `quarantine` WHERE id = :id");
        $stmt->execute(array(
          ':id' => $row['id']
        ));
      }
      logger(array('return' => array(
        array(
          'type' => 'success',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => array('item_deleted', $row['id'])
        )
      )));
    break;
    case 'quick_release':
      // Dont return results, just log
      $hash = trim($_data);
      if (preg_match("/^([a-f0-9]{64})$/", $hash) === false) {
        logger(array('return' => array(
          array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          )
        )));
        return false;
      }
      $stmt = $pdo->prepare('SELECT `id` FROM `quarantine` LEFT OUTER JOIN `user_acl` ON `user_acl`.`username` = `rcpt`
        WHERE `qhash` = :hash
          AND `user_acl`.`quarantine` = 1
          AND `username` IN (SELECT `username` FROM `mailbox`)');
      $stmt->execute(array(':hash' => $hash));
      $row = $stmt->fetch(PDO::FETCH_ASSOC);
      if (empty($row['id']) || !is_numeric($row['id'])) {
        logger(array('return' => array(
          array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          )
        )));
        return false;
      }
      else {
        $stmt = $pdo->prepare('SELECT `msg`, `qid`, `sender`, `rcpt` FROM `quarantine` WHERE `id` = :id');
        $stmt->execute(array(':id' => $row['id']));
        $detail_row = $stmt->fetch(PDO::FETCH_ASSOC);
        $sender = !empty($detail_row['sender']) ? $detail_row['sender'] : 'sender-unknown@rspamd';
        if (!empty(gethostbynamel('postfix-mailcow'))) {
          $postfix = 'postfix-mailcow';
        }
        if (!empty(gethostbynamel('postfix'))) {
          $postfix = 'postfix';
        }
        else {
          logger(array('return' => array(
            array(
              'type' => 'warning',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('release_send_failed', 'Cannot determine Postfix host')
            )
          )));
        return false;
        }
        try {
          $release_format = $redis->Get('Q_RELEASE_FORMAT');
        }
        catch (RedisException $e) {
          logger(array('return' => array(
            array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('redis_error', $e)
            )
          )));
          return false;
        }
        if ($release_format == 'attachment') {
          try {
            $mail = new PHPMailer(true);
            $mail->isSMTP();
            $mail->SMTPDebug = 0;
            $mail->SMTPOptions = array(
              'ssl' => array(
                  'verify_peer' => false,
                  'verify_peer_name' => false,
                  'allow_self_signed' => true
              )
            );
            if (!empty(gethostbynamel('postfix-mailcow'))) {
              $postfix = 'postfix-mailcow';
            }
            if (!empty(gethostbynamel('postfix'))) {
              $postfix = 'postfix';
            }
            else {
              logger(array('return' => array(
                array(
                  'type' => 'warning',
                  'log' => array(__FUNCTION__, $_action, $_data_log),
                  'msg' => array('release_send_failed', 'Cannot determine Postfix host')
                )
              )));
              return false;
            }
            $mail->Host = $postfix;
            $mail->Port = 590;
            $mail->setFrom($sender);
            $mail->CharSet = 'UTF-8';
            $mail->Subject = sprintf($lang['quarantine']['release_subject'], $detail_row['qid']);
            $mail->addAddress($detail_row['rcpt']);
            $mail->IsHTML(false);
            $msg_tmpf = tempnam("/tmp", $detail_row['qid']);
            file_put_contents($msg_tmpf, $detail_row['msg']);
            $mail->addAttachment($msg_tmpf, $detail_row['qid'] . '.eml');
            $mail->Body = sprintf($lang['quarantine']['release_body']);
            $mail->send();
            unlink($msg_tmpf);
          }
          catch (phpmailerException $e) {
            unlink($msg_tmpf);
            logger(array('return' => array(
              array(
                'type' => 'warning',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => array('release_send_failed', $e->errorMessage())
              )
            )));
            return false;
          }
        }
        elseif ($release_format == 'raw') {
          $detail_row['msg'] = preg_replace('/^X-Spam-Flag: (.*)/m', 'X-Pre-Release-Spam-Flag: $1', $detail_row['msg']);
          // dot-stuffing per RFC5321 4.5.2: escape leading dots
          $detail_row['msg'] = preg_replace('~^\.~m', '..', $detail_row['msg']);
          $postfix_talk = array(
            array('220', 'HELO quarantine' . chr(10)),
            array('250', 'MAIL FROM: ' . $sender . chr(10)),
            array('250', 'RCPT TO: ' . $detail_row['rcpt'] . chr(10)),
            array('250', 'DATA' . chr(10)),
            array('354', $detail_row['msg'] . chr(10) . '.' . chr(10)),
            array('250', 'QUIT' . chr(10)),
            array('221', '')
          );
          // Thanks to https://stackoverflow.com/questions/6632399/given-an-email-as-raw-text-how-can-i-send-it-using-php
          $smtp_connection = fsockopen($postfix, 590, $errno, $errstr, 1);
          if (!$smtp_connection) {
            logger(array('return' => array(
              array(
                'type' => 'warning',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => 'Cannot connect to Postfix'
              )
            )));
            return false;
          }
          for ($i=0; $i < count($postfix_talk); $i++) {
            $smtp_resource = fgets($smtp_connection, 256);
            if (substr($smtp_resource, 0, 3) !== $postfix_talk[$i][0]) {
              $ret = substr($smtp_resource, 0, 3);
              $ret = (empty($ret)) ? '-' : $ret;
              logger(array('return' => array(
                array(
                  'type' => 'warning',
                  'log' => array(__FUNCTION__, $_action, $_data_log),
                  'msg' => 'Postfix returned SMTP code ' . $smtp_resource . ', expected ' . $postfix_talk[$i][0]
                )
              )));
            return false;
            }
            if ($postfix_talk[$i][1] !== '')  {
              fputs($smtp_connection, $postfix_talk[$i][1]);
            }
          }
          fclose($smtp_connection);
        }
        $stmt = $pdo->prepare("DELETE FROM `quarantine` WHERE id = :id");
        $stmt->execute(array(
          ':id' => $row['id']
        ));
      }
    logger(array('return' => array(
      array(
        'type' => 'success',
        'log' => array(__FUNCTION__, $_action, $_data_log),
        'msg' => array('item_released', $hash)
      )
    )));
    break;
    case 'delete':
      if (!is_array($_data['id'])) {
        $ids = array();
        $ids[] = $_data['id'];
      }
      else {
        $ids = $_data['id'];
      }
      if (!isset($_SESSION['acl']['quarantine']) || $_SESSION['acl']['quarantine'] != "1" ) {
        $_SESSION['return'][] = array(
          'type' => 'danger',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => 'access_denied'
        );
        return false;
      }
      foreach ($ids as $id) {
        if (!is_numeric($id)) {
          $_SESSION['return'][] = array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          );
          continue;
        }
        $stmt = $pdo->prepare('SELECT `rcpt` FROM `quarantine` WHERE `id` = :id');
        $stmt->execute(array(':id' => $id));
        $row = $stmt->fetch(PDO::FETCH_ASSOC);
        if (!hasMailboxObjectAccess($_SESSION['mailcow_cc_username'], $_SESSION['mailcow_cc_role'], $row['rcpt']) && $_SESSION['mailcow_cc_role'] != 'admin') {
          $_SESSION['return'][] = array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          );
          continue;
        }
        else {
          $stmt = $pdo->prepare("DELETE FROM `quarantine` WHERE `id` = :id");
          $stmt->execute(array(
            ':id' => $id
          ));
        }
        $_SESSION['return'][] = array(
          'type' => 'success',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => array('item_deleted', $id)
        );
      }
    break;
    case 'edit':
      if (!isset($_SESSION['acl']['quarantine']) || $_SESSION['acl']['quarantine'] != "1" ) {
        $_SESSION['return'][] = array(
          'type' => 'danger',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => 'access_denied'
        );
        return false;
      }
      // Edit settings
      if ($_data['action'] == 'settings') {
        if ($_SESSION['mailcow_cc_role'] != "admin") {
          $_SESSION['return'][] = array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          );
          return false;
        }
        $retention_size = $_data['retention_size'];
        if ($_data['release_format'] == 'attachment' || $_data['release_format'] == 'raw') {
          $release_format = $_data['release_format'];
        }
        else {
          $release_format = 'raw';
        }
        $max_size = $_data['max_size'];
        if ($_data['max_score'] == "") {
          $max_score = '';
        }
        else {
          $max_score = floatval($_data['max_score']);
        }
        $max_age = intval($_data['max_age']);
        $subject = $_data['subject'];
        if (!filter_var($_data['bcc'], FILTER_VALIDATE_EMAIL)) {
          $bcc = '';
        }
        else {
          $bcc = $_data['bcc'];
        }
        if (!filter_var($_data['redirect'], FILTER_VALIDATE_EMAIL)) {
          $redirect = '';
        }
        else {
          $redirect = $_data['redirect'];
        }
        if (!filter_var($_data['sender'], FILTER_VALIDATE_EMAIL)) {
          $sender = '';
        }
        else {
          $sender = $_data['sender'];
        }
        $html = $_data['html_tmpl'];
        if ($max_age <= 0) {
          $max_age = 365;
        }
        $exclude_domains = (array)$_data['exclude_domains'];
        try {
          $redis->Set('Q_RETENTION_SIZE', intval($retention_size));
          $redis->Set('Q_MAX_SIZE', intval($max_size));
          $redis->Set('Q_MAX_SCORE', $max_score);
          $redis->Set('Q_MAX_AGE', $max_age);
          $redis->Set('Q_EXCLUDE_DOMAINS', json_encode($exclude_domains));
          $redis->Set('Q_RELEASE_FORMAT', $release_format);
          $redis->Set('Q_SENDER', $sender);
          $redis->Set('Q_BCC', $bcc);
          $redis->Set('Q_REDIRECT', $redirect);
          $redis->Set('Q_SUBJ', $subject);
          $redis->Set('Q_HTML', $html);
        }
        catch (RedisException $e) {
          $_SESSION['return'][] = array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => array('redis_error', $e)
          );
          return false;
        }
        $_SESSION['return'][] = array(
          'type' => 'success',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => 'saved_settings'
        );
      }
      // Release item
      elseif ($_data['action'] == 'release' || $_data['action'] == 'learnham') {
        if (!is_array($_data['id'])) {
          $ids = array();
          $ids[] = $_data['id'];
        }
        else {
          $ids = $_data['id'];
        }
        foreach ($ids as $id) {
          if (!is_numeric($id)) {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => 'access_denied'
            );
            continue;
          }
          $stmt = $pdo->prepare('SELECT `msg`, `action`, `qid`, `sender`, `rcpt` FROM `quarantine` WHERE `id` = :id');
          $stmt->execute(array(':id' => $id));
          $row = $stmt->fetch(PDO::FETCH_ASSOC);
          if (!hasMailboxObjectAccess($_SESSION['mailcow_cc_username'], $_SESSION['mailcow_cc_role'], $row['rcpt']) && $_SESSION['mailcow_cc_role'] != 'admin' || empty($row['rcpt'])) {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => 'access_denied'
            );
            continue;
          }
          $sender = !empty($row['sender']) ? $row['sender'] : 'sender-unknown@rspamd';
          if (!empty(gethostbynamel('postfix-mailcow'))) {
            $postfix = 'postfix-mailcow';
          }
          if (!empty(gethostbynamel('postfix'))) {
            $postfix = 'postfix';
          }
          else {
            $_SESSION['return'][] = array(
              'type' => 'warning',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('release_send_failed', 'Cannot determine Postfix host')
            );
            continue;
          }
          try {
            $release_format = $redis->Get('Q_RELEASE_FORMAT');
          }
          catch (RedisException $e) {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('redis_error', $e)
            );
            return false;
          }
          if ($release_format == 'attachment') {
            try {
              $mail = new PHPMailer(true);
              $mail->isSMTP();
              $mail->SMTPDebug = 0;
              $mail->SMTPOptions = array(
                'ssl' => array(
                    'verify_peer' => false,
                    'verify_peer_name' => false,
                    'allow_self_signed' => true
                )
              );
              if (!empty(gethostbynamel('postfix-mailcow'))) {
                $postfix = 'postfix-mailcow';
              }
              if (!empty(gethostbynamel('postfix'))) {
                $postfix = 'postfix';
              }
              else {
                $_SESSION['return'][] = array(
                  'type' => 'warning',
                  'log' => array(__FUNCTION__, $_action, $_data_log),
                  'msg' => array('release_send_failed', 'Cannot determine Postfix host')
                );
                continue;
              }
              $mail->Host = $postfix;
              $mail->Port = 590;
              $mail->setFrom($sender);
              $mail->CharSet = 'UTF-8';
              $mail->Subject = sprintf($lang['quarantine']['release_subject'], $row['qid']);
              $mail->addAddress($row['rcpt']);
              $mail->IsHTML(false);
              $msg_tmpf = tempnam("/tmp", $row['qid']);
              file_put_contents($msg_tmpf, $row['msg']);
              $mail->addAttachment($msg_tmpf, $row['qid'] . '.eml');
              $mail->Body = sprintf($lang['quarantine']['release_body']);
              $mail->send();
              unlink($msg_tmpf);
            }
            catch (phpmailerException $e) {
              unlink($msg_tmpf);
              $_SESSION['return'][] = array(
                'type' => 'warning',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => array('release_send_failed', $e->errorMessage())
              );
              continue;
            }
          }
          elseif ($release_format == 'raw') {
            $row['msg'] = preg_replace('/^X-Spam-Flag: (.*)/m', 'X-Pre-Release-Spam-Flag: $1', $row['msg']);
            // dot-stuffing per RFC5321 4.5.2: escape leading dots
            $row['msg'] = preg_replace('~^\.~m', '..', $row['msg']);
            $postfix_talk = array(
              array('220', 'HELO quarantine' . chr(10)),
              array('250', 'MAIL FROM: ' . $sender . chr(10)),
              array('250', 'RCPT TO: ' . $row['rcpt'] . chr(10)),
              array('250', 'DATA' . chr(10)),
              array('354', $row['msg'] . chr(10) . '.' . chr(10)),
              array('250', 'QUIT' . chr(10)),
              array('221', '')
            );
            // Thanks to https://stackoverflow.com/questions/6632399/given-an-email-as-raw-text-how-can-i-send-it-using-php
            $smtp_connection = fsockopen($postfix, 590, $errno, $errstr, 1);
            if (!$smtp_connection) {
              $_SESSION['return'][] = array(
                'type' => 'warning',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => 'Cannot connect to Postfix'
              );
              return false;
            }
            for ($i=0; $i < count($postfix_talk); $i++) {
              $smtp_resource = fgets($smtp_connection, 256);
              if (substr($smtp_resource, 0, 3) !== $postfix_talk[$i][0]) {
                $ret = substr($smtp_resource, 0, 3);
                $ret = (empty($ret)) ? '-' : $ret;
                $_SESSION['return'][] = array(
                  'type' => 'warning',
                  'log' => array(__FUNCTION__, $_action, $_data_log),
                  'msg' => 'Postfix returned SMTP code ' . $smtp_resource . ', expected ' . $postfix_talk[$i][0]
                );
                return false;
              }
              if ($postfix_talk[$i][1] !== '')  {
                fputs($smtp_connection, $postfix_talk[$i][1]);
              }
            }
            fclose($smtp_connection);
          }
          $stmt = $pdo->prepare("DELETE FROM `quarantine` WHERE `id` = :id");
          $stmt->execute(array(
            ':id' => $id
          ));
          $_SESSION['return'][] = array(
            'type' => 'success',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => array('item_released', $id)
          );
          // Item was released and deleted from quarantine, now learning ham
          $curl = curl_init();
          curl_setopt($curl, CURLOPT_UNIX_SOCKET_PATH, '/var/lib/rspamd/rspamd.sock');
          curl_setopt($curl, CURLOPT_RETURNTRANSFER, 1);
          curl_setopt($curl, CURLOPT_POST, 1);
          curl_setopt($curl, CURLOPT_TIMEOUT, 30);
          curl_setopt($curl, CURLOPT_HTTPHEADER, array('Content-Type: text/plain'));
          curl_setopt($curl, CURLOPT_URL,"http://rspamd/learnham");
          curl_setopt($curl, CURLOPT_POSTFIELDS, $row['msg']);
          $response = curl_exec($curl);
          if (!curl_errno($curl)) {
            $response = json_decode($response, true);
            if (isset($response['error'])) {
              if (stripos($response['error'], 'already learned') === false) {
                $_SESSION['return'][] = array(
                  'type' => 'danger',
                  'log' => array(__FUNCTION__, $_action, $_data_log),
                  'msg' => array('ham_learn_error', $response['error'])
                );
                continue;
              }
            }
            $curl = curl_init();
            curl_setopt($curl, CURLOPT_UNIX_SOCKET_PATH, '/var/lib/rspamd/rspamd.sock');
            curl_setopt($curl, CURLOPT_RETURNTRANSFER, 1);
            curl_setopt($curl, CURLOPT_POST, 1);
            curl_setopt($curl, CURLOPT_TIMEOUT, 30);
            curl_setopt($curl, CURLOPT_HTTPHEADER, array('Content-Type: text/plain', 'Flag: 11'));
            curl_setopt($curl, CURLOPT_URL,"http://rspamd/fuzzydel");
            curl_setopt($curl, CURLOPT_POSTFIELDS, $row['msg']);
            // It is most likely not a spam hash, so we ignore any error/warning response
            // $response = curl_exec($curl);
            if (!curl_errno($curl)) {
              $curl = curl_init();
              curl_setopt($curl, CURLOPT_UNIX_SOCKET_PATH, '/var/lib/rspamd/rspamd.sock');
              curl_setopt($curl, CURLOPT_RETURNTRANSFER, 1);
              curl_setopt($curl, CURLOPT_POST, 1);
              curl_setopt($curl, CURLOPT_TIMEOUT, 30);
              curl_setopt($curl, CURLOPT_HTTPHEADER, array('Content-Type: text/plain', 'Flag: 13'));
              curl_setopt($curl, CURLOPT_URL,"http://rspamd/fuzzyadd");
              curl_setopt($curl, CURLOPT_POSTFIELDS, $row['msg']);
              $response = curl_exec($curl);
              curl_exec($curl);
              if (!curl_errno($curl)) {
                $response = json_decode($response, true);
                if (isset($response['error'])) {
                  if (stripos($response['error'], 'No content to generate fuzzy') === false) {
                    $_SESSION['return'][] = array(
                      'type' => 'warning',
                      'log' => array(__FUNCTION__, $_action, $_data_log),
                      'msg' => array('fuzzy_learn_error', $response['error'])
                    );
                  }
                }
              }
              $_SESSION['return'][] = array(
                'type' => 'success',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => array('learned_ham', $id)
              );
              continue;
            }
            else {
              $_SESSION['return'][] = array(
                'type' => 'danger',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => array('ham_learn_error', 'Curl: ' . curl_strerror(curl_errno($curl)))
              );
              continue;
            }
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('ham_learn_error', 'unknown')
            );
            continue;
          }
          else {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('ham_learn_error', 'Curl: ' . curl_strerror(curl_errno($curl)))
            );
            continue;
          }
          $_SESSION['return'][] = array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => array('ham_learn_error', 'unknown')
          );
          continue;
        }
      }
      elseif ($_data['action'] == 'learnspam') {
        if (!is_array($_data['id'])) {
          $ids = array();
          $ids[] = $_data['id'];
        }
        else {
          $ids = $_data['id'];
        }
        foreach ($ids as $id) {
          if (!is_numeric($id)) {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => 'access_denied'
            );
            continue;
          }
          $stmt = $pdo->prepare('SELECT `msg`, `rcpt`, `action` FROM `quarantine` WHERE `id` = :id');
          $stmt->execute(array(':id' => $id));
          $row = $stmt->fetch(PDO::FETCH_ASSOC);
          if (!hasMailboxObjectAccess($_SESSION['mailcow_cc_username'], $_SESSION['mailcow_cc_role'], $row['rcpt']) && $_SESSION['mailcow_cc_role'] != 'admin' || empty($row['rcpt'])) {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => 'access_denied'
            );
            continue;
          }
          $stmt = $pdo->prepare("DELETE FROM `quarantine` WHERE `id` = :id");
          $stmt->execute(array(
            ':id' => $id
          ));
          $curl = curl_init();
          curl_setopt($curl, CURLOPT_UNIX_SOCKET_PATH, '/var/lib/rspamd/rspamd.sock');
          curl_setopt($curl, CURLOPT_RETURNTRANSFER, 1);
          curl_setopt($curl, CURLOPT_POST, 1);
          curl_setopt($curl, CURLOPT_TIMEOUT, 30);
          curl_setopt($curl, CURLOPT_HTTPHEADER, array('Content-Type: text/plain'));
          curl_setopt($curl, CURLOPT_URL,"http://rspamd/learnspam");
          curl_setopt($curl, CURLOPT_POSTFIELDS, $row['msg']);
          $response = curl_exec($curl);
          if (!curl_errno($curl)) {
            $response = json_decode($response, true);
            if (isset($response['error'])) {
              if (stripos($response['error'], 'already learned') === false) {
                $_SESSION['return'][] = array(
                  'type' => 'danger',
                  'log' => array(__FUNCTION__, $_action, $_data_log),
                  'msg' => array('spam_learn_error', $response['error'])
                );
                continue;
              }
            }
            $curl = curl_init();
            curl_setopt($curl, CURLOPT_UNIX_SOCKET_PATH, '/var/lib/rspamd/rspamd.sock');
            curl_setopt($curl, CURLOPT_RETURNTRANSFER, 1);
            curl_setopt($curl, CURLOPT_POST, 1);
            curl_setopt($curl, CURLOPT_TIMEOUT, 30);
            curl_setopt($curl, CURLOPT_HTTPHEADER, array('Content-Type: text/plain', 'Flag: 13'));
            curl_setopt($curl, CURLOPT_URL,"http://rspamd/fuzzydel");
            curl_setopt($curl, CURLOPT_POSTFIELDS, $row['msg']);
            // It is most likely not a spam hash, so we ignore any error/warning response
            // $response = curl_exec($curl);
            if (!curl_errno($curl)) {
              $curl = curl_init();
              curl_setopt($curl, CURLOPT_UNIX_SOCKET_PATH, '/var/lib/rspamd/rspamd.sock');
              curl_setopt($curl, CURLOPT_RETURNTRANSFER, 1);
              curl_setopt($curl, CURLOPT_POST, 1);
              curl_setopt($curl, CURLOPT_TIMEOUT, 30);
              curl_setopt($curl, CURLOPT_HTTPHEADER, array('Content-Type: text/plain', 'Flag: 11'));
              curl_setopt($curl, CURLOPT_URL,"http://rspamd/fuzzyadd");
              curl_setopt($curl, CURLOPT_POSTFIELDS, $row['msg']);
              $response = curl_exec($curl);
              curl_exec($curl);
              if (!curl_errno($curl)) {
                $response = json_decode($response, true);
                if (isset($response['error'])) {
                  if (stripos($response['error'], 'No content to generate fuzzy') === false) {
                    $_SESSION['return'][] = array(
                      'type' => 'warning',
                      'log' => array(__FUNCTION__, $_action, $_data_log),
                      'msg' => array('fuzzy_learn_error', $response['error'])
                    );
                  }
                }
              }
              $_SESSION['return'][] = array(
                'type' => 'success',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => array('qlearn_spam', $id)
              );
              continue;
            }
            else {
              $_SESSION['return'][] = array(
                'type' => 'danger',
                'log' => array(__FUNCTION__, $_action, $_data_log),
                'msg' => array('spam_learn_error', 'Curl: ' . curl_strerror(curl_errno($curl)))
              );
              continue;
            }
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('spam_learn_error', 'unknown')
            );
            continue;
          }
          else {
            $_SESSION['return'][] = array(
              'type' => 'danger',
              'log' => array(__FUNCTION__, $_action, $_data_log),
              'msg' => array('spam_learn_error', 'Curl: ' . curl_strerror(curl_errno($curl)))
            );
            continue;
          }
          $_SESSION['return'][] = array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => array('spam_learn_error', 'unknown')
          );
          continue;
        }
      }
      return true;
    break;
    case 'get':
      if ($_SESSION['mailcow_cc_role'] == "user") {
        $stmt = $pdo->prepare('SELECT `id`, `qid`, `subject`, LOCATE("VIRUS_FOUND", `symbols`) AS `virus_flag`, `score`, `rcpt`, `sender`, `action`, UNIX_TIMESTAMP(`created`) AS `created`, `notified` FROM `quarantine` WHERE `rcpt` = :mbox');
        $stmt->execute(array(':mbox' => $_SESSION['mailcow_cc_username']));
        $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);
        while($row = array_shift($rows)) {
          $q_meta[] = $row;
        }
      }
      elseif ($_SESSION['mailcow_cc_role'] == "admin") {
        $stmt = $pdo->query('SELECT `id`, `qid`, `subject`, LOCATE("VIRUS_FOUND", `symbols`) AS `virus_flag`, `score`, `rcpt`, `sender`, `action`, UNIX_TIMESTAMP(`created`) AS `created`, `notified` FROM `quarantine`');
        $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);
        while($row = array_shift($rows)) {
          $q_meta[] = $row;
        }
      }
      else {
        $domains = array_merge(mailbox('get', 'domains'), mailbox('get', 'alias_domains'));
        foreach ($domains as $domain) {
          // Compare the domain part exactly, a regex would treat dots in the domain as wildcards
          $stmt = $pdo->prepare('SELECT `id`, `qid`, `subject`, LOCATE("VIRUS_FOUND", `symbols`) AS `virus_flag`, `score`, `rcpt`, `sender`, `action`, UNIX_TIMESTAMP(`created`) AS `created`, `notified` FROM `quarantine` WHERE SUBSTRING_INDEX(`rcpt`, "@", -1) = :domain');
          $stmt->execute(array(':domain' => $domain));
          $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);
          while($row = array_shift($rows)) {
            $q_meta[] = $row;
          }
        }
      }
      return $q_meta;
    break;
    case 'settings':
      try {
        if ($_SESSION['mailcow_cc_role'] == "admin") {
          $settings['exclude_domains'] = json_decode($redis->Get('Q_EXCLUDE_DOMAINS'), true);
        }
        $settings['max_size'] = $redis->Get('Q_MAX_SIZE');
        $settings['max_score'] = $redis->Get('Q_MAX_SCORE');
        $settings['max_age'] = $redis->Get('Q_MAX_AGE');
        $settings['retention_size'] = $redis->Get('Q_RETENTION_SIZE');
        $settings['release_format'] = $redis->Get('Q_RELEASE_FORMAT');
        $settings['subject'] = $redis->Get('Q_SUBJ');
        $settings['sender'] = $redis->Get('Q_SENDER');
        $settings['bcc'] = $redis->Get('Q_BCC');
        $settings['redirect'] = $redis->Get('Q_REDIRECT');
        $settings['html_tmpl'] = htmlspecialchars($redis->Get('Q_HTML'));
        if (empty($settings['html_tmpl'])) {
          $settings['html_tmpl'] = htmlspecialchars(file_get_contents("/tpls/quarantine.tpl"));
        }
      }
      catch (RedisException $e) {
        $_SESSION['return'][] = array(
          'type' => 'danger',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => array('redis_error', $e)
        );
        return false;
      }
      return $settings;
    break;
    case 'details':
      if (!is_numeric($_data) || empty($_data)) {
        return false;
      }
      $stmt = $pdo->prepare('SELECT * FROM `quarantine` WHERE `id`= :id');
      $stmt->execute(array(':id' => $_data));
      $row = $stmt->fetch(PDO::FETCH_ASSOC);
      if (hasMailboxObjectAccess($_SESSION['mailcow_cc_username'], $_SESSION['mailcow_cc_role'], $row['rcpt']) || $_SESSION['mailcow_cc_role'] == 'admin') {
        return $row;
      }
      logger(array('return' => array(
        array(
          'type' => 'danger',
          'log' => array(__FUNCTION__, $_action, $_data_log),
          'msg' => 'access_denied'
        )
      )));
      return false;
    break;
    case 'hash_details':
      $hash = trim($_data);
      if (preg_match("/^([a-f0-9]{64})$/", $hash) === false) {
        logger(array('return' => array(
          array(
            'type' => 'danger',
            'log' => array(__FUNCTION__, $_action, $_data_log),
            'msg' => 'access_denied'
          )
        )));
        return false;
      }
      $stmt = $pdo->prepare('SELECT * FROM `quarantine` WHERE `qhash` = :hash');
      $stmt->execute(array(':hash' => $hash));
      return $stmt->fetch(PDO::FETCH_ASSOC);
    break;
  }
}

function quarantine_review_evidence($symbols, $labels, $fallback) {
  if (!is_array($symbols)) {
    $symbols = array();
  }
  $normalized = array();
  foreach ($symbols as $symbol) {
    if (!is_array($symbol) || !isset($symbol['name']) || !isset($symbol['score']) || !is_numeric($symbol['score'])) {
      continue;
    }
    $name = strtoupper((string)$symbol['name']);
    if (!preg_match('/^[A-Z0-9_]+$/', $name)) {
      continue;
    }
    $normalized[] = array(
      'name' => $name,
      'score' => (float)$symbol['score'],
      'label' => $labels[$name] ?? $fallback
    );
  }
  usort($normalized, function ($left, $right) {
    return abs($right['score']) <=> abs($left['score']);
  });
  $positive = array_values(array_filter($normalized, function ($symbol) {
    return $symbol['score'] > 0;
  }));
  $negative = array_values(array_filter($normalized, function ($symbol) {
    return $symbol['score'] < 0;
  }));
  return array(
    'positive' => array_slice($positive, 0, 4),
    'negative' => array_slice($negative, 0, 4),
    'all' => $normalized
  );
}

function quarantine_review_threshold_pair($low, $high, $source) {
  if (!is_numeric($low) || !is_numeric($high) ||
      !in_array($source, array('mailbox', 'server'), true)) {
    return false;
  }
  $low = (float)$low;
  $high = (float)$high;
  if (!is_finite($low) || !is_finite($high) || $low <= 0 || $high <= $low) {
    return false;
  }
  return array('low' => $low, 'high' => $high, 'source' => $source);
}

function quarantine_review_subject($subject, $missing_label) {
  $subject = trim((string)$subject);
  return ($subject === '') ? $missing_label : $subject;
}

function quarantine_review_rspamd_thresholds($response) {
  $actions = json_decode($response, true);
  if (!is_array($actions)) {
    return false;
  }
  $thresholds = array();
  foreach ($actions as $action) {
    if (!is_array($action) || !isset($action['action']) || !isset($action['value'])) {
      continue;
    }
    if ($action['action'] === 'add header') {
      if (array_key_exists('low', $thresholds)) {
        return false;
      }
      $thresholds['low'] = $action['value'];
    }
    elseif ($action['action'] === 'reject') {
      if (array_key_exists('high', $thresholds)) {
        return false;
      }
      $thresholds['high'] = $action['value'];
    }
  }
  if (!isset($thresholds['low']) || !isset($thresholds['high'])) {
    return false;
  }
  return quarantine_review_threshold_pair($thresholds['low'], $thresholds['high'], 'server');
}

function quarantine_review_server_thresholds() {
  if (!function_exists('curl_init')) {
    return false;
  }
  $curl = curl_init();
  if ($curl === false) {
    return false;
  }
  curl_setopt_array($curl, array(
    CURLOPT_UNIX_SOCKET_PATH => '/var/lib/rspamd/rspamd.sock',
    CURLOPT_URL => 'http://rspamd/actions',
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_CONNECTTIMEOUT_MS => 1000,
    CURLOPT_TIMEOUT_MS => 1000
  ));
  $response = curl_exec($curl);
  $status = curl_getinfo($curl, CURLINFO_HTTP_CODE);
  curl_close($curl);
  if (!is_string($response) || $status !== 200) {
    return false;
  }
  return quarantine_review_rspamd_thresholds($response);
}

/**
 * Show only a complete exact-mailbox override or the live Rspamd server
 * defaults. Historical thresholds are not stored with quarantine rows.
 */
function quarantine_review_score_thresholds($recipient) {
  global $pdo;
  if (!is_string($recipient) || !filter_var($recipient, FILTER_VALIDATE_EMAIL)) {
    return false;
  }
  try {
    $stmt = $pdo->prepare("SELECT `option`, `value` FROM `filterconf`
      WHERE `object` = :recipient
      AND `option` IN ('lowspamlevel', 'highspamlevel')");
    $stmt->execute(array(':recipient' => $recipient));
    $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);
  }
  catch (PDOException $e) {
    return false;
  }
  if (!is_array($rows)) {
    return false;
  }
  if (count($rows) > 0) {
    $values = array();
    foreach ($rows as $row) {
      if (!isset($row['option'], $row['value']) ||
          !in_array($row['option'], array('lowspamlevel', 'highspamlevel'), true) ||
          array_key_exists($row['option'], $values)) {
        return false;
      }
      $values[$row['option']] = $row['value'];
    }
    if (!isset($values['lowspamlevel'], $values['highspamlevel'])) {
      return false;
    }
    return quarantine_review_threshold_pair(
      $values['lowspamlevel'],
      $values['highspamlevel'],
      'mailbox'
    );
  }
  return quarantine_review_server_thresholds();
}

/**
 * Validate the single-POST review action against a session-bound, action-
 * specific nonce. Each accepted nonce is one-use.
 */
function quarantine_review_request_dispatch($method, $hash, $posted_hash, $action, $nonce) {
  if ($method !== 'POST') {
    return array('state' => 'show');
  }
  if (!is_string($hash) || !preg_match('/^[a-f0-9]{64}$/', $hash) ||
      !is_string($posted_hash) || !hash_equals($hash, $posted_hash) ||
      !is_string($action) || !is_string($nonce)) {
    return array('state' => 'invalid');
  }
  if (!in_array($action, array('delete', 'spam', 'ham_release', 'ham_learn', 'copy_release', 'release_only'), true)) {
    return array('state' => 'invalid');
  }
  $expected_nonce = $_SESSION['quarantine_review_nonces'][$hash][$action] ?? '';
  if (!is_string($expected_nonce) || $expected_nonce === '' || !hash_equals($expected_nonce, $nonce)) {
    return array('state' => 'invalid');
  }
  unset($_SESSION['quarantine_review_nonces'][$hash][$action]);
  if (empty($_SESSION['quarantine_review_nonces'][$hash])) {
    unset($_SESSION['quarantine_review_nonces'][$hash]);
  }
  return array('state' => 'execute', 'action' => $action);
}

function quarantine_review_nonce($hash, $action) {
  if (!is_string($hash) || !preg_match('/^[a-f0-9]{64}$/', $hash) ||
      !in_array($action, array('delete', 'spam', 'ham_release', 'ham_learn', 'copy_release', 'release_only'), true)) {
    return false;
  }
  if (!isset($_SESSION['quarantine_review_nonces']) || !is_array($_SESSION['quarantine_review_nonces'])) {
    $_SESSION['quarantine_review_nonces'] = array();
  }
  if (!isset($_SESSION['quarantine_review_nonces'][$hash])) {
    $_SESSION['quarantine_review_nonces'][$hash] = array();
  }
  $nonce = bin2hex(random_bytes(32));
  $_SESSION['quarantine_review_nonces'][$hash][$action] = $nonce;
  if (count($_SESSION['quarantine_review_nonces']) > 10) {
    $_SESSION['quarantine_review_nonces'] = array_slice($_SESSION['quarantine_review_nonces'], -10, null, true);
  }
  return $nonce;
}

/**
 * Load only the fields needed by the loginless quarantine review page.
 * The bearer hash is deliberately not logged and access requires the same
 * mailbox quarantine ACL used by the legacy quick actions.
 */
function quarantine_review_details($hash, $lock = false, $include_message = false) {
  global $pdo;
  if (!is_string($hash) || !preg_match('/^[a-f0-9]{64}$/', $hash)) {
    return false;
  }
  $fields = 'q.`id`, q.`qid`, q.`subject`, q.`score`, q.`action`, q.`symbols`, q.`sender`, q.`rcpt`';
  if ($include_message) {
    $fields .= ', q.`msg`';
  }
  $stmt = $pdo->prepare('SELECT ' . $fields . '
    FROM `quarantine` q
    INNER JOIN `user_acl` ua ON ua.`username` = q.`rcpt` AND ua.`quarantine` = 1
    INNER JOIN `mailbox` m ON m.`username` = q.`rcpt`
    WHERE q.`qhash` = :hash
    LIMIT 1' . ($lock ? ' FOR UPDATE' : ''));
  $stmt->execute(array(':hash' => $hash));
  return $stmt->fetch(PDO::FETCH_ASSOC);
}

/**
 * Send a quarantined message with the same SMTP delivery formats used by the
 * regular quarantine release action. Returns false on delivery failure.
 */
function quarantine_send_release($row) {
  global $redis;
  global $lang;
  $sender = trim((string)($row['sender'] ?? ''));
  if (($sender !== '' && !filter_var($sender, FILTER_VALIDATE_EMAIL)) || !filter_var($row['rcpt'], FILTER_VALIDATE_EMAIL)) {
    return array('status' => 'failed', 'code' => 'invalid_envelope');
  }
  $postfix = (!empty(gethostbynamel('postfix'))) ? 'postfix' : 'postfix-mailcow';
  if (empty(gethostbynamel($postfix))) {
    return array('status' => 'failed', 'code' => 'postfix_unavailable');
  }
  try {
    $release_format = $redis->Get('Q_RELEASE_FORMAT');
  }
  catch (RedisException $e) {
    return array('status' => 'failed', 'code' => 'release_settings_unavailable');
  }
  if ($release_format == 'attachment') {
    $msg_tmpf = tempnam('/tmp', $row['qid']);
    if ($msg_tmpf === false) {
      return array('status' => 'failed', 'code' => 'release_prepare_failed');
    }
    if (file_put_contents($msg_tmpf, $row['msg']) === false) {
      unlink($msg_tmpf);
      return array('status' => 'failed', 'code' => 'release_prepare_failed');
    }
    try {
      $mail = new PHPMailer(true);
      $mail->isSMTP();
      $mail->SMTPDebug = 0;
      $mail->SMTPOptions = array(
        'ssl' => array(
          'verify_peer' => false,
          'verify_peer_name' => false,
          'allow_self_signed' => true
        )
      );
      $mail->Host = $postfix;
      $mail->Port = 590;
      $mail->Timeout = 5;
      $mail->SMTPKeepAlive = false;
      $mail->setFrom(($sender !== '') ? $sender : 'quarantine@localhost');
      $mail->CharSet = 'UTF-8';
      $mail->Subject = sprintf($lang['quarantine']['release_subject'], $row['qid']);
      $mail->addAddress($row['rcpt']);
      $mail->isHTML(false);
      $mail->addAttachment($msg_tmpf, $row['qid'] . '.eml');
      $mail->Body = sprintf($lang['quarantine']['release_body']);
      $mail->send();
    }
    catch (Exception $e) {
      unlink($msg_tmpf);
      return array('status' => 'failed', 'code' => 'release_delivery_failed');
    }
    unlink($msg_tmpf);
    return array('status' => 'sent');
  }
  if ($release_format !== 'raw') {
    $release_format = 'raw';
  }
  $msg = preg_replace('/^X-Spam-Flag: (.*)/m', 'X-Pre-Release-Spam-Flag: $1', $row['msg']);
  // Keep the existing raw SMTP release safeguards: rename and dot-stuff.
  $msg = preg_replace('~^\.~m', '..', $msg);
  $smtp_connection = @fsockopen($postfix, 590, $errno, $errstr, 2);
  if (!$smtp_connection) {
    return array('status' => 'failed', 'code' => 'postfix_unavailable');
  }
  stream_set_timeout($smtp_connection, 2);
  $commands = array(
    array('220', 'HELO quarantine' . "\r\n"),
    array('250', 'MAIL FROM: ' . (($sender !== '') ? $sender : '<>') . "\r\n"),
    array('250', 'RCPT TO: ' . $row['rcpt'] . "\r\n"),
    array('250', 'DATA' . "\r\n")
  );
  foreach ($commands as $step) {
    if (!quarantine_smtp_expect($smtp_connection, $step[0]) || !quarantine_smtp_write($smtp_connection, $step[1])) {
      fclose($smtp_connection);
      return array('status' => 'failed', 'code' => 'release_delivery_failed');
    }
  }
  if (!quarantine_smtp_expect($smtp_connection, '354') || !quarantine_smtp_write($smtp_connection, $msg . "\r\n.\r\n")) {
    fclose($smtp_connection);
    return array('status' => 'failed', 'code' => 'release_delivery_failed');
  }
  if (!quarantine_smtp_expect($smtp_connection, '250')) {
    fclose($smtp_connection);
    return array('status' => 'failed', 'code' => 'release_delivery_failed');
  }
  // A 250 after DATA means the message is accepted. QUIT is best-effort; do
  // not report failure or invite a retry if the peer closes before 221.
  @quarantine_smtp_write($smtp_connection, "QUIT\r\n");
  fclose($smtp_connection);
  return array('status' => 'sent');
}

function quarantine_smtp_expect($socket, $expected_code) {
  for ($line_count = 0; $line_count < 5; $line_count++) {
    $line = fgets($socket, 512);
    if ($line === false || strlen($line) < 4 || substr($line, 0, 3) !== $expected_code) {
      return false;
    }
    if ($line[3] === ' ') {
      return true;
    }
  }
  return false;
}

function quarantine_smtp_write($socket, $data) {
  $length = strlen($data);
  $written = 0;
  while ($written < $length) {
    $chunk = @fwrite($socket, substr($data, $written));
    if ($chunk === false || $chunk === 0) {
      return false;
    }
    $written += $chunk;
  }
  return true;
}

/**
 * Train Rspamd through its trusted Unix socket. The optional fuzzy operations
 * mirror the existing quarantine learn-ham/learn-spam behavior.
 */
function quarantine_rspamd_learn($kind, $message, $requester = null) {
  if (!in_array($kind, array('spam', 'ham'), true)) {
    return array('status' => 'failed', 'code' => 'learning_failed');
  }
  $endpoint = ($kind === 'spam') ? 'learnspam' : 'learnham';
  $bayes_result = quarantine_rspamd_request($endpoint, $message, null, true, false, $requester);
  if ($bayes_result === 'not_performed') {
    return array('status' => 'not_performed');
  }
  if (!$bayes_result) {
    return array('status' => 'failed', 'code' => 'learning_failed');
  }
  $fuzzy_delete_flag = ($kind === 'spam') ? '13' : '11';
  $fuzzy_add_flag = ($kind === 'spam') ? '11' : '13';
  foreach (array(array('fuzzydel', $fuzzy_delete_flag), array('fuzzyadd', $fuzzy_add_flag)) as $fuzzy) {
    if (!quarantine_rspamd_request($fuzzy[0], $message, $fuzzy[1], false, true, $requester)) {
      return array('status' => 'learned', 'fuzzy_warning' => true);
    }
  }
  return array('status' => 'learned', 'fuzzy_warning' => false);
}

function quarantine_rspamd_request($endpoint, $message, $flag = null, $already_learned_is_ok = false, $no_fuzzy_ok = false, $requester = null) {
  $headers = array('Content-Type: text/plain');
  if ($flag !== null) {
    $headers[] = 'Flag: ' . $flag;
  }
  if (is_callable($requester)) {
    $result = $requester($endpoint, $message, $headers);
    $response = $result['response'] ?? null;
    $http_code = (int)($result['http_code'] ?? 0);
    $transport_failed = !empty($result['curl_error']);
    $failed = $transport_failed || $http_code < 200 || $http_code >= 300;
  }
  else {
    $curl = curl_init();
    curl_setopt_array($curl, array(
      CURLOPT_UNIX_SOCKET_PATH => '/var/lib/rspamd/rspamd.sock',
      CURLOPT_RETURNTRANSFER => true,
      CURLOPT_POST => true,
      CURLOPT_CONNECTTIMEOUT_MS => 1000,
      CURLOPT_TIMEOUT_MS => 3000,
      CURLOPT_HTTPHEADER => $headers,
      CURLOPT_URL => 'http://rspamd/' . $endpoint,
      CURLOPT_POSTFIELDS => $message
    ));
    $response = curl_exec($curl);
    $http_code = (int)curl_getinfo($curl, CURLINFO_HTTP_CODE);
    $transport_failed = curl_errno($curl) !== 0;
    $failed = $transport_failed || $http_code < 200 || $http_code >= 300;
    curl_close($curl);
  }
  if ($transport_failed || !is_string($response)) {
    return false;
  }
  // Rspamd 4.3.2 uses HTTP 204 for several no-learning outcomes, including
  // when all learn conditions deny the classifier. Its controller does not
  // expose that per-classifier reason reliably, so never report it as success.
  if ($http_code === 204 && in_array($endpoint, array('learnspam', 'learnham'), true)) {
    return 'not_performed';
  }
  $decoded = json_decode($response, true);
  if (!is_array($decoded)) {
    return false;
  }
  if (isset($decoded['error'])) {
    $error = (string)$decoded['error'];
    // Rspamd reports these expected idempotent/no-op outcomes with non-2xx
    // status codes (e.g. fuzzydel "No content..." is HTTP 404). Do not let
    // them mask transport errors or unrelated HTTP/API failures.
    if (!$failed && $http_code >= 200 && $http_code < 300) {
      return false;
    }
    if ($already_learned_is_ok &&
        in_array($endpoint, array('learnspam', 'learnham'), true) &&
        stripos($error, 'already learned as ' . (($endpoint === 'learnspam') ? 'spam' : 'ham')) !== false) {
      return true;
    }
    if ($no_fuzzy_ok &&
        in_array($endpoint, array('fuzzydel', 'fuzzyadd'), true) &&
        $http_code === 404 &&
        stripos($error, 'No content to generate fuzzy') !== false) {
      return true;
    }
    return false;
  }
  if ($failed) {
    return false;
  }
  if (isset($decoded['success']) && $decoded['success'] === true) {
    return true;
  }
  return false;
}

/**
 * Process a capability-authorized review action. It intentionally accepts no
 * action via GET. Database deletion is conditional so stale concurrent POSTs
 * cannot report success after another request removed the item.
 */
function quarantine_review_action($hash, $action, $release_transport = null, $learn_transport = null) {
  global $pdo;
  $allowed_actions = array('delete', 'spam', 'ham_release', 'ham_learn', 'copy_release', 'release_only');
  if (!is_string($hash) || !preg_match('/^[a-f0-9]{64}$/', $hash) || !in_array($action, $allowed_actions, true)) {
    return array('status' => 'failed', 'code' => 'invalid_action');
  }
  if (in_array($action, array('ham_release', 'copy_release', 'release_only'), true) &&
      !empty($_SESSION['quarantine_review_delivered'][$hash])) {
    return array('status' => 'failed', 'code' => 'already_delivered');
  }
  $delivered = false;
  try {
    $pdo->beginTransaction();
    // Lock just this authorized item while bounded external operations run;
    // delete by both row ID and bearer hash before releasing the transaction.
    $stmt = $pdo->prepare('SELECT q.`id`, q.`qhash`, q.`msg`, q.`action`, q.`qid`, q.`sender`, q.`rcpt`
      FROM `quarantine` q
      INNER JOIN `user_acl` ua ON ua.`username` = q.`rcpt` AND ua.`quarantine` = 1
      INNER JOIN `mailbox` m ON m.`username` = q.`rcpt`
      WHERE q.`qhash` = :hash
      LIMIT 1 FOR UPDATE');
    $stmt->execute(array(':hash' => $hash));
    $item = $stmt->fetch(PDO::FETCH_ASSOC);
    if ($item === false) {
      $pdo->rollBack();
      return array('status' => 'failed', 'code' => 'not_available');
    }
    if (($action === 'ham_release' && $item['action'] !== 'reject') ||
        ($action === 'copy_release' && $item['action'] === 'reject')) {
      $pdo->rollBack();
      return array('status' => 'failed', 'code' => 'action_not_applicable');
    }

    if ($action === 'delete') {
      $stmt = $pdo->prepare('DELETE FROM `quarantine` WHERE `id` = :id AND `qhash` = :hash');
      $stmt->execute(array(':id' => $item['id'], ':hash' => $hash));
      if ($stmt->rowCount() !== 1) {
        $pdo->rollBack();
        return array('status' => 'failed', 'code' => 'already_handled');
      }
      $pdo->commit();
      return array('status' => 'deleted', 'trained' => false);
    }

    if ($action === 'spam' || $action === 'ham_learn') {
      $learn = is_callable($learn_transport)
        ? $learn_transport(($action === 'spam') ? 'spam' : 'ham', $item['msg'])
        : quarantine_rspamd_learn(($action === 'spam') ? 'spam' : 'ham', $item['msg']);
      if ($learn['status'] === 'not_performed') {
        $pdo->rollBack();
        return array('status' => 'learning_not_performed');
      }
      if ($learn['status'] !== 'learned') {
        $pdo->rollBack();
        return array('status' => 'failed', 'code' => 'learning_failed');
      }
      if ($action === 'ham_learn') {
        $pdo->commit();
        return array('status' => 'learned_ham', 'fuzzy_warning' => $learn['fuzzy_warning']);
      }
      $stmt = $pdo->prepare('DELETE FROM `quarantine` WHERE `id` = :id AND `qhash` = :hash');
      $stmt->execute(array(':id' => $item['id'], ':hash' => $hash));
      if ($stmt->rowCount() !== 1) {
        $pdo->rollBack();
        return array('status' => 'failed', 'code' => 'learned_not_deleted');
      }
      $pdo->commit();
      return array('status' => 'learned_spam_deleted', 'fuzzy_warning' => $learn['fuzzy_warning']);
    }

    $release = is_callable($release_transport) ? $release_transport($item) : quarantine_send_release($item);
    if ($release['status'] !== 'sent') {
      $pdo->rollBack();
      return array('status' => 'failed', 'code' => $release['code']);
    }
    $delivered = true;
    if (!isset($_SESSION['quarantine_review_delivered']) || !is_array($_SESSION['quarantine_review_delivered'])) {
      $_SESSION['quarantine_review_delivered'] = array();
    }
    $_SESSION['quarantine_review_delivered'][$hash] = $action;
    if (count($_SESSION['quarantine_review_delivered']) > 10) {
      $_SESSION['quarantine_review_delivered'] = array_slice($_SESSION['quarantine_review_delivered'], -10, null, true);
    }
    if (session_status() === PHP_SESSION_ACTIVE) {
      session_write_close();
    }
    // Delivery is complete at the SMTP DATA 250 (or PHPMailer send success).
    // Learning happens after delivery so a classifier outage cannot block it.
    $learn = array('status' => 'not_requested', 'fuzzy_warning' => false);
    if ($action === 'ham_release') {
      $learn = is_callable($learn_transport)
        ? $learn_transport('ham', $item['msg'])
        : quarantine_rspamd_learn('ham', $item['msg']);
    }
    $stmt = $pdo->prepare('DELETE FROM `quarantine` WHERE `id` = :id AND `qhash` = :hash');
    $stmt->execute(array(':id' => $item['id'], ':hash' => $hash));
    if ($stmt->rowCount() !== 1) {
      $pdo->rollBack();
      return array('status' => 'failed', 'code' => 'delivered_not_deleted');
    }
    $pdo->commit();
    if ($action === 'ham_release' && $learn['status'] === 'not_performed') {
      return array('status' => 'released_learning_not_performed');
    }
    if ($action === 'ham_release' && $learn['status'] !== 'learned') {
      return array('status' => 'released_learning_failed');
    }
    if ($action === 'ham_release') {
      return array('status' => 'released_ham', 'fuzzy_warning' => $learn['fuzzy_warning']);
    }
    if ($action === 'copy_release') {
      return array('status' => 'copy_released');
    }
    return array('status' => 'released');
  }
  catch (Throwable $e) {
    if ($pdo->inTransaction()) {
      $pdo->rollBack();
    }
    if ($delivered) {
      return array('status' => 'failed', 'code' => 'delivered_not_deleted');
    }
    return array('status' => 'failed', 'code' => 'storage_or_transport_failed');
  }
}
