<?php

declare(strict_types=1);

namespace Mailcow\Tests\ServiceSettings;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\ServiceSettings\Repository\SettingsRepository;
use Mailcow\ServiceSettings\Service\SettingsService;
use Mailcow\ServiceSettings\Types;
use Mailcow\Tests\Support\FakeContext;
use Mailcow\Tests\Support\FakeDescriptions;
use Mailcow\Tests\Support\FakePmClient;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class SettingsServiceTest extends TestCase
{
    private const DNS_APIS = [
        'dns_cf' => ['name' => 'CloudFlare', 'fields' => ['CF_Key' => 'secret', 'CF_Email' => 'text', 'CF_Token' => 'secret', 'CF_Account_ID' => 'text', 'CF_Zone_ID' => 'text']],
        'dns_servercow' => ['name' => 'ServerCow.de', 'fields' => ['SERVERCOW_API_Username' => 'text', 'SERVERCOW_API_Password' => 'secret']],
        'dns_pdns' => ['name' => 'PowerDNS', 'fields' => ['PDNS_Url' => 'url', 'PDNS_Token' => 'secret']],
    ];

    private SettingsRepository&MockObject $repository;
    private FakePmClient $pm;
    private FakeDescriptions $descriptions;

    protected function setUp(): void
    {
        $this->repository = $this->createMock(SettingsRepository::class);
        $this->pm = new FakePmClient();
        $this->descriptions = FakeDescriptions::ofManifest('acme', ['dns_apis' => self::DNS_APIS]);
    }

    private function service(?Context $context = null): SettingsService
    {
        return new SettingsService($this->repository, new Types(), $this->descriptions, $this->pm, $context ?? FakeContext::admin());
    }

    private function assertRefused(array $values, string $key, array $args): void
    {
        try {
            $this->service()->save('acme', $values);
            $this->fail('no error for ' . json_encode($values));
        } catch (UserError $e) {
            $this->assertSame([$key, $args], [$e->key, $e->args]);
        }
    }

    private function row(array $result, string $name): array
    {
        foreach ($result['settings'] as $row) {
            if ($row['name'] === $name) {
                return $row;
            }
        }
        $this->fail("no row $name");
    }

    public function testGetShowsSourceAndWhetherTheContainerUsesTheValue(): void
    {
        $this->repository->method('stored')->with('acme')->willReturn(['ADDITIONAL_SAN' => 'db.example.org', 'LE_STAGING' => 'y']);
        $this->pm->status = ['ok' => true, 'ready' => true, 'jobs' => ['acme' => ['state' => 'waiting']], 'settings' => [
            'ADDITIONAL_SAN' => ['value' => 'db.example.org', 'source' => 'service'],
            'LE_STAGING' => ['value' => 'n', 'source' => 'env'],
            'ACME_KEY_TYPE' => ['value' => 'ecdsa', 'source' => 'env'],
            'SKIP_IP_CHECK' => ['value' => 'y', 'source' => 'global'],
        ]];
        $result = $this->service()->get('acme');
        $this->assertTrue($result['reachable']);
        $this->assertCount(16, $result['settings']);
        $this->assertSame(['name' => 'ADDITIONAL_SAN', 'type' => 'hosts', 'value' => 'db.example.org', 'source' => 'ui', 'applied' => true],
            $this->row($result, 'ADDITIONAL_SAN'));
        $this->assertSame(['y', 'ui', false], array_values(array_intersect_key($this->row($result, 'LE_STAGING'), array_flip(['value', 'source', 'applied']))));
        $this->assertSame(['ecdsa', 'mailcow.conf', true], array_values(array_intersect_key($this->row($result, 'ACME_KEY_TYPE'), array_flip(['value', 'source', 'applied']))));
        $this->assertSame('global', $this->row($result, 'SKIP_IP_CHECK')['source']);
        $this->assertSame([null, null, true], array_values(array_intersect_key($this->row($result, 'DIRECTORY_URL'), array_flip(['value', 'source', 'applied']))));
        $this->assertSame(['ready' => true, 'jobs' => ['acme' => ['state' => 'waiting']]], $result['status']);
    }

    public function testGetNeverReturnsSecrets(): void
    {
        $this->repository->method('stored')->willReturn(['ACME_DNS_CREDENTIALS' => "CF_Token=stored-token\nCF_Account_ID=1"]);
        $this->pm->status = ['ok' => true, 'settings' => [
            'ACME_DNS_CREDENTIALS' => ['value' => null, 'set' => true, 'source' => 'service'],
            'ACME_EAB_HMAC_KEY' => ['value' => 'reported-key', 'set' => true, 'source' => 'env'],
        ]];
        $result = $this->service()->get('acme');
        $this->assertStringNotContainsString('stored-token', json_encode($result));
        $this->assertStringNotContainsString('reported-key', json_encode($result));
        $this->assertSame(['name' => 'ACME_DNS_CREDENTIALS', 'type' => 'credentials', 'value' => null, 'source' => 'ui', 'applied' => true,
            'set' => true, 'keys' => ['CF_Token', 'CF_Account_ID']], $this->row($result, 'ACME_DNS_CREDENTIALS'));
        $this->assertSame(['name' => 'ACME_EAB_HMAC_KEY', 'type' => 'secret', 'value' => null, 'source' => 'mailcow.conf', 'applied' => true,
            'set' => true], $this->row($result, 'ACME_EAB_HMAC_KEY'));
    }

    public function testStoredSecretIsAppliedOnlyWhenTheContainerHasIt(): void
    {
        $this->repository->method('stored')->willReturn(['ACME_EAB_HMAC_KEY' => 'zWNDZM6eQGHWpSRTPal5eIUY']);
        $this->pm->status = ['ok' => true, 'settings' => ['ACME_EAB_HMAC_KEY' => ['value' => null, 'set' => false, 'source' => 'env']]];
        $this->assertFalse($this->row($this->service()->get('acme'), 'ACME_EAB_HMAC_KEY')['applied']);
    }

    public function testGetWithoutContainerShowsTheStoredValues(): void
    {
        $this->repository->method('stored')->willReturn(['LE_STAGING' => 'y']);
        $result = $this->service()->get('acme');
        $this->assertFalse($result['reachable']);
        $this->assertNull($result['status']);
        $this->assertSame(['name' => 'LE_STAGING', 'type' => 'bool', 'value' => 'y', 'source' => 'ui', 'applied' => null],
            $this->row($result, 'LE_STAGING'));
        $this->assertNull($this->row($result, 'ADDITIONAL_SAN')['source']);
    }

    public function testSaveNormalizesStoresAndReloads(): void
    {
        $this->repository->expects($this->once())->method('save')
            ->with('acme', ['ADDITIONAL_SAN' => 'a.example.org,b.example.org', 'LE_STAGING' => 'y']);
        $this->assertTrue($this->service()->save('acme', ['ADDITIONAL_SAN' => 'A.example.org, b.example.org', 'LE_STAGING' => 'yes']));
        $this->assertSame([['acme', 'reload']], $this->pm->calls);
    }

    public function testSaveReportsAContainerThatDidNotReload(): void
    {
        $this->repository->expects($this->once())->method('save');
        $this->pm->answers['reload'] = null;
        $this->assertFalse($this->service()->save('acme', ['LE_STAGING' => 'n']));
        $this->pm->answers['reload'] = ['ok' => false, 'error' => 'database down'];
        $this->repository = $this->createMock(SettingsRepository::class);
        $this->assertFalse($this->service()->save('acme', ['LE_STAGING' => 'n']));
    }

    public function testSaveStoresNothingWhenOneValueIsWrong(): void
    {
        $this->repository->expects($this->never())->method('save');
        $this->assertRefused(['LE_STAGING' => 'y', 'DIRECTORY_URL' => 'http://x'], 'service_setting_invalid', ['DIRECTORY_URL']);
        $this->assertRefused(['SKIP_LETS_ENCRYPT' => 'y'], 'service_setting_unknown', ['SKIP_LETS_ENCRYPT']);
        $this->assertRefused(['PATH' => '/tmp'], 'service_setting_unknown', ['PATH']);
        $this->assertRefused(['ACME_KEY_TYPE' => 'ed25519'], 'service_setting_invalid', ['ACME_KEY_TYPE']);
        $this->assertRefused([], 'service_setting_none', []);
        $this->assertSame([], $this->pm->calls);
    }

    public function testChoiceIsStoredAsTheManifestSpellsIt(): void
    {
        $this->repository->expects($this->once())->method('save')->with('acme', ['ACME_KEY_TYPE' => 'rsa']);
        $this->assertTrue($this->service()->save('acme', ['ACME_KEY_TYPE' => 'RSA']));
    }

    public function testDnsApiMustBeOneTheContainerHas(): void
    {
        $this->repository->expects($this->once())->method('save')->with('acme', ['ACME_DNS_PROVIDER' => 'dns_servercow']);
        $this->assertRefused(['ACME_DNS_PROVIDER' => 'dns_example'], 'service_setting_invalid', ['ACME_DNS_PROVIDER']);
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_PROVIDER' => 'dns_servercow']));
    }

    public function testAccessDataTakesOnlyTheVariablesOfTheChosenDnsApi(): void
    {
        $this->repository->method('stored')->willReturn(['ACME_DNS_PROVIDER' => 'dns_servercow']);
        $this->repository->expects($this->exactly(2))->method('save');
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_CREDENTIALS' => "SERVERCOW_API_Username=u
SERVERCOW_API_Password=p"]));
        $this->assertRefused(['ACME_DNS_CREDENTIALS' => "SERVERCOW_API_Username=u
CF_Token=t"], 'service_credential_unknown', ['CF_Token', 'dns_servercow']);
        $this->assertRefused(['ACME_DNS_CREDENTIALS' => 'PATH=/tmp'], 'service_credential_unknown', ['PATH', 'dns_servercow']);
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_CREDENTIALS' => 'CF_Token=t', 'ACME_DNS_PROVIDER' => 'dns_cf']),
            'the API of the same request counts');
        $this->assertRefused(['ACME_DNS_CREDENTIALS' => 'CF_Tokn=t', 'ACME_DNS_PROVIDER' => 'dns_cf'], 'service_credential_unknown', ['CF_Tokn', 'dns_cf']);
    }

    public function testTheAddressOfADnsApiMustBeHttps(): void
    {
        $this->repository->expects($this->once())->method('save');
        $this->assertRefused(['ACME_DNS_PROVIDER' => 'dns_pdns', 'ACME_DNS_CREDENTIALS' => "PDNS_Url=http://ns.example.org:8081\nPDNS_Token=t"],
            'service_credential_https', ['PDNS_Url']);
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_PROVIDER' => 'dns_pdns', 'ACME_DNS_CREDENTIALS' => "PDNS_Url=https://ns.example.org:8081\nPDNS_Token=t"]));
    }

    public function testTextFieldsOfADnsApiTakeNoAddresses(): void
    {
        $this->repository->expects($this->once())->method('save');
        $this->assertRefused(['ACME_DNS_PROVIDER' => 'dns_servercow', 'ACME_DNS_CREDENTIALS' => "SERVERCOW_API_Username=https://example.org/u\nSERVERCOW_API_Password=p"],
            'service_credential_text', ['SERVERCOW_API_Username']);
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_PROVIDER' => 'dns_servercow', 'ACME_DNS_CREDENTIALS' => "SERVERCOW_API_Username=dns+acme@example.org\nSERVERCOW_API_Password=p/w\"x"]));
    }

    public function testAccessDataWithoutAKnownDnsApiIsLeftToTheContainer(): void
    {
        $this->repository->expects($this->once())->method('save')->with('acme', ['ACME_DNS_CREDENTIALS' => 'CF_Token=t']);
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_CREDENTIALS' => 'CF_Token=t']), 'container down, the API only stands in mailcow.conf');
    }

    public function testAccessDataAreCheckedAgainstTheDnsApiOfMailcowConf(): void
    {
        $this->pm->status = ['ok' => true, 'settings' => ['ACME_DNS_PROVIDER' => ['value' => 'dns_servercow', 'source' => 'env']]];
        $this->repository->expects($this->once())->method('save');
        $this->assertRefused(['ACME_DNS_CREDENTIALS' => 'CF_Token=t'], 'service_credential_unknown', ['CF_Token', 'dns_servercow']);
        $this->assertRefused(['ACME_DNS_CREDENTIALS' => "SERVERCOW_API_Username=https://example.org/u\nSERVERCOW_API_Password=p"],
            'service_credential_text', ['SERVERCOW_API_Username']);
        $this->assertTrue($this->service()->save('acme', ['ACME_DNS_CREDENTIALS' => "SERVERCOW_API_Username=u\nSERVERCOW_API_Password=p"]));
    }

    public function testWithoutTheDnsApisOfTheContainerNoDnsApiCanBeChosen(): void
    {
        $this->descriptions = FakeDescriptions::ofManifest('acme');
        $this->repository->expects($this->once())->method('save')->with('acme', ['LE_STAGING' => 'y']);
        $this->assertRefused(['ACME_DNS_PROVIDER' => 'dns_cf'], 'service_setting_invalid', ['ACME_DNS_PROVIDER']);
        $this->assertTrue($this->service()->save('acme', ['LE_STAGING' => 'y']));
    }

    public function testSettingsOfATypeThisWebCodeDoesNotKnowAreLeftOut(): void
    {
        $this->descriptions->add(['service' => 'demo', 'settings' => ['DEMO_SINCE' => ['type' => 'duration'], 'DEMO_ON' => ['type' => 'bool']]]);
        $this->assertSame(['DEMO_ON'], array_column($this->service()->get('demo')['settings'], 'name'));
        try {
            $this->service()->save('demo', ['DEMO_SINCE' => '5m']);
            $this->fail('stored a value of an unknown type');
        } catch (UserError $e) {
            $this->assertSame(['service_setting_unknown', ['DEMO_SINCE']], [$e->key, $e->args]);
        }
    }

    public function testSecretsAreWhatTheServiceSaysNotWhatTheTypeSays(): void
    {
        $this->descriptions->add(['service' => 'demo', 'settings' => ['DEMO_TOKEN' => ['type' => 'text']], 'secrets' => ['DEMO_TOKEN']]);
        $this->pm->status = ['ok' => true, 'settings' => ['DEMO_TOKEN' => ['value' => 'reported', 'set' => true, 'source' => 'env']]];
        $this->assertSame(['name' => 'DEMO_TOKEN', 'type' => 'text', 'value' => null, 'source' => 'mailcow.conf', 'applied' => true, 'set' => true],
            $this->service()->get('demo')['settings'][0]);
    }

    public function testWriteOnlyTypesStayHiddenWhateverTheListSays(): void
    {
        $this->descriptions->add(['service' => 'demo', 'settings' => ['DEMO_KEY' => ['type' => 'secret'], 'DEMO_DATA' => ['type' => 'credentials']], 'secrets' => []]);
        $this->repository->method('stored')->willReturn(['DEMO_KEY' => 'stored-key', 'DEMO_DATA' => 'A=stored']);
        $result = $this->service()->get('demo');
        $this->assertNull($this->row($result, 'DEMO_KEY')['value']);
        $this->assertNull($this->row($result, 'DEMO_DATA')['value']);
        $this->assertStringNotContainsString('stored', json_encode($result));
    }

    public function testReadOnlyApiKeysOnlyRead(): void
    {
        $context = new Context('admin', 'API', [], false, 'ro');
        $this->repository->expects($this->never())->method('save');
        $this->repository->expects($this->never())->method('delete');
        $this->assertSame('acme', $this->service($context)->get('acme')['service']);
        foreach (['save' => ['acme', ['LE_STAGING' => 'y']], 'reset' => ['acme', ['LE_STAGING']], 'run' => ['acme']] as $method => $args) {
            try {
                $this->service($context)->$method(...$args);
                $this->fail("$method allowed for a read-only API key");
            } catch (AccessDenied) {
            }
        }
        $this->assertSame([['acme', 'status']], $this->pm->calls);
    }

    public function testResetIgnoresNamesThatAreNoText(): void
    {
        $this->repository->expects($this->once())->method('delete')->with('acme', ['LE_STAGING']);
        $this->service()->reset('acme', ['LE_STAGING', ['ADDITIONAL_SAN']]);
    }

    public function testHas(): void
    {
        $this->assertTrue($this->service()->has('acme'));
        $this->assertFalse($this->service()->has('postfix'));
        $this->assertFalse($this->service(FakeContext::domainAdmin())->has('acme'));
    }

    public function testInfoIsWhatTheServicePublished(): void
    {
        $this->assertSame(['dns_apis' => self::DNS_APIS], $this->service()->info('acme'));
        $this->assertSame([], $this->service()->info('postfix'));
        $this->assertSame([], $this->service(FakeContext::domainAdmin())->info('acme'));
    }

    public function testReset(): void
    {
        $this->repository->expects($this->once())->method('delete')->with('acme', ['LE_STAGING', 'ADDITIONAL_SAN']);
        $this->assertTrue($this->service()->reset('acme', ['LE_STAGING', 'ADDITIONAL_SAN', 'LE_STAGING']));
        $this->assertSame([['acme', 'reload']], $this->pm->calls);
    }

    public function testResetOfAnUnknownName(): void
    {
        $this->repository->expects($this->never())->method('delete');
        $this->expectExceptionObject(new UserError('service_setting_unknown', ['SKIP_LETS_ENCRYPT']));
        $this->service()->reset('acme', ['SKIP_LETS_ENCRYPT']);
    }

    public function testRun(): void
    {
        $this->service()->run('acme');
        $this->assertSame([['acme', 'run']], $this->pm->calls);
        $this->pm->answers['run'] = null;
        $this->expectExceptionObject(new UserError('service_unreachable', ['acme']));
        $this->service()->run('acme');
    }

    public function testOnlyAdmins(): void
    {
        $this->repository->expects($this->never())->method($this->anything());
        foreach ([FakeContext::domainAdmin(), FakeContext::user(), Context::system()] as $context) {
            foreach (['get' => ['acme'], 'save' => ['acme', ['LE_STAGING' => 'y']], 'reset' => ['acme', ['LE_STAGING']], 'run' => ['acme']] as $method => $args) {
                try {
                    $this->service($context)->$method(...$args);
                    $this->fail("$method allowed for {$context->role}");
                } catch (AccessDenied) {
                }
            }
        }
        $this->assertSame([], $this->pm->calls);
    }

    public function testUnknownService(): void
    {
        $this->expectExceptionObject(new UserError('service_unknown', ['postfix']));
        $this->service()->get('postfix');
    }
}
