<?php

declare(strict_types=1);

namespace Mailcow\Tests\ServiceSettings;

use Mailcow\ServiceSettings\AcmeProviders;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

class AcmeProvidersTest extends TestCase
{
    public function testEveryShippedProviderIsValid(): void
    {
        $files = glob(__DIR__ . '/../../../data/web/inc/lib/mailcow/ServiceSettings/AcmeProviders/*.json');
        $providers = (new AcmeProviders())->all();
        $this->assertNotEmpty($files);
        $this->assertCount(count($files), $providers, 'a provider file is not valid');
        $this->assertSame(AcmeProviders::DEFAULT, array_key_first($providers));
        $this->assertSame('https://acme-v02.api.letsencrypt.org/directory', $providers['letsencrypt']['directory']);
        $this->assertSame(count($providers), count(array_unique(array_column($providers, 'directory'))), 'two providers share a directory');
    }

    public function testDefaultFirstThenByName(): void
    {
        $directory = sys_get_temp_dir() . '/acme-providers-' . bin2hex(random_bytes(4));
        mkdir($directory);
        $files = [
            'zeta' => ['name' => 'Zeta CA', 'directory' => 'https://zeta.example/dir', 'eab' => 'required'],
            'letsencrypt' => ['name' => "Let's Encrypt", 'directory' => 'https://le.example/dir', 'eab' => 'none'],
            'alpha' => ['name' => 'Alpha CA', 'directory' => 'https://alpha.example/dir', 'eab' => 'optional', 'test' => true],
        ];
        foreach ($files as $id => $data) {
            file_put_contents("$directory/$id.json", json_encode($data));
        }
        file_put_contents("$directory/broken.json", '{"name": "Broken"');
        try {
            $providers = (new AcmeProviders($directory))->all();
        } finally {
            array_map('unlink', glob("$directory/*.json"));
            rmdir($directory);
        }
        $this->assertSame(['letsencrypt', 'alpha', 'zeta'], array_keys($providers));
        $this->assertSame(['name' => 'Alpha CA', 'directory' => 'https://alpha.example/dir', 'eab' => 'optional', 'test' => true, 'website' => null],
            $providers['alpha']);
    }

    public static function invalid(): array
    {
        $valid = ['name' => 'Example CA', 'directory' => 'https://acme.example/dir', 'eab' => 'none'];
        return [
            'id with capital letters' => ['Example', $valid],
            'reserved id custom' => ['custom', $valid],
            'no name' => ['example', array_diff_key($valid, ['name' => 1])],
            'empty name' => ['example', ['name' => ' '] + $valid],
            'http directory' => ['example', ['directory' => 'http://acme.example/dir'] + $valid],
            'quote in directory' => ['example', ['directory' => 'https://acme.example/"dir'] + $valid],
            'unknown eab' => ['example', ['eab' => 'maybe'] + $valid],
            'test not bool' => ['example', ['test' => 'yes'] + $valid],
            'http website' => ['example', ['website' => 'http://example.org'] + $valid],
            'unknown field' => ['example', ['command' => 'id'] + $valid],
        ];
    }

    #[DataProvider('invalid')]
    public function testInvalidProviders(string $id, array $data): void
    {
        $this->assertNull((new AcmeProviders())->parse($id, (string)json_encode($data)));
    }
}
