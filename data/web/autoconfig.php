<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/vars.inc.php';
$default_autodiscover_config = $autodiscover_config;
if(file_exists('inc/vars.local.inc.php')) {
  include_once 'inc/vars.local.inc.php';
}
$autodiscover_config = array_merge($default_autodiscover_config, $autodiscover_config);

error_reporting(0);

if (empty($mailcow_hostname)) {
  exit();
}

$domain_dot = strpos($_SERVER['HTTP_HOST'], '.');
$domain_port = strpos($_SERVER['HTTP_HOST'], ':');
if ($domain_port === FALSE) {
  $domain = substr($_SERVER['HTTP_HOST'], $domain_dot+1);
  $port = 443;
}
else {
  $domain = substr($_SERVER['HTTP_HOST'], $domain_dot+1, $domain_port-$domain_dot-1);
  $port = substr($_SERVER['HTTP_HOST'], $domain_port+1);
}

// Proxied autoconfig requests may use a host outside the mailbox domain.
$emailaddress = $_GET['emailaddress'] ?? null;
if (is_string($emailaddress) && filter_var(trim($emailaddress), FILTER_VALIDATE_EMAIL)) {
  $emailaddress = trim($emailaddress);
  $domain = strtolower(substr($emailaddress, strrpos($emailaddress, '@') + 1));
}

function autoconfig_service_enabled($service) {
  global $autodiscover_config, $domain;
  $services = [
    'imaps' => ['imap', 'portDisabled'],
    'imap' => ['imap', 'tlsportDisabled'],
    'pop3s' => ['pop3', 'portDisabled'],
    'pop3' => ['pop3', 'tlsportDisabled'],
    'smtps' => ['smtp', 'portDisabled'],
    'submission' => ['smtp', 'tlsportDisabled'],
  ];
  [$protocol, $disabled_key] = $services[$service];
  if (($autodiscover_config[$protocol][$disabled_key] ?? false) === true) {
    return false;
  }

  // A DNS failure does not mean that the configured service is disabled.
  $records = dns_get_record('_' . $service . '._tcp.' . $domain, DNS_SRV);
  if ($records === false || count($records) !== 1) {
    return true;
  }
  // RFC 2782: a sole root target means the service is not available.
  // PHP represents that target as an empty string on some platforms.
  return !in_array($records[0]['target'], ['', '.'], true);
}

header('Content-Type: application/xml');
?>
<?= '<?xml version="1.0"?>'; ?>
<clientConfig version="1.1">
    <emailProvider id="<?=$mailcow_hostname; ?>">
      <domain>%EMAILDOMAIN%</domain>
      <displayName><?=$autodiscover_config['displayName']; ?></displayName>
      <displayShortName><?=$autodiscover_config['displayShortName']; ?></displayShortName>

<?php if (autoconfig_service_enabled('imaps')) { ?>
      <incomingServer type="imap">
         <hostname><?=$autodiscover_config['imap']['server']; ?></hostname>
         <port><?=$autodiscover_config['imap']['port']; ?></port>
         <socketType>SSL</socketType>
         <username>%EMAILADDRESS%</username>
         <authentication>password-cleartext</authentication>
      </incomingServer>
<?php } ?>
<?php if (autoconfig_service_enabled('imap')) { ?>
      <incomingServer type="imap">
         <hostname><?=$autodiscover_config['imap']['server']; ?></hostname>
         <port><?=$autodiscover_config['imap']['tlsport']; ?></port>
         <socketType>STARTTLS</socketType>
         <username>%EMAILADDRESS%</username>
         <authentication>password-cleartext</authentication>
      </incomingServer>
<?php } ?>

<?php
if (autoconfig_service_enabled('pop3s')) { ?>
      <incomingServer type="pop3">
         <hostname><?=$autodiscover_config['pop3']['server']; ?></hostname>
         <port><?=$autodiscover_config['pop3']['port']; ?></port>
         <socketType>SSL</socketType>
         <username>%EMAILADDRESS%</username>
         <authentication>password-cleartext</authentication>
      </incomingServer>
<?php } ?>
<?php
if (autoconfig_service_enabled('pop3')) { ?>
      <incomingServer type="pop3">
         <hostname><?=$autodiscover_config['pop3']['server']; ?></hostname>
         <port><?=$autodiscover_config['pop3']['tlsport']; ?></port>
         <socketType>STARTTLS</socketType>
         <username>%EMAILADDRESS%</username>
         <authentication>password-cleartext</authentication>
      </incomingServer>
<?php } ?>

<?php if (autoconfig_service_enabled('smtps')) { ?>
      <outgoingServer type="smtp">
         <hostname><?=$autodiscover_config['smtp']['server']; ?></hostname>
         <port><?=$autodiscover_config['smtp']['port']; ?></port>
         <socketType>SSL</socketType>
         <username>%EMAILADDRESS%</username>
         <authentication>password-cleartext</authentication>
      </outgoingServer>
<?php } ?>
<?php if (autoconfig_service_enabled('submission')) { ?>
      <outgoingServer type="smtp">
         <hostname><?=$autodiscover_config['smtp']['server']; ?></hostname>
         <port><?=$autodiscover_config['smtp']['tlsport']; ?></port>
         <socketType>STARTTLS</socketType>
         <username>%EMAILADDRESS%</username>
         <authentication>password-cleartext</authentication>
      </outgoingServer>
<?php } ?>

      <enable visiturl="https://<?=$mailcow_hostname; ?><?php if ($port != 443) echo ':'.$port; ?>/admin">
         <instruction>If you didn't change the password given to you by the administrator or if you didn't change it in a long time, please consider doing that now.</instruction>
         <instruction lang="de">Sollten Sie das Ihnen durch den Administrator vergebene Passwort noch nicht geändert haben, empfehlen wir dies nun zu tun. Auch ein altes Passwort sollte aus Sicherheitsgründen geändert werden.</instruction>
      </enable>

    </emailProvider>

    <webMail>
      <loginPage url="https://<?=$mailcow_hostname; ?><?php if ($port != 443) echo ':'.$port; ?>/SOGo/" />
    </webMail>
</clientConfig>
