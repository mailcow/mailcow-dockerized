<?php

declare(strict_types=1);

namespace {
    require_once __DIR__ . '/../../data/web/inc/functions.quarantine.inc.php';
}

namespace Mailcow\Tests {
    use PHPUnit\Framework\TestCase;

    class QuarantineReviewFixtureStatement
    {
        private $pdo;
        private $sql;
        private $rowCount = 0;

        public function __construct($pdo, string $sql)
        {
            $this->pdo = $pdo;
            $this->sql = $sql;
        }

        public function execute(array $params = []): bool
        {
            if (strpos($this->sql, 'SELECT q.`id`') === 0) {
                return true;
            }
            if (strpos($this->sql, 'DELETE FROM `quarantine`') === 0) {
                $this->rowCount = $this->pdo->deleteRows;
                return true;
            }
            return true;
        }

        public function fetch(int $mode = 0)
        {
            return (strpos($this->sql, 'SELECT q.`id`') === 0) ? $this->pdo->item : false;
        }

        public function fetchAll(int $mode = 0): array
        {
            return (strpos($this->sql, 'FROM `filterconf`') !== false) ? $this->pdo->filterconf : [];
        }

        public function rowCount(): int
        {
            return $this->rowCount;
        }
    }

    class QuarantineReviewFixturePdo
    {
        public array $item;
        public int $deleteRows = 1;
        public bool $transaction = false;
        public bool $committed = false;
        public bool $rolledBack = false;
        public int $deletes = 0;
        public array $filterconf = [];

        public function __construct()
        {
            $this->item = [
                'id' => 42,
                'qhash' => str_repeat('a', 64),
                'msg' => "Subject: fixture\r\n\r\nbody",
                'action' => 'reject',
                'qid' => 'fixture',
                'sender' => 'sender@example.org',
                'rcpt' => 'recipient@example.org',
            ];
        }

        public function beginTransaction(): bool
        {
            $this->transaction = true;
            return true;
        }

        public function prepare(string $sql): QuarantineReviewFixtureStatement
        {
            if (strpos($sql, 'DELETE FROM `quarantine`') === 0) {
                $this->deletes++;
            }
            return new QuarantineReviewFixtureStatement($this, $sql);
        }

        public function commit(): bool
        {
            $this->committed = true;
            $this->transaction = false;
            return true;
        }

        public function rollBack(): bool
        {
            $this->rolledBack = true;
            $this->transaction = false;
            return true;
        }

        public function inTransaction(): bool
        {
            return $this->transaction;
        }
    }

    class QuarantineReviewTest extends TestCase
    {
        private $previousPdo;

        protected function setUp(): void
        {
            $this->previousPdo = $GLOBALS['pdo'] ?? null;
            $_SESSION = [];
        }

        protected function tearDown(): void
        {
            $GLOBALS['pdo'] = $this->previousPdo;
        }

        public function testEvidenceIsSortedSeparatedAndBounded(): void
        {
            $symbols = [
                ['name' => 'BAYES_SPAM', 'score' => 3.2],
                ['name' => 'MISSING_MID', 'score' => 1.1],
                ['name' => 'SUSPICIOUS_URL_IN_SUSPICIOUS_MESSAGE', 'score' => 4.0],
                ['name' => 'REPLYTO_MX_BROKEN', 'score' => -2.0],
                ['name' => 'ALLOWLISTED', 'score' => -0.5],
                ['name' => 'ZERO_SCORE', 'score' => 0],
                ['name' => '<img src=x onerror=alert(1)>', 'score' => 99],
                ['name' => 'BROKEN', 'score' => 'not-a-number'],
                'malformed'
            ];

            $evidence = \quarantine_review_evidence($symbols, ['BAYES_SPAM' => 'Bayesian spam classification'], 'Other signal');

            self::assertSame(
                ['SUSPICIOUS_URL_IN_SUSPICIOUS_MESSAGE', 'BAYES_SPAM', 'MISSING_MID'],
                array_column($evidence['positive'], 'name')
            );
            self::assertSame(['REPLYTO_MX_BROKEN', 'ALLOWLISTED'], array_column($evidence['negative'], 'name'));
            self::assertCount(6, $evidence['all']);
            self::assertSame('Bayesian spam classification', $evidence['all'][1]['label']);
            self::assertSame('Other signal', $evidence['all'][0]['label']);
            self::assertArrayNotHasKey('options', $evidence['all'][0]);
        }

