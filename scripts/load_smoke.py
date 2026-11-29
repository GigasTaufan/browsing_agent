"""Smoke beban manual untuk API; tidak dijalankan di CI karena memakai LLM berbayar."""

from __future__ import annotations

import argparse
import math
import statistics
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx


def percentile(values: list[float], percentage: int) -> float | None:
    """Percentile nearest-rank dari nilai detik."""
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentage / 100 * len(ordered)) - 1)
    return ordered[index]


def summarize(latencies: list[float], statuses: list[int]) -> dict[str, Any]:
    return {
        "requests": len(latencies),
        "status_counts": dict(sorted(Counter(statuses).items())),
        "latency_median": statistics.median(latencies) if latencies else None,
        "latency_p95": percentile(latencies, 95),
        "latency_max": max(latencies) if latencies else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke beban API (memakai inference berbayar).")
    parser.add_argument("--url", default="http://localhost:8080/api/v1/ask")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--question", default="Apa itu HTTP/3?")
    parser.add_argument("--requests", type=int, default=8)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=200.0)
    args = parser.parse_args(argv)
    if args.requests <= 0 or args.concurrency <= 0:
        parser.error("--requests dan --concurrency harus > 0")

    latencies: list[float] = []
    statuses: list[int] = []
    lock = threading.Lock()

    with httpx.Client(timeout=args.timeout) as client:

        def request_once() -> None:
            started = time.perf_counter()
            try:
                response = client.post(
                    args.url,
                    headers={"Authorization": f"Bearer {args.api_key}"},
                    json={"question": args.question},
                )
                status = response.status_code
            except httpx.HTTPError:
                status = 0
            elapsed = time.perf_counter() - started
            with lock:
                latencies.append(elapsed)
                statuses.append(status)

        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            list(pool.map(lambda _: request_once(), range(args.requests)))

    result = summarize(latencies, statuses)
    print(f"URL: {args.url}")
    print(f"Concurrency: {args.concurrency}; requests: {result['requests']}")
    print(f"Status: {result['status_counts']}")
    for key in ("latency_median", "latency_p95", "latency_max"):
        value = result[key]
        print(f"{key}: {value:.3f}s" if value is not None else f"{key}: —")
    return 1 if any(status >= 500 or status == 0 for status in statuses) else 0


if __name__ == "__main__":
    raise SystemExit(main())
