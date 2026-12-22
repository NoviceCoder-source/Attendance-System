#!/usr/bin/env python
"""Basic concurrent load test using only the Python standard library.

Simulates N students who log in, open their dashboard, check in remotely to a
session that is currently open (the demo data includes one) and reload the
dashboard, plus a few admins opening dashboards and reports at the same time.

Usage (against a server seeded with `python manage.py seed_demo`):

    # relax the per-IP login limits on the server under test, because every
    # simulated user comes from the same machine/IP:
    #   LOGIN_RATE_LIMIT=10000/m THROTTLE_AUTH=10000/min THROTTLE_ATTENDANCE=10000/min
    python scripts/load_test.py --base http://127.0.0.1:8000 --users 60

Targets from the specification: login < 2 s, check-in < 2 s, dashboard < 3 s,
batch report < 3 s.
"""
import argparse
import http.cookiejar
import json
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

TARGETS = {"login": 2.0, "check_in": 2.0, "student_dashboard": 3.0, "admin_dashboard": 3.0, "report": 3.0}
results = defaultdict(list)
errors = defaultdict(int)
error_codes = defaultdict(lambda: defaultdict(int))
lock = threading.Lock()


def record(step, seconds, ok=True, status=None):
    with lock:
        results[step].append(seconds)
        if not ok:
            errors[step] += 1
            error_codes[step][status] += 1


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def csrf(self):
        return next((c.value for c in self.jar if c.name == "csrftoken"), "")

    def request(self, path, data=None, json_body=None, headers=None):
        headers = dict(headers or {})
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode()
            headers["Content-Type"] = "application/json"
        elif data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if body is not None:
            headers.setdefault("X-CSRFToken", self.csrf())
            headers.setdefault("Referer", self.base + "/")
        req = urllib.request.Request(self.base + path, data=body, headers=headers)
        start = time.perf_counter()
        try:
            with self.opener.open(req, timeout=30) as res:
                content = res.read()
                return res.status, content, time.perf_counter() - start
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), time.perf_counter() - start
        except (urllib.error.URLError, OSError) as exc:  # refused/reset connections count as failures
            return 0, str(exc).encode(), time.perf_counter() - start

    def login(self, tenant, username, password):
        self.request(f"/login/?t={tenant}")
        status, _, elapsed = self.request("/login/", data={"username": username, "password": password})
        ok = status in (200, 302) and any(c.name == "sessionid" for c in self.jar)
        record("login", elapsed, ok, status)
        return ok


def student_flow(args, code, delay=0.0):
    time.sleep(delay)
    c = Client(args.base)
    if not c.login(args.tenant, code, args.password):
        return
    status, _, elapsed = c.request("/attendance/my/")
    record("student_dashboard", elapsed, status == 200)
    # The JSON API accepts the same session cookie (plus CSRF header), exactly like the web UI.
    status, body, _ = c.request("/api/v1/student/sessions/")
    sessions = [s for s in json.loads(body) if s["state"] == "open" and s["remote_token"]] if status == 200 else []
    if sessions:
        status, body, elapsed = c.request("/api/v1/attendance/remote/check-in/",
                                          json_body={"token": sessions[0]["remote_token"], "device_id": f"load-{code}"})
        duplicate = status == 400 and b"duplicate" in body
        record("check_in", elapsed, status == 200 or duplicate)
    status, _, elapsed = c.request("/attendance/my/")
    record("student_dashboard", elapsed, status == 200)


def admin_flow(args):
    c = Client(args.base)
    if not c.login(args.tenant, f"{args.tenant}-admin", args.password):
        return
    for path, step in [("/dashboard/", "admin_dashboard"), ("/reports/?period=monthly", "report"),
                       ("/reports/students/?period=monthly", "report")]:
        status, _, elapsed = c.request(path)
        record(step, elapsed, status == 200)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--base", default="http://127.0.0.1:8000")
    p.add_argument("--tenant", default="bignalytics")
    p.add_argument("--password", default="Demo@12345")
    p.add_argument("--users", type=int, default=60)
    p.add_argument("--admins", type=int, default=3)
    p.add_argument("--ramp", type=float, default=3.0, help="Seconds over which users start (0 = all at once).")
    p.add_argument("--codes", default="DA101-DA118,AI101-AI112,GEN101-GEN106",
                   help="Student ID ranges to use (cycled if fewer than --users).")
    args = p.parse_args()

    codes = []
    for part in args.codes.split(","):
        first, _, last = part.partition("-")
        prefix = first.rstrip("0123456789")
        for n in range(int(first[len(prefix):]), int((last or first)[len(prefix):]) + 1):
            codes.append(f"{prefix}{n}")
    users = [codes[i % len(codes)] for i in range(args.users)]

    print(f"Running {args.users} students + {args.admins} admins against {args.base} ...")
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.users + args.admins) as pool:
        futures = [pool.submit(student_flow, args, code, args.ramp * i / max(1, len(users))) for i, code in enumerate(users)]
        futures += [pool.submit(admin_flow, args) for _ in range(args.admins)]
        for fut in futures:
            fut.result()
    total = time.perf_counter() - started

    print(f"\nFinished in {total:.1f}s\n")
    print(f"{'step':<20}{'n':>5}{'err':>5}{'p50':>8}{'p95':>8}{'max':>8}{'target':>8}  result")
    failed = False
    if not results:
        print("No requests completed – is the server running?")
        raise SystemExit(1)
    for step, values in sorted(results.items()):
        values = sorted(values)
        p50 = statistics.median(values)
        p95 = values[min(len(values) - 1, int(len(values) * 0.95))]
        target = TARGETS.get(step)
        ok = target is None or (p95 <= target and errors[step] == 0)
        failed |= not ok
        print(f"{step:<20}{len(values):>5}{errors[step]:>5}{p50:>8.2f}{p95:>8.2f}{values[-1]:>8.2f}{(target or 0):>8.1f}  {'PASS' if ok else 'FAIL'}")
    for step, codes in error_codes.items():
        print(f"  {step} errors by HTTP status (0 = connection refused/reset): {dict(codes)}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
