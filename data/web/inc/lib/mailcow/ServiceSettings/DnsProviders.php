<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings;

/**
 * DNS providers for the DNS-01 challenge: the list dns-apis.json of the acme image as the container publishes it
 * (`dns_apis`): API => name and the fields the UI sets, each with its type (text, secret, url). The UI stores the API as
 * ACME_DNS_PROVIDER and the fields as KEY=value lines in ACME_DNS_CREDENTIALS. A DNS API or a field the list does not
 * hold is set up in mailcow.conf and dns-01.conf.
 */
class DnsProviders
{
    public const LIST = 'dns_apis';
    public const FIRST = 'dns_servercow';
    public const TYPES = ['text', 'secret', 'url'];
    private const MAX_FIELDS = 16;

    /**
     * @param array $info what the acme container published next to its settings
     * @return array<string, array{name: string, fields: list<array{key: string, type: string}>}> API => provider, FIRST on
     *         top, then by name
     */
    public function all(array $info): array
    {
        $providers = [];
        foreach (is_array($info[self::LIST] ?? null) ? $info[self::LIST] : [] as $id => $entry) {
            $provider = $this->provider((string)$id, $entry);
            if ($provider !== null) {
                $providers[(string)$id] = $provider;
            }
        }
        uksort($providers, fn(string $a, string $b): int =>
            [$a !== self::FIRST, strtolower($providers[$a]['name']), $a] <=> [$b !== self::FIRST, strtolower($providers[$b]['name']), $b]);
        return $providers;
    }

    private function provider(string $id, mixed $entry): ?array
    {
        $name = is_array($entry) && is_string($entry['name'] ?? null) ? trim((string)preg_replace('/[\x00-\x1f\x7f\s]+/u', ' ', $entry['name'])) : '';
        $fields = [];
        foreach (is_array($entry['fields'] ?? null) ? $entry['fields'] : [] as $key => $type) {
            if (preg_match('/^[A-Za-z_][A-Za-z0-9_]{0,63}$/', (string)$key) && in_array($type, self::TYPES, true) && count($fields) < self::MAX_FIELDS) {
                $fields[] = ['key' => (string)$key, 'type' => $type];
            }
        }
        if (!preg_match('/^dns_[a-z0-9_]{1,64}$/', $id) || $name === '' || mb_strlen($name) > 64 || empty($fields)) {
            return null;
        }
        return ['name' => $name, 'fields' => $fields];
    }
}
