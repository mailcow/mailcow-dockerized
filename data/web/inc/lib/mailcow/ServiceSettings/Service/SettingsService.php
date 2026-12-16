<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Service;

use Mailcow\Core\AccessDenied;
use Mailcow\Core\Context;
use Mailcow\Core\UserError;
use Mailcow\ServiceSettings\Description;
use Mailcow\ServiceSettings\Pm\Descriptions;
use Mailcow\ServiceSettings\Pm\PmClient;
use Mailcow\ServiceSettings\Repository\SettingsRepository;
use Mailcow\ServiceSettings\Types;

/**
 * Settings of a container from the UI. mailcow.conf stays the base: a stored value overrides it, a reset deletes the
 * value again. After every change mailcow-pm in the container reads the values again. Which settings a service has
 * says the description its container published, so values can be stored while the container is down.
 */
class SettingsService
{
    public function __construct(
        private SettingsRepository $settings,
        private Types $types,
        private Descriptions $descriptions,
        private PmClient $pm,
        private Context $context
    ) {
    }

    /**
     * Every value of the service with its source (`ui`, `mailcow.conf`, `global`) and whether the container uses it
     * already (`applied`, null when the container cannot be reached), plus the state mailcow-pm reports.
     * Secrets have no value, only `set` and for access data the names (`keys`).
     */
    public function get(string $service): array
    {
        $description = $this->description($service);
        $stored = $this->settings->stored($service);
        $status = $this->pm->command($service, 'status');
        $reported = ($status !== null && is_array($status['settings'] ?? null)) ? $status['settings'] : [];
        $rows = [];
        foreach ($this->definitions($description) as $name => $definition) {
            $type = $definition['type'];
            $current = is_array($reported[$name] ?? null) ? $reported[$name] : null;
            $secret = $description->isSecret($name) || in_array($type, [Types::SECRET, Types::CREDENTIALS], true);
            if (array_key_exists($name, $stored)) {
                $value = $stored[$name];
                $source = 'ui';
                $applied = ($current['source'] ?? null) === 'service'
                    && ($secret ? ($current['set'] ?? null) === ($value !== '') : ($current['value'] ?? null) === $value);
            } else {
                $value = $current['value'] ?? null;
                $source = $current === null ? null : (($current['source'] ?? null) === 'global' ? 'global' : 'mailcow.conf');
                $applied = ($current['source'] ?? null) !== 'service';
            }
            $row = ['name' => $name, 'type' => $type, 'value' => $secret ? null : $value, 'source' => $source,
                'applied' => $status === null ? null : $applied];
            if ($secret) {
                $row['set'] = array_key_exists($name, $stored) ? $stored[$name] !== '' : (bool)($current['set'] ?? false);
                if ($type === Types::CREDENTIALS) {
                    $row['keys'] = array_key_exists($name, $stored) ? $this->types->credentialKeys($stored[$name]) : [];
                }
            }
            $rows[] = $row;
        }
        if ($status !== null) {
            unset($status['settings'], $status['ok']);
        }
        return ['service' => $service, 'reachable' => $status !== null, 'settings' => $rows, 'status' => $status];
    }

    /**
     * Stores the given values; returns whether the container took them over right away.
     *
     * @throws UserError for an unknown name or an invalid value, nothing is stored then
     */
    public function save(string $service, array $values): bool
    {
        $description = $this->description($service, true);
        $definitions = $this->definitions($description);
        $normalized = [];
        foreach ($values as $name => $value) {
            $name = (string)$name;
            if (!isset($definitions[$name])) {
                throw new UserError('service_setting_unknown', [$name]);
            }
            $clean = $this->types->normalize($definitions[$name], $value, $description->info);
            if ($clean === null) {
                throw new UserError('service_setting_invalid', [$name]);
            }
            $normalized[$name] = $clean;
        }
        if (empty($normalized)) {
            throw new UserError('service_setting_none');
        }
        $known = $normalized + $this->settings->stored($service);
        foreach ($normalized as $name => $value) {
            $selector = $definitions[$name]['selected_by'] ?? null;
            if (is_string($selector) && !array_key_exists($selector, $known)) {
                $known[$selector] = $this->reported($service, $selector);
            }
            $selected = is_string($selector) ? ($known[$selector] ?? null) : null;
            $unknown = $this->types->unknownNames($definitions[$name], $value, $description->info, $selected);
            if (!empty($unknown)) {
                throw new UserError('service_credential_unknown', [$unknown[0], (string)$selected]);
            }
            $misfits = $this->types->misfits($definitions[$name], $value, $description->info, $selected);
            if (!empty($misfits)) {
                $field = array_key_first($misfits);
                throw new UserError($misfits[$field] === Types::URL ? 'service_credential_https' : 'service_credential_text', [$field]);
            }
        }
        $this->settings->save($service, $normalized);
        return $this->reload($service);
    }

    /** Deletes the stored values, mailcow.conf applies again; returns whether the container took that over */
    public function reset(string $service, array $names): bool
    {
        $definitions = $this->definitions($this->description($service, true));
        $names = array_values(array_unique(array_map('strval', array_filter($names, 'is_scalar'))));
        foreach ($names as $name) {
            if (!isset($definitions[$name])) {
                throw new UserError('service_setting_unknown', [$name]);
            }
        }
        if (empty($names)) {
            throw new UserError('service_setting_none');
        }
        $this->settings->delete($service, $names);
        return $this->reload($service);
    }

    /** Runs the jobs of the service now (for acme: check and renew the certificates) */
    public function run(string $service): void
    {
        $this->description($service, true);
        $answer = $this->pm->command($service, 'run');
        if (($answer['ok'] ?? false) !== true) {
            throw new UserError('service_unreachable', [$service]);
        }
    }

    private function reload(string $service): bool
    {
        return ($this->pm->command($service, 'reload')['ok'] ?? false) === true;
    }

    /** The value the container uses for a setting without a stored one (mailcow.conf), null when it cannot be reached */
    private function reported(string $service, string $name): ?string
    {
        $value = $this->pm->command($service, 'status')['settings'][$name]['value'] ?? null;
        return is_string($value) ? $value : null;
    }

    /** Whether an admin asks and the service published its settings */
    public function has(string $service): bool
    {
        return $this->context->isAdmin() && $this->descriptions->find($service) !== null;
    }

    /** What the service published next to its settings (for acme the DNS APIs of acme.sh), empty without a description */
    public function info(string $service): array
    {
        return $this->has($service) ? $this->descriptions->find($service)->info : [];
    }

    /** For admins only, a change not with a read-only API key */
    private function description(string $service, bool $write = false): Description
    {
        if (!$this->context->isAdmin() || ($write && $this->context->isReadOnlyApi())) {
            throw new AccessDenied();
        }
        $description = $this->descriptions->find($service);
        if ($description === null) {
            throw new UserError('service_unknown', [$service]);
        }
        return $description;
    }

    /** @return array<string, array{type: string}> the settings of a type this web code can check */
    private function definitions(Description $description): array
    {
        return array_filter($description->settings, fn(array $definition): bool => $this->types->supports($definition));
    }
}
