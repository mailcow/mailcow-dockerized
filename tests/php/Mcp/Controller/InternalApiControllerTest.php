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
        $this->tokens->method('introspect')->willReturnMap([['good', ['username' => 'a@b']], ['bad', null]]);
        $api = new InternalApiController($this->tokens);
        $this->assertSame([200, ['active' => true, 'username' => 'a@b']],
            $api->handle(['action' => 'introspect', 'token' => 'good']));
        $this->assertSame([200, ['active' => false]], $api->handle(['action' => 'introspect', 'token' => 'bad']));
    }

    public function testAuditPassesTheClientIpAndRefusesInvalidTokens(): void
    {
        $this->tokens->expects($this->exactly(2))->method('audit')
            ->with('t', 'read_email', 'folder INBOX', 'success', '198.51.100.7')
            ->willReturnOnConsecutiveCalls('r', null);
        $api = new InternalApiController($this->tokens);
        $body = ['action' => 'audit', 'token' => 't', 'client_ip' => '198.51.100.7', 'tool' => 'read_email', 'summary' => 'folder INBOX', 'status' => 'success'];
        $this->assertSame([200, ['receipt' => 'r']], $api->handle($body));
        $this->assertSame(403, $api->handle($body)[0]);
    }

    public function testAuditResultNeedsOnlyTheReceipt(): void
    {
        $this->tokens->method('auditResult')->willReturnMap([['r', 'done', 'success', true], ['used', 'done', 'success', false]]);
        $api = new InternalApiController($this->tokens);
        $body = ['action' => 'audit_result', 'summary' => 'done', 'status' => 'success'];
        $this->assertSame([200, ['ok' => true]], $api->handle($body + ['receipt' => 'r']));
        $this->assertSame(403, $api->handle($body + ['receipt' => 'used'])[0]);
    }

    public function testAccount(): void
    {
        $this->tokens->method('account')->willReturnMap([['good', ['address' => 'a@b']], ['bad', null]]);
        $api = new InternalApiController($this->tokens);
        $this->assertSame([200, ['address' => 'a@b']], $api->handle(['action' => 'account', 'token' => 'good']));
        $this->assertSame(403, $api->handle(['action' => 'account', 'token' => 'bad'])[0]);
    }

    public function testContacts(): void
    {
        $this->tokens->method('contacts')->willReturnMap([['good', 'anna', [['name' => 'Anna']]], ['bad', 'anna', null], ['good', '', []]]);
        $api = new InternalApiController($this->tokens);
        $this->assertSame([200, ['contacts' => [['name' => 'Anna']]]], $api->handle(['action' => 'contacts', 'token' => 'good', 'query' => 'anna']));
        $this->assertSame(403, $api->handle(['action' => 'contacts', 'token' => 'bad', 'query' => 'anna'])[0]);
        $this->assertSame([200, ['contacts' => []]], $api->handle(['action' => 'contacts', 'token' => 'good', 'query' => ['x']]));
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
        $this->tokens->expects($this->once())->method('introspect')->with('')->willReturn(null);
        $this->assertSame([200, ['active' => false]], $api->handle(['action' => 'introspect', 'token' => ['array']]));
    }
}
