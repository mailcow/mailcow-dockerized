<?php

// Record requests to the maildir garbage collector without contacting Docker or SOGo.
function docker($method, $container, $action, $fields)
{
    $GLOBALS['maildirCleanups'][] = $fields['maildir'];
    return '{"type":"success"}';
}

function update_sogo_static_view()
{
}
