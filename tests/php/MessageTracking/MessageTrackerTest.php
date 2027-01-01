<?php

declare(strict_types=1);

namespace Mailcow\Tests\MessageTracking;

use Mailcow\MessageTracking\Service\MessageTracker;
use PHPUnit\Framework\Attributes\TestWith;
use PHPUnit\Framework\TestCase;

class MessageTrackerTest extends TestCase
{
    private const MID = 'message-id=<invoice@example.org>';
    private const FROM = 'from=<a@example.org>, size=1024, nrcpt=1 (queue active)';
    private const GREY = 'milter-reject: END-OF-MESSAGE from mx[192.0.2.1]: 4.7.1 Greylisted; from=<a@example.org> to=<b@example.net> proto=ESMTP helo=<mx>';
    private const DEFERRED = 'to=<b@example.net>, relay=none, delay=1, dsn=4.4.1, status=deferred (timeout)';
    private const SENT = 'to=<b@example.net>, relay=dovecot[192.0.2.4]:24, delay=0.8, delays=0.1/0.1/0.1/0.5, dsn=2.0.0, status=sent (250 2.0.0 Saved)';

    private function line(int $time, string $program, string $message, string $id = 'A82F431C2'): array
    {
        return ['time' => (string)$time, 'program' => 'postfix/' . $program, 'message' => "$id: $message"];
    }

    private function rows(array $lines): array
    {
        return (new MessageTracker())->snapshot(array_reverse($lines))['rows'];
    }

    public function testOnlyMetadataAndNoRawDiagnostic(): void
    {
        $snapshot = (new MessageTracker())->snapshot([
            $this->line(8, 'smtpd', 'lost connection after EHLO from secret', 'NOQUEUE'),
            $this->line(7, 'lmtp', self::SENT),
            $this->line(6, 'qmgr', self::FROM),
            $this->line(5, 'cleanup', self::MID),
            $this->line(4, 'cleanup', 'warning: header Subject: private'),
            $this->line(3, 'submission/smtpd', 'client=secret, sasl_username=private'),
            null,
        ]);
        $this->assertSame(3, $snapshot['start']);
        $this->assertSame(8, $snapshot['end']);
        $this->assertCount(1, $snapshot['rows']);
        $row = $snapshot['rows'][0];
        $this->assertSame('delivered', $row['status']);
        $this->assertSame('invoice@example.org', $row['message_id']);
        $this->assertSame(1024, $row['size']);
        $this->assertSame(0.8, $row['events'][1]['delay']);
        $this->assertSame('250', $row['events'][1]['smtp']);
        $this->assertDoesNotMatchRegularExpression('/secret|private|192\.0\.2|Saved/', json_encode($snapshot));
    }

    public function testIndependentRecipientsAndRetries(): void
    {
        $rows = $this->rows([
            $this->line(1, 'qmgr', str_replace('nrcpt=1', 'nrcpt=2', self::FROM)),
            $this->line(2, 'smtp', self::DEFERRED),
            $this->line(3, 'smtp', 'to=<c@example.net>, relay=mx, delay=2, dsn=5.1.1, status=bounced (host mx said: 550 unknown)'),
            $this->line(4, 'qmgr', self::FROM),
            $this->line(4, 'smtp', 'to=<b@example.net>, relay=mx, delay=3, dsn=2.0.0, status=sent (250 queued as BC123DEF)'),
            $this->line(5, 'qmgr', 'removed'),
        ]);
        $this->assertSame(['sent', 'bounced'], array_column($rows, 'status'));
        $this->assertSame(['queued', 'deferred', 'sent'], array_column($rows[0]['events'], 'type'));
        $this->assertSame('BC123DEF', $rows[0]['events'][2]['remote_id']);
        $this->assertSame('550', $rows[1]['events'][1]['smtp']);
    }

