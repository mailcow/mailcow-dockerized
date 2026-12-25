<?php

declare(strict_types=1);

namespace Mailcow\Mcp\Controller;

use Mailcow\Mcp\Service\TokenService;

/**
 * The internal endpoint of mcp-mailcow (data/conf/phpfpm/mcp-internal/index.php, nginx port 9083, not published).
 * JSON in, JSON out; every action but audit_result takes the token mcp-mailcow was called with:
 *
 *   {"action": "introspect", "token": ...}  -> {"active": true, "username": ..., ...} or {"active": false}
 *   {"action": "audit", "token": ..., "client_ip": ..., "tool": ..., "summary": ..., "status": ...}  -> {"receipt": ...}
 *                                           (client_ip: the agent's address, for the audit log)
 *   {"action": "audit_result", "receipt": ..., "summary": ..., "status": ...}  -> {"ok": true}, needs no token
 *   {"action": "account", "token": ...}  -> get_my_account data of the token's mailbox
 *   {"action": "contacts", "token": ..., "query": ...}  -> {"contacts": [...]} of the token's mailbox
 *   {"action": "exchange", "token": ...} -> {"username": ..., "login": ..., "expires_in": ...}, the short-lived mail
 *                                           login mcp-mailcow uses for IMAP/SMTP instead of the token
 */
class InternalApiController
{
    public function __construct(private TokenService $tokens)
    {
    }

    /** @return array{0: int, 1: array} HTTP status and response body */
    public function handle(mixed $body): array
    {
        if (!is_array($body)) {
            return [400, ['error' => 'invalid_request']];
        }
        $token = is_string($body['token'] ?? null) ? $body['token'] : '';
        $text = fn(string $key): string => is_scalar($body[$key] ?? null) ? (string)$body[$key] : '';

        switch ($body['action'] ?? null) {
            case 'introspect':
                $info = $this->tokens->introspect($token);
                return [200, $info === null ? ['active' => false] : ['active' => true] + $info];
            case 'audit':
                $receipt = $this->tokens->audit($token, $text('tool'), $text('summary'), $text('status'), $text('client_ip'));
                return $receipt === null ? [403, ['error' => 'invalid_token']] : [200, ['receipt' => $receipt]];
            case 'audit_result':
                $ok = $this->tokens->auditResult($text('receipt'), $text('summary'), $text('status'));
                return [$ok ? 200 : 403, $ok ? ['ok' => true] : ['error' => 'invalid_receipt']];
            case 'exchange':
                $login = $this->tokens->exchange($token);
                return $login === null ? [403, ['error' => 'invalid_token']] : [200, $login];
            case 'account':
                $account = $this->tokens->account($token);
                return $account === null ? [403, ['error' => 'invalid_token']] : [200, $account];
            case 'contacts':
                $contacts = $this->tokens->contacts($token, $text('query'));
                return $contacts === null ? [403, ['error' => 'invalid_token']] : [200, ['contacts' => $contacts]];
            default:
                return [400, ['error' => 'unknown_action']];
        }
    }
}
