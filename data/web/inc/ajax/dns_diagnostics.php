<?php
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/prerequisites.inc.php';
require_once $_SERVER['DOCUMENT_ROOT'] . '/inc/spf.inc.php';

define('state_optional', " <sup>2</sup>");

if (isset($_SESSION['mailcow_cc_role']) && ($_SESSION['mailcow_cc_role'] == "admin"|| $_SESSION['mailcow_cc_role'] == "domainadmin")) {

  $alias_domains = array();

  if (isset($_GET['domain'])) {
    $domain_details = mailbox('get', 'domain_details', $_GET['domain']);
    if ($domain_details !== false) {
      $domain = $_GET['domain'];
      $alias_domains = array_merge($alias_domains, mailbox('get', 'alias_domains', $domain));
    }
    else {
      echo "No such domain in context";
      exit();
    }
  }

  $ch = curl_init('http://ip4.mailcow.email');
  curl_setopt($ch, CURLOPT_IPRESOLVE, CURL_IPRESOLVE_V4);
  curl_setopt($ch, CURLOPT_VERBOSE, false);
  curl_setopt($ch, CURLOPT_HEADER, false);
  curl_setopt($ch, CURLOPT_RETURNTRANSFER, 1);
  curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 3);
  $ip = filter_var(trim((string)curl_exec($ch)), FILTER_VALIDATE_IP, FILTER_FLAG_IPV4);

  $ch = curl_init('http://ip6.mailcow.email');
  curl_setopt($ch, CURLOPT_IPRESOLVE, CURL_IPRESOLVE_V6);
  curl_setopt($ch, CURLOPT_VERBOSE, false);
  curl_setopt($ch, CURLOPT_HEADER, false);
  curl_setopt($ch, CURLOPT_RETURNTRANSFER, 1);
  curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 3);
  $ip6 = filter_var(trim((string)curl_exec($ch)), FILTER_VALIDATE_IP, FILTER_FLAG_IPV6);

  $ptr = implode('.', array_reverse(explode('.', $ip))) . '.in-addr.arpa';
  if (!empty($ip6)) {
    $ip6_full = str_replace('::', str_repeat(':', 9-substr_count($ip6, ':')), $ip6);
    $ip6_full = str_replace('::', ':0:', $ip6_full);
    $ip6_full = str_replace('::', ':0:', $ip6_full);
    $ptr6 = '';
    foreach (explode(':', $ip6_full) as $part) {
      $ptr6 .= str_pad($part, 4, '0', STR_PAD_LEFT);
    }
    $ptr6 = implode('.', array_reverse(str_split($ptr6, 1))) . '.ip6.arpa';
  }

  $https_port = strpos($_SERVER['HTTP_HOST'], ':');
  if ($https_port === FALSE) {
    $https_port = 443;
  }
  else {
    $https_port = substr($_SERVER['HTTP_HOST'], $https_port+1);
  }

  if (!isset($autodiscover_config['sieve'])) {
    $autodiscover_config['sieve'] = array(
      'server' => $mailcow_hostname,
      'port' => array_pop(explode(':', getenv('SIEVE_PORT')))
    );
  }

  // Init records array
  $spf_link = '<a href="http://www.open-spf.org/SPF_Record_Syntax/" target="_blank" rel="noopener">SPF Record Syntax</a>';
  $dmarc_link = '<a href="https://www.kitterman.com/dmarc/assistant.html" target="_blank" rel="noopener">DMARC Assistant</a>';
  $mtasts_report_link = '<a href="https://mxtoolbox.com/dmarc/smtp-tls/how-to-setup-smtp-tls-reports" target="_blank" rel="noopener">TLS Report Record Syntax</a>';
  $links = array($spf_link, $dmarc_link, $mtasts_report_link);

  $records = array();

  if ($_SESSION['mailcow_cc_role'] == "admin") {
    $records[] = array(
      $mailcow_hostname,
      'A',
      $ip
    );
    $records[] = array(
      $ptr,
      'PTR',
      $mailcow_hostname
    );
    if (!empty($ip6)) {
      $records[] = array(
        $mailcow_hostname,
        'AAAA',
        expand_ipv6($ip6)
      );
      $records[] = array(
        $ptr6,
        'PTR',
        $mailcow_hostname
      );
    }
    // TLSA of the key the server presents and of the other key of the ACME certificates (switching the key type)
    $tlsa = generate_tlsa_digest($autodiscover_config['smtp']['server'], 25, 1);
    $tlsa_keys = array_filter((array)$redis->hGetAll('ACME_TLSA'), function($value) {
      return is_string($value) && strpos($value, '3 1 1 ') === 0;
    });
    $records[] = array(
      '_25._tcp.' . $autodiscover_config['smtp']['server'],
      'TLSA',
      $tlsa,
      'tlsa' => 'active',
      'key' => array_search($tlsa, $tlsa_keys, true)
    );
    foreach ($tlsa_keys as $key_type => $tlsa_acme) {
      if ($tlsa_acme != $tlsa) {
        $records[] = array(
          '_25._tcp.' . $autodiscover_config['smtp']['server'],
          'TLSA',
          $tlsa_acme,
          state_optional,
          'tlsa' => 'standby',
          'key' => $key_type
        );
      }
    }
  }

  $records[] = array(
    $domain,
    'MX',
    $mailcow_hostname
  );

  if (!in_array($domain, $alias_domains)) {
    $records[] = array(
      'autodiscover.' . $domain,
      'CNAME',
      $mailcow_hostname
    );
    $records[] = array(
      '_autodiscover._tcp.' . $domain,
      'SRV',
      $mailcow_hostname . ' ' . $https_port
    );
    $records[] = array(
      'autoconfig.' . $domain,
      'CNAME',
      $mailcow_hostname
    );
  }

  // Check if domain is an alias domain and get target domain's MTA-STS
  $alias_domain_details = mailbox('get', 'alias_domain_details', $domain);
  $mta_sts_domain = $domain;
  
  if ($alias_domain_details !== false && !empty($alias_domain_details['target_domain'])) {
    // This is an alias domain, check target domain for MTA-STS
    $mta_sts_domain = $alias_domain_details['target_domain'];
  }
  
  $mta_sts = mailbox('get', 'mta_sts', $mta_sts_domain);
  if (count($mta_sts) > 0 && $mta_sts['active'] == 1) {
    if (!in_array($domain, $alias_domains)) {
      $records[] = array(
        'mta-sts.' . $domain,
        'CNAME',
        $mailcow_hostname
      );
    }
    $records[] = array(
        '_mta-sts.' . $domain,
        'TXT',
        "v={$mta_sts['version']};id={$mta_sts['id']};",
    );
    $records[] = array(
        '_smtp._tls.' . $domain,
        'TXT',
        $mtasts_report_link,
    );
  }

  $records[] = array(
    $domain,
    'TXT',
    $spf_link,
    state_optional
  );

  $records[] = array(
    '_dmarc.' . $domain,
    'TXT',
    $dmarc_link,
    state_optional
  );

  if (!empty($dkim = dkim('details', $domain))) {
    $records[] = array(
      $dkim['dkim_selector'] . '._domainkey.' . $domain,
      'TXT',
      $dkim['dkim_txt']
    );
  }

  if (!in_array($domain, $alias_domains)) {
    $current_records = (array)dns_get_record('_pop3._tcp.' . $domain, DNS_SRV);
    if (count($current_records) == 0 || $current_records[0]['target'] != '') {
      if ($autodiscover_config['pop3']['tlsport'] != '110') {
        $records[] = array(
          '_pop3._tcp.' . $domain,
          'SRV',
          $autodiscover_config['pop3']['server'] . ' ' . $autodiscover_config['pop3']['tlsport']
        );
      }
    }
    else {
      $records[] = array(
        '_pop3._tcp.' . $domain,
        'SRV',
        '. 0'
      );
    }

    $current_records = (array)dns_get_record('_pop3s._tcp.' . $domain, DNS_SRV);

    if (count($current_records) == 0 || $current_records[0]['target'] != '') {
      if ($autodiscover_config['pop3']['port'] != '995') {
        $records[] = array(
          '_pop3s._tcp.' . $domain,
          'SRV',
          $autodiscover_config['pop3']['server'] . ' ' . $autodiscover_config['pop3']['port']
        );
      }
    }
    else {
      $records[] = array(
        '_pop3s._tcp.' . $domain,
        'SRV',
        '. 0'
      );
    }

    if ($autodiscover_config['imap']['tlsport'] != '143') {
      $records[] = array(
        '_imap._tcp.' . $domain,
        'SRV',
        $autodiscover_config['imap']['server'] . ' ' . $autodiscover_config['imap']['tlsport']
      );
    }

    if ($autodiscover_config['imap']['port'] != '993') {
      $records[] = array(
        '_imaps._tcp.' . $domain,
        'SRV',
        $autodiscover_config['imap']['server'] . ' ' . $autodiscover_config['imap']['port']
      );
    }

    if ($autodiscover_config['smtp']['tlsport'] != '587') {
      $records[] = array(
        '_submission._tcp.' . $domain,
        'SRV',
        $autodiscover_config['smtp']['server'] . ' ' . $autodiscover_config['smtp']['tlsport']
      );
    }

    if ($autodiscover_config['smtp']['port'] != '465') {
      $records[] = array(
        '_smtps._tcp.' . $domain,
        'SRV',
        $autodiscover_config['smtp']['server'] . ' ' . $autodiscover_config['smtp']['port']
      );
    }

    if ($autodiscover_config['sieve']['port'] != '4190') {
      $records[] = array(
        '_sieve._tcp.' . $domain,
        'SRV',
        $autodiscover_config['sieve']['server'] . ' ' . $autodiscover_config['sieve']['port']
      );
    }
  }

  $record_types = array(
    'A' => DNS_A,
    'AAAA' => DNS_AAAA,
    'CNAME' => DNS_CNAME,
    'MX' => DNS_MX,
    'PTR' => DNS_PTR,
    'SRV' => DNS_SRV,
    'TXT' => DNS_TXT,
  );

  $data_field = array(
    'A' => 'ip',
    'AAAA' => 'ipv6',
    'CNAME' => 'target',
    'MX' => 'target',
    'PTR' => 'target',
    'SRV' => 'data',
    'TLSA' => 'data',
    'TXT' => 'txt',
  );

  // server, mail delivery, client setup
  foreach ($records as &$record) {
    $record[1] = strtoupper($record[1]);
    if (in_array($record[1], array('A', 'AAAA', 'PTR', 'TLSA'))) {
      $record['group'] = 0;
    }
    elseif ($record[1] == 'SRV' || ($record[1] == 'CNAME' && strpos($record[0], 'mta-sts.') !== 0)) {
      $record['group'] = 2;
    }
    else {
      $record['group'] = 1;
    }
  }
  unset($record);
  usort($records, function($a, $b) {
    return $a['group'] - $b['group'];
  });

  $tlsa_published = array();
  foreach ($records as &$record) {
    $optional = isset($record[3]) && $record[3] == state_optional;
    // state: good, missing, nomatch or optional; found: current values (raw), derived: value from A/AAAA instead of CNAME
    $record['state'] = 'missing';
    $record['found'] = array();
    $record['derived'] = false;

    if ($record[1] == 'TLSA') {
      // one lookup per name for the records of both keys; false if the lookup failed
      if (!array_key_exists($record[0], $tlsa_published)) {
        $tlsa_published[$record[0]] = dns_get_tlsa($record[0]);
      }
      $currents = array();
      foreach ($tlsa_published[$record[0]] ?: array() as $published) {
        $currents[] = array('type' => 'TLSA', 'data' => $published);
      }
    }
    else {
      $currents = (array)dns_get_record($record[0], $record_types[$record[1]]);
      if ($record[0] == $mailcow_hostname && ($record[1] == "A" || $record[1] == "AAAA")) {
        if (!empty((array)dns_get_record($record[0], DNS_CNAME))) {
          $currents = array(array('type' => $record[1], 'ip' => 'CNAME', 'ipv6' => 'CNAME'));
        }
      }
      if ($record[1] == 'SRV') {
        foreach ($currents as &$current) {
          if ($current['target'] == '') {
            $current['target'] = '.';
            $current['port'] = '0';
          }
          $current['data'] = $current['target'] . ' ' . $current['port'];
        }
        unset($current);
      }
      elseif ($record[1] == 'AAAA') {
        foreach ($currents as &$current) {
          if ($current['ipv6'] != 'CNAME') {
            $current['ipv6'] = expand_ipv6($current['ipv6']);
          }
        }
        unset($current);
      }
    }

    if ($record[1] == 'CNAME' && count($currents) == 0) {
      // A and AAAA are also valid instead of CNAME
      $a = (array)dns_get_record($record[0], DNS_A);
      $cname = (array)dns_get_record($record[2], DNS_A);
      if (count($a) > 0 && count($cname) > 0) {
        $record['derived'] = true;
        if ($a[0]['ip'] == $cname[0]['ip']) {
          $currents = array(array('type' => 'CNAME', 'target' => $record[2]));
          $aaaa = (array)dns_get_record($record[0], DNS_AAAA);
          $cname = (array)dns_get_record($record[2], DNS_AAAA);
          if (count($aaaa) != count($cname) || (count($aaaa) > 0 && expand_ipv6($aaaa[0]['ipv6']) != expand_ipv6($cname[0]['ipv6']))) {
            $currents[0]['target'] = count($aaaa) > 0 ? expand_ipv6($aaaa[0]['ipv6']) : $lang['diagnostics']['no_aaaa'];
          }
        }
        else {
          $currents = array(array('type' => 'CNAME', 'target' => $a[0]['ip']));
        }
      }
    }

    foreach ($currents as $current) {
      $value = isset($data_field[$current['type']]) ? $current[$data_field[$current['type']]] : '';
      if ($current['type'] == 'TXT') {
        if (stripos($current['txt'], 'v=sts') === 0) {
          $record['state'] = strtolower($value) == strtolower($record[2]) ? 'good' : 'nomatch';
          $record['found'][] = $value;
        }
        elseif (stripos($current['txt'], 'v=dmarc') === 0 && $record[2] == $dmarc_link) {
          $record['state'] = 'good';
          $record['found'][] = str_replace(' ', '', $value);
        }
        elseif (stripos($current['txt'], 'v=tlsrpt') === 0 && $record[2] == $mtasts_report_link) {
          $record['state'] = 'good';
          $record['found'][] = $value;
        }
        elseif (stripos($current['txt'], 'v=spf') === 0 && $record[2] == $spf_link) {
          $rslt = get_spf_allowed_hosts($record[0], true);
          $record['state'] = (in_array($ip, $rslt) && (empty($ip6) || in_array(expand_ipv6($ip6), $rslt))) ? 'good' : 'nomatch';
          $record['found'][] = $value;
        }
        elseif (stripos($current['txt'], 'v=dkim') === 0 && stripos($record[2], 'v=dkim') === 0) {
          // the key decides, tags like k=rsa or t=s are optional and their order is free
          preg_match('/(?:^|;)\s*p=([^;]*)/i', $value, $dkim_matches_current);
          preg_match('/(?:^|;)\s*p=([^;]*)/i', $record[2], $dkim_matches_good);
          if (isset($dkim_matches_current[1], $dkim_matches_good[1]) && preg_replace('/\s+/', '', $dkim_matches_current[1]) == preg_replace('/\s+/', '', $dkim_matches_good[1])) {
            $record['state'] = 'good';
          }
          elseif ($record['state'] != 'good') {
            $record['state'] = 'nomatch';
            $record['found'][] = $value;
          }
        }
      }
      elseif ($value !== '' && $record['state'] != 'good') {
        $record['state'] = $value == $record[2] ? 'good' : 'nomatch';
        $record['found'][] = $value;
      }
    }
    if ($record['state'] == 'good' && !in_array($record[2], $links, true)) {
      $record['found'] = array();
    }

    if ($optional && ($record['state'] == 'missing' || $record['state'] == 'nomatch') && !in_array($record[2], $links, true)) {
      $record['state'] = 'optional';
    }
    elseif ($optional && $record['state'] == 'missing') {
      $record['state'] = 'optional';
    }
  }
  unset($record);

  // TLSA: optional without DANE; once TLSA records exist, the one of the presented key must be among them
  foreach ($records as &$record) {
    if (isset($record['tlsa']) && $tlsa_published[$record[0]] === false) {
      // unknown, the lookup failed
      $record['state'] = 'optional';
      $record['found'] = array();
      $record['lookup_failed'] = true;
    }
    elseif (isset($record['tlsa']) && $record['tlsa'] == 'active') {
      if (empty($tlsa_published[$record[0]])) {
        $record['state'] = 'optional';
      }
      elseif ($record['state'] != 'good') {
        $record['state'] = 'missing';
        $record['found'] = array_values(array_unique($tlsa_published[$record[0]]));
      }
      if ($record['state'] != 'missing') {
        $record['found'] = array();
      }
    }
    elseif (isset($record['tlsa'])) {
      $record['found'] = array();
    }
  }
  unset($record);

  $states = array(
    'good' => array('bi-check-circle-fill', 'success', $lang['diagnostics']['state_ok']),
    'missing' => array('bi-x-circle-fill', 'danger', $lang['diagnostics']['state_missing']),
    'nomatch' => array('bi-exclamation-circle-fill', 'danger', $lang['diagnostics']['state_different']),
    'optional' => array('bi-dash-circle', 'muted', $lang['diagnostics']['state_optional']),
  );
  $counts = array_fill_keys(array_keys($states), 0);
  $groups = array(
    0 => array('bi-hdd-network', $lang['diagnostics']['group_server']),
    1 => array('bi-envelope-check', $lang['diagnostics']['group_delivery']),
    2 => array('bi-laptop', $lang['diagnostics']['group_clients']),
  );
  // the whole value, wrapped; $copy adds a button to copy it
  $value_html = function($value, $copy = true) use ($lang) {
    $html = sprintf('<span class="dns-value">%s</span>', htmlspecialchars($value));
    if ($copy) {
      $html .= sprintf('<button type="button" class="btn btn-link btn-sm p-0 dns-copy" data-value="%s" title="%s"><i class="bi bi-clipboard"></i></button>',
        htmlspecialchars($value), htmlspecialchars($lang['diagnostics']['copy']));
    }
    return $html;
  };
  $items = array();
  foreach ($records as $record) {
    $counts[$record['state']]++;
    list($icon, $color, $label) = $states[$record['state']];
    $badge = '';
    $lines = array();
    if (in_array($record[2], $links, true)) {
      $lines[] = sprintf('<div class="dns-line">%s</div>', str_replace('</a>', ' <i class="bi bi-box-arrow-up-right"></i></a>', $record[2]));
    }
    elseif ($record[1] == 'TLSA' && strpos($record[2], '3 1 1 ') !== 0) {
      // the server could not be asked for its certificate
      $lines[] = sprintf('<div class="dns-line text-danger">%s</div>', htmlspecialchars($record[2]));
    }
    else {
      $lines[] = sprintf('<div class="dns-line">%s</div>', $value_html($record[2]));
    }
    if (isset($record['tlsa'])) {
      $key = !empty($record['key']) ? ' (' . strtoupper($record['key']) . ')' : '';
      if ($record['tlsa'] == 'active') {
        $badge = sprintf('<span class="dns-tag dns-tag-active">%s%s</span>', htmlspecialchars($lang['diagnostics']['tlsa_active']), htmlspecialchars($key));
        $lines[] = sprintf('<div class="dns-hint">%s</div>', htmlspecialchars($lang['diagnostics']['tlsa_active_info']));
        if ($record['state'] == 'missing') {
          $lines[] = sprintf('<div class="dns-hint text-danger">%s</div>', htmlspecialchars($lang['diagnostics']['tlsa_dane_fails']));
        }
      }
      else {
        $badge = sprintf('<span class="dns-tag">%s%s</span>', htmlspecialchars($lang['diagnostics']['tlsa_standby']), htmlspecialchars($key));
        $lines[] = sprintf('<div class="dns-hint">%s</div>', htmlspecialchars($lang['diagnostics']['tlsa_standby_info']));
      }
      if (!empty($record['lookup_failed'])) {
        $lines[] = sprintf('<div class="dns-hint text-danger">%s</div>', htmlspecialchars($lang['diagnostics']['tlsa_lookup_failed']));
      }
    }
    foreach ($record['found'] as $found) {
      $lines[] = sprintf('<div class="dns-line dns-current"><span class="dns-label">%s:</span>%s</div>', htmlspecialchars($lang['diagnostics']['current']), $value_html($found, false));
    }
    if ($record['derived'] && !empty($record['found'])) {
      $lines[] = sprintf('<div class="dns-hint">%s</div>', htmlspecialchars($lang['diagnostics']['cname_from_a']));
    }
    $items[$record['group']][] = sprintf('
        <div class="list-group-item dns-item dns-%s">
          <i class="bi %s text-%s dns-icon"></i>
          <div class="dns-body">
            <div class="dns-head"><span class="dns-type">%s</span><span class="dns-name">%s</span>%s<span class="dns-state text-%s">%s</span></div>
            %s
          </div>
        </div>', $record['state'], $icon, $color, htmlspecialchars($record[1]), str_replace('.', '.<wbr>', htmlspecialchars($record[0])), $badge, $color, htmlspecialchars($label), implode("\n            ", $lines));
  }

  // Make a hostname RHS absolute so it is not read relative to $ORIGIN.
  // Already-absolute names, the SRV root target "." and IP addresses are left alone.
  $absolutize = function($host) {
    $host = trim($host);
    if ($host === '' || $host === '.' || substr($host, -1) === '.' || filter_var($host, FILTER_VALIDATE_IP)) {
      return $host;
    }
    return $host . '.';
  };

  $dns_data = sprintf("\$ORIGIN %s.\n", $domain);
  foreach ($records as $record) {
    if ($domain == substr($record[0], -strlen($domain))) {
      $label = substr($record[0], 0, -strlen($domain)-1);
      $val = $record[2];

      if (strlen($label) == 0) {
        $label = "@";
      }

      $vals = array();
      if (in_array($val, $links, true)) {
        // these are all TXT values, their RHS is a character string, not a name
        foreach ($record['found'] as $found) {
          $vals[] = sprintf("%s\tIN\t%s\t%s\n", $label, $record[1], $found);
        }
        if (empty($vals)) {
          $vals[] = sprintf(";%s\tIN\t%s\t%s\n", $label, $record[1], "**TODO**");
        }
      }
      else {
        if ($record[1] == 'MX' || $record[1] == 'CNAME') {
          $val = $absolutize($val);
        }
        elseif ($record[1] == 'SRV') {
          // format here is "target port"; only the target is a name
          $parts = explode(' ', $val, 2);
          $parts[0] = $absolutize($parts[0]);
          $val = implode(' ', $parts);
        }
        $vals[] = sprintf("%s\tIN\t%s\t%s\n", $label, $record[1], $val);
      }

      foreach ($vals as $val) {
        $dns_data .= $val;
      }
    }
  }
  ?>
  <div id="dnscheck" data-copied="<?=htmlspecialchars($lang['admin']['copy_to_clipboard']);?>">
    <div class="dns-summary">
      <?php foreach ($counts as $code => $count) { if ($count > 0) { ?>
      <span class="text-<?=$states[$code][1];?>"><i class="bi <?=$states[$code][0];?>"></i> <?=htmlspecialchars($states[$code][2]);?>: <?=$count;?></span>
      <?php } } ?>
      <a id="download-zonefile" class="btn btn-sm btn-outline-secondary ms-auto" data-zonefile="<?=base64_encode($dns_data);?>" download="<?=htmlspecialchars($_GET['domain']);?>.txt" type="text/csv"><i class="bi bi-download"></i> <?=$lang['diagnostics']['download_zonefile'];?></a>
    </div>
    <?php foreach ($items as $group => $group_items) { ?>
    <div class="dns-group"><i class="bi <?=$groups[$group][0];?>"></i> <?=htmlspecialchars($groups[$group][1]);?></div>
    <div class="list-group"><?=implode('', $group_items);?>
    </div>
    <?php } ?>
    <script>
      var zonefile_dl_link = document.getElementById('download-zonefile');
      var zonefile = atob(zonefile_dl_link.getAttribute('data-zonefile'));
      var data = new Blob([zonefile]);
      var download_zonefile_link = document.getElementById('download-zonefile');
      download_zonefile_link.href = URL.createObjectURL(data);
    </script>
  </div>
  <?php
}
else {
  echo "Session invalid";
  exit();
}
?>
