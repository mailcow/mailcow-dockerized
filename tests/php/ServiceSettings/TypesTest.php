<?php

declare(strict_types=1);

namespace Mailcow\Tests\ServiceSettings;

use Mailcow\ServiceSettings\Types;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

class TypesTest extends TestCase
{
    private const INFO = ['dns_apis' => ['dns_cf' => ['name' => 'CloudFlare', 'fields' => ['CF_Token' => 'secret', 'CF_Account_ID' => 'text']],
        'dns_pdns' => ['name' => 'PowerDNS', 'fields' => ['PDNS_Url' => 'url', 'PDNS_Token' => 'secret']], 'dns_broken' => 'x'], 'modes' => ['fast', 'safe']];

    public function testEveryManifestOfTheRepositoryIsSupported(): void
    {
        $types = new Types();
        $files = glob(__DIR__ . '/../../../data/Dockerfiles/*/mailcow-pm.json');
        $this->assertNotEmpty($files);
        foreach ($files as $file) {
            $manifest = json_decode((string)file_get_contents($file), true);
            foreach ($manifest['settings'] as $name => $definition) {
                $definition = is_string($definition) ? ['type' => $definition] : $definition;
                $this->assertTrue($types->supports($definition), "$file: type of $name");
                if ($definition['type'] === Types::CHOICE) {
                    $this->assertTrue(!empty($definition['values']) || isset($definition['values_from']), "$file: $name lists no values");
                }
                if (isset($definition['selected_by'])) {
                    $this->assertArrayHasKey($definition['selected_by'], $manifest['settings'], "$file: $name");
                }
                if (isset($definition['values_from']) || isset($definition['names_from'])) {
                    $this->assertArrayHasKey('describe_command', $manifest, "$file: $name needs the describe command");
                }
            }
        }
    }

    public function testSupports(): void
    {
        $types = new Types();
        $this->assertTrue($types->supports(['type' => 'bool']));
        $this->assertFalse($types->supports(['type' => 'duration']));
        $this->assertFalse($types->supports([]));
        $this->assertNull($types->normalize(['type' => 'duration'], '5'));
    }

    private static function certificate(string $name): string
    {
        $key = openssl_pkey_new(['private_key_type' => OPENSSL_KEYTYPE_EC, 'curve_name' => 'prime256v1']);
        $csr = openssl_csr_new(['commonName' => $name], $key);
        openssl_x509_export(openssl_csr_sign($csr, null, $key, 30), $pem);
        return trim($pem);
    }

    public function testPem(): void
    {
        $types = new Types();
        $pem = ['type' => Types::PEM];
        $root = self::certificate('Corp Root CA');
        $issuing = self::certificate('Corp Issuing CA');
        $this->assertSame($root, $types->normalize($pem, "\n" . str_replace("\n", "\r\n", $root) . "\r\n"));
        $this->assertSame($root . "\n" . $issuing, $types->normalize($pem, $root . "\n\n" . $issuing . "\n"));
        $this->assertSame('', $types->normalize($pem, " \n"));
        openssl_pkey_export(openssl_pkey_new(['private_key_type' => OPENSSL_KEYTYPE_EC, 'curve_name' => 'prime256v1']), $key);
        $this->assertNull($types->normalize($pem, $key), 'private key');
        $this->assertNull($types->normalize($pem, $root . "\n" . $key), 'certificate and key');
        $this->assertNull($types->normalize($pem, "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"), 'no certificate');
        $this->assertNull($types->normalize($pem, 'text ' . $root), 'text around it');
        $this->assertNull($types->normalize($pem, implode("\n", array_fill(0, 11, $root))), 'too many');
    }

