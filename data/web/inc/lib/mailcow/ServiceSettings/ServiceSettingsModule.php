<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings;

use Mailcow\Core\ApiResponse;
use Mailcow\Core\Context;
use Mailcow\ServiceSettings\Controller\ServiceSettingsApiController;
use Mailcow\ServiceSettings\Pm\Descriptions;
use Mailcow\ServiceSettings\Pm\DockerApiPmClient;
use Mailcow\ServiceSettings\Pm\PmClient;
use Mailcow\ServiceSettings\Pm\RedisDescriptions;
use Mailcow\ServiceSettings\Repository\SettingsRepository;
use Mailcow\ServiceSettings\Service\SettingsService;
use PDO;

/**
 * Composition root of the container settings from the UI (table `service_settings`, read by mailcow-pm; which
 * settings a container has, mailcow-pm publishes in Redis). Procedural legacy code uses fromGlobals().
 */
class ServiceSettingsModule
{
    public function __construct(public readonly SettingsService $settings, public readonly ServiceSettingsApiController $api)
    {
    }

    public static function create(PDO $pdo, Descriptions $descriptions, Context $context, ?PmClient $pm = null): self
    {
        $settings = new SettingsService(new SettingsRepository($pdo), new Types(), $descriptions, $pm ?? new DockerApiPmClient(), $context);
        return new self($settings, new ServiceSettingsApiController($settings, new ApiResponse($descriptions->secretNames())));
    }

    public static function fromGlobals(?Context $context = null): self
    {
        return self::create($GLOBALS['pdo'], new RedisDescriptions($GLOBALS['redis']), $context ?? Context::fromSession($_SESSION ?? []));
    }
}
