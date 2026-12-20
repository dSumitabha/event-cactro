"""Orchestrates stepped k6 stress tests (50, 100, 200, 500, 1000 VUs),
verifies MongoDB correctness, cleans up synthetic test records per level,
and saves per-level raw metrics + JSON summaries without touching app code.
"""

from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time
import urllib.error
import urllib.request

from bson import ObjectId
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT = Path(__file__).resolve().parent.parent
LOADTESTS_DIR = ROOT / "loadtests"
STRESS_SCRIPT = LOADTESTS_DIR / "booking_stress.js"
K6_BIN = "/home/saikat/.local/bin/k6"
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:8000")
LEVELS = [int(x) for x in os.getenv("STRESS_LEVELS", "50,100,200,500,1000").split(",")]
SEATS = int(os.getenv("SEATS", "10"))
CUSTOMER_COUNT = int(os.getenv("CUSTOMER_COUNT", "10"))
REQ_TIMEOUT = os.getenv("REQ_TIMEOUT", "30s")
MAX_DURATION = os.getenv("MAX_DURATION", "120s")
COOLDOWN_SEC = int(os.getenv("COOLDOWN_SEC", "5"))


def check_health(timeout: float = 5.0) -> tuple[bool, int | None, str | None]:
    try:
        req = urllib.request.Request(f"{BASE_URL}/health", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200, resp.status, None
    except urllib.error.HTTPError as exc:
        return False, exc.code, str(exc)
    except Exception as exc:
        return False, None, str(exc)


def get_mongo_db():
    load_dotenv(ROOT / ".env")
    mongo_url = os.getenv("MONGO_URL", "").strip()
    db_name = os.getenv("DB_NAME", "event_cactro").strip()
    if not mongo_url:
        raise RuntimeError("MONGO_URL is missing in .env")
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=10000)
    return client, client[db_name]


def verify_and_cleanup_level(db, run_id: str, event_id: str | None) -> dict:
    email_regex = f"^k6-stress-{re.escape(run_id)}-"
    verification = {
        "event_found": False,
        "total_seats": None,
        "available_seats": None,
        "booking_docs_count": 0,
        "sum_booked_seats": 0,
        "unique_users_booked": 0,
        "duplicate_booking_users_count": 0,
        "oversold": False,
        "seat_mismatch": False,
        "cleanup": {"deleted_bookings": 0, "deleted_events": 0, "deleted_users": 0},
    }

    if event_id:
        ev_oid = ObjectId(event_id)
        ev = db["events"].find_one({"_id": ev_oid})
        bookings = list(db["bookings"].find({"event_id": event_id}))
        if ev:
            verification["event_found"] = True
            verification["total_seats"] = ev["total_seats"]
            verification["available_seats"] = ev["available_seats"]
            sum_seats = sum(int(b.get("seats", 0)) for b in bookings)
            user_counts = Counter(b["user_email"] for b in bookings)
            dups = {u: c for u, c in user_counts.items() if c > 1}

            verification["booking_docs_count"] = len(bookings)
            verification["sum_booked_seats"] = sum_seats
            verification["unique_users_booked"] = len(user_counts)
            verification["duplicate_booking_users_count"] = len(dups)
            verification["oversold"] = (
                ev["available_seats"] < 0 or sum_seats > ev["total_seats"]
            )
            verification["seat_mismatch"] = (
                ev["total_seats"] - ev["available_seats"] != sum_seats
            )

        # Clean up strictly this run's synthetic bookings & event
        del_bookings = db["bookings"].delete_many({"event_id": event_id})
        del_events = db["events"].delete_many({"_id": ev_oid})
        verification["cleanup"]["deleted_bookings"] = del_bookings.deleted_count
        verification["cleanup"]["deleted_events"] = del_events.deleted_count

    # Clean up strictly this run's synthetic manager + customer accounts
    del_users = db["users"].delete_many({"email": {"$regex": email_regex}})
    verification["cleanup"]["deleted_users"] = del_users.deleted_count
    return verification


