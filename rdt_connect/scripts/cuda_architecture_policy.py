#!/usr/bin/env python3
"""Validate the locked CUDA SASS + PTX architecture policy."""
from __future__ import annotations

import argparse
import re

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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--value", required=True, help="semicolon-separated CMake CUDA architecture list")
    args = parser.parse_args()
    try:
        tokens = parse_cuda_architectures(args.value)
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
