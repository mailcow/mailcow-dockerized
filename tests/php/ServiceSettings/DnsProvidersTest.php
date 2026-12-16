<?php

declare(strict_types=1);

namespace Mailcow\Tests\ServiceSettings;

use Mailcow\ServiceSettings\DnsProviders;
use Mailcow\ServiceSettings\Types;
use PHPUnit\Framework\TestCase;

class DnsProvidersTest extends TestCase
{
    /** dns_apis as the acme container publishes data/conf/acme/dns-apis.json */
    private const LIST = [
        'dns_cf' => ['name' => 'CloudFlare', 'fields' => ['CF_Token' => 'secret', 'CF_Account_ID' => 'text', 'CF_Zone_ID' => 'text']],
        'dns_servercow' => ['name' => 'ServerCow.de', 'fields' => ['SERVERCOW_API_Username' => 'text', 'SERVERCOW_API_Password' => 'secret']],
        'dns_pdns' => ['name' => 'PowerDNS Server API', 'fields' => ['PDNS_Url' => 'url', 'PDNS_Token' => 'secret']],
    ];

    public function testProvidersAreTheListOfTheContainer(): void
    {
        $providers = (new DnsProviders())->all([DnsProviders::LIST => self::LIST]);
        $this->assertSame(['dns_servercow', 'dns_cf', 'dns_pdns'], array_keys($providers));
        $this->assertSame(['name' => 'PowerDNS Server API', 'fields' => [['key' => 'PDNS_Url', 'type' => 'url'], ['key' => 'PDNS_Token', 'type' => 'secret']]],
            $providers['dns_pdns']);
    }

    public function testTheShippedListIsComplete(): void
    {
        $list = json_decode((string)file_get_contents(__DIR__ . '/../../../data/conf/acme/dns-apis.json'), true);
        $this->assertSame(count($list['dns_apis']), count((new DnsProviders())->all($list)), 'every entry of the list is offered');
    }

    public function testTheUiCanStoreTheFieldsOfEveryProvider(): void
    {
        $types = new Types();
        foreach ((new DnsProviders())->all([DnsProviders::LIST => self::LIST]) as $id => $provider) {
            $lines = array_map(fn(array $field): string => $field['key'] . '=' . ($field['type'] === 'url' ? 'https://ns.example.org' : 'value'), $provider['fields']);
            $this->assertNotNull($types->normalize(['type' => Types::CREDENTIALS], implode("\n", $lines)), $id);
        }
    }

    public function testWithoutAListThereIsNoProvider(): void
    {
        $this->assertSame([], (new DnsProviders())->all([]));
        $this->assertSame([], (new DnsProviders())->all([DnsProviders::LIST => 'dns_cf']));
    }

    public function testWhatTheUiCannotUseIsLeftOut(): void
    {
        $valid = ['name' => 'Example', 'fields' => ['EX_Token' => 'secret']];
        $providers = (new DnsProviders())->all([DnsProviders::LIST => [
            'dns_ok' => $valid,
            'example' => $valid,
            'dns_Example' => $valid,
            'dns_noname' => ['name' => ' '] + $valid,
            'dns_longname' => ['name' => str_repeat('x', 65)] + $valid,
            'dns_nofields' => ['name' => 'Example', 'fields' => []],
            'dns_text' => 'Example',
            'dns_fields' => ['name' => 'Example', 'fields' => ['EX-TOKEN' => 'text', 'EX_File' => 'file', 'EX_Bool' => true, 'EX_Token' => 'secret']],
            'dns_lines' => ['name' => "Example\nDNS", 'fields' => ['EX_Token' => 'secret']],
            'dns_many' => ['name' => 'Example', 'fields' => array_fill_keys(array_map(fn(int $i): string => "EX_$i", range(1, 40)), 'text')],
        ]]);
        $this->assertSame(['dns_fields', 'dns_many', 'dns_ok', 'dns_lines'], array_keys($providers));
        $this->assertSame([['key' => 'EX_Token', 'type' => 'secret']], $providers['dns_fields']['fields']);
        $this->assertSame('Example DNS', $providers['dns_lines']['name']);
        $this->assertCount(16, $providers['dns_many']['fields']);
    }
}
