<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings\Pm;

/**
 * dockerapi runs `mailcow-pm <task>` in the container <service>-mailcow. The docker() call sits in a protected
 * method so tests can replace it.
 */
class DockerApiPmClient implements PmClient
{
    public function command(string $service, string $task, array $args = []): ?array
    {
        if (!preg_match('/^[a-z0-9-]+$/D', $service)) {
            return null;
        }
        $answer = json_decode((string)$this->exec($service . '-mailcow', ['cmd' => 'pm', 'task' => $task] + $args), true);
        return (is_array($answer) && isset($answer['ok'])) ? $answer : null;
    }

    protected function exec(string $container, array $fields): mixed
    {
        return docker('post', $container, 'exec', $fields);
    }
}
