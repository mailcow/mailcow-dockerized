<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Repository;

use Mailcow\Mcp\Repository\MailLoginStore;
use PHPUnit\Framework\TestCase;

class MailLoginStoreTest extends TestCase
{
    private function redis(): object
    {
        return new class {
            public array $data = [];
            public array $ttl = [];

            public function setex(string $key, int $ttl, string $value): bool
            {
                $this->data[$key] = $value;
                $this->ttl[$key] = $ttl;
                return true;
            }

            public function get(string $key): string|false
            {
                return $this->data[$key] ?? false;
            }

            public function del(string $key): int
            {
                $found = isset($this->data[$key]) ? 1 : 0;
                unset($this->data[$key]);
                return $found;
            }
        };
    }

    public function testStoresOnlyTheHashOfTheSecretWithItsLifetime(): void
    {
        $redis = $this->redis();
        $store = new MailLoginStore($redis);
        $store->put('s3cret', 'user@example.org', 'mcp-abc', 300);
        $key = 'MCP_MAIL_LOGIN:' . hash('sha256', 's3cret');
        $this->assertSame([$key], array_keys($redis->data));
        $this->assertSame(300, $redis->ttl[$key]);
        $this->assertStringNotContainsString('s3cret', $redis->data[$key]);
        $this->assertSame(['username' => 'user@example.org', 'client_id' => 'mcp-abc'], $store->get('s3cret'));
        $this->assertNull($store->get('other'));
    }

    public function testReceiptsWorkOnceAndAreNoLogin(): void
    {
        $redis = $this->redis();
        $store = new MailLoginStore($redis);
        $store->putReceipt('receipt', 42, 3600);
        $this->assertStringNotContainsString('=receipt', implode('=', array_keys($redis->data)));
        $this->assertNull($store->get('receipt'));
        $this->assertSame(42, $store->takeReceipt('receipt'));
        $this->assertNull($store->takeReceipt('receipt'));
        $store->put('login', 'user@example.org', 'mcp-abc', 300);
        $this->assertNull($store->takeReceipt('login'));
    }

    public function testBrokenEntriesAreNoLogin(): void
    {
        $redis = $this->redis();
        $redis->data['MCP_MAIL_LOGIN:' . hash('sha256', 'a')] = 'not json';
        $redis->data['MCP_MAIL_LOGIN:' . hash('sha256', 'b')] = '{"username": ["x"], "client_id": "c"}';
        $store = new MailLoginStore($redis);
        $this->assertNull($store->get('a'));
        $this->assertNull($store->get('b'));
    }
}
