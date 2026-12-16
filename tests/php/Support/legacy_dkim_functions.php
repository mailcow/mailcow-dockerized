<?php

// Stand-ins for data/web/inc/functions.inc.php and the phpredis client, used by DkimKeyNameTest only

if (!function_exists('is_valid_domain_name')) {
    function is_valid_domain_name($domain_name, $options = array())
    {
        return (bool)preg_match('/^([a-z0-9-]+\.)+[a-z]{2,}$/i', (string)$domain_name);
    }
}

// The hash commands of phpredis that dkim() uses, on plain arrays
class LegacyDkimRedis
{
    public array $hashes = [];

    public function hGet($key, $field)
    {
        return $this->hashes[$key][$field] ?? false;
    }

    public function hSet($key, $field, $value)
    {
        $new = !isset($this->hashes[$key][$field]);
        $this->hashes[$key][$field] = $value;
        return $new ? 1 : 0;
    }

    public function hExists($key, $field)
    {
        return isset($this->hashes[$key][$field]);
    }

    public function hDel($key, ...$fields)
    {
        $deleted = 0;
        foreach ($fields as $field) {
            if (isset($this->hashes[$key][$field])) {
                unset($this->hashes[$key][$field]);
                $deleted++;
            }
        }
        return $deleted;
    }

    public function hKeys($key)
    {
        return array_keys($this->hashes[$key] ?? []);
    }
}
