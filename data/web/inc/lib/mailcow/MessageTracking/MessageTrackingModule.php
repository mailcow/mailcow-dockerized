<?php

declare(strict_types=1);

namespace Mailcow\MessageTracking;

use Mailcow\Core\Context;
use Mailcow\MessageTracking\Controller\MessageTrackingController;
use Mailcow\MessageTracking\Service\MessageTracker;

class MessageTrackingModule
{
    public function __construct(public readonly MessageTrackingController $api)
    {
    }

    public static function create(Context $context): self
    {
        return new self(new MessageTrackingController($context, new MessageTracker()));
    }

    public static function fromGlobals(?Context $context = null): self
    {
        return self::create($context ?? Context::fromSession($_SESSION ?? []));
    }
}
