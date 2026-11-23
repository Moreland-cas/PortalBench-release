"""Minimal OpenAI-compatible Chat Completions connectivity test.

This intentionally bypasses PortalBench's VLM helpers so endpoint, credential,
model, and SDK issues can be diagnosed independently.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_PROXY_URL = None
DEFAULT_MODEL = "gpt-5.6-terra"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one minimal OpenAI-compatible text request."
    )
    parser.add_argument("--key", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--proxy", default=DEFAULT_PROXY_URL)
    parser.add_argument("--prompt", default="Tell me a joke.")
    args = parser.parse_args()

    try:
        import httpx
        from openai import OpenAI

        http_client = httpx.Client(
            proxy=args.proxy,
            timeout=httpx.Timeout(120.0),
        )
        client = OpenAI(
            api_key=args.key,
            base_url=args.base_url,
            http_client=http_client,
        )
        print(f"base_url: {args.base_url}")
        print(f"proxy: {args.proxy}")
        print(f"model: {args.model}")
        print(f"prompt: {args.prompt}")

        try:
            start = time.perf_counter()
            completion = client.chat.completions.create(
                model=args.model,
                messages=[
                    {
                        "role": "user",
                        "content": args.prompt,
                    },
                ],
            )
            elapsed = time.perf_counter() - start
        finally:
            client.close()

        content = completion.choices[0].message.content
        print(f"response ({elapsed:.2f}s):")
        print(content)
        print("PASS")
        return 0
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
