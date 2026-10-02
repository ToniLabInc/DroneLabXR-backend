<?php
// Container healthcheck: Apache answers the login page (200, or 303 to the canonical wwwroot).
$context = stream_context_create(['http' => ['follow_location' => 0, 'ignore_errors' => true, 'timeout' => 8]]);
@file_get_contents('http://127.0.0.1:' . getenv('APACHE_HTTP_PORT_NUMBER') . '/login/index.php', false, $context);
$status = $http_response_header[0] ?? '';
exit(preg_match('/ (200|303) /', $status) ? 0 : 1);