def parse_metric(summary: dict, name: str, key: str, default=0):
    metric = summary.get("metrics", {}).get(name)
    if not metric:
        return default
    return metric.get(key, default)


def analyze_raw_booking_metrics(raw_path: Path) -> dict:
    statuses = Counter()
    error_codes = Counter()
    booking_durs = []
    booking_timestamps = []

    if not raw_path.exists():
        return {
            "status_counts": {},
            "error_codes": {},
            "booking_throughput_rps": 0.0,
            "booking_window_sec": 0.0,
            "booking_count_raw": 0,
        }

    with raw_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("type") != "Point":
                continue
            metric = rec.get("metric")
            data = rec.get("data", {})
            tags = data.get("tags", {})
            if tags.get("endpoint") != "booking":
                continue
            if metric == "http_reqs":
                status_str = str(tags.get("status", "unknown"))
                statuses[status_str] += 1
                if tags.get("error_code"):
                    error_codes[str(tags["error_code"])] += 1
                ts = data.get("time")
                if ts and status_str.isdigit() and int(status_str) >= 100:
                    booking_timestamps.append(ts)
            elif metric == "http_req_duration":
                booking_durs.append(float(data.get("value", 0.0)))

    window_sec = 0.0
    rps = 0.0
    total_bookings_reqs = sum(statuses.values())
    completed_http_reqs = sum(
        cnt for st, cnt in statuses.items() if st.isdigit() and int(st) >= 100
    )
    if len(booking_timestamps) >= 2:
        t0 = datetime.fromisoformat(min(booking_timestamps).replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(max(booking_timestamps).replace("Z", "+00:00"))
        window_sec = max((t1 - t0).total_seconds(), 0.001)
        rps = completed_http_reqs / window_sec

    return {
        "status_counts": dict(statuses),
        "error_codes": dict(error_codes),
        "booking_throughput_rps": round(rps, 2),
        "booking_window_sec": round(window_sec, 3),
        "booking_count_raw": total_bookings_reqs,
    }


def extract_meta(output_text: str, tag: str) -> dict | None:
    pattern = rf"\[{re.escape(tag)}\]\s+(\{{.*?\}})"
    matches = re.findall(pattern, output_text)
    if not matches:
        return None
    raw = matches[-1].replace('\\"', '"')
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def set_client_fd_limit():
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = min(8192, hard) if hard != resource.RLIM_INFINITY else 8192
    if soft < target:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))


