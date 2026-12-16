<?php

declare(strict_types=1);

namespace Mailcow\ServiceSettings;

/**
 * Checks for the values of container settings. Which settings a service has and of which type they are says the
 * description the container publishes (Description); this class only knows what a type allows.
 */
class Types
{
    public const BOOL = 'bool';
    public const HOSTS = 'hosts';
    public const URL = 'url';
    public const EMAIL = 'email';
    public const TEXT = 'text';
    /** one of `values`, or of the entries the description holds under `values_from` */
    public const CHOICE = 'choice';
    /** write-only: the API never returns the value */
    public const SECRET = 'secret';
    public const PEM = 'pem';
    /** KEY=value lines, write-only, values without spaces, single quotes and backslashes; `names_from` names the entry
     * of the description that maps the value of the setting `selected_by` to its fields (`fields`: name => type) */
    public const CREDENTIALS = 'credentials';

    private const ALL = [self::BOOL, self::HOSTS, self::URL, self::EMAIL, self::TEXT, self::CHOICE, self::SECRET, self::PEM, self::CREDENTIALS];

    private const CERTIFICATE = '/-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+\/=\n]+\n-----END CERTIFICATE-----/';

    private const HOST_LABEL = '[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?';

    /** a name, a wildcard name (*.example.org) or name.* (the name in every mail domain) */
    private const HOST = '/^(\*\.' . self::HOST_LABEL . '(\.' . self::HOST_LABEL . ')+|' . self::HOST_LABEL . '(\.' . self::HOST_LABEL . ')*(\.\*)?)$/D';

    private const CHOICE_VALUE = '/^[A-Za-z0-9][A-Za-z0-9._-]*$/D';
    /** value of a text field of access data: names, IDs, hosts, regions */
    private const CREDENTIAL_TEXT = '/^([A-Za-z0-9_][A-Za-z0-9._~:+=@,-]*)?$/D';

    /** @param array{type: string} $definition */
    public function supports(array $definition): bool
    {
        return in_array($definition['type'] ?? null, self::ALL, true);
    }

    /**
     * @param array{type: string} $definition
     * @param array $info what the service published next to its settings
     * @return ?string[] the values of a choice, null when nothing lists them
     */
    public function choices(array $definition, array $info): ?array
    {
        $values = $definition['values'] ?? null;
        $from = $definition['values_from'] ?? null;
        if (!is_array($values) && is_string($from) && is_array($info[$from] ?? null)) {
            $values = array_is_list($info[$from]) ? $info[$from] : array_keys($info[$from]);
        }
        return is_array($values) ? array_values(array_filter(array_map('strval', array_filter($values, 'is_scalar')),
            fn(string $value): bool => (bool)preg_match(self::CHOICE_VALUE, $value))) : null;
    }

    /** @return string[] the names of normalized access data, without the values */
    public function credentialKeys(string $value): array
    {
        return array_values(array_filter(array_map(fn(string $line): string => explode('=', $line, 2)[0], explode("\n", $value)), 'strlen'));
    }

    /**
     * Names in normalized access data the selected entry does not take, e.g. fields the chosen DNS API does not have.
     * Nothing limits the names without `names_from` or while the selecting value is not known.
     *
     * @param array{type: string} $definition
     * @return string[]
     */
    public function unknownNames(array $definition, string $value, array $info, ?string $selected): array
    {
        $fields = $this->fields($definition, $info, $selected);
        return $fields === null ? [] : array_values(array_diff($this->credentialKeys($value), array_map('strval', array_keys($fields))));
    }

    /**
     * Names in normalized access data whose value does not fit the type of their field in the selected entry: url takes
     * an https URL, text letters, digits and . _ ~ : + = @ , -
     *
     * @param array{type: string} $definition
     * @return array<string, string> name => type of the field
     */
    public function misfits(array $definition, string $value, array $info, ?string $selected): array
    {
        $fields = $this->fields($definition, $info, $selected) ?? [];
        $misfits = [];
        foreach (array_filter(explode("\n", $value), 'strlen') as $line) {
            [$name, $field] = explode('=', $line, 2) + [1 => ''];
            $type = $fields[$name] ?? null;
            if (($type === self::URL && $field !== '' && $this->normalize(['type' => self::URL], $field) !== $field)
                || ($type === self::TEXT && !preg_match(self::CREDENTIAL_TEXT, $field))) {
                $misfits[$name] = $type;
            }
        }
        return $misfits;
    }

