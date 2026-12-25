"""YAML data catalog loader for yam2pa5x."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


def get_data_dir() -> Path:
    """Resolve the data/ directory for both editable repo installs and built wheels."""
    # Repo root: src/yam2pa5x/data_loader.py -> parents[2] / "data"
    repo_data = Path(__file__).resolve().parents[2] / "data"
    if repo_data.is_dir():
        return repo_data
    pkg_data = Path(__file__).resolve().parent / "data"
    if pkg_data.is_dir():
        return pkg_data
    raise FileNotFoundError("Could not locate yam2pa5x YAML data directory")


@lru_cache(maxsize=32)
def load_yaml(relative_path: str) -> dict[str, Any]:
    """Load a YAML file relative to the data/ directory."""
    path = get_data_dir() / relative_path
    if not path.is_file():
        raise FileNotFoundError(f"Data file not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    return raw


def list_pa5x_profiles() -> list[str]:
    """Return available Pa5X profile names (e.g. ['gm2_safe', 'international', 'musikant'])."""
    profiles_dir = get_data_dir() / "pa5x_profiles"
    if not profiles_dir.is_dir():
        return []
    return sorted(p.stem for p in profiles_dir.glob("*.yaml"))


def load_pa5x_profile(profile_name: str) -> dict[str, Any]:
    """Load a Pa5X target sound profile by name."""
    return load_yaml(f"pa5x_profiles/{profile_name}.yaml")
