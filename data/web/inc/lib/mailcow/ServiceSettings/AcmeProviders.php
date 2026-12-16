<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings;

/**
 * Certificate authorities for the acme container, one JSON file per provider in AcmeProviders/ (see the README there),
 * so a new provider is a single file. Invalid files are left out, the tests check every shipped file. The UI turns the
 * selected provider into DIRECTORY_URL, the container only knows that URL.
 */
class AcmeProviders
{
    public const DEFAULT = 'letsencrypt';
    private const EAB = ['none', 'optional', 'required'];

    public function __construct(private string $directory = __DIR__ . '/AcmeProviders')
    {
    }

    /** @return array<string, array{name: string, directory: string, eab: string, test: bool, website: ?string}> id => provider, the default first, then by name */
    public function all(): array
    {
        $providers = [];
        foreach (glob($this->directory . '/*.json') ?: [] as $file) {
            $id = basename($file, '.json');
            $provider = $this->parse($id, (string)file_get_contents($file));
            if ($provider !== null) {
                $providers[$id] = $provider;
            }
        }
        uksort($providers, fn(string $a, string $b): int =>
            [$a !== self::DEFAULT, strtolower($providers[$a]['name'])] <=> [$b !== self::DEFAULT, strtolower($providers[$b]['name'])]);
        return $providers;
    }

    /** @return ?array{name: string, directory: string, eab: string, test: bool, website: ?string} the provider of a file, null when it is not valid */
    public function parse(string $id, string $json): ?array
    {
        $data = json_decode($json, true);
        if (!preg_match('/^[a-z0-9][a-z0-9-]{0,63}$/', $id) || $id === 'custom' || !is_array($data)) {
            return null;
        }
        $test = $data['test'] ?? false;
        $website = $data['website'] ?? null;
        if (!$this->isName($data['name'] ?? null) || !$this->isHttps($data['directory'] ?? null)
            || !in_array($data['eab'] ?? null, self::EAB, true) || !is_bool($test) || ($website !== null && !$this->isHttps($website))
            || array_diff(array_keys($data), ['name', 'directory', 'eab', 'test', 'website'])) {
            return null;
        }
        return ['name' => trim($data['name']), 'directory' => $data['directory'], 'eab' => $data['eab'], 'test' => $test, 'website' => $website];
    }

    private function isName(mixed $name): bool
    {
        return is_string($name) && trim($name) !== '' && strlen($name) <= 64;
    }

    private function isHttps(mixed $url): bool
    {
        return is_string($url) && filter_var($url, FILTER_VALIDATE_URL) !== false && str_starts_with($url, 'https://')
            && !preg_match('/[\s"\'`\\\\<>]/', $url);
    }
}