    public function testGreylistingAcrossDifferentQueueIds(): void
    {
        $rows = $this->rows([
            $this->line(1, 'cleanup', self::MID, 'AB123'),
            $this->line(2, 'cleanup', self::GREY, 'AB123'),
            $this->line(3, 'cleanup', self::MID, 'EB456'),
            $this->line(4, 'cleanup', self::GREY, 'EB456'),
            ...$this->delivery(29399, 'A82F431C2', str_replace('to=<b', 'to=<alias@example.net>, orig_to=<b', self::SENT)),
        ]);
        $this->assertCount(1, $rows);
        $this->assertSame('delivered', $rows[0]['status']);
        $this->assertSame(['AB123', 'EB456', 'A82F431C2', 'A82F431C2'], array_column($rows[0]['events'], 'id'));
        $this->assertSame([true, true], array_column($rows[0]['events'], 'possible_match'));
        $this->assertSame('4.7.1', $rows[0]['events'][0]['dsn']);
    }

    public function testNoMatchForAmbiguousLateOrDifferentEnvelopes(): void
    {
        $grey = [$this->line(1, 'cleanup', self::MID), $this->line(2, 'cleanup', self::GREY)];
        $delivery = $this->delivery(3, 'BBB12');
        $this->assertCount(3, $this->rows([...$grey, ...$delivery, ...$this->delivery(6, 'CCC12')]));
        foreach ([
            [str_replace('invoice', 'other', self::MID), self::GREY],
            [self::MID, str_replace('a@', 'x@', self::GREY)],
            [self::MID, str_replace('b@', 'x@', self::GREY)],
        ] as [$mid, $reject]) {
            $this->assertCount(2, $this->rows([
                $this->line(1, 'cleanup', $mid), $this->line(2, 'cleanup', $reject), ...$delivery,
            ]));
        }
        $this->assertCount(2, $this->rows([...$grey, ...$this->delivery(89999, 'BBB12')]));
    }

    public function testNoQueueRejectionsAreSeparateAndConnectionNoiseIsIgnored(): void
    {
        $rows = $this->rows([
            $this->line(1, 'smtpd', 'lost connection after CONNECT', 'NOQUEUE'),
            $this->line(1, 'smtpd', 'timeout after EHLO', 'NOQUEUE'),
            $this->line(2, 'postscreen', 'reject: RCPT from [192.0.2.7]: 550 5.7.1 Blocked using secret.example; from=<> to=<b@example.net>', 'NOQUEUE'),
            $this->line(3, 'smtpd', 'reject: RCPT from mx: 454 4.7.1 Relay access denied; from=<a@example.org> to=<b@example.net>', 'NOQUEUE'),
        ]);
        $this->assertSame(['temporary', 'rejected'], array_column($rows, 'status'));
        $this->assertSame('relay_denied', $rows[0]['events'][0]['reason']);
        $this->assertSame('blocklist', $rows[1]['events'][0]['reason']);
        $this->assertStringNotContainsString('secret.example', json_encode($rows));
        $this->assertNull($rows[0]['id']);
        $this->assertSame('', $rows[1]['sender']);
    }

    public function testReusedQueueIdAndIncompleteHistory(): void
    {
        $rows = $this->rows([
            $this->line(1, 'lmtp', self::SENT),
            $this->line(1, 'qmgr', 'removed'),
            $this->line(1, 'qmgr', self::FROM),
            $this->line(2, 'qmgr', 'removed'),
        ]);
        $this->assertCount(2, $rows);
        $this->assertSame('delivered', $rows[0]['status']);
        $this->assertNull($rows[0]['sender']);
        $this->assertSame('incomplete', $rows[1]['status']);
        $this->assertNull($rows[1]['recipient']);
    }

    public function testExpiryAndDiscardAreNotSuccessfulDeliveries(): void
    {
        $rows = $this->rows([
            $this->line(1, 'qmgr', 'from=<a@example.org>, status=expired, returned to sender'),
            $this->line(2, 'discard', self::SENT, '4AbCdE0aBcD1'),
        ]);
        $this->assertSame('a@example.org', $rows[1]['sender']);
        $this->assertSame(['discarded', 'expired'], array_column($rows, 'status'));
    }

