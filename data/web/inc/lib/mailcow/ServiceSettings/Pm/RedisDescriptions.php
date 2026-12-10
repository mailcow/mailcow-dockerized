<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Pm;

use Mailcow\ServiceSettings\Description;
use RedisException;

/**
 * Reads the hash PM_SERVICES (service => description as JSON), which `mailcow-pm publish` writes at the start of a
 * container and once an hour.
 */
class RedisDescriptions implements Descriptions
{
    public const KEY = 'PM_SERVICES';

    /** @param \Redis $redis */
    public function __construct(private object $redis)
    {
    }

    public function find(string $service): ?Description
    {
        try {
            $json = $this->redis->hGet(self::KEY, $service);
        } catch (RedisException) {
            return null;
        }
        $description = is_string($json) ? Description::parse($json) : null;
        return ($description !== null && $description->service === $service) ? $description : null;
    }

    public function secretNames(): array
    {
        try {
            $all = $this->redis->hGetAll(self::KEY);
        } catch (RedisException) {
            return [];
        }
        $names = [];
        foreach (is_array($all) ? $all : [] as $json) {
            $names = array_merge($names, (is_string($json) ? Description::parse($json) : null)?->secrets ?? []);
        }
        return array_values(array_unique($names));
    }
}