    public function testCredentials(): void
    {
        $types = new Types();
        $credentials = ['type' => Types::CREDENTIALS];
        $value = $types->normalize($credentials, "# Cloudflare\r\nCF_Token = abc=def\n\nCF_Account_ID=\"123\"\n");
        $this->assertSame("CF_Token=abc=def\nCF_Account_ID=\"123\"", $value);
        $this->assertSame(['CF_Token', 'CF_Account_ID'], $types->credentialKeys($value));
        $this->assertSame([], $types->credentialKeys(''));
        $this->assertSame('', $types->normalize($credentials, ''));
        foreach (['no equals sign', '1KEY=x', 'KEY-NAME=x', 'KEY NAME=x', '=x'] as $line) {
            $this->assertNull($types->normalize($credentials, "CF_Token=abc\n" . $line), $line);
        }
        $this->assertNull($types->normalize($credentials, "CF_Token=a\x1bb"), 'control character');
        $this->assertNull($types->normalize($credentials, 'CF_Token=a b'), 'a space inside the value');
        $this->assertNull($types->normalize($credentials, "CF_Token=a\tb"), 'a tab inside the value');
        $this->assertSame('CF_Token=ab', $types->normalize($credentials, ' CF_Token = ab '), 'spaces around the line and the sign');
        $this->assertNull($types->normalize($credentials, "CF_Token=a'b"), 'a single quote inside the value');
        $this->assertNull($types->normalize($credentials, 'CF_Token=a\\b'), 'a backslash inside the value');
        $this->assertSame('PLESK_Pass=a$b"c`d', $types->normalize($credentials, 'PLESK_Pass=a$b"c`d'), 'other characters of a password');
        $this->assertNull($types->normalize($credentials, implode("\n", array_map(fn(int $i): string => "KEY_$i=x", range(1, 51)))), 'too many');
    }

    public function testNamesOfAccessDataAreThoseOfTheSelectedEntry(): void
    {
        $types = new Types();
        $definition = ['type' => Types::CREDENTIALS, 'names_from' => 'dns_apis', 'selected_by' => 'ACME_DNS_PROVIDER'];
        $this->assertSame([], $types->unknownNames($definition, "CF_Token=a\nCF_Account_ID=1", self::INFO, 'dns_cf'));
        $this->assertSame(['PATH', 'cf_token'], $types->unknownNames($definition, "CF_Token=a\nPATH=/tmp\ncf_token=b", self::INFO, 'dns_cf'));
        $this->assertSame(['CF_Token'], $types->unknownNames($definition, 'CF_Token=a', self::INFO, 'dns_pdns'));
        $this->assertSame(['CF_Token'], $types->unknownNames($definition, 'CF_Token=a', self::INFO, 'dns_broken'), 'an entry without fields');
        $this->assertSame(['CF_Token'], $types->unknownNames($definition, 'CF_Token=a', self::INFO, 'dns_other'), 'an entry the service does not have');
        $this->assertSame([], $types->unknownNames($definition, '', self::INFO, 'dns_other'));
        $this->assertSame([], $types->unknownNames($definition, 'PATH=/tmp', self::INFO, null), 'the selecting value is not known');
        $this->assertSame([], $types->unknownNames($definition, 'PATH=/tmp', [], 'dns_cf'), 'the service published no entries');
        $this->assertSame([], $types->unknownNames(['type' => Types::CREDENTIALS], 'PATH=/tmp', self::INFO, 'dns_cf'), 'nothing limits the names');
    }

    public function testAddressesOfTheSelectedEntryAreHttpsUrls(): void
    {
        $types = new Types();
        $definition = ['type' => Types::CREDENTIALS, 'names_from' => 'dns_apis', 'selected_by' => 'ACME_DNS_PROVIDER'];
        $info = self::INFO;
        $this->assertSame([], $types->misfits($definition, "PDNS_Url=https://ns.example.org:8081\nPDNS_Token=t", $info, 'dns_pdns'));
        $this->assertSame([], $types->misfits($definition, 'PDNS_Url=', $info, 'dns_pdns'), 'no address, the default of the API');
        foreach (['http://ns.example.org:8081', 'ns.example.org:8081', 'file:///etc/hostname', 'ftp://ns.example.org', 'https://ns.example.org/"x', 'https://', 'https://ns.example.org/../x'] as $address) {
            $this->assertSame(['PDNS_Url' => 'url'], $types->misfits($definition, "PDNS_Token=t\nPDNS_Url=$address", $info, 'dns_pdns'), $address);
        }
        $this->assertSame([], $types->misfits($definition, 'PDNS_Token=http://x', $info, 'dns_pdns'), 'not an address field');
        $this->assertSame([], $types->misfits($definition, 'PDNS_Url=http://x', $info, 'dns_cf'), 'another API');
        $this->assertSame([], $types->misfits($definition, 'PDNS_Url=http://x', $info, null), 'the selecting value is not known');
        $this->assertSame([], $types->misfits(['type' => Types::CREDENTIALS], 'PDNS_Url=http://x', $info, 'dns_pdns'), 'nothing names addresses');
    }

