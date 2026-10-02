#!/usr/bin/env bash
# End-to-end test of the running stack, acting like the headset and the professor
# (Moodle LTI launch, game login, telemetry, WHIP/WHEP video, chat, xAPI, grades, KPIs).
# Everything it creates is flagged synthetic and excluded from KPI reports; its
# sessions are deleted at the end (keep them with --keep). The test grade of
# SEED_STUDENT_1 stays in the Moodle gradebook.
#
# Usage: ./scripts/smoke-test.sh [--keep] [seconds-of-gameplay]
. "$(dirname "$0")/lib.sh"
load_env

KEEP=0
SECONDS_OF_PLAY=20
for arg in "$@"; do
    case "$arg" in
        --keep) KEEP=1 ;;
        ''|*[!0-9]*) die "usage: $0 [--keep] [seconds-of-gameplay]" ;;
        *) SECONDS_OF_PLAY="$arg" ;;
    esac
done

compose --profile test build smoke_test >/dev/null
compose --profile test run --rm -e SMOKE_TEST_KEEP="$KEEP" -e SMOKE_TEST_SECONDS="$SECONDS_OF_PLAY" smoke_test
