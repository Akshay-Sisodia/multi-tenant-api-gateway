"""
Load test: 5000 concurrent requests to the API gateway.
Measures throughput, latency (min/max/avg/p50/p95/p99), and error rates.
"""

import asyncio
import json
import statistics
import sys
import time
from typing import Any

import httpx

TARGET = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
CONCURRENCY = int(sys.argv[2]) if len(sys.argv) > 2 else 5000
ENDPOINT = f"{TARGET}/v1/test/completions"
HEALTH_ENDPOINT = f"{TARGET}/health"

# Generate a valid JWT for testing
# Using the same secret as the application
import jwt

JWT_SECRET = "dev-secret-change-in-prod"


def make_token(tenant_id: str, user_id: str) -> str:
    return jwt.encode(
        {
            "sub": user_id,
            "tenant_id": tenant_id,
            "exp": int(time.time()) + 3600,
            "iat": int(time.time()),
            "iss": "multi-tenant-api-gateway",
        },
        JWT_SECRET,
        algorithm="HS256",
    )


TOKEN = make_token("load-test-tenant", "load-test-user")

PAYLOAD = {
    "model": "gpt-4",
    "messages": [{"role": "user", "content": "What is the capital of France?"}],
    "stream": False,
    "temperature": 0.7,
    "max_tokens": 100,
}

HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Content-Type": "application/json",
}


async def send_request(client: httpx.AsyncClient, request_id: int) -> dict[str, Any]:
    start = time.monotonic()
    try:
        response = await client.post(ENDPOINT, json=PAYLOAD, headers=HEADERS)
        elapsed = time.monotonic() - start
        return {
            "id": request_id,
            "status": response.status_code,
            "latency_ms": round(elapsed * 1000, 2),
            "error": None,
            "body_preview": response.text[:100] if response.status_code != 200 else "",
        }
    except Exception as e:
        elapsed = time.monotonic() - start
        return {
            "id": request_id,
            "status": 0,
            "latency_ms": round(elapsed * 1000, 2),
            "error": str(e),
            "body_preview": "",
        }


async def run_load_test() -> None:
    print(f"\n{'='*60}")
    print(f"LOAD TEST: {CONCURRENCY} concurrent requests")
    print(f"Target: {ENDPOINT}")
    print(f"{'='*60}\n")

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(30.0),
        limits=httpx.Limits(
            max_connections=CONCURRENCY,
            max_keepalive_connections=min(CONCURRENCY, 100),
        ),
    ) as client:
        # Warmup check
        try:
            r = await client.get(HEALTH_ENDPOINT)
            print(f"[Warmup] Health check: {r.status_code} - {r.json()}\n")
        except Exception as e:
            print(f"[Warmup] FAILED: {e}")
            print(f"Make sure the server is running on {TARGET}")
            return

        # Create all tasks
        tasks = [send_request(client, i) for i in range(CONCURRENCY)]

        start_batch = time.monotonic()
        results = await asyncio.gather(*tasks)
        total_time = time.monotonic() - start_batch

    # Analyze results
    latencies = [r["latency_ms"] for r in results]
    statuses = [r["status"] for r in results]
    errors = [r for r in results if r["error"]]

    success = sum(1 for s in statuses if 200 <= s < 300)
    failed = sum(1 for s in statuses if s >= 400 or s == 0)
    error_free = sum(1 for s in statuses if 200 <= s < 500)
    throughput = CONCURRENCY / total_time

    sorted_lat = sorted(latencies)
    n = len(sorted_lat)

    print(f"{'='*60}")
    print(f"  RESULTS")
    print(f"{'='*60}")
    print(f"  Total requests:     {CONCURRENCY}")
    print(f"  Total time:         {total_time:.2f}s")
    print(f"  Throughput:         {throughput:.0f} req/s")
    print(f"  Success (2xx):      {success}")
    print(f"  Client err (4xx):   {sum(1 for s in statuses if 400 <= s < 500)}")
    print(f"  Server err (5xx):   {sum(1 for s in statuses if 500 <= s < 600)}")
    print(f"  Connection err:     {len(errors)}")
    print(f"")
    print(f"  LATENCY (ms)")
    print(f"  {'-'*40}")
    print(f"  Min:                {sorted_lat[0]:.2f}")
    print(f"  Max:                {sorted_lat[-1]:.2f}")
    print(f"  Avg:                {statistics.mean(sorted_lat):.2f}")
    print(f"  Median (P50):       {sorted_lat[n // 2]:.2f}")
    print(f"  P75:                {sorted_lat[int(n * 0.75)]:.2f}")
    print(f"  P90:                {sorted_lat[int(n * 0.90)]:.2f}")
    print(f"  P95:                {sorted_lat[int(n * 0.95)]:.2f}")
    print(f"  P99:                {sorted_lat[int(n * 0.99)]:.2f}")
    print(f"{'='*60}\n")

    if errors:
        print(f"  Errors ({len(errors)}):")
        for e in errors[:5]:
            print(f"    - [{e['id']}] {e['error']}")
        if len(errors) > 5:
            print(f"    ... and {len(errors) - 5} more")

    # Save raw results to file
    with open("load_test_results.json", "w") as f:
        json.dump(
            {
                "config": {
                    "target": TARGET,
                    "concurrency": CONCURRENCY,
                    "endpoint": ENDPOINT,
                },
                "summary": {
                    "total_requests": CONCURRENCY,
                    "total_time_sec": round(total_time, 2),
                    "throughput_req_per_sec": round(throughput, 1),
                    "success_2xx": success,
                    "failed": failed,
                    "connection_errors": len(errors),
                    "latency_ms": {
                        "min": sorted_lat[0],
                        "max": sorted_lat[-1],
                        "avg": round(statistics.mean(sorted_lat), 2),
                        "p50": sorted_lat[n // 2],
                        "p75": sorted_lat[int(n * 0.75)],
                        "p90": sorted_lat[int(n * 0.90)],
                        "p95": sorted_lat[int(n * 0.95)],
                        "p99": sorted_lat[int(n * 0.99)],
                    },
                },
                "errors": [e for e in errors[:20]],
            },
            f,
            indent=2,
        )
        print(f"\n  Raw results saved to load_test_results.json")


if __name__ == "__main__":
    asyncio.run(run_load_test())