    public function testRejectionDoesNotMistakeAnIpAddressForADsn(): void
    {
        $rows = $this->rows([
            $this->line(1, 'smtpd', 'reject: RCPT from mx[4.7.1.2]: 554 5.7.1 cannot find your hostname; from=<> to=<b@example.net>', 'NOQUEUE'),
        ]);
        $this->assertSame('reverse_dns', $rows[0]['events'][0]['reason']);
        $this->assertSame('5.7.1', $rows[0]['events'][0]['dsn']);
    }

    private function delivery(int $start, string $id, string $sent = self::SENT): array
    {
        return [
            $this->line($start, 'cleanup', self::MID, $id),
            $this->line($start + 1, 'qmgr', self::FROM, $id),
            $this->line($start + 2, 'lmtp', $sent, $id),
        ];
    }

    private function localDelivery(string $token = 'secretToken', bool $withId = true): array
    {
        $sent = str_replace(' Saved', ' <b@example.net> ' . $token . ' Saved', self::SENT);
        $lines = $this->delivery(98, 'A82F431C2', $sent);
        return array_reverse($withId ? $lines : array_slice($lines, 1));
    }

    private function dovecot(string $action, string $token = 'secretToken', int $time = 100): array
    {
        $session = $token === '' ? '' : "<$token>";
        return [
            'time' => $time, 'program' => 'dovecot',
            'message' => "lmtp(b@example.net)<123>$session: sieve: msgid=<invoice@example.org>: $action",
        ];
    }

    public function testInitialDeliveryActionsStayPrivate(): void
    {
        foreach ([
            "stored mail into mailbox 'INBOX'" => 'inbox',
            "fileinto action: stored mail into mailbox 'Junk'" => 'junk',
            "fileinto action: stored mail into mailbox 'Private'" => 'other_folder',
            'redirect action: forwarded to <private@example.org>' => 'redirected',
            'discard action: Marked message to be discarded if not explicitly delivered (discard action)' => 'sieve_discard',
        ] as $log => $action) {
            $result = (new MessageTracker())->snapshot($this->localDelivery(), [$this->dovecot($log)]);
            $this->assertSame(['action' => $action, 'time' => 100], $result['rows'][0]['delivery']);
            $this->assertDoesNotMatchRegularExpression('/secretToken|private|forwarded to|session/i', json_encode($result));
        }
    }

    public function testMatchesWithoutMessageIdAndReportsOnlyPostfixWhenLogsAreMissing(): void
    {
        $lines = $this->localDelivery('secretToken', false);
        $action = $this->dovecot("stored mail into mailbox 'INBOX'");
        $action['message'] = str_replace('<invoice@example.org>', 'unspecified', $action['message']);
        $tracker = new MessageTracker();
        $this->assertSame('inbox', $tracker->snapshot($lines, [$action])['rows'][0]['delivery']['action']);
        $row = $tracker->snapshot($lines)['rows'][0];
        $this->assertSame('delivered', $row['status']);
        $this->assertArrayNotHasKey('delivery', $row);
        $this->assertStringNotContainsString('secretToken', json_encode($row));
    }

    public function testSameMessageIdWithoutSharedSessionIsInsufficient(): void
    {
        $tracker = new MessageTracker();
        $action = $this->dovecot("stored mail into mailbox 'Junk'", '');
        $this->assertArrayNotHasKey('delivery', $tracker->snapshot($this->localDelivery(), [$action])['rows'][0]);
        $this->assertArrayNotHasKey('delivery', $tracker->snapshot($this->localDelivery(''), [$action])['rows'][0]);
    }

