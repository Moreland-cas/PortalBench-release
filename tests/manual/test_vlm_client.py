"""Minimal OpenAI-compatible image perception test.

This script does not start or connect to Portal 2. It sends either a supplied
local image or a generated shapes image directly through Chat Completions.
"""

from __future__ import annotations

import argparse
import base64
import mimetypes
from pathlib import Path
import sys
import tempfile
import time


DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_PROXY_URL = None
DEFAULT_MODEL = "gpt-5.6-terra"
DEFAULT_PROMPT = (
    "Describe the visible shapes, their colors, and their left-to-right order."
)


def _create_test_image(path: Path) -> None:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (640, 360), color=(245, 245, 245))
    draw = ImageDraw.Draw(image)
    draw.rectangle((70, 90, 250, 270), fill=(220, 45, 45))
    draw.ellipse((390, 90, 570, 270), fill=(45, 90, 220))
    image.show()
    image.save(path)


def _image_data_url(path: Path) -> str:
    mime_type, _ = mimetypes.guess_type(path.name)
    mime_type = mime_type or "application/octet-stream"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _run_request(args, image_path: Path) -> None:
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
    print(f"image: {image_path}")
    print(f"prompt: {args.prompt}")

    try:
        start = time.perf_counter()
        completion = client.chat.completions.create(
            model=args.model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": args.prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": _image_data_url(image_path)},
                        },
                    ],
                },
            ],
        )
        elapsed = time.perf_counter() - start
    finally:
        client.close()

    print(f"response ({elapsed:.2f}s):")
    print(completion.choices[0].message.content)
    print("PASS")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one minimal OpenAI-compatible image perception request."
    )
    parser.add_argument("--key", required=True)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--proxy", default=DEFAULT_PROXY_URL)
    parser.add_argument("--image", default=None)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    args = parser.parse_args()

    try:
        if args.image is not None:
            image_path = Path(args.image).expanduser().resolve()
            if not image_path.is_file():
                raise FileNotFoundError(f"image not found: {image_path}")
            _run_request(args, image_path)
        else:
            with tempfile.TemporaryDirectory(prefix="pbench-vlm-smoke-") as tmp:
                image_path = Path(tmp) / "shapes.png"
                _create_test_image(image_path)
                print(f"generated test image: {image_path}")
                _run_request(args, image_path)
        return 0
    except Exception as exc:
        print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
