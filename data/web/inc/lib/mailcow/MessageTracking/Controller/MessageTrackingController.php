<?php

declare(strict_types=1);

namespace Mailcow\MessageTracking\Controller;

use Mailcow\Core\Context;
use Mailcow\MessageTracking\Service\MessageTracker;
use RedisException;

class MessageTrackingController
{
    public function __construct(private readonly Context $context, private readonly MessageTracker $tracker)
    {
    }

    public function get(?string $count, ?string $extra): array
    {
        if (!$this->context->isAdmin()) {
            http_response_code($this->context->role === '' ? 401 : 403);
            return [];
        }
        if ($extra !== null || !in_array($count, ['1000', '2500', '5000', '10000'], true)) {
            http_response_code(400);
            return [];
        }

        return $this->tracker->snapshot($this->readLog('postfix-mailcow', $count), $this->dovecotLog($count));
    }

    /** Only read the second log if the Postfix window contains a usable LMTP session. */
    private function dovecotLog(string $count): iterable
    {
        try {
            yield from $this->readLog('dovecot-mailcow', $count);
        } catch (RedisException) {
            // Keep the Postfix results when the optional log is unavailable.
        }
    }

    protected function readLog(string $service, string $count): array
    {
        return get_logs($service, $count) ?: [];
    }
}
