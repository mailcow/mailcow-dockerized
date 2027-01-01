<?php

declare(strict_types=1);

namespace Mailcow\Mcp;

use RuntimeException;

/**
 * A rejected dynamic client registration (RFC 7591 section 3.2.2): `error` code plus a description,
 * answered with HTTP 400 as JSON. Not a UserError: the caller is an OAuth client, not the mailcow UI.
 */
class RegistrationError extends RuntimeException
{
    public function __construct(public readonly string $error, public readonly string $description)
    {
        parent::__construct($error . ': ' . $description);
    }

    public function toArray(): array
    {
        return ['error' => $this->error, 'error_description' => $this->description];
    }
}