        public function testReviewScoreThresholdsUseOnlyCompleteExactMailboxOverrides(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $pdo->filterconf = [
                ['option' => 'lowspamlevel', 'value' => '7.5'],
                ['option' => 'highspamlevel', 'value' => '15']
            ];
            $GLOBALS['pdo'] = $pdo;

            self::assertSame(
                ['low' => 7.5, 'high' => 15.0, 'source' => 'mailbox'],
                \quarantine_review_score_thresholds('recipient@example.org')
            );

            $pdo->filterconf = [['option' => 'lowspamlevel', 'value' => '7.5']];
            self::assertFalse(\quarantine_review_score_thresholds('recipient@example.org'));
            self::assertFalse(\quarantine_review_score_thresholds('not-an-email'));
        }

        public function testRspamdActionThresholdsRequireACompleteOrderedPair(): void
        {
            self::assertSame(
                ['low' => 9.0, 'high' => 15.0, 'source' => 'server'],
                \quarantine_review_rspamd_thresholds('[{"action":"greylist","value":6.5},{"action":"reject","value":15},{"action":"add header","value":9}]')
            );
            self::assertFalse(
                \quarantine_review_rspamd_thresholds('[{"action":"reject","value":9},{"action":"add header","value":15}]')
            );
            self::assertFalse(
                \quarantine_review_rspamd_thresholds('[{"action":"reject","value":15}]')
            );
        }

        public function testMissingReviewSubjectUsesLocalizedPlaceholder(): void
        {
            self::assertSame(
                'Kein Betreff vorhanden',
                \quarantine_review_subject(" \t\r\n", 'Kein Betreff vorhanden')
            );
            self::assertSame(
                'Synthetic subject',
                \quarantine_review_subject(' Synthetic subject ', 'Kein Betreff vorhanden')
            );
        }