    public function testTextFieldsOfTheSelectedEntryTakeNamesAndIds(): void
    {
        $types = new Types();
        $definition = ['type' => Types::CREDENTIALS, 'names_from' => 'dns_apis', 'selected_by' => 'ACME_DNS_PROVIDER'];
        foreach (['', 'acme+dns@example.org', 'ns.example.org:8443', '2001:db8::1', '_acme-challenge.example.org:12345', 'eu-central-1', 'ab12CD34=='] as $text) {
            $this->assertSame([], $types->misfits($definition, "CF_Account_ID=$text", self::INFO, 'dns_cf'), $text);
        }
        foreach (['https://example.org/ip', 'a/b', 'a\\tb', '"x"', '@/etc/hostname', '-x', 'a;b', 'a$b', 'a`b', 'a#b', 'a?b', 'a%2fb', '[::1]'] as $text) {
            $this->assertSame(['CF_Account_ID' => 'text'], $types->misfits($definition, "CF_Token=t\nCF_Account_ID=$text", self::INFO, 'dns_cf'), $text);
        }
        $this->assertSame([], $types->misfits($definition, 'CF_Token=a/b"c', self::INFO, 'dns_cf'), 'a secret takes other characters');
    }

    public function testChoices(): void
    {
        $types = new Types();
        $this->assertSame(['ecdsa', 'rsa'], $types->choices(['type' => Types::CHOICE, 'values' => ['ecdsa', 'rsa']], self::INFO));
        $this->assertSame(['dns_cf', 'dns_pdns', 'dns_broken'], $types->choices(['type' => Types::CHOICE, 'values_from' => 'dns_apis'], self::INFO));
        $this->assertSame(['fast', 'safe'], $types->choices(['type' => Types::CHOICE, 'values_from' => 'modes'], self::INFO));
        $this->assertNull($types->choices(['type' => Types::CHOICE, 'values_from' => 'dns_apis'], []));
        $this->assertNull($types->choices(['type' => Types::CHOICE], self::INFO));
    }

