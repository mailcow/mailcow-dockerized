<?php
// This suite only connects to ASCII localhost; production php-fpm supplies intl.
if (!function_exists('idn_to_ascii')) {
    define('INTL_IDNA_VARIANT_UTS46', 1);
    function idn_to_ascii($host, $flags = 0, $variant = 1) { return $host; }
}
require __DIR__ . '/../../data/web/inc/functions.inc.php';
set_error_handler(function ($severity, $message) {
    if (error_reporting() & $severity) {
        throw new ErrorException($message, 0, $severity);
    }
    return false;
});
echo generate_tlsa_digest('localhost', (int)$argv[1], (int)$argv[2]);
