<?php

declare(strict_types=1);

namespace Mailcow\Tests\MessageTracking;

use Mailcow\Core\Context;
use Mailcow\MessageTracking\Controller\MessageTrackingController;
use Mailcow\MessageTracking\Service\MessageTracker;
use PHPUnit\Framework\Attributes\TestWith;
use PHPUnit\Framework\TestCase;
use RedisException;

class MessageTrackingControllerTest extends TestCase
{
    protected function tearDown(): void
    {
        http_response_code(200);
    }

    private function controller(Context $context): MessageTrackingController
    {
        return $this->getMockBuilder(MessageTrackingController::class)
            ->setConstructorArgs([$context, new MessageTracker()])
            ->onlyMethods(['readLog'])->getMock();
    }

    public function testOnlyAdminsCanReadLogs(): void
    {
        foreach (['' => 401, 'domainadmin' => 403, 'user' => 403] as $role => $status) {
            $controller = $this->controller(new Context($role, null, accessAll: true));
            $controller->expects($this->never())->method('readLog');
            $this->assertSame([], $controller->get('5000', null));
            $this->assertSame($status, http_response_code());
        }
    }

    public function testRejectInvalidWindowBeforeReading(): void
    {
        $controller = $this->controller(new Context('admin', 'admin'));
        $controller->expects($this->never())->method('readLog');
        foreach ([[null, null], ['0', null], ['10001', null], ['1-1000', null], ['5000', 'extra']] as [$count, $extra]) {
            $this->assertSame([], $controller->get($count, $extra));
            $this->assertSame(400, http_response_code());
        }
    }

    public function testRelayOnlySkipsDovecotForEveryAllowedLimit(): void
    {
        foreach (['1000', '2500', '5000', '10000'] as $count) {
            $controller = $this->controller(new Context('admin', 'API', apiAccess: 'ro'));
            $controller->expects($this->once())->method('readLog')->with('postfix-mailcow', $count)
                ->willReturn([['time' => 3, 'program' => 'postfix/smtp',
                    'message' => 'ABC12: to=<b@example.net>, relay=mx, delay=1, dsn=2.0.0, status=sent (250 OK)']]);
            $result = $controller->get($count, null);
            $this->assertSame('sent', $result['rows'][0]['status']);
            $this->assertSame(0, $result['dovecot']['lines']);
        }
    }

    #[TestWith(['title', 'Translated title'])]
    #[TestWith(['hours_short', 'hr'])]
    public function testPartialTranslationKeepsEnglishLabels(string $key, string $translation): void
    {
        $web = __DIR__ . '/../../../data/web';
        require_once $web . '/inc/lib/array_merge_real.php';
        $english = json_decode(file_get_contents($web . '/lang/lang.en-gb.json'), true, flags: JSON_THROW_ON_ERROR);
        $merged = array_merge_real($english, ['message_tracking' => [$key => $translation]]);
        $labels = $merged['message_tracking'];
        $this->assertSame($translation, $labels[$key]);
        $this->assertSame('Status', $labels['status']);
        $this->assertSame('min', $labels['minutes_short']);
        $this->assertSame('s', $labels['seconds_short']);
    }

    public function testAnonymisedLogPairAndOptionalLogFailure(): void
    {
        // Representative syslog-ng records, newest first. Identifiers and addresses replaced.
        $postfix = [
            ['time' => '103', 'program' => 'postfix/qmgr', 'message' => 'AB123: removed'],
            ['time' => '102', 'program' => 'postfix/lmtp', 'message' => 'AB123: to=<user@example.org>, orig_to=<orders@example.org>, relay=dovecot[192.0.2.1]:24, delay=0.17, delays=0.1/0/0/0.07, dsn=2.0.0, status=sent (250 2.0.0 <user@example.org> Test+Token123 Saved)'],
            ['time' => '100', 'program' => 'postfix/qmgr', 'message' => 'AB123: from=<sender@example.net>, size=442, nrcpt=1 (queue active)'],
        ];
        $dovecot = [
            ['time' => '101', 'program' => 'dovecot', 'message' => "lmtp(user@example.org)<42><Test+Token123>: sieve: msgid=unspecified: fileinto action: stored mail into mailbox 'Junk'"],
        ];
        foreach ([true, false] as $available) {
            $controller = $this->controller(new Context('admin', 'admin'));
            $controller->expects($this->exactly(2))->method('readLog')->willReturnCallback(
                function ($service, $count) use ($postfix, $dovecot, $available) {
                    $this->assertSame('5000', $count);
                    if ($service === 'postfix-mailcow') {
                        return $postfix;
                    }
                    $this->assertSame('dovecot-mailcow', $service);
                    return $available ? $dovecot : throw new RedisException();
                }
            );
            $result = $controller->get('5000', null);
            $row = $result['rows'][0];
            $this->assertSame('delivered', $row['status']);
            $this->assertSame($available ? ['action' => 'junk', 'time' => 101] : null, $row['delivery'] ?? null);
            $this->assertStringNotContainsString('Test+Token123', json_encode($result));
        }
    }
}
