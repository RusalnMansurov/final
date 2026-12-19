import collections
import json
import os
import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
import httpx

base = os.getenv("API_URL", "http://localhost:8000")
token = os.environ["ADMIN_TOKEN"]
sender = os.environ["SENDER_ID"]
receiver = os.environ["RECEIVER_ID"]
count = int(os.getenv("REQUEST_COUNT", "50"))
workers = int(os.getenv("CONCURRENCY", "5"))
# If DURATION_SECONDS > 0 the load runs for that many seconds (used in the failure
# experiment so the workload covers the whole outage). Otherwise REQUEST_COUNT is used.
duration = float(os.getenv("DURATION_SECONDS", "0"))
timeline = os.getenv("PRINT_TIMELINE", "") != ""
headers = {"X-Admin-Token": token}

t0 = time.perf_counter()


def one_request(_):
    key = str(uuid.uuid4())
    started = time.perf_counter()
    try:
        response = httpx.post(f"{base}/transfers",
            json={"from_account": sender, "to_account": receiver, "amount": "1.00"},
            headers={**headers, "Idempotency-Key": key}, timeout=60)
        code = response.status_code
    except Exception as exc:  # report connection failures honestly
        code = type(exc).__name__
    ended = time.perf_counter()
    return code, (ended - started) * 1000, started - t0


def worker_loop(_):
    out = []
    while time.perf_counter() - t0 < duration:
        out.append(one_request(None))
    return out


with ThreadPoolExecutor(max_workers=workers) as pool:
    if duration > 0:
        results = [r for chunk in pool.map(worker_loop, range(workers)) for r in chunk]
        count = len(results)
    else:
        results = list(pool.map(one_request, range(count)))
elapsed = time.perf_counter() - t0

if timeline:
    # only slow (>1 s) or failed requests, with offset from workload start
    for code, ms, offset in sorted(results, key=lambda r: r[2]):
        if ms > 1000 or code not in (200, 201):
            print(f"TL t=+{offset:.1f}s latency={ms:.0f}ms status={code}")

latencies = sorted(r[1] for r in results)
errors = [r for r in results if r[0] not in (200, 201)]
p95_index = min(len(latencies) - 1, int(0.95 * len(latencies)))
print(json.dumps({"requests": count, "concurrency": workers, "seconds": round(elapsed, 2),
       "requests_per_second": round(count / elapsed, 2),
       "median_ms": round(statistics.median(latencies), 2),
       "p95_ms": round(latencies[p95_index], 2), "max_ms": round(latencies[-1], 2),
       "errors": len(errors),
       "status_codes": dict(collections.Counter(str(r[0]) for r in results))}))
