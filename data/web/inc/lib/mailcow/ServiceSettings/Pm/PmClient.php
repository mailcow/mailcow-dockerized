<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Pm;

/**
 * Commands for mailcow-pm in the container of a service: status, reload, run and, as the task `call` with `command`
 * and `args`, the commands of the service itself. Today they go through dockerapi, later through NATS; the services
 * only see this interface.
 */
interface PmClient
{
    /** The answer of mailcow-pm (always with the key `ok`), null when the container cannot be reached */
    public function command(string $service, string $task, array $args = []): ?array;
}