    public function testReuseWithoutRemovalDoesNotMergeAttempts(): void
    {
        $rows = $this->rows([
            $this->line(1, 'cleanup', self::MID),
            $this->line(2, 'qmgr', self::FROM),
            $this->line(3, 'smtp', self::DEFERRED),
            $this->line(4, 'cleanup', 'message-id=<new@example.org>'),
            $this->line(5, 'qmgr', str_replace('a@', 'new@', self::FROM)),
            $this->line(6, 'lmtp', self::SENT),
        ]);
        $this->assertSame(['new@example.org', 'a@example.org'], array_column($rows, 'sender'));
        $this->assertSame(['delivered', 'deferred'], array_column($rows, 'status'));
        $this->assertSame([5, 6], array_column($rows[0]['events'], 'time'));
    }

    public function testOriginalRecipientWinsForAliasGreylisting(): void
    {
        $rows = $this->rows([
            $this->line(1, 'cleanup', self::MID, 'DIR01'),
            $this->line(2, 'cleanup', self::GREY, 'DIR01'),
            $this->line(3, 'cleanup', self::MID, 'ALS02'),
            $this->line(4, 'cleanup', str_replace('b@', 'sales@', self::GREY), 'ALS02'),
            ...$this->delivery(5, 'A82F431C2', str_replace('relay=', 'orig_to=<sales@example.net>, relay=', self::SENT)),
        ]);
        $this->assertSame('ALS02', $rows[0]['events'][0]['id']);
        $this->assertSame('DIR01', $rows[1]['id']);
    }

    public function testTruncatedWindowDoesNotInventQueueTimeOrOtherRecipients(): void
    {
        $rows = $this->rows([
            $this->line(1, 'smtp', self::DEFERRED),
            $this->line(300, 'qmgr', str_replace('nrcpt=1', 'nrcpt=2', self::FROM)),
            $this->line(301, 'lmtp', self::SENT),
        ]);
        $this->assertCount(1, $rows);
        $this->assertSame([1, 301], array_column($rows[0]['events'], 'time'));
        $this->assertSame(301, $rows[0]['time']);
        $rows = $this->rows([$this->line(1, 'cleanup', self::MID), $this->line(2, 'qmgr', self::FROM)]);
        $this->assertSame(2, $rows[0]['time']);
        $this->assertSame('incomplete', $rows[0]['status']);
    }

    public function testAmbiguousConflictingOrUnrelatedActionsAreIgnored(): void
    {
        $tracker = new MessageTracker();
        $lines = $this->localDelivery();
        $log = "stored mail into mailbox 'INBOX'";
        $action = $this->dovecot($log);
        foreach (['b@example.net', 'invoice@example.org', 'lmtp(', 'secretToken'] as $part) {
            $other = $action;
            $other['message'] = str_replace($part, 'other', $other['message']);
            $this->assertArrayNotHasKey('delivery', $tracker->snapshot($lines, [$other])['rows'][0]);
        }
        foreach ([
            [$action, $this->dovecot("fileinto action: stored mail into mailbox 'Private'")],
            [$this->dovecot($log, 'secretToken', 161)],
            [$this->dovecot('failed to store mail'), null, [], 'malformed'],
        ] as $actions) {
            $this->assertArrayNotHasKey('delivery', $tracker->snapshot($lines, $actions)['rows'][0]);
        }
        $reused = [...$lines, $this->line(97, 'qmgr', 'removed'), ...$lines];
        $this->assertSame([], array_column($tracker->snapshot($reused, [$action])['rows'], 'delivery'));
    }

    public function testExpiryAfterSenderChangeStartsANewLifecycle(): void
    {
        $rows = $this->rows([
            $this->line(1, 'qmgr', self::FROM),
            $this->line(2, 'lmtp', self::SENT),
            $this->line(3, 'qmgr', 'from=<other@example.org>, status=expired, returned to sender'),
        ]);
        $this->assertSame(['expired', 'delivered'], array_column($rows, 'status'));
        $this->assertSame(['other@example.org', 'a@example.org'], array_column($rows, 'sender'));
        $this->assertNull($rows[0]['recipient']);
    }

