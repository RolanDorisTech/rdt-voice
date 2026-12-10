#!/usr/bin/env python3
"""Validate the locked CUDA SASS + PTX architecture policy."""
from __future__ import annotations

import argparse
import re
import subprocess

_TOKEN = re.compile(r"^(?P<arch>[0-9]+[af]?)-(?P<kind>real|virtual)$")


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
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = completed.stdout or ""
    if output:
        print(output, end="" if output.endswith("\n") else "\n")
    if completed.returncode != 0:
        raise ValueError(
            f"nvcc {option} failed with exit code {completed.returncode}"
        )
    supported = set(
        re.findall(rf"(?<![A-Za-z0-9_]){prefix}_([0-9]+[af]?)(?![A-Za-z0-9_])", output)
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
