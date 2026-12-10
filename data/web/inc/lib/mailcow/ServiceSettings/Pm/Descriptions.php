<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Pm;

use Mailcow\ServiceSettings\Description;

/**
 * Descriptions the containers with mailcow-pm published. They stay readable while a container is down.
 */
interface Descriptions
{
    /** null for a service that never published one */
    public function find(string $service): ?Description;

    /** @return string[] names of the write-only settings of all services, masked in the log */
    public function secretNames(): array;
}
