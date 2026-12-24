<?php

declare(strict_types=1);

namespace {
    if (!class_exists('RedisException')) {
        class RedisException extends \RuntimeException
        {
        }
    }
}

namespace Mailcow\Tests\Mailbox {

    use PHPUnit\Framework\Attributes\RunTestsInSeparateProcesses;
    use PHPUnit\Framework\Attributes\PreserveGlobalState;
    use PHPUnit\Framework\TestCase;
    use RedisException;


    interface SpamAliasRedisClient
    {
        public function SRem(string $key, string $domain): int|false;
    }

    #[RunTestsInSeparateProcesses]
    #[PreserveGlobalState(false)]
    class SpamAliasRedisTest extends TestCase
    {
        protected function setUp(): void
        {
            require_once __DIR__ . '/../../../data/web/inc/functions.inc.php';
        }

        public function testDisableAnonymousDomain(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->once())
                ->method('SRem')
                ->with('SPAM_ALIAS_DOMAINS', 'main.example')
                ->willReturn(1);

            spam_alias_apply_flags(null, $redis, 'main.example', [
                'spam_domain' => 0,
            ]);
        }

        public function testEnableOwnDomain(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->once())
                ->method('SRem')
                ->with('OWN_SPAM_ALIAS_DISABLED_DOMAINS', 'main.example')
                ->willReturn(1);

            spam_alias_apply_flags(null, $redis, 'main.example', [
                'own_spam_domain_disabled' => 0,
            ]);
        }

        public function testMissingFlagsDoNotChangeSettings(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->never())
                ->method('SRem');

            spam_alias_apply_flags(null, $redis, 'main.example', []);
        }

        public function testAlreadyRemovedDomain(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->once())
                ->method('SRem')
                ->with('SPAM_ALIAS_DOMAINS', 'main.example')
                ->willReturn(0);

            spam_alias_apply_flags(null, $redis, 'main.example', [
                'spam_domain' => 0,
            ]);
        }

        public function testAnonymousRemovalFailure(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->method('SRem')->willReturn(false);

            $this->expectException(RedisException::class);

            spam_alias_apply_flags(null, $redis, 'main.example', [
                'spam_domain' => 0,
            ]);
        }

        public function testOwnDomainRemovalFailure(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->method('SRem')->willReturn(false);

            $this->expectException(RedisException::class);

            spam_alias_apply_flags(null, $redis, 'main.example', [
                'own_spam_domain_disabled' => 0,
            ]);
        }

        public function testDomainCleanup(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);
            $calls = [];

            $redis->expects($this->exactly(2))
                ->method('SRem')
                ->willReturnCallback(
                    function ($key, $domain) use (&$calls) {
                        $calls[] = [$key, $domain];
                        return 1;
                    }
                );

            spam_alias_remove_domain($redis, 'main.example');

            $this->assertSame([
                ['SPAM_ALIAS_DOMAINS', 'main.example'],
                ['OWN_SPAM_ALIAS_DISABLED_DOMAINS', 'main.example'],
            ], $calls);
        }

        public function testDomainCleanupIsIdempotent(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->exactly(2))
                ->method('SRem')
                ->willReturn(0);

            spam_alias_remove_domain($redis, 'main.example');
        }

        public function testFirstCleanupFailure(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->exactly(2))
                ->method('SRem')
                ->willReturn(false, 1);

            $this->expectException(RedisException::class);

            spam_alias_remove_domain($redis, 'main.example');
        }

        public function testSecondCleanupFailure(): void
        {
            $redis = $this->createMock(SpamAliasRedisClient::class);

            $redis->expects($this->exactly(2))
                ->method('SRem')
                ->willReturn(1, false);

            $this->expectException(RedisException::class);

            spam_alias_remove_domain($redis, 'main.example');
        }
    }
}
