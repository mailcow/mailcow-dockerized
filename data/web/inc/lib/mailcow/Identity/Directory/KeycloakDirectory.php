<?php

declare(strict_types=1);

namespace Mailcow\Identity\Directory;

use Mailcow\Identity\Http\KeycloakClient;
use Mailcow\Identity\Model\DirectoryGroup;
use Mailcow\Identity\Model\DirectoryUser;
use Mailcow\Identity\Model\Listing;
use Mailcow\Identity\Model\Settings;

/**
 * Keycloak realm users and the groups selected by their path. Only direct group members count.
 */
class KeycloakDirectory implements Directory
{
    private const PAGE = 100;

    public function __construct(private KeycloakClient $client, private Settings $settings)
    {
    }

    public function listAll(bool $withGroups): Listing
    {
        $rows = [];
        foreach ($this->paged('/users', ['briefRepresentation' => 'false']) as $row) {
            if (isset($row['id'])) {
                $rows[(string)$row['id']] = $row;
            }
        }
        $inherited = $this->groupTemplates(array_keys(array_filter($rows, fn(array $row): bool => self::templates($row) === [])));
        $users = [];
        foreach ($rows as $row) {
            $user = self::user($row, $inherited[(string)$row['id']] ?? []);
            $users[$user->id] = $user;
        }
        return new Listing($users, $withGroups ? $this->groups($users) : null);
    }

    /**
     * A user of the admin REST API
     *
     * @param string[] $groupTemplates template values of its groups, used if the user has none of its own
     */
    public static function user(array $row, array $groupTemplates = []): DirectoryUser
    {
        $email = (isset($row['email']) && $row['email'] !== '') ? strtolower((string)$row['email']) : null;
        return new DirectoryUser((string)$row['id'], $email, trim(($row['firstName'] ?? '') . ' ' . ($row['lastName'] ?? '')),
            !empty($row['enabled']), self::templates($row) ?: $groupTemplates);
    }

    /** @return string[] values of the mailcow_template attribute of a user or group */
    private static function templates(array $row): array
    {
        return array_values(array_map('strval', (array)($row['attributes']['mailcow_template'] ?? [])));
    }

    /**
     * Template values from the groups of the users (the admin API lists only attributes set on the user): a group
     * without the attribute has the values of its closest parent, a user in several groups gets the values of all.
     *
     * @param string[] $userIds users without their own template values
     * @return array<string, string[]> by user id
     */
    private function groupTemplates(array $userIds): array
    {
        if ($userIds === []) {
            return [];
        }
        $wanted = array_fill_keys($userIds, true);
        $values = [];
        foreach ($this->templateGroups($this->paged('/groups', ['briefRepresentation' => 'false']), []) as $id => $templates) {
            foreach ($this->paged('/groups/' . rawurlencode((string)$id) . '/members', ['briefRepresentation' => 'true']) as $member) {
                if (isset($member['id'], $wanted[$member['id']])) {
                    $values[$member['id']] = array_values(array_unique(array_merge($values[$member['id']] ?? [], $templates)));
                }
            }
        }
        return $values;
    }

    /**
     * @param string[] $inherited template values of the parent group
     * @return array<string, string[]> groups (and subgroups) with template values, by group id
     */
    private function templateGroups(array $rows, array $inherited): array
    {
        $groups = [];
        foreach ($rows as $row) {
            $templates = self::templates($row) ?: $inherited;
            if ($templates !== [] && isset($row['id'])) {
                $groups[(string)$row['id']] = $templates;
            }
            $children = $row['subGroups'] ?? [];
            if (empty($children) && (int)($row['subGroupCount'] ?? 0) > 0) {
                $children = $this->paged('/groups/' . rawurlencode((string)$row['id']) . '/children', ['briefRepresentation' => 'false']);
            }
            $groups += $this->templateGroups($children, $templates);
        }
        return $groups;
    }

    /**
     * @param array<string, DirectoryUser> $users
     * @return array<string, DirectoryGroup> selected groups, members limited to listed users
     */
    private function groups(array $users): array
    {
        $groups = [];
        foreach ($this->paged('/groups', ['briefRepresentation' => 'false']) as $row) {
            $this->collect($row, $groups);
        }
        foreach ($groups as $id => $group) {
            foreach ($this->paged('/groups/' . rawurlencode((string)$id) . '/members', ['briefRepresentation' => 'true']) as $member) {
                if (isset($member['id'], $users[$member['id']])) {
                    $group->memberIds[] = (string)$member['id'];
                }
            }
        }
        return $groups;
    }

    /** Adds the group and its subgroups that match the configured paths (Keycloak >= 23 lists children separately) */
    private function collect(array $row, array &$groups): void
    {
        $path = (string)($row['path'] ?? '/' . ($row['name'] ?? ''));
        if ($this->selected($path)) {
            $mail = $row['attributes']['mail'][0] ?? null;
            $groups[(string)$row['id']] = new DirectoryGroup((string)$row['id'], (string)($row['name'] ?? $path),
                is_string($mail) && $mail !== '' ? strtolower($mail) : null);
        }
        $children = $row['subGroups'] ?? [];
        if (empty($children) && (int)($row['subGroupCount'] ?? 0) > 0) {
            $children = $this->paged('/groups/' . rawurlencode((string)$row['id']) . '/children', ['briefRepresentation' => 'false']);
        }
        foreach ($children as $child) {
            $this->collect($child, $groups);
        }
    }

    /** '/a' exactly, '/a/*' every group below /a, '/*' every group */
    private function selected(string $path): bool
    {
        foreach ($this->settings->groupPaths as $pattern) {
            if ($pattern === $path || (str_ends_with($pattern, '/*') && str_starts_with($path, substr($pattern, 0, -1)))) {
                return true;
            }
        }
        return false;
    }

    /** @return array[] all rows of a paged list endpoint */
    private function paged(string $path, array $query): array
    {
        $rows = [];
        for ($first = 0; ; $first += self::PAGE) {
            $page = array_values($this->client->get($path, $query + ['first' => $first, 'max' => self::PAGE]));
            $rows = array_merge($rows, $page);
            if (count($page) < self::PAGE) {
                return $rows;
            }
        }
    }
}
