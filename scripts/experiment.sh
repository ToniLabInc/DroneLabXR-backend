#!/usr/bin/env bash
# Experiment runs and KPI reports (see docs/METRICS.md).
#
#   ./scripts/experiment.sh start pilot-day1-urllc --kind pilot --profile 5g-urllc --notes "room B, 6 learners"
#   ./scripts/experiment.sh status
#   ./scripts/experiment.sh stop
#   ./scripts/experiment.sh report --run pilot-day1-urllc
#   ./scripts/experiment.sh export video_samples --run pilot-day1-urllc > video.csv
. "$(dirname "$0")/lib.sh"
compose exec -T dlxr_api python -m app.experiment "$@"
