<?php

declare(strict_types=1);

namespace Mailcow\Tests\ServiceSettings;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\UserError;
use Mailcow\ServiceSettings\Controller\ServiceSettingsApiController;
use Mailcow\ServiceSettings\Pm\DockerApiPmClient;
use Mailcow\ServiceSettings\Service\SettingsService;
use Mailcow\Tests\Support\FakeDescriptions;
use PDOException;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class ApiControllerTest extends TestCase
{
    private SettingsService&MockObject $settings;
    private ServiceSettingsApiController $api;

    protected function setUp(): void
    {
        $_SESSION = [];
        $this->settings = $this->createMock(SettingsService::class);
        $this->settings->method('has')->willReturn(true);
        $this->api = new ServiceSettingsApiController($this->settings, new ApiResponse());
    }

    private function messages(): array
    {
        return array_map(fn(array $m): array => [$m['type'], $m['msg']], $_SESSION['return'] ?? []);
    }

    public function testEdit(): void
    {
        $this->settings->expects($this->once())->method('save')->with('acme', ['LE_STAGING' => 'y'])->willReturn(true);
        $this->assertTrue($this->api->edit('acme', ['LE_STAGING' => 'y']));
        $this->assertSame([['success', 'service_settings_saved']], $this->messages());
        $this->assertSame(['service_settings', 'edit', 'acme', ['LE_STAGING' => 'y']], $_SESSION['return'][0]['log']);
    }

    public function testEditWarnsWhenTheContainerDidNotApplyIt(): void
    {
        $this->settings->method('save')->willReturn(false);
        $this->assertTrue($this->api->edit('acme', ['LE_STAGING' => 'y']));
        $this->assertSame([['warning', ['service_settings_not_applied', 'acme']], ['success', 'service_settings_saved']], $this->messages());
    }

    public function testSecretsAreMaskedInTheLog(): void
    {
        $this->settings->method('save')->willReturn(true);
        $api = new ServiceSettingsApiController($this->settings, new ApiResponse(FakeDescriptions::ofManifest('acme')->secretNames()));
        $api->edit('acme', ['ACME_EAB_KID' => 'kid-1', 'ACME_EAB_HMAC_KEY' => 'zWNDZM6eQGHWpSRTPal5eIUY', 'ACME_DNS_CREDENTIALS' => 'CF_Token=abc']);
        $log = json_encode($_SESSION['return']);
        $this->assertStringNotContainsString('zWNDZM6eQGHWpSRTPal5eIUY', $log);
        $this->assertStringNotContainsString('CF_Token=abc', $log);
        $this->assertStringContainsString('kid-1', $log);
    }

    public function testNoValuesInTheLogForAServiceWithoutDescription(): void
    {
        $settings = $this->createMock(SettingsService::class);
        $settings->method('has')->willReturn(false);
        $settings->method('save')->willThrowException(new UserError('service_unknown', ['other']));
        $api = new ServiceSettingsApiController($settings, new ApiResponse());
        $this->assertFalse($api->edit('other', ['ACME_EAB_HMAC_KEY' => 'zWNDZM6eQGHWpSRTPal5eIUY']));
        $this->assertSame(['service_settings', 'edit', 'other', null], $_SESSION['return'][0]['log']);
    }

    public function testErrors(): void
    {
        $this->settings->method('save')->willThrowException(new UserError('service_setting_invalid', ['DIRECTORY_URL']));
        $this->settings->method('reset')->willThrowException(new PDOException('gone'));
        $this->assertFalse($this->api->edit('acme', ['DIRECTORY_URL' => 'x']));
        $this->assertFalse($this->api->reset('acme', ['LE_STAGING']));
        $this->assertSame([['danger', ['service_setting_invalid', 'DIRECTORY_URL']], ['danger', ['mysql_error', 'gone']]], $this->messages());
    }

    public function testResetAndRun(): void
    {
        $this->settings->expects($this->once())->method('reset')->with('acme', ['LE_STAGING'])->willReturn(true);
        $this->settings->expects($this->once())->method('run')->with('acme');
        $this->assertTrue($this->api->reset('acme', ['LE_STAGING']));
        $this->assertTrue($this->api->run('acme'));
        $this->assertSame([['success', 'service_settings_reset'], ['success', ['service_job_started', 'acme']]], $this->messages());
    }

    public function testGetHidesErrors(): void
    {
        $this->settings->method('get')->willThrowException(new UserError('access_denied'));
        $this->assertSame([], $this->api->get('acme'));
        $this->assertSame([], $this->messages());
    }

    public function testDockerApiClient(): void
    {
        $client = new class extends DockerApiPmClient {
            public array $calls = [];
            public mixed $response = null;

            protected function exec(string $container, array $fields): mixed
            {
                $this->calls[] = [$container, $fields];
                return $this->response;
            }
        };
        $client->response = '{"ok": true, "changed": false}';
        $this->assertSame(['ok' => true, 'changed' => false], $client->command('acme', 'reload'));
        $client->response = '{"ok": false, "error": "unknown job x"}';
        $this->assertSame(['ok' => false, 'error' => 'unknown job x'], $client->command('acme', 'run', ['job' => 'x']));
        $client->response = 'Failed to connect to dockerapi';
        $this->assertNull($client->command('acme', 'status'));
        $client->response = null;
        $this->assertNull($client->command('acme', 'status'));
        $this->assertNull($client->command('../acme', 'status'));
        $this->assertSame([
            ['acme-mailcow', ['cmd' => 'pm', 'task' => 'reload']],
            ['acme-mailcow', ['cmd' => 'pm', 'task' => 'run', 'job' => 'x']],
            ['acme-mailcow', ['cmd' => 'pm', 'task' => 'status']],
            ['acme-mailcow', ['cmd' => 'pm', 'task' => 'status']],
        ], $client->calls);
    }
}
