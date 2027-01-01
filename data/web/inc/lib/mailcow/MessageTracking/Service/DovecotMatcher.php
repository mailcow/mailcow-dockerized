<?php

declare(strict_types=1);

namespace Mailcow\MessageTracking\Service;

/** Only consider initial LMTP actions. Never return session IDs, folder names or Sieve arguments. */
class DovecotMatcher
{
    private const SESSION_WINDOW = 60;

    /** @return array{start: ?int, end: ?int, lines: int} */
    public function enrich(array &$rows, iterable $lines): array
    {
        $window = ['start' => null, 'end' => null, 'lines' => 0];
        $sessions = [];
        foreach ($rows as $i => $row) {
            foreach ($row['events'] as $j => $event) {
                if (!isset($event['session'])) {
                    continue;
                }
                unset($rows[$i]['events'][$j]['session']);
                if ($j === array_key_last($row['events'])) {
                    $sessions[$event['session']][] = $i;
                }
            }
        }
        if (!$sessions) {
            return $window;
        }

        $matches = [];
        foreach ($lines as $line) {
            ++$window['lines'];
            if (!is_numeric($line['time'] ?? null)) {
                continue;
            }
            $time = (int)$line['time'];
            $window['start'] = min($window['start'] ?? $time, $time);
            $window['end'] = max($window['end'] ?? $time, $time);
            $action = $this->parse($line);
            if ($action !== null && isset($sessions[$action['token']])) {
                $matches[$action['token']][] = $action;
            }
        }

        // Multiple Sieve actions (e.g. fileinto :copy plus keep) have no single destination.
        foreach ($matches as $token => $actions) {
            if (count($sessions[$token]) !== 1 || count($actions) !== 1) {
                continue;
            }
            $i = $sessions[$token][0];
            $action = $actions[0];
            if ($this->matches($rows[$i], $action)) {
                $rows[$i]['time'] = max($rows[$i]['time'], $action['time']);
                $rows[$i]['delivery'] = ['action' => $action['action'], 'time' => $action['time']];
            }
        }
        return $window;
    }

    private function matches(array $row, array $action): bool
    {
        return $row['status'] === 'delivered'
            && strtolower($row['recipient']) === $action['address']
            && abs($row['time'] - $action['time']) <= self::SESSION_WINDOW
            && (!$row['message_id'] || !$action['mid'] || $row['message_id'] === $action['mid']);
    }

    private function parse(mixed $line): ?array
    {
        if (($line['program'] ?? null) !== 'dovecot' || !is_string($line['message'] ?? null)
            || !preg_match('~^lmtp\(([^()]+@[^()]+)\)(?:<\d+>)?<([^<>]+)>: (?:sieve: )?'
                . 'msgid=(?:<([^<>]*)>|unspecified): (.+)$~D', $line['message'], $m)) {
            return null;
        }
        if (preg_match("~^(?:fileinto action: )?(?:stored mail into|saved mail to) mailbox '(.+)'$~D", $m[4], $folder)) {
            $action = match (strtolower($folder[1])) {
                'inbox' => 'inbox',
                'junk', 'spam' => 'junk',
                default => 'other_folder',
            };
        } elseif (str_starts_with($m[4], 'redirect action: forwarded to ')) {
            $action = 'redirected';
        } elseif (str_starts_with($m[4], 'discard action: Marked message to be discarded')) {
            $action = 'sieve_discard';
        } else {
            return null;
        }
        return [
            'time' => (int)$line['time'], 'address' => strtolower($m[1]),
            'token' => $m[2], 'mid' => $m[3] ?: null, 'action' => $action,
        ];
    }
}
