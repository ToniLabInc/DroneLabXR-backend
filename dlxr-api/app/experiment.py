"""Operator CLI for experiment runs and KPI reports (runs inside the API container).

    ./scripts/experiment.sh start <name> --kind pilot|test --profile <network profile> [--notes TEXT]
    ./scripts/experiment.sh stop [<name>]
    ./scripts/experiment.sh status
    ./scripts/experiment.sh list
    ./scripts/experiment.sh report [--run NAME] [--from ISO] [--to ISO] [--include-tests]
    ./scripts/experiment.sh export sessions|network_probes|video_samples|telemetry|xapi|sus [--run NAME] [--real-emails] > file.csv
"""

import argparse
import os
import sys

import httpx

BASE = f"http://127.0.0.1:{os.environ['API_INTERNAL_PORT']}"
HEADERS = {"X-Admin-Token": os.environ["ADMIN_API_TOKEN"]}


def call(method: str, path: str, **kwargs) -> httpx.Response:
    response = httpx.request(method, f"{BASE}{path}", headers=HEADERS, timeout=120, **kwargs)
    if response.status_code >= 400:
        detail = response.json().get("detail") if "json" in response.headers.get("content-type", "") else response.text
        sys.exit(f"error: {detail}")
    return response


def fmt(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def show_run(run: dict | None) -> None:
    if not run:
        print("No active run. Sessions started now are not tagged with a run.")
        return
    state = f"ended {run['ended_at']}" if run["ended_at"] else "ACTIVE"
    print(f"{run['name']}  kind={run['kind']}  profile={run['network_profile']}  started={run['started_at']}  {state}")
    if run.get("notes"):
        print(f"  notes: {run['notes']}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="experiment.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="start a run (new sessions are tagged with it)")
    start.add_argument("name")
    start.add_argument("--kind", choices=["pilot", "test"], required=True)
    start.add_argument("--profile", required=True, help="network profile, e.g. wifi-baseline, 5g-embb, 5g-urllc")
    start.add_argument("--notes")
    stop = sub.add_parser("stop", help="stop a run (default: the active one)")
    stop.add_argument("name", nargs="?")
    sub.add_parser("status", help="show the active run")
    sub.add_parser("list", help="list all runs")
    report = sub.add_parser("report", help="KPI report with sample counts")
    report.add_argument("--run")
    report.add_argument("--from", dest="from_")
    report.add_argument("--to")
    report.add_argument("--include-tests", action="store_true", help="include synthetic test sessions")
    export = sub.add_parser("export", help="raw data as CSV on stdout")
    export.add_argument("kind", choices=["sessions", "network_probes", "video_samples", "telemetry", "xapi", "sus"])
    export.add_argument("--run")
    export.add_argument("--from", dest="from_")
    export.add_argument("--to")
    export.add_argument("--include-tests", action="store_true")
    export.add_argument("--real-emails", action="store_true", help="do not pseudonymize learners")
    args = parser.parse_args()

    if args.command == "start":
        run = call("POST", "/api/runs", json={"name": args.name, "kind": args.kind,
                                               "network_profile": args.profile, "notes": args.notes}).json()
        print("Run started:")
        show_run(run)
    elif args.command == "stop":
        name = args.name or (call("GET", "/api/runs/active").json() or {}).get("name")
        if not name:
            sys.exit("error: no active run")
        print("Run stopped:")
        show_run(call("POST", f"/api/runs/{name}/stop").json())
    elif args.command == "status":
        show_run(call("GET", "/api/runs/active").json())
    elif args.command == "list":
        for run in call("GET", "/api/runs").json():
            show_run(run)
    elif args.command == "report":
        params = {"include_synthetic": str(args.include_tests).lower()}
        for key, value in (("run", args.run), ("from", args.from_), ("to", args.to)):
            if value:
                params[key] = value
        data = call("GET", "/api/reports/kpis", params=params).json()
        scope = data["scope"]
        print(f"KPI report  run={scope['run'] or 'all'}  from={scope['from']}  to={scope['to']}  "
              f"test data={'included' if scope['include_synthetic'] else 'excluded'}")
        print(f"{'KPI':6}{'metric':72}{'measured':>10} {'unit':7}{'n':>7} {'target':>8}  status")
        for row in data["kpis"]:
            status = "" if row["target"] is None else ("no data" if row["target_met"] is None
                                                       else ("met" if row["target_met"] else "NOT met"))
            target = "" if row["target"] is None else f"{row['comparator']}{fmt(row['target'])}"
            print(f"{row['kpi_id']:6}{row['metric'][:71]:72}{fmt(row['measured']):>10} {row['unit']:7}"
                  f"{row['samples']:>7} {target:>8}  {status}")
    elif args.command == "export":
        params = {"include_synthetic": str(args.include_tests).lower(), "pseudonymize": str(not args.real_emails).lower()}
        for key, value in (("run", args.run), ("from", args.from_), ("to", args.to)):
            if value:
                params[key] = value
        with httpx.stream("GET", f"{BASE}/api/reports/{args.kind}.csv", headers=HEADERS, params=params, timeout=None) as response:
            if response.status_code >= 400:
                sys.exit(f"error: HTTP {response.status_code}")
            for chunk in response.iter_text():
                sys.stdout.write(chunk)


if __name__ == "__main__":
    main()
