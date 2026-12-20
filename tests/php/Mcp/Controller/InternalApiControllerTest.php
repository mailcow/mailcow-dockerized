<?php

declare(strict_types=1);

namespace Mailcow\Tests\Mcp\Controller;

use Mailcow\Mcp\Controller\InternalApiController;
use Mailcow\Mcp\Service\TokenService;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

class InternalApiControllerTest extends TestCase
{
    private TokenService&MockObject $tokens;

    protected function setUp(): void
    {
        $this->tokens = $this->createMock(TokenService::class);
    }

    public function testIntrospect(): void
    {
        $this->tokens->method('introspect')->willReturnMap([['good', '198.51.100.7', ['kind' => 'mailbox']], ['bad', null, null]]);
        $api = new InternalApiController($this->tokens);
        $this->assertSame([200, ['active' => true, 'kind' => 'mailbox']],
            $api->handle(['action' => 'introspect', 'token' => 'good', 'client_ip' => '198.51.100.7']));
        $this->assertSame([200, ['active' => false]], $api->handle(['action' => 'introspect', 'token' => 'bad', 'client_ip' => 'nope']));
    }

    public function testAuditPassesTheClientIpAndRefusesInvalidTokens(): void
    {
        $this->tokens->expects($this->exactly(2))->method('audit')
            ->with('t', '198.51.100.7', 'read_email', 'folder INBOX', 'success', '198.51.100.7')
            ->willReturnOnConsecutiveCalls(true, false);
        $api = new InternalApiController($this->tokens);
        $body = ['action' => 'audit', 'token' => 't', 'client_ip' => '198.51.100.7', 'tool' => 'read_email', 'summary' => 'folder INBOX', 'status' => 'success'];
        $this->assertSame([200, ['ok' => true]], $api->handle($body));
        $this->assertSame(403, $api->handle($body)[0]);
    }

    public function testAccount(): void
    {
        $this->tokens->method('account')->willReturnMap([['good', ['address' => 'a@b']], ['bad', null]]);
        $api = new InternalApiController($this->tokens);
        $this->assertSame([200, ['address' => 'a@b']], $api->handle(['action' => 'account', 'token' => 'good']));
        $this->assertSame(403, $api->handle(['action' => 'account', 'token' => 'bad'])[0]);
    }

    public function testExchange(): void
    {
        $this->tokens->method('exchange')->willReturnMap([['good', ['username' => 'a@b', 'login' => 'x', 'expires_in' => 300]], ['bad', null]]);
        $api = new InternalApiController($this->tokens);
        $this->assertSame([200, ['username' => 'a@b', 'login' => 'x', 'expires_in' => 300]], $api->handle(['action' => 'exchange', 'token' => 'good']));
        $this->assertSame(403, $api->handle(['action' => 'exchange', 'token' => 'bad'])[0]);
    }

    public function testBadRequests(): void
    {
        $api = new InternalApiController($this->tokens);
        $this->assertSame(400, $api->handle(null)[0]);
        $this->assertSame(400, $api->handle('x')[0]);
        $this->assertSame(400, $api->handle(['action' => 'delete_everything'])[0]);
        $this->tokens->expects($this->once())->method('introspect')->with('', null)->willReturn(null);
        $this->assertSame([200, ['active' => false]], $api->handle(['action' => 'introspect', 'token' => ['array']]));
    }
}
