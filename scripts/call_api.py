#!/usr/bin/env python3
"""Signed CLI for the Technocede agent services.

Every /v1 endpoint requires an HMAC signature, which makes curl awkward and
makes a mistyped signature look like an auth bug. Use this instead.

    export TECHNOCEDE_API_BASE=https://api.technocede.example
    export TECHNOCEDE_HMAC_SECRET=...

    scripts/call_api.py GET  /v1/collections/worklist --tenant mahlangu-civils
    scripts/call_api.py POST /v1/tenants --data '{"slug":"acme","name":"Acme"}'
    scripts/call_api.py POST /v1/compliance/briefing --tenant acme
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request


def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("method", choices=["GET", "POST", "PUT", "DELETE"])
    parser.add_argument("path", help="e.g. /v1/collections/worklist")
    parser.add_argument("--data", default=None, help="JSON request body")
    parser.add_argument("--data-file", default=None, help="File containing the JSON body")
    parser.add_argument("--tenant", default=os.environ.get("TECHNOCEDE_TENANT_ID"))
    parser.add_argument("--base", default=os.environ.get("TECHNOCEDE_API_BASE", "http://localhost:8000"))
    parser.add_argument("--secret", default=os.environ.get("TECHNOCEDE_HMAC_SECRET"))
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()

    if not args.secret:
        print("TECHNOCEDE_HMAC_SECRET is not set", file=sys.stderr)
        return 2

    if args.data_file:
        raw = open(args.data_file).read()
    else:
        raw = args.data if args.data is not None else "{}"

    # The signature covers the exact bytes sent. A GET carries no body, so it
    # signs the empty string — signing "{}" while sending nothing is the
    # mismatch that makes a correct secret look like an auth failure.
    if args.method == "GET":
        body = b""
    else:
        try:
            # Re-serialise so the bytes we sign are the bytes we send, whatever
            # whitespace came in on the command line.
            body = json.dumps(json.loads(raw), separators=(",", ":")).encode()
        except json.JSONDecodeError as exc:
            print(f"request body is not valid JSON: {exc}", file=sys.stderr)
            return 2

    timestamp = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-Technocede-Timestamp": timestamp,
        "X-Technocede-Signature": sign(args.secret, timestamp, body),
    }
    if args.tenant:
        headers["X-Tenant-Id"] = args.tenant

    request = urllib.request.Request(
        args.base.rstrip("/") + args.path,
        data=body or None,
        headers=headers,
        method=args.method,
    )

    try:
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            payload = response.read().decode()
            print(json.dumps(json.loads(payload), indent=2) if payload else "(no content)")
            return 0
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()
        print(f"HTTP {exc.code}", file=sys.stderr)
        try:
            print(json.dumps(json.loads(detail), indent=2), file=sys.stderr)
        except json.JSONDecodeError:
            print(detail, file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"could not reach {args.base}: {exc.reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
