#!/usr/bin/env python3
"""Validate the locked CUDA SASS + PTX architecture policy."""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

_TOKEN = re.compile(r"^(?P<arch>[1-9][0-9]*)-(?P<kind>real|virtual)$")


def parse_cuda_architectures(value: str) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("RDT_CUDA_ARCHITECTURES is required")
    raw_tokens = value.split(";")
    if any(item != item.strip() for item in raw_tokens):
        raise ValueError("RDT_CUDA_ARCHITECTURES tokens must not contain surrounding whitespace")
    tokens = raw_tokens
    if any(not item for item in tokens):
        raise ValueError("RDT_CUDA_ARCHITECTURES contains an empty architecture token")
    if len(tokens) != len(set(tokens)):
        raise ValueError("RDT_CUDA_ARCHITECTURES contains duplicate architecture tokens")
    for token in tokens:
        if not _TOKEN.fullmatch(token):
            raise ValueError(
                f"invalid CUDA architecture token {token!r}; use explicit <compute>-real SASS targets and one <compute>-virtual PTX target"
            )
    real = [token for token in tokens if token.endswith("-real")]
    virtual = [token for token in tokens if token.endswith("-virtual")]
    if not real:
        raise ValueError("RDT_CUDA_ARCHITECTURES requires at least one -real SASS target")
    if len(virtual) != 1:
        raise ValueError("RDT_CUDA_ARCHITECTURES requires exactly one -virtual PTX target")
    return tokens


def _query_nvcc_architectures(nvcc: str, option: str, prefix: str) -> set[str]:
    command = [nvcc, option]
    print(f"NVCC_PROBE={nvcc} {option}")
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""

    # Preserve the compiler's original diagnostics for the build log.
    if stdout:
        print(stdout, end="" if stdout.endswith("\n") else "\n")
    if stderr:
        print(f"NVCC_STDERR={option}", file=sys.stderr)
        print(stderr, end="" if stderr.endswith("\n") else "\n", file=sys.stderr)

    if completed.returncode != 0:
        raise ValueError(
            f"nvcc {option} failed with exit code {completed.returncode}"
        )

    # NVCC documents these options as listing non-architecture-specific
    # sm_XX and compute_XX targets. Accept whitespace or comma delimiters,
    # but reject banners, warnings, suffix variants and any other text.
    # Strip ANSI CSI sequences only from the private parsing copy; the
    # original stdout/stderr above remain unchanged in the terminal log.
    parsing_output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", stdout)
    raw_tokens = [
        token
        for token in re.split(r"[\s,]+", parsing_output.strip())
        if token
    ]
    token_pattern = re.compile(rf"{re.escape(prefix)}_([1-9][0-9]*)")
    supported: set[str] = set()
    unexpected: list[str] = []

    for token in raw_tokens:
        match = token_pattern.fullmatch(token)
        if match:
            supported.add(match.group(1))
        else:
            unexpected.append(token)

    if unexpected:
        raise ValueError(
            f"nvcc {option} returned unexpected output token(s): "
            + ", ".join(repr(token) for token in unexpected)
        )
    if not supported:
        raise ValueError(
            f"nvcc {option} returned no recognizable {prefix}_ architecture entries"
        )
    return supported


def validate_cuda_architectures_against_nvcc(value: str, nvcc: str) -> list[str]:
    tokens = parse_cuda_architectures(value)
    supported_sass = _query_nvcc_architectures(nvcc, "--list-gpu-code", "sm")
    supported_ptx = _query_nvcc_architectures(nvcc, "--list-gpu-arch", "compute")

    requested_sass = [token[:-5] for token in tokens if token.endswith("-real")]
    requested_ptx = [token[:-8] for token in tokens if token.endswith("-virtual")]

    missing_sass = sorted(set(requested_sass) - supported_sass)
    missing_ptx = sorted(set(requested_ptx) - supported_ptx)

    if missing_sass:
        raise ValueError(
            "configured SASS targets are not supported by this nvcc: "
            + ", ".join(missing_sass)
        )
    if missing_ptx:
        raise ValueError(
            "configured PTX targets are not supported by this nvcc: "
            + ", ".join(missing_ptx)
        )

    print("PASS: every configured SASS target is supported by installed nvcc.")
    print("PASS: the configured PTX target is supported by installed nvcc.")
    return tokens


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--value", required=True, help="semicolon-separated CMake CUDA architecture list")
    parser.add_argument("--nvcc", default="", help="optional installed nvcc executable to verify target support")
    args = parser.parse_args()
    try:
        tokens = (
            validate_cuda_architectures_against_nvcc(args.value, args.nvcc)
            if args.nvcc
            else parse_cuda_architectures(args.value)
        )
    except ValueError as exc:
        raise SystemExit(f"STOP: {exc}") from exc
    real = [token for token in tokens if token.endswith("-real")]
    virtual = [token for token in tokens if token.endswith("-virtual")]
    print("CUDA_ARCHITECTURES_POLICY=explicit-sass-plus-ptx")
    print(f"CUDA_SASS_TARGETS={';'.join(real)}")
    print(f"CUDA_PTX_TARGET={virtual[0]}")
    print(f"CUDA_ARCHITECTURES={';'.join(tokens)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
