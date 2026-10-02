<?php
// Pins $CFG->wwwroot in config.php to DLXR_MOODLE_WWWROOT (run as root by
// entrypoint.sh, because config.php belongs to root). Bitnami's default
// wwwroot follows the request's Host header; a fixed value keeps the LTI
// issuer stable and redirects any other host name to the canonical URL.
$wwwroot = getenv('DLXR_MOODLE_WWWROOT');
if ($wwwroot === false || $wwwroot === '') {
    fwrite(STDERR, "[pin-wwwroot.php] missing environment variable DLXR_MOODLE_WWWROOT\n");
    exit(1);
}
$wwwroot = rtrim($wwwroot, '/');
$configfile = '/opt/bitnami/moodle/config.php';
$source = file_get_contents($configfile);
if ($source === false) {
    fwrite(STDERR, "[pin-wwwroot.php] cannot read $configfile\n");
    exit(1);
}
$marker = '// DLXR-MANAGED wwwroot';
$include = "require_once(__DIR__ . '/lib/setup.php');";
$source = preg_replace('/^.*' . preg_quote($marker, '/') . '\R/m', '', $source);
$source = str_replace($include, '$CFG->wwwroot = ' . var_export($wwwroot, true) . "; $marker\n$include", $source, $count);
if ($count !== 1) {
    fwrite(STDERR, "[pin-wwwroot.php] could not find \"$include\" in $configfile\n");
    exit(1);
}
file_put_contents($configfile, $source);
fwrite(STDOUT, "[pin-wwwroot.php] wwwroot pinned to $wwwroot\n");
