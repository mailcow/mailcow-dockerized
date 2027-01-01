<?php

declare(strict_types=1);

namespace Mailcow\MessageTracking\Service;

class MessageTracker
{
    private const GREYLIST_WINDOW = 86400;

    public function __construct(
        private readonly PostfixLogParser $parser = new PostfixLogParser(),
        private readonly DovecotMatcher $matcher = new DovecotMatcher(),
    ) {
    }

    /** Redis returns newest first. Preserve insertion order for events with equal timestamps. */
    public function snapshot(array $lines, iterable $dovecot = []): array
    {
        $start = $end = null;
        $queues = $rows = [];
        foreach (array_reverse($lines) as $line) {
            if (!is_numeric($line['time'] ?? null) || !is_string($line['program'] ?? null)
                || !is_string($line['message'] ?? null)) {
                continue;
            }
            $time = (int)$line['time'];
            $start = min($start ?? $time, $time);
            $end = max($end ?? $time, $time);
            $event = $this->parser->parse($line['program'], $line['message']);
            if ($event === null) {
                continue;
            }
            $event['time'] = $time;
            $id = $event['id'];
            if ($id === null) {
                $rows[] = $this->row([], [$event]);
                continue;
            }

            // A fresh cleanup record or a changed sender can reveal reuse even if "removed" was lost.
            if (isset($queues[$id]) && $this->endsLifecycle($queues[$id], $event)) {
                $this->finish($queues[$id], $rows);
                unset($queues[$id]);
            }
            if ($event['type'] === 'removed') {
                continue;
            }
            $queues[$id] ??= ['id' => $id, 'deliveries' => []];
            $this->record($queues[$id], $event);
            if (!empty($event['terminal'])) {
                $this->finish($queues[$id], $rows);
                unset($queues[$id]);
            }
        }
        foreach ($queues as $queue) {
            $this->finish($queue, $rows);
        }

        $window = $this->matcher->enrich($rows, $dovecot);
        $this->linkGreylisting($rows);
        usort($rows, static fn(array $a, array $b): int => $b['time'] <=> $a['time']);
        return [
            'start' => $start, 'end' => $end, 'lines' => count($lines),
            'dovecot' => $window, 'rows' => $rows,
        ];
    }

    private function record(array &$queue, array $event): void
    {
        $type = $event['type'];
        if ($type === 'message_id') {
            $queue['message_id'] = $event['message_id'];
        } elseif ($type === 'expired') {
            $queue['sender'] = $event['sender'];
            $queue['expired'] = $event['time'];
        } elseif ($type === 'queued') {
            $queue['sender'] = $event['sender'];
            $queue['size'] = $event['size'];
            // A retry after a truncated log window is not the original queue time.
            if (!$queue['deliveries']) {
                $queue['queued'] ??= $event['time'];
            }
        } else {
            $key = $event['recipient'] . "\0" . ($event['original'] ?? '');
            $queue['deliveries'][$key][] = $event;
        }
    }

    private function endsLifecycle(array $queue, array $event): bool
    {
        return match ($event['type']) {
            'removed' => true,
            'message_id' => isset($queue['queued']) || $queue['deliveries']
                || (isset($queue['message_id']) && $event['message_id'] !== $queue['message_id']),
            'queued', 'expired' => isset($queue['sender']) && $event['sender'] !== $queue['sender'],
            default => false,
        };
    }

    private function finish(array $queue, array &$rows): void
    {
        if (!$queue['deliveries'] && (isset($queue['queued']) || isset($queue['expired']))) {
            $queue['deliveries'][] = [];
        }
        foreach ($queue['deliveries'] as $events) {
            $last = $events[count($events) - 1]['type'] ?? null;
            if (isset($queue['expired']) && ($last === null || $last === 'deferred')) {
                $events[] = ['type' => 'expired', 'time' => $queue['expired'], 'id' => $queue['id']];
            }
            $rows[] = $this->row($queue, $events);
        }
    }

    private function row(array $queue, array $events): array
    {
        $first = $events[0] ?? [];
        $timeline = [];
        if (isset($queue['queued'])) {
            $timeline[] = ['type' => 'queued', 'time' => $queue['queued'], 'id' => $queue['id']];
        }
        foreach ($events as $event) {
            unset($event['recipient'], $event['sender'], $event['original'], $event['terminal']);
            $timeline[] = $event;
        }
        usort($timeline, static fn(array $a, array $b): int => $a['time'] <=> $b['time']);
        $last = $timeline[array_key_last($timeline)];
        return [
            'time' => $last['time'], 'status' => $last['type'] === 'queued' ? 'incomplete' : $last['type'],
            'id' => $queue['id'] ?? null, 'message_id' => $queue['message_id'] ?? null,
            'sender' => $queue['sender'] ?? $first['sender'] ?? null, 'size' => $queue['size'] ?? null,
            'recipient' => $first['recipient'] ?? null, 'original' => $first['original'] ?? null,
            'events' => $timeline,
        ];
    }

    /** Link only a unique observed destination. Keep the original queue IDs and label the inference. */
    private function linkGreylisting(array &$rows): void
    {
        $keys = [];
        foreach ($rows as $i => $row) {
            if (!isset($row['sender'], $row['recipient'], $row['message_id']) || $row['sender'] === ''
                || !str_contains($row['message_id'], '@')) {
                continue;
            }
            // Greylisting occurs before address rewriting. Compare the SMTP envelope recipient.
            $address = $row['original'] ?? $row['recipient'];
            $key = serialize([$row['message_id'], $row['sender'], $address]);
            $kind = $row['status'] === 'greylisted' ? 'grey' : 'targets';
            $keys[$key][$kind][] = $i;
        }
        foreach ($keys as $group) {
            if (empty($group['grey']) || count($group['targets'] ?? []) !== 1) {
                continue;
            }
            $target = $group['targets'][0];
            $arrival = $rows[$target]['events'][0];
            if ($arrival['type'] !== 'queued') {
                continue;
            }
            $related = [];
            foreach ($group['grey'] as $i) {
                $age = $arrival['time'] - $rows[$i]['time'];
                if ($age > 0 && $age <= self::GREYLIST_WINDOW) {
                    $related[] = $rows[$i]['events'][0] + ['possible_match' => true];
                    unset($rows[$i]);
                }
            }
            usort($related, static fn(array $a, array $b): int => $a['time'] <=> $b['time']);
            $rows[$target]['events'] = array_merge($related, $rows[$target]['events']);
        }
    }
}
