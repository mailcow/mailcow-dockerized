<?php

declare(strict_types=1);

namespace Mailcow\Tests\ServiceSettings;

use Mailcow\ServiceSettings\Description;
use Mailcow\ServiceSettings\Pm\RedisDescriptions;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

class DescriptionTest extends TestCase
{
    private const PUBLISHED = '{"service": "acme", "settings": {"LE_STAGING": {"type": "bool"}, "ACME_KEY_TYPE": {"type": "choice",'
        . ' "values": ["ecdsa", "rsa"]}, "ACME_EAB_HMAC_KEY": {"type": "secret"}}, "secrets": ["ACME_EAB_HMAC_KEY"],'
        . ' "info": {"dns_apis": {"dns_cf": ["CF_Token"]}}, "published": 1764200000}';

    private function redis(array $hash): object
    {
        return new class ($hash) {
            public function __construct(private array $hash)
            {
            }

            public function hGet(string $key, string $field): string|false
            {
                return $key === 'PM_SERVICES' ? ($this->hash[$field] ?? false) : false;
            }

            public function hGetAll(string $key): array
            {
                return $key === 'PM_SERVICES' ? $this->hash : [];
            }
        };
    }

    public function testParse(): void
    {
        $description = Description::parse(self::PUBLISHED);
        $this->assertSame('acme', $description->service);
        $this->assertSame(['LE_STAGING', 'ACME_KEY_TYPE', 'ACME_EAB_HMAC_KEY'], array_keys($description->settings));
        $this->assertSame(['type' => 'choice', 'values' => ['ecdsa', 'rsa']], $description->settings['ACME_KEY_TYPE']);
        $this->assertTrue($description->isSecret('ACME_EAB_HMAC_KEY'));
        $this->assertFalse($description->isSecret('LE_STAGING'));
        $this->assertSame(['dns_apis' => ['dns_cf' => ['CF_Token']]], $description->info);
    }

    public function testWithoutSettingsSecretsAndInfo(): void
    {
        $description = Description::parse('{"service": "demo", "settings": {}}');
        $this->assertSame([[], [], []], [$description->settings, $description->secrets, $description->info]);
        $this->assertSame([], Description::parse('{"service": "demo", "settings": {"A": {"type": "text"}}, "secrets": ["A", "OTHER", 5]}')->info);
        $this->assertSame(['A'], Description::parse('{"service": "demo", "settings": {"A": {"type": "text"}}, "secrets": ["A", "OTHER", 5]}')->secrets);
    }

    public static function invalid(): array
    {
        return [
            'no json' => ['acme'],
            'a list' => ['[]'],
            'no service' => ['{"settings": {}}'],
            'service name' => ['{"service": "Acme!", "settings": {}}'],
            'no settings' => ['{"service": "acme"}'],
            'setting name' => ['{"service": "acme", "settings": {"lower": {"type": "bool"}}}'],
            'setting without type' => ['{"service": "acme", "settings": {"A": {"values": []}}}'],
            'type as string' => ['{"service": "acme", "settings": {"A": "bool"}}'],
            'secrets no list' => ['{"service": "acme", "settings": {}, "secrets": "A"}'],
        ];
    }

    #[DataProvider('invalid')]
    public function testInvalid(string $json): void
    {
        $this->assertNull(Description::parse($json));
    }

    public function testRedis(): void
    {
        $descriptions = new RedisDescriptions($this->redis([
            'acme' => self::PUBLISHED,
            'postfix' => '{"service": "postfix", "settings": {"DEMO_KEY": {"type": "secret"}}, "secrets": ["DEMO_KEY"]}',
            'broken' => '{"service": "broken"',
            'other' => '{"service": "acme", "settings": {}}',
        ]));
        $this->assertSame('acme', $descriptions->find('acme')->service);
        $this->assertNull($descriptions->find('dovecot'), 'never published');
        $this->assertNull($descriptions->find('broken'));
        $this->assertNull($descriptions->find('other'), 'the description of another service');
        $this->assertSame(['ACME_EAB_HMAC_KEY', 'DEMO_KEY'], $descriptions->secretNames());
        $this->assertSame([], (new RedisDescriptions($this->redis([])))->secretNames());
    }
}
