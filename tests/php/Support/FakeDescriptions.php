<?php

declare(strict_types=1);

namespace Mailcow\Tests\Support;

use Mailcow\ServiceSettings\Description;
use Mailcow\ServiceSettings\Pm\Descriptions;

/**
 * Descriptions of services without Redis.
 */
class FakeDescriptions implements Descriptions
{
    /** @var array<string, Description> */
    public array $descriptions = [];

    /**
     * What mailcow-pm publishes for the manifest of an image of this repository; $info stands for the output of its
     * describe command.
     */
    public static function ofManifest(string $service, array $info = []): self
    {
        $manifest = json_decode((string)file_get_contents(__DIR__ . "/../../../data/Dockerfiles/$service/mailcow-pm.json"), true);
        $settings = array_map(fn(mixed $definition): array => is_string($definition) ? ['type' => $definition] : $definition, $manifest['settings']);
        $secrets = array_keys(array_filter($settings, fn(array $definition): bool => in_array($definition['type'], ['secret', 'credentials'], true)));
        $fake = new self();
        $fake->add(['service' => $manifest['service'], 'settings' => $settings, 'secrets' => $secrets, 'info' => $info, 'published' => 1764200000]);
        return $fake;
    }

    public function add(array $description): void
    {
        $this->descriptions[$description['service']] = Description::parse((string)json_encode($description));
    }

    public function find(string $service): ?Description
    {
        return $this->descriptions[$service] ?? null;
    }

    public function secretNames(): array
    {
        return array_values(array_unique(array_merge([], ...array_values(array_map(fn(Description $d): array => $d->secrets, $this->descriptions)))));
    }
}