def run_level(db, vus: int) -> dict:
    run_id = f"{vus}-{int(time.time())}"
    summary_path = LOADTESTS_DIR / f"stress_summary_{vus}.json"
    raw_path = LOADTESTS_DIR / f"stress_raw_{vus}.json"

    healthy_before, health_code, health_err = check_health()
    if not healthy_before:
        return {
            "vus": vus,
            "run_id": run_id,
            "skipped": True,
            "reason": f"Server unhealthy before stage (status={health_code}, error={health_err})",
        }

    env = os.environ.copy()
    env["K6_SUMMARY_TREND_STATS"] = "avg,min,med,max,p(90),p(95),p(99)"

    cmd = [
        K6_BIN,
        "run",
        "--summary-export",
        str(summary_path),
        "--out",
        f"json={raw_path}",
        "-e",
        f"BASE_URL={BASE_URL}",
        "-e",
        f"VUS={vus}",
        "-e",
        f"SEATS={SEATS}",
        "-e",
        f"CUSTOMER_COUNT={CUSTOMER_COUNT}",
        "-e",
        f"REQ_TIMEOUT={REQ_TIMEOUT}",
        "-e",
        f"MAX_DURATION={MAX_DURATION}",
        "-e",
        f"RUN_ID={run_id}",
        str(STRESS_SCRIPT),
    ]

    print(f"\n=== Running stress level: {vus} VUs (seats={SEATS}, customers={CUSTOMER_COUNT}) ===", flush=True)
    started_at = datetime.now(timezone.utc).isoformat()
    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        preexec_fn=set_client_fd_limit,
        timeout=300,
    )
    elapsed_sec = round(time.monotonic() - t0, 2)
    combined_out = (proc.stdout or "") + "\n" + (proc.stderr or "")

    setup_meta = extract_meta(combined_out, "setup-meta") or {}
    teardown_meta = extract_meta(combined_out, "teardown-meta") or {}
    event_id = setup_meta.get("event_id") or teardown_meta.get("event_id")

    summary = {}
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if "setup_data" in summary:
            # Strip JWT tokens emitted by k6's --summary-export before saving to repo
            summary.pop("setup_data", None)
            summary_path.write_text(json.dumps(summary, indent=4), encoding="utf-8")

    raw_analysis = analyze_raw_booking_metrics(raw_path)
    db_check = verify_and_cleanup_level(db, run_id, event_id)
    healthy_after, after_code, after_err = check_health()

    created = int(parse_metric(summary, "bookings_created", "count", 0))
    rejected_409 = int(parse_metric(summary, "bookings_rejected_full", "count", 0))
    http_429 = int(parse_metric(summary, "http_429", "count", 0))
    http_5xx = int(parse_metric(summary, "http_5xx", "count", 0))
    http_timeouts = int(parse_metric(summary, "http_timeouts", "count", 0))
    http_conn_errors = int(parse_metric(summary, "http_conn_errors", "count", 0))
    http_other_errors = int(parse_metric(summary, "http_other_errors", "count", 0))
    dropped_iters = int(parse_metric(summary, "dropped_iterations", "count", 0))
    completed_iters = int(parse_metric(summary, "iterations", "count", 0))
    overall_http_reqs = int(parse_metric(summary, "http_reqs", "count", 0))
    overall_rps = round(float(parse_metric(summary, "http_reqs", "rate", 0.0)), 2)

    booking_dur = summary.get("metrics", {}).get("booking_req_duration", {})
    race_duration_ms = teardown_meta.get("race_duration_ms")
    race_rps_from_teardown = (
        round((completed_iters / (race_duration_ms / 1000.0)), 2)
        if race_duration_ms and race_duration_ms > 0
        else 0.0
    )

    total_errors = http_429 + http_5xx + http_timeouts + http_conn_errors + http_other_errors
    result = {
        "vus": vus,
        "run_id": run_id,
        "event_id": event_id,
        "started_at": started_at,
        "wall_elapsed_sec": elapsed_sec,
        "k6_exit_code": proc.returncode,
        "summary_file": f"loadtests/{summary_path.name}",
        "raw_file": f"loadtests/{raw_path.name}",
        "seats": SEATS,
        "customer_count": CUSTOMER_COUNT,
        "bookings_created_201": created,
        "bookings_rejected_409": rejected_409,
        "http_429": http_429,
        "http_5xx": http_5xx,
        "http_timeouts": http_timeouts,
        "http_conn_errors": http_conn_errors,
        "http_other_errors": http_other_errors,
        "total_unexpected_errors": total_errors,
        "completed_iterations": completed_iters,
        "dropped_iterations": dropped_iters,
        "overall_http_reqs": overall_http_reqs,
        "overall_rps": overall_rps,
        "race_duration_ms": race_duration_ms,
        "booking_throughput_rps_teardown": race_rps_from_teardown,
        "booking_throughput_rps_raw": raw_analysis["booking_throughput_rps"],
        "booking_window_sec_raw": raw_analysis["booking_window_sec"],
        "booking_status_counts": raw_analysis["status_counts"],
        "booking_error_codes": raw_analysis["error_codes"],
        "booking_latency_ms": {
            "min": round(float(booking_dur.get("min", 0.0)), 2),
            "avg": round(float(booking_dur.get("avg", 0.0)), 2),
            "med": round(float(booking_dur.get("med", 0.0)), 2),
            "p90": round(float(booking_dur.get("p(90)", 0.0)), 2),
            "p95": round(float(booking_dur.get("p(95)", 0.0)), 2),
            "p99": round(float(booking_dur.get("p(99)", 0.0)), 2),
            "max": round(float(booking_dur.get("max", 0.0)), 2),
        },
        "db_verification": db_check,
        "server_healthy_after": healthy_after,
        "server_health_after_code": after_code,
        "server_health_after_error": after_err,
        "setup_error": None if setup_meta else (combined_out[-500:].strip() if proc.returncode != 0 else None),
    }

    print(
        f"  -> exit={proc.returncode} | 201={created} 409={rejected_409} err={total_errors} "
        f"(429={http_429} 5xx={http_5xx} to={http_timeouts} conn={http_conn_errors}) "
        f"| drop={dropped_iters} | p95={result['booking_latency_ms']['p95']}ms "
        f"p99={result['booking_latency_ms']['p99']}ms "
        f"| rps={result['booking_throughput_rps_raw']} "
        f"| oversold={db_check['oversold']} dups={db_check['duplicate_booking_users_count']} "
        f"| cleanup={db_check['cleanup']}",
        flush=True,
    )
    return result


