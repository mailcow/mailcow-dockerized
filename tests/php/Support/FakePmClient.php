<?php

declare(strict_types=1);

namespace Mailcow\Tests\Support;

use Mailcow\ServiceSettings\Pm\PmClient;

/**
 * mailcow-pm without a container: records the commands, `status` answers with $status, other tasks with
 * $answers[task] (default ok).
 */
class FakePmClient implements PmClient
{
    public array $calls = [];
    public ?array $status = null;
    public array $answers = [];

    public function command(string $service, string $task, array $args = []): ?array
    {
        $this->calls[] = [$service, $task];
        if ($task === 'status') {
            return $this->status;
        }
        return array_key_exists($task, $this->answers) ? $this->answers[$task] : ['ok' => true];
    }
}
