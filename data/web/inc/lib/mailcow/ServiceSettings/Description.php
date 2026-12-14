<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings;

/**
 * What a container says about itself: mailcow-pm publishes it from the manifest of the image (hash PM_SERVICES in
 * Redis). The UI may set exactly these settings, so no list of them exists in the web code.
 */
final class Description
{
    /**
     * @param array<string, array{type: string}> $settings name => type and what the type needs (e.g. `values`)
     * @param string[] $secrets names of the write-only settings
     * @param array $info output of the describe command of the image, e.g. the DNS APIs of acme.sh
     */
    public function __construct(
        public readonly string $service,
        public readonly array $settings,
        public readonly array $secrets,
        public readonly array $info
    ) {
    }

    public static function parse(string $json): ?self
    {
        $data = json_decode($json, true);
        if (!is_array($data) || !is_string($data['service'] ?? null) || !preg_match('/^[a-z0-9][a-z0-9-]*$/D', $data['service'])
            || $data['service'] === 'global' || !is_array($data['settings'] ?? null) || !is_array($data['secrets'] ?? [])) {
            return null;
        }
        foreach ($data['settings'] as $name => $definition) {
            if (!preg_match('/^[A-Z][A-Z0-9_]*$/D', (string)$name) || !is_array($definition) || !is_string($definition['type'] ?? null)) {
                return null;
            }
        }
        $secrets = array_values(array_filter($data['secrets'] ?? [], fn(mixed $name): bool => is_string($name) && isset($data['settings'][$name])));
        return new self($data['service'], $data['settings'], $secrets, is_array($data['info'] ?? null) ? $data['info'] : []);
    }

    public function isSecret(string $name): bool
    {
        return in_array($name, $this->secrets, true);
    }
}
