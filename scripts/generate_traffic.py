import argparse
import json
import time
from collections import Counter
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_URL = "http://127.0.0.1:8000"


def send_request(request: Request) -> tuple[int, float]:
    started = time.perf_counter()
    try:
        with urlopen(request, timeout=10) as response:
            status = response.status
    except HTTPError as error:
        status = error.code
        error.close()

    return status, time.perf_counter() - started


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate traffic for the local demo shop.")
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--delay", type=float, default=0.5, help="Seconds between rounds")
    args = parser.parse_args()
    if args.rounds < 1 or args.delay < 0:
        parser.error("--rounds must be at least 1 and --delay must be nonnegative")

    requests = [
        Request(f"{BASE_URL}/products", method="GET"),
        Request(
            f"{BASE_URL}/checkout",
            data=json.dumps({"items": [1]}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        ),
    ]
    counts: Counter[tuple[str, int]] = Counter()

    for round_number in range(args.rounds):
        for request in requests:
            try:
                status, duration = send_request(request)
            except (URLError, TimeoutError) as error:
                raise SystemExit(f"Request failed. Check the local demo app. {error}") from error

            route = f"{request.method} {request.selector}"
            counts[route, status] += 1
            print(f"{route} -> {status} ({duration:.2f}s)")

        if round_number + 1 < args.rounds:
            time.sleep(args.delay)

    print("\nSummary")
    for (route, status), count in sorted(counts.items()):
        print(f"{route} -> {status}: {count}")


if __name__ == "__main__":
    main()