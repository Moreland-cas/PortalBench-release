"""Paid model-preset smoke test; credentials stay in env or stdin, never reports.

Run from the repository root with the pbench interpreter. No game is required.
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from io import BytesIO
import json
import getpass
import os
from pathlib import Path
import sys
import time

from PIL import Image, ImageDraw

from pbench.harnesses.common.model_client import call_llm, classify_model_error
from pbench.harnesses.common.trace import record_model_calls
from pbench.experiments.composition import MODEL_PRESETS, load_component


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-stdin", action="store_true")
    parser.add_argument("--proxy", default="http://127.0.0.1:8888")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--model", help="Paper model alias from the individual model presets; default: all")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.key_stdin:
        print("Waiting for API key on stdin (not logged).", flush=True)
        key = (getpass.getpass("API key: ") if sys.stdin.isatty()
               else sys.stdin.readline()).strip()
    else:
        key = os.getenv("OPENAI_API_KEY", "")
    if not key:
        raise SystemExit("Missing API key")
    models = {alias: load_component("models", name)[0]["agent_model"] for alias, name in MODEL_PRESETS.items()}
    if args.model:
        if args.model not in models:
            parser.error(f"Unknown model alias: {args.model}")
        models = {args.model: models[args.model]}
    if args.repeat < 1 or args.workers < 1:
        parser.error("repeat and workers must be positive")
    image = Image.new("RGB", (256, 128), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((24, 32, 88, 96), fill="red")
    draw.ellipse((168, 32, 232, 96), fill="blue")
    buf = BytesIO()
    image.save(buf, format="PNG")
    image_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    expected = {"ok": True, "left_shape": "red square", "right_shape": "blue circle", "sum": 5}

    def probe(alias, settings, repetition):
        events, started = [], time.monotonic()
        result = {"alias": alias, "requested_model": settings["name"],
                  "repetition": repetition,
                  "settings": dict(settings), "passed": False}
        try:
            with record_model_calls(events.append):
                parsed = call_llm(
                    settings["name"], "Inspect the image. Return raw JSON only, without Markdown or code fences.",
                    'Return keys ok (true), left_shape (color and shape), right_shape '
                    '(color and shape), and sum (2+3). left_shape and right_shape MUST be '
                    'strings such as "green triangle", never objects. sum MUST be an integer. '
                    'Use lowercase English shape names. Do not wrap JSON in a Markdown code block.',
                    api_key=key, base_url=settings["base_url"], proxy_url=args.proxy,
                    reasoning_effort=settings["reasoning_effort"], temperature=settings["temperature"],
                    provider=settings["provider"], max_tokens=settings.get("max_tokens"), max_retries=0,
                    image_detail=settings.get("image_detail"),
                    prompt_cache=settings.get("prompt_cache"),
                    response_format=settings.get("response_format"),
                    output_schema={"type": "object", "properties": {
                        "ok": {"type": "boolean"}, "left_shape": {"type": "string"},
                        "right_shape": {"type": "string"}, "sum": {"type": "integer"}},
                        "required": list(expected), "additionalProperties": False},
                    top_p=settings.get("top_p"), top_k=settings.get("top_k"),
                    presence_penalty=settings.get("presence_penalty"),
                    user_images=[image_url])
            result["parsed"] = parsed
            result["passed"] = parsed == expected
        except Exception as exc:
            # Avoid exception strings: HTTP SDK errors can contain request details.
            result["error_type"] = type(exc).__name__
            result["error_category"] = getattr(exc, "category", classify_model_error(exc)[0])
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        # Model request contains the key-free full prompt/image; do not duplicate it.
        result["events"] = [e for e in events if e["type"] != "model_request"]
        result["request_attempts"] = sum(e["type"] == "model_request" for e in events)
        result["completed_returns"] = sum(e["type"] == "model_response" for e in events)
        result["transport_passed"] = result["completed_returns"] == 1
        result["json_passed"] = "parsed" in result
        return result

    report = {"tested_at": datetime.now(timezone.utc).isoformat(),
              "proxy": args.proxy, "task": "two-shape image + JSON + 2+3",
              "max_tokens_source": "model preset", "automatic_retries": 0,
              "repeat": args.repeat, "workers": args.workers, "results": []}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        tasks = {pool.submit(probe, alias, settings, repetition): alias
                 for repetition in range(1, args.repeat + 1) for alias, settings in models.items()}
        for task in as_completed(tasks):
            result = task.result()
            report["results"].append(result)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            responses = [e for e in result["events"] if e["type"] == "model_response"]
            response = responses[-1] if responses else {}
            print(json.dumps({"alias": result["alias"], "passed": result["passed"],
                              "repetition": result["repetition"],
                              "elapsed_seconds": result["elapsed_seconds"],
                              "error_category": result.get("error_category"),
                              "finish_reason": response.get("finish_reason"),
                              "usage": response.get("usage"),
                              "stream_progress": response.get("stream_progress")}), flush=True)
    print(f"Report saved: {args.output}", flush=True)
    return 0 if all(r["passed"] for r in report["results"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
