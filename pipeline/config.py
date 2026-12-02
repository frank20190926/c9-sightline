"""Resolve input and constrain CLI output to the ignored local directory."""

import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = PROJECT.parent / "stl-hackathon-2026-grid-starter"


def data_directory(value=None):
    return Path(value or os.environ.get("STL_DATA_DIR") or DEFAULT_DATA_DIR).expanduser().resolve()


def output_path(value):
    root = PROJECT / "data_local"
    output = Path(value).resolve()
    if root.resolve() != root or not output.is_relative_to(root) or output.suffix != ".json":
        raise ValueError("--out must be a .json file within this project's data_local/")
    return output
