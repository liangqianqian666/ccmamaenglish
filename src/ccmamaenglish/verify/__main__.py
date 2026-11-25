"""CLI: ``cc-verify [CHECK ...]`` or ``python -m ccmamaenglish.verify``."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from ..config import MissingEnvError
from . import checks

CHECK_NAMES = ("livekit", "asr", "llm", "tts", "vad")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cc-verify",
        description="Run one minimal live call against each external dependency.",
    )
    parser.add_argument(
        "checks",
        nargs="*",
        metavar="CHECK",
        help=f"checks to run (default: all): {' '.join(CHECK_NAMES)}",
    )
    parser.add_argument(
        "--audio",
        type=Path,
        default=None,
        help="16 kHz mono WAV for the asr check (default: generated English sample)",
    )
    parser.add_argument(
        "--asr-language",
        default=None,
        help="Paraformer language hint for the asr check (default: $ASR_LANGUAGE or en)",
    )
    return parser


def _runners(
    args: argparse.Namespace,
) -> dict[str, Callable[[], Coroutine[Any, Any, str]]]:
    return {
        "livekit": checks.check_livekit,
        "asr": lambda: checks.check_asr(
            audio=args.audio, language=args.asr_language
        ),
        "llm": checks.check_llm,
        "tts": checks.check_tts,
        "vad": checks.check_vad,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    unknown = [name for name in args.checks if name not in CHECK_NAMES]
    if unknown:
        parser.error(
            f"unknown check(s): {', '.join(unknown)}; choose from {', '.join(CHECK_NAMES)}"
        )

    selected = args.checks or list(CHECK_NAMES)
    runners = _runners(args)
    failures = 0

    for name in selected:
        print(f"[ .. ] {name}: calling...", flush=True)
        try:
            detail: str = asyncio.run(runners[name]())
        except MissingEnvError as error:
            failures += 1
            print(f"[SKIP] {name}: {error}", flush=True)
        except Exception as error:  # noqa: BLE001 - report every failure verbatim
            failures += 1
            print(f"[FAIL] {name}: {type(error).__name__}: {error}", flush=True)
        else:
            print(f"[ OK ] {name}: {detail}", flush=True)

    print()
    if failures:
        print(f"{failures}/{len(selected)} check(s) did not pass.")
        return 1
    print(f"All {len(selected)} check(s) passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
