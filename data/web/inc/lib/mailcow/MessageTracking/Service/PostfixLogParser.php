<?php

declare(strict_types=1);

namespace Mailcow\MessageTracking\Service;

/** Only project delivery metadata. Free-form replies can contain headers, IPs and authentication details. */
class PostfixLogParser
{
    public function parse(string $program, string $message): ?array
    {
        if (!preg_match('~^(?:postfix(?:/[\w-]+)?|enforced-tls-smtp|haproxy)/([\w-]+)$~D', $program, $p)
            || !preg_match('/^([a-zA-Z0-9]{5,30}): (.+)$/D', $message, $m)) {
            return null;
        }
        $service = $p[1];
        $id = $m[1] === 'NOQUEUE' ? null : $m[1];
        $text = $m[2];
        if (in_array($service, ['cleanup', 'smtpd', 'postscreen'], true)
            && preg_match('/^(?:milter-)?reject: (.+)$/D', $text, $reject)) {
            return $this->rejection($id, $reject[1], str_starts_with($text, 'milter-reject: END-OF-MESSAGE '));
        }
        if ($id === null) {
            return null;
        }
        if ($service === 'cleanup' && preg_match('/^message-id=<([^<>\s]*)>$/D', $text, $mid)) {
            return ['id' => $id, 'type' => 'message_id', 'message_id' => $mid[1] ?: null];
        }
        if ($text === 'removed' && in_array($service, ['qmgr', 'cleanup'], true)) {
            return ['id' => $id, 'type' => 'removed'];
        }
        if ($service === 'qmgr' && preg_match('/^from=<([^>]*)>, size=(\d+), nrcpt=\d+/', $text, $from)) {
            return ['id' => $id, 'type' => 'queued', 'sender' => $from[1], 'size' => (int)$from[2]];
        }
        if ($service === 'qmgr' && preg_match('/^from=<([^>]*)>, status=expired,/', $text, $from)) {
            return ['id' => $id, 'type' => 'expired', 'sender' => $from[1]];
        }
        if (!in_array($service, ['smtp', 'lmtp', 'local', 'virtual', 'pipe', 'error', 'retry', 'discard'], true)
            || !preg_match('/^to=<([^>]*)>, (?:orig_to=<([^>]*)>, )?relay=.+?, delay=([\d.]+), '
                . '(?:delays=[\d.\/]+, )?(?:conn_use=\d+, )?dsn=([245]\.\d+\.\d+), status=(sent|deferred|bounced) \((.*)$/D', $text, $to)) {
            return null;
        }

        $type = $service === 'discard' ? 'discarded' : $to[5];
        if ($type === 'sent' && in_array($service, ['lmtp', 'local', 'virtual'], true)) {
            $type = 'delivered';
        }
        preg_match('/^(?:host .*? said: )?([245]\d\d)\b/', $to[6], $smtp);
        if ($service === 'smtp' && $type === 'sent') {
            // Never return a partial identifier from an unfamiliar SMTP reply.
            preg_match('/\bqueued as ([a-zA-Z0-9][a-zA-Z0-9._-]{3,62}[a-zA-Z0-9])(?=[\s)]|$)/i', $to[6], $remote);
        }
        if ($service === 'lmtp' && $type === 'delivered') {
            preg_match('~^250 2\.0\.0 <[^>]+> ([a-zA-Z0-9+/=_:.-]+) Saved\)$~D', $to[6], $session);
        }
        $event = [
            'id' => $id, 'type' => $type, 'recipient' => $to[1], 'original' => $to[2] ?: null,
            'transport' => $service, 'delay' => (float)$to[3], 'dsn' => $to[4],
            'smtp' => $smtp[1] ?? null, 'remote_id' => $remote[1] ?? null,
        ];
        if (isset($session[1])) {
            $event['session'] = $session[1];
        }
        return $event;
    }

    private function rejection(?string $id, string $text, bool $terminal): ?array
    {
        if (!preg_match('/^(.*?);\s+from=<([^>]*)>\s+to=<([^>]+)>/', $text, $fields)) {
            return null;
        }
        // Exclude the client name and quoted envelope addresses from reason matching.
        $diagnostic = preg_replace('/^[\w-]+ from .*?:\s+/', '', $fields[1]);
        $diagnostic = preg_replace('/<[^>]*>/', '', $diagnostic);
        preg_match('/(?:^|:\s)([45]\d\d)\b/', $diagnostic, $smtp);
        preg_match('/(?<![.\w])([45]\.\d{1,3}\.\d{1,3})(?![.\w])/', $diagnostic, $dsn);
        $class = ($smtp[1] ?? $dsn[1] ?? '')[0] ?? '';
        $type = match ($class) {
            '4' => preg_match('/gr[ae]ylist/i', $diagnostic) ? 'greylisted' : 'temporary',
            '5' => 'rejected',
            default => 'incomplete',
        };
        return [
            'terminal' => $terminal,
            'id' => $id, 'type' => $type, 'sender' => $fields[2], 'recipient' => $fields[3],
            'smtp' => $smtp[1] ?? null, 'dsn' => $dsn[1] ?? null,
            'reason' => match (true) {
                (bool)preg_match('/blocked using |listed by |\b(?:dnsbl|rbl)\b/i', $diagnostic) => 'blocklist',
                (bool)preg_match('/reverse (?:dns|host)|cannot find your hostname/i', $diagnostic) => 'reverse_dns',
                stripos($diagnostic, 'relay access denied') !== false => 'relay_denied',
                stripos($diagnostic, 'user unknown') !== false => 'unknown_user',
                default => null,
            },
        ];
    }
}
