"""Repeatable synthetic concurrency & load test for U-CERT (10, 50, 100, 500 requests)."""

from __future__ import annotations

import argparse
import statistics
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(int(len(sorted_vals) * pct), len(sorted_vals) - 1)
    return sorted_vals[idx]


def run_level(base_url: str, total_requests: int, concurrency: int) -> dict:
    url = f"{base_url.rstrip('/')}/api/health/"

    def _hit(_i: int) -> tuple[int, float]:
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                resp.read()
                return resp.status, (time.perf_counter() - t0) * 1000.0
        except urllib.error.HTTPError as e:
            return e.code, (time.perf_counter() - t0) * 1000.0
        except Exception:
            return 0, (time.perf_counter() - t0) * 1000.0

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(_hit, range(total_requests)))
    elapsed = time.perf_counter() - t_start

    latencies = sorted(lat for _, lat in results)
    errors = sum(1 for code, _ in results if code < 200 or code >= 400)
    return {
        "requests": total_requests,
        "concurrency": concurrency,
        "elapsed_s": round(elapsed, 3),
        "rps": round(total_requests / elapsed, 1) if elapsed else 0.0,
        "errors": errors,
        "error_rate_pct": round((errors / total_requests) * 100.0, 2),
        "median_ms": round(statistics.median(latencies), 2),
        "p95_ms": round(_percentile(latencies, 0.95), 2),
        "p99_ms": round(_percentile(latencies, 0.99), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run synthetic concurrency load tests against U-CERT.")
    parser.add_argument("--url", default="http://127.0.0.1:8019")
    args = parser.parse_args()

    for total, conc in [(10, 5), (50, 15), (100, 25), (500, 50)]:
        res = run_level(args.url, total, conc)
        print(
            f"n={res['requests']:>3} conc={res['concurrency']:>2} | "
            f"rps={res['rps']:>6} | median={res['median_ms']:>6}ms | "
            f"p95={res['p95_ms']:>6}ms | p99={res['p99_ms']:>6}ms | "
            f"err={res['errors']} ({res['error_rate_pct']}%)"
        )


if __name__ == "__main__":
    main()
