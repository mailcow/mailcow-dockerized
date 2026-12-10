<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Controller;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\UserError;
use Mailcow\ServiceSettings\Service\SettingsService;
use PDOException;

/**
 * Adapter between json_api.php and the settings service; the service is the object of the route
 * (get/service_settings/acme, edit/service_settings/acme, delete/service_settings/acme, edit/service_job/acme).
 */
class ServiceSettingsApiController
{
    public function __construct(private SettingsService $settings, private ApiResponse $response)
    {
    }

    /** GET service_settings/<service> */
    public function get(?string $service): array
    {
        try {
            return $this->settings->get((string)$service);
        } catch (UserError) {
            return [];
        }
    }

    /** POST edit/service_settings/<service>: attr holds name => value */
    public function edit(?string $service, array $attr): bool
    {
        return $this->handle('edit', $service, $attr, fn(array $log): bool =>
            $this->applied($this->settings->save((string)$service, $attr), $service, 'service_settings_saved', $log));
    }

    /** POST delete/service_settings/<service>: items holds the names to reset to mailcow.conf */
    public function reset(?string $service, array $items): bool
    {
        return $this->handle('reset', $service, $items, fn(array $log): bool =>
            $this->applied($this->settings->reset((string)$service, $items), $service, 'service_settings_reset', $log));
    }

    /** POST edit/service_job/<service> */
    public function run(?string $service): bool
    {
        return $this->handle('run', $service, null, function (array $log) use ($service): bool {
            $this->settings->run((string)$service);
            return $this->response->success(['service_job_started', (string)$service], $log);
        });
    }

    private function applied(bool $applied, ?string $service, string $msg, array $log): bool
    {
        if (!$applied) {
            $this->response->warning(['service_settings_not_applied', (string)$service], $log);
        }
        return $this->response->success($msg, $log);
    }

    private function handle(string $action, ?string $service, mixed $data, callable $work): bool
    {
        // the names of the secrets come with the description of the service, without one no value is logged
        $log = ['service_settings', $action, (string)$service, $this->settings->has((string)$service) ? $data : null];
        try {
            $result = $work($log);
        } catch (UserError $e) {
            $result = $this->response->error($e, $log);
        } catch (PDOException $e) {
            $result = $this->response->danger(['mysql_error', $e->getMessage()], $log);
        }
        $this->response->flush();
        return $result;
    }
}