    public static function values(): array
    {
        $bool = ['type' => Types::BOOL];
        $keyType = ['type' => Types::CHOICE, 'values' => ['ecdsa', 'rsa']];
        $dnsApi = ['type' => Types::CHOICE, 'values_from' => 'dns_apis'];
        $hosts = ['type' => Types::HOSTS];
        $url = ['type' => Types::URL];
        $email = ['type' => Types::EMAIL];
        $text = ['type' => Types::TEXT];
        $secret = ['type' => Types::SECRET];
        return [
            'bool y' => [$bool, 'y', 'y'],
            'bool yes' => [$bool, 'YES', 'y'],
            'bool true' => [$bool, true, 'y'],
            'bool 1' => [$bool, 1, 'y'],
            'bool n' => [$bool, 'n', 'n'],
            'bool false' => [$bool, false, 'n'],
            'bool 0' => [$bool, '0', 'n'],
            'bool other' => [$bool, 'maybe', null],
            'bool empty' => [$bool, '', null],
            'choice in other case' => [$keyType, 'RSA', 'rsa'],
            'choice' => [$keyType, 'ecdsa', 'ecdsa'],
            'choice other' => [$keyType, 'ed25519', null],
            'choice empty' => [$keyType, '', null],
            'choice without values' => [['type' => Types::CHOICE], 'rsa', null],
            'choice from the description' => [$dnsApi, 'dns_cf', 'dns_cf'],
            'choice not in the description' => [$dnsApi, 'dns_servercow', null],
            'choice shell' => [$dnsApi, 'dns_cf;id', null],
            'choice from a list in the description' => [['type' => Types::CHOICE, 'values_from' => 'modes'], 'safe', 'safe'],
            'choice from a missing entry' => [['type' => Types::CHOICE, 'values_from' => 'other'], 'safe', null],
            'choice an option could start with' => [['type' => Types::CHOICE, 'values' => ['-x', 'ok']], '-x', null],
            'hosts' => [$hosts, ' Mail.example.org, imap.* ,*.example.net,', 'mail.example.org,imap.*,*.example.net'],
            'hosts array' => [$hosts, ['a.example.org', 'b.example.org'], 'a.example.org,b.example.org'],
            'hosts empty' => [$hosts, '', ''],
            'hosts space' => [$hosts, 'a.example.org b.example.org', null],
            'hosts shell' => [$hosts, 'a.example.org;id', null],
            'hosts dash at end' => [$hosts, 'a-.example.org', null],
            'hosts newline' => [$hosts, "a.example.org\nb.example.org", null],
            'hosts star alone' => [$hosts, '*', null],
            'hosts star inside' => [$hosts, 'a.*.example.org', null],
            'hosts wildcard of a top level domain' => [$hosts, '*.org', null],
            'hosts wildcard and every domain' => [$hosts, '*.mail.*', null],
            'hosts list in a list' => [$hosts, [['a.example.org']], null],
            'url' => [$url, 'https://acme.example.org/directory', 'https://acme.example.org/directory'],
            'url empty' => [$url, '', ''],
            'url http' => [$url, 'http://acme.example.org/directory', null],
            'url quote' => [$url, 'https://acme.example.org/"x', null],
            'url no url' => [$url, 'acme.example.org', null],
            'url with dots in a name' => [$url, 'https://acme.example.org/v1.2/directory', 'https://acme.example.org/v1.2/directory'],
            'url dot segment' => [$url, 'https://acme.example.org/../acme-v02.api.letsencrypt.org/directory', null],
            'url dot segment at the end' => [$url, 'https://acme.example.org/dir/..', null],
            'url single dot segment' => [$url, 'https://acme.example.org/./dir', null],
            'url encoded dot' => [$url, 'https://acme.example.org/%2E%2e/dir', null],
            'email' => [$email, 'admin@example.org', 'admin@example.org'],
            'email invalid' => [$email, 'admin', null],
            'email empty' => [$email, '', null],
            'email with plus' => [$email, 'acme+le@example.org', 'acme+le@example.org'],
            'email quote' => [$email, "o'brien@example.org", null],
            'email backtick' => [$email, 'a`b@example.org', null],
            'email quoted local part' => [$email, '"a b"@example.org', null],
            'eab key id' => [$text, 'kid-1:abc/DEF+=', 'kid-1:abc/DEF+='],
            'eab key id empty' => [$text, '', ''],
            'eab key id space' => [$text, 'kid 1', null],
            'hmac key' => [$secret, 'zWNDZM6eQGHWpSRTPal5eIUYFTu7EajV', 'zWNDZM6eQGHWpSRTPal5eIUYFTu7EajV'],
            'hmac key empty' => [$secret, '', ''],
            'hmac key short' => [$secret, 'abc', null],
            'hmac key quote' => [$secret, "abcdefgh'x", null],
            'array for a string' => [$email, ['admin@example.org'], null],
        ];
    }

    #[DataProvider('values')]
    public function testNormalize(array $definition, mixed $value, ?string $expected): void
    {
        $this->assertSame($expected, (new Types())->normalize($definition, $value, self::INFO));
    }
}