    public function testSessionWindowBoundaryAndClockSkew(): void
    {
        $tracker = new MessageTracker();
        foreach ([40, 160, 39, 161] as $time) {
            $action = $this->dovecot("stored mail into mailbox 'Junk'", 'secretToken', $time);
            $row = $tracker->snapshot($this->localDelivery(), [$action])['rows'][0];
            $this->assertSame(abs($time - 100) <= 60, isset($row['delivery']));
        }
    }

    public function testEndOfMessageRejectionClosesQueueWithoutRemoval(): void
    {
        $rows = $this->rows([
            $this->line(1, 'cleanup', self::MID),
            $this->line(2, 'cleanup', self::GREY),
            $this->line(3, 'qmgr', str_replace('a@', 'new@', self::FROM)),
            $this->line(4, 'lmtp', self::SENT),
        ]);
        $this->assertSame(['delivered', 'greylisted'], array_column($rows, 'status'));
        $this->assertSame([null, 'invoice@example.org'], array_column($rows, 'message_id'));
        $this->assertSame(['new@example.org', 'a@example.org'], array_column($rows, 'sender'));
        $this->assertSame(['queued', 'delivered'], array_column($rows[0]['events'], 'type'));
        $this->assertArrayNotHasKey('terminal', $rows[1]['events'][0]);
    }

    public function testRejectReasonExcludesClientAndEnvelope(): void
    {
        foreach (['greylist', 'dnsbl', 'rbl'] as $name) {
            $rows = $this->rows([$this->line(1, 'smtpd',
                "reject: RCPT from $name.example.org[192.0.2.1]: 454 4.7.1 <$name@example.net>: Relay access denied; "
                . "from=<> to=<$name@example.net>", 'NOQUEUE')]);
            $this->assertSame('temporary', $rows[0]['status']);
            $this->assertSame('relay_denied', $rows[0]['events'][0]['reason']);
        }
    }

    #[TestWith(['12ABC-34DEFG-3H', '12ABC-34DEFG-3H'])]
    #[TestWith(['ABCDEF123.abc', 'ABCDEF123.abc'])]
    #[TestWith(['ABCDEF_345', 'ABCDEF_345'])]
    #[TestWith(['ABCDEF/345', null])]
    #[TestWith(['12345678901234567890123456789012345678901234567890123456789012345', null])]
    public function testRemoteQueueIdIsCompleteOrAbsent(string $id, ?string $expected): void
    {
        $reply = "to=<b@example.net>, relay=mx, delay=1, dsn=2.0.0, status=sent (250 queued as $id)";
        $row = $this->rows([$this->line(1, 'smtp', $reply)])[0];
        $this->assertSame($expected, $row['events'][0]['remote_id']);
    }

    public function testLastEventIncludesDovecotWithoutChangingPostfixTime(): void
    {
        $lines = [$this->line(105, 'smtp', self::SENT, 'BBB12'), ...$this->localDelivery()];
        foreach ([90, 110] as $time) {
            $action = $this->dovecot("stored mail into mailbox 'INBOX'", 'secretToken', $time);
            $rows = (new MessageTracker())->snapshot($lines, [$action])['rows'];
            $this->assertSame($time === 110 ? [110, 105] : [105, 100], array_column($rows, 'time'));
            $local = $rows[$time === 110 ? 0 : 1];
            $this->assertSame(100, $local['events'][1]['time']);
            $this->assertSame($time, $local['delivery']['time']);
        }
    }

    public function testEmptyWindow(): void
    {
        $empty = ['start' => null, 'end' => null, 'lines' => 0];
        $this->assertSame($empty + ['dovecot' => $empty, 'rows' => []],
            (new MessageTracker())->snapshot([]));
    }
}