        public function testReviewTemplateLabelsAndEscapesFullSubjectInBothLocales(): void
        {
            $subject = str_pad('Synthetic & <img src=x onerror=alert(1)>', 500, 'x');
            $loader = new \Twig\Loader\ChainLoader([
                new \Twig\Loader\ArrayLoader([
                    'base.twig' => '<html>{% block content %}{% endblock %}</html>'
                ]),
                new \Twig\Loader\FilesystemLoader(__DIR__ . '/../../data/web/templates')
            ]);
            $twig = new \Twig\Environment($loader, ['autoescape' => 'html']);

            foreach (['en-gb', 'de-de'] as $locale) {
                $lang = json_decode(
                    file_get_contents(__DIR__ . '/../../data/web/lang/lang.' . $locale . '.json'),
                    true
                );
                foreach (['mailbox', 'server', false] as $threshold_source) {
                    $thresholds = ($threshold_source === false) ? false : [
                        'low' => 7.5,
                        'high' => 15.0,
                        'source' => $threshold_source
                    ];
                    $html = $twig->render('qhandler.twig', [
                        'lang' => $lang,
                        'mailcow_locale' => $locale,
                        'csrf_token' => 'synthetic-csrf',
                        'review_hash' => str_repeat('a', 64),
                        'review_nonces' => [
                            'ham_release' => 'synthetic-ham',
                            'spam' => 'synthetic-spam',
                            'delete' => 'synthetic-delete'
                        ],
                        'review_pending_action' => null,
                        'review_action_disabled' => false,
                        'review_result' => null,
                        'review_error' => null,
                        'review_action' => null,
                        'review_score_thresholds' => $thresholds,
                        'review_details' => [
                            'subject' => $subject,
                            'sender' => 'sender@example.test',
                            'score' => '8.25',
                            'action' => 'reject',
                            'action_label' => $lang['quarantine']['review_action_labels']['reject'],
                            'is_rejected' => true,
                            'positive_symbols' => [],
                            'negative_symbols' => [],
                            'all_symbols' => []
                        ]
                    ]);
                    $escaped_subject = htmlspecialchars($subject, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');

                    self::assertStringContainsString($lang['quarantine']['review_subject'], $html);
                    self::assertStringContainsString($escaped_subject, $html);
                    self::assertStringNotContainsString('<img src=x onerror=alert(1)>', $html);
                    self::assertStringNotContainsString('text-truncate', $html);
                    self::assertLessThan(
                        strpos($html, 'id="review-subject-label"'),
                        strpos($html, '<form')
                    );
                    if ($threshold_source === false) {
                        self::assertStringContainsString($lang['quarantine']['review_score_reference_unavailable'], $html);
                    }
                    else {
                        $reference_key = ($threshold_source === 'mailbox')
                            ? 'review_score_current_mailbox'
                            : 'review_score_current_server';
                        self::assertStringContainsString(
                            sprintf($lang['quarantine'][$reference_key], '7.50', '15.00'),
                            $html
                        );
                        self::assertStringContainsString($lang['quarantine']['review_score_reference_limits'], $html);
                    }
                }
            }
        }

        public function testNonceIsSessionAndActionBoundAndSingleUseAtDispatch(): void
        {
            $hash = str_repeat('a', 64);
            $nonce = \quarantine_review_nonce($hash, 'spam');
            self::assertIsString($nonce);
            self::assertSame(64, strlen($nonce));

            self::assertSame(
                ['state' => 'show'],
                \quarantine_review_request_dispatch('GET', $hash, '', 'spam', '')
            );
            $delete_nonce = \quarantine_review_nonce($hash, 'delete');
            self::assertNotSame($nonce, $delete_nonce);
            self::assertSame(
                ['state' => 'invalid'],
                \quarantine_review_request_dispatch('POST', $hash, $hash, 'delete', $nonce)
            );
            self::assertSame(
                ['state' => 'execute', 'action' => 'spam'],
                \quarantine_review_request_dispatch('POST', $hash, $hash, 'spam', $nonce)
            );
            self::assertSame(
                ['state' => 'invalid'],
                \quarantine_review_request_dispatch('POST', $hash, $hash, 'spam', $nonce)
            );
            self::assertSame(
                ['state' => 'invalid'],
                \quarantine_review_request_dispatch('POST', $hash, str_repeat('b', 64), 'delete', $delete_nonce)
            );
        }

        public function testNoContentOutcomeRendersWarningAndKeepsDeleteWithoutTrainingAvailable(): void
        {
            $loader = new \Twig\Loader\ChainLoader([
                new \Twig\Loader\ArrayLoader([
                    'base.twig' => '<html>{% block content %}{% endblock %}</html>'
                ]),
                new \Twig\Loader\FilesystemLoader(__DIR__ . '/../../data/web/templates')
            ]);
            $twig = new \Twig\Environment($loader, ['autoescape' => 'html']);

            foreach (['en-gb', 'de-de'] as $locale) {
                $lang = json_decode(
                    file_get_contents(__DIR__ . '/../../data/web/lang/lang.' . $locale . '.json'),
                    true
                );
                $warning = $lang['quarantine']['review_warning_learning_not_performed'];
                $html = $twig->render('qhandler.twig', [
                    'lang' => $lang,
                    'mailcow_locale' => $locale,
                    'csrf_token' => 'synthetic-csrf',
                    'review_hash' => str_repeat('a', 64),
                    'review_nonces' => [
                        'ham_release' => 'synthetic-ham',
                        'spam' => 'synthetic-spam',
                        'delete' => 'synthetic-delete'
                    ],
                    'review_pending_action' => null,
                    'review_action_disabled' => false,
                    'review_result' => ['status' => 'learning_not_performed'],
                    'review_error' => $warning,
                    'review_action' => 'spam',
                    'review_score_thresholds' => false,
                    'review_details' => [
                        'subject' => 'Synthetic fixture subject',
                        'sender' => 'sender@example.test',
                        'score' => '8.25',
                        'action' => 'reject',
                        'action_label' => $lang['quarantine']['review_action_labels']['reject'],
                        'is_rejected' => true,
                        'positive_symbols' => [],
                        'negative_symbols' => [],
                        'all_symbols' => []
                    ]
                ]);

                self::assertStringContainsString('alert-warning', $html);
                self::assertStringContainsString($warning, $html);
                self::assertStringContainsString($lang['quarantine']['review_delete'], $html);
                self::assertStringNotContainsString($lang['quarantine']['review_done_spam'], $html);

                $released_warning = $lang['quarantine']['review_warning_released_learning_not_performed'];
                $released_html = $twig->render('qhandler.twig', [
                    'lang' => $lang,
                    'mailcow_locale' => $locale,
                    'review_result' => ['status' => 'released_learning_not_performed'],
                    'review_error' => $released_warning,
                    'review_details' => null,
                    'review_action_disabled' => false
                ]);
                self::assertStringContainsString($lang['quarantine']['review_done_ham_delivery_only'], $released_html);
                self::assertStringContainsString($released_warning, $released_html);
                self::assertStringNotContainsString($lang['quarantine']['review_done_ham'], $released_html);
            }
        }

        public function testRspamdResponsesFailClosedAndAllowAlreadyLearned(): void
        {
            self::assertFalse(\quarantine_rspamd_request(
                'learnspam', 'fixture', null, true, false,
                static fn() => ['http_code' => 500, 'response' => '{"success":true}']
            ));
            self::assertFalse(\quarantine_rspamd_request(
                'learnspam', 'fixture', null, true, false,
                static fn() => ['http_code' => 200, 'response' => 'not json']
            ));
            self::assertFalse(\quarantine_rspamd_request(
                'learnspam', 'fixture', null, true, false,
                static fn() => ['http_code' => 200, 'response' => '{"success":false}']
            ));
            self::assertTrue(\quarantine_rspamd_request(
                'learnspam', 'fixture', null, true, false,
                static fn() => ['http_code' => 404, 'response' => '{"error":"Message has already learned as spam"}']
            ));
            self::assertFalse(\quarantine_rspamd_request(
                'learnham', 'fixture', null, true, false,
                static fn() => ['http_code' => 404, 'response' => '{"error":"Message has already learned as spam"}']
            ));
            self::assertTrue(\quarantine_rspamd_request(
                'learnham', 'fixture', null, true, false,
                static fn() => ['http_code' => 404, 'response' => '{"error":"Message has already learned as ham"}']
            ));
            self::assertTrue(\quarantine_rspamd_request(
                'learnham', 'fixture', null, true, false,
                static fn() => ['http_code' => 200, 'response' => '{"success":true}']
            ));
            self::assertSame('not_performed', \quarantine_rspamd_request(
                'learnspam', 'fixture', null, true, false,
                static fn() => ['http_code' => 204, 'response' => '']
            ));
            self::assertSame('not_performed', \quarantine_rspamd_request(
                'learnham', 'fixture', null, true, false,
                static fn() => ['http_code' => 204, 'response' => '{"success":true}']
            ));
            $requested_endpoints = [];
            self::assertSame(
                ['status' => 'not_performed'],
                \quarantine_rspamd_learn(
                    'spam',
                    'fixture',
                    static function (string $endpoint) use (&$requested_endpoints): array {
                        $requested_endpoints[] = $endpoint;
                        return ['http_code' => 204, 'response' => ''];
                    }
                )
            );
            self::assertSame(['learnspam'], $requested_endpoints);
            self::assertFalse(\quarantine_rspamd_request(
                'fuzzydel', 'fixture', '11', false, true,
                static fn() => ['http_code' => 204, 'response' => '']
            ));
            self::assertFalse(\quarantine_rspamd_request(
                'learnspam', 'fixture', null, true, false,
                static fn() => ['http_code' => 204, 'response' => '', 'curl_error' => true]
            ));
            self::assertTrue(\quarantine_rspamd_request(
                'fuzzydel', 'fixture', '11', false, true,
                static fn() => ['http_code' => 404, 'response' => '{"error":"No content to generate fuzzy for flag 11"}']
            ));
            self::assertFalse(\quarantine_rspamd_request(
                'fuzzydel', 'fixture', '11', false, true,
                static fn() => ['http_code' => 404, 'response' => '{"error":"fuzzy storage unavailable"}']
            ));
        }

        public function testLearningFailurePreservesQuarantineAndDoesNotReportSuccess(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $GLOBALS['pdo'] = $pdo;
            $result = \quarantine_review_action(
                str_repeat('a', 64),
                'spam',
                null,
                static fn() => ['status' => 'failed', 'code' => 'learning_failed']
            );

            self::assertSame(['status' => 'failed', 'code' => 'learning_failed'], $result);
            self::assertSame(0, $pdo->deletes);
            self::assertTrue($pdo->rolledBack);
            self::assertFalse($pdo->committed);
        }

        public function testRspamdNoContentLearningOutcomeKeepsSpamFixtureAndReportsNoSuccess(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $GLOBALS['pdo'] = $pdo;
            $result = \quarantine_review_action(
                str_repeat('a', 64),
                'spam',
                null,
                static fn() => ['status' => 'not_performed']
            );

            self::assertSame(['status' => 'learning_not_performed'], $result);
            self::assertSame(0, $pdo->deletes);
            self::assertTrue($pdo->rolledBack);
            self::assertFalse($pdo->committed);
        }

        public function testRspamdNoContentAfterHamReleaseDoesNotClaimLearningOrResend(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $GLOBALS['pdo'] = $pdo;
            $result = \quarantine_review_action(
                str_repeat('a', 64),
                'ham_release',
                static fn() => ['status' => 'sent'],
                static fn() => ['status' => 'not_performed']
            );

            self::assertSame(['status' => 'released_learning_not_performed'], $result);
            self::assertSame(1, $pdo->deletes);
            self::assertTrue($pdo->committed);
            self::assertFalse($pdo->rolledBack);
        }

        public function testSmtpFailurePreventsHamLearningAndKeepsQuarantine(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $GLOBALS['pdo'] = $pdo;
            $learnCalled = false;
            $result = \quarantine_review_action(
                str_repeat('a', 64),
                'ham_release',
                static fn() => ['status' => 'failed', 'code' => 'release_delivery_failed'],
                static function () use (&$learnCalled): array {
                    $learnCalled = true;
                    return ['status' => 'learned', 'fuzzy_warning' => false];
                }
            );

            self::assertSame(['status' => 'failed', 'code' => 'release_delivery_failed'], $result);
            self::assertFalse($learnCalled);
            self::assertSame(0, $pdo->deletes);
            self::assertTrue($pdo->rolledBack);
        }

        public function testAcceptedSmtpWithClassifierOutageDeletesWithoutClaimingHamTraining(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $GLOBALS['pdo'] = $pdo;
            $order = [];
            $result = \quarantine_review_action(
                str_repeat('a', 64),
                'ham_release',
                static function () use (&$order): array {
                    $order[] = 'smtp-data-250';
                    return ['status' => 'sent'];
                },
                static function () use (&$order): array {
                    $order[] = 'rspamd-failure';
                    return ['status' => 'failed', 'code' => 'learning_failed'];
                }
            );

            self::assertSame(['status' => 'released_learning_failed'], $result);
            self::assertSame(['smtp-data-250', 'rspamd-failure'], $order);
            self::assertSame(1, $pdo->deletes);
            self::assertTrue($pdo->committed);
        }

        public function testDeleteFailureAfterAcceptedSmtpIsExplicitlyNotRetryable(): void
        {
            $pdo = new QuarantineReviewFixturePdo();
            $pdo->deleteRows = 0;
            $pdo->item['action'] = 'add header';
            $GLOBALS['pdo'] = $pdo;
            $releaseCalls = 0;
            $result = \quarantine_review_action(
                str_repeat('a', 64),
                'copy_release',
                static function () use (&$releaseCalls): array {
                    $releaseCalls++;
                    return ['status' => 'sent'];
                },
                null
            );

            self::assertSame(['status' => 'failed', 'code' => 'delivered_not_deleted'], $result);
            self::assertTrue($pdo->rolledBack);
            $retry = \quarantine_review_action(
                str_repeat('a', 64),
                'copy_release',
                static function () use (&$releaseCalls): array {
                    $releaseCalls++;
                    return ['status' => 'sent'];
                },
                null
            );
            self::assertSame(['status' => 'failed', 'code' => 'already_delivered'], $retry);
            self::assertSame(1, $releaseCalls);
        }
    }
}