def main():
    client, db = get_mongo_db()
    results = []
    try:
        for idx, vus in enumerate(LEVELS):
            res = run_level(db, vus)
            results.append(res)
            if idx < len(LEVELS) - 1:
                time.sleep(COOLDOWN_SEC)
    finally:
        client.close()

    # Determine breaking point and maximum stable concurrency
    stable_levels = []
    breaking_point = None
    for r in results:
        if r.get("skipped"):
            if breaking_point is None:
                breaking_point = {"vus": r["vus"], "reason": r["reason"]}
            continue
        is_stable = (
            r["total_unexpected_errors"] == 0
            and r["dropped_iterations"] == 0
            and r["completed_iterations"] == r["vus"]
            and r["bookings_created_201"] == r["seats"]
            and r["bookings_rejected_409"] == max(r["vus"] - r["seats"], 0)
            and not r["db_verification"]["oversold"]
            and not r["db_verification"]["seat_mismatch"]
            and r["server_healthy_after"]
        )
        if is_stable and breaking_point is None:
            stable_levels.append(r["vus"])
        elif not is_stable and breaking_point is None:
            reasons = []
            if r["http_timeouts"] > 0:
                reasons.append(f"{r['http_timeouts']} timeouts")
            if r["http_conn_errors"] > 0:
                reasons.append(f"{r['http_conn_errors']} connection errors")
            if r["http_5xx"] > 0:
                reasons.append(f"{r['http_5xx']} HTTP 5xx")
            if r["http_429"] > 0:
                reasons.append(f"{r['http_429']} HTTP 429")
            if r["http_other_errors"] > 0:
                reasons.append(f"{r['http_other_errors']} other HTTP errors")
            if r["dropped_iterations"] > 0:
                reasons.append(f"{r['dropped_iterations']} dropped iterations")
            if r["db_verification"]["oversold"]:
                reasons.append("OVERSOLD")
            if r["db_verification"]["seat_mismatch"]:
                reasons.append("seat count mismatch")
            if not r["server_healthy_after"]:
                reasons.append("server unhealthy after stage")
            if not reasons and r["setup_error"]:
                reasons.append("setup failed")
            if not reasons:
                reasons.append("booking count mismatch")
            breaking_point = {"vus": r["vus"], "reasons": reasons}

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE_URL,
        "levels": LEVELS,
        "seats_per_level": SEATS,
        "customers_per_level": CUSTOMER_COUNT,
        "req_timeout": REQ_TIMEOUT,
        "max_duration": MAX_DURATION,
        "max_stable_concurrency_vus": max(stable_levels) if stable_levels else 0,
        "breaking_point": breaking_point,
        "results": results,
    }
    out_path = LOADTESTS_DIR / "stress_suite_results.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"\nSaved suite results to {out_path}", flush=True)
    print(f"Max stable concurrency: {payload['max_stable_concurrency_vus']} VUs", flush=True)
    print(f"Breaking point: {payload['breaking_point']}", flush=True)


if __name__ == "__main__":
    main()