    /** name => type of the fields of the selected entry (`names_from`), null when nothing limits the names */
    private function fields(array $definition, array $info, ?string $selected): ?array
    {
        $from = $definition['names_from'] ?? null;
        if (!is_string($from) || $selected === null || !is_array($info[$from] ?? null)) {
            return null;
        }
        $entry = $info[$from][$selected] ?? null;
        return is_array($entry) && is_array($entry['fields'] ?? null) ? $entry['fields'] : [];
    }

    /**
     * The value as mailcow.conf writes it, null when it is not valid for the type
     *
     * @param array{type: string} $definition
     */
    public function normalize(array $definition, mixed $value, array $info = []): ?string
    {
        $type = $definition['type'] ?? null;
        if (is_array($value) && $type === self::HOSTS) {
            if (count(array_filter($value, 'is_scalar')) !== count($value)) {
                return null;
            }
            $value = implode(',', array_map('strval', $value));
        }
        if (is_bool($value)) {
            $value = $value ? 'y' : 'n';
        }
        if (!is_scalar($value)) {
            return null;
        }
        if ($type === self::PEM) {
            return $this->pem((string)$value);
        }
        if ($type === self::CREDENTIALS) {
            return $this->credentials((string)$value);
        }
        $value = trim((string)$value);
        if (strlen($value) > 2048 || preg_match('/[\x00-\x1f\x7f]/', $value)) {
            return null;
        }
        switch ($type) {
            case self::BOOL:
                $value = strtolower($value);
                if (in_array($value, ['y', 'yes', '1', 'true'], true)) {
                    return 'y';
                }
                return in_array($value, ['n', 'no', '0', 'false'], true) ? 'n' : null;
            case self::CHOICE:
                foreach ($this->choices($definition, $info) ?? [] as $choice) {
                    if (strcasecmp($choice, $value) === 0) {
                        return $choice;
                    }
                }
                return null;
            case self::HOSTS:
                $hosts = array_values(array_filter(array_map('trim', explode(',', strtolower($value))), 'strlen'));
                foreach ($hosts as $host) {
                    if (strlen($host) > 253 || !preg_match(self::HOST, $host)) {
                        return null;
                    }
                }
                return implode(',', $hosts);
            case self::URL:
                if ($value === '') {
                    return '';
                }
                return (filter_var($value, FILTER_VALIDATE_URL) !== false && str_starts_with(strtolower($value), 'https://')
                    && !preg_match('/[\s"\'`\\\\]/', $value) && !preg_match('#/\.\.?(/|\?|\#|$)|%2e#i', $value)) ? $value : null;
            case self::EMAIL:
                return (filter_var($value, FILTER_VALIDATE_EMAIL) !== false && preg_match('/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$/D', $value))
                    ? $value : null;
            case self::TEXT:
                return preg_match('/^[A-Za-z0-9._~:+\/=-]{0,256}$/', $value) ? $value : null;
            case self::SECRET:
                return preg_match('/^([A-Za-z0-9_+\/=-]{8,512})?$/', $value) ? $value : null;
        }
        return null;
    }

    /** One or more certificates in PEM form, nothing else (a CA certificate, never a key) */
    private function pem(string $value): ?string
    {
        $value = trim(str_replace("\r", '', $value));
        if ($value === '') {
            return '';
        }
        if (strlen($value) > 65535 || !preg_match_all(self::CERTIFICATE, $value, $matches) || count($matches[0]) > 10
            || trim((string)preg_replace(self::CERTIFICATE, '', $value)) !== '') {
            return null;
        }
        foreach ($matches[0] as $certificate) {
            if (@openssl_x509_read($certificate) === false) {
                return null;
            }
        }
        return implode("\n", $matches[0]);
    }

    /** KEY=value lines as in data/conf/acme/dns-01.conf */
    private function credentials(string $value): ?string
    {
        $lines = [];
        foreach (preg_split('/\r?\n/', $value) as $line) {
            $line = trim($line);
            if ($line === '' || str_starts_with($line, '#')) {
                continue;
            }
            if (!preg_match('/^([A-Za-z_][A-Za-z0-9_]{0,63})\s*=\s*(.*)$/', $line, $match)
                || strlen($match[2]) > 1024 || preg_match('/[\s\x00-\x1f\x7f\'\\\\]/', $match[2])) {
                return null;
            }
            $lines[] = $match[1] . '=' . $match[2];
        }
        return count($lines) <= 50 ? implode("\n", $lines) : null;
    }
}
