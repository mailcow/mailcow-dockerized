<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Repository;

use Mailcow\Core\Repository;
use PDO;

/**
 * SQL for the table `service_settings` (service, name => value), which mailcow-pm reads in the containers.
 */
class SettingsRepository extends Repository
{
    /** @return array<string, string> name => value set for the service */
    public function stored(string $service): array
    {
        return $this->query("SELECT `name`, `value` FROM `service_settings` WHERE `service` = :service",
            ['service' => $service])->fetchAll(PDO::FETCH_KEY_PAIR);
    }

    /** @param array<string, string> $values name => value */
    public function save(string $service, array $values): void
    {
        $this->transaction(function () use ($service, $values): void {
            foreach ($values as $name => $value) {
                $this->query("INSERT INTO `service_settings` (`service`, `name`, `value`) VALUES (:service, :name, :value)
                    ON DUPLICATE KEY UPDATE `value` = VALUES(`value`)", ['service' => $service, 'name' => $name, 'value' => $value]);
            }
        });
    }

    /** @param string[] $names */
    public function delete(string $service, array $names): void
    {
        $this->transaction(function () use ($service, $names): void {
            foreach ($names as $name) {
                $this->query("DELETE FROM `service_settings` WHERE `service` = :service AND `name` = :name",
                    ['service' => $service, 'name' => $name]);
            }
        });
    }
}
