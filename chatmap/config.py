"""Configuration file support for chatmap."""

from __future__ import annotations

from pathlib import Path

DEFAULT_CONFIG_DIR = Path.home() / ".chatmap"
DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_DIR / "config.yaml"

DEFAULTS: dict = {
    "db_path": None,
    "proxy": {
        "host": "127.0.0.1",
        "port": 8888,
        "max_db_size_mb": None,
    },
    "patterns": None,
}


def _deep_merge(base: dict, override: dict) -> dict:
    """Merge override into base, recursing into nested dicts."""
    result = dict(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: str | Path | None = None) -> dict:
    """Load configuration from a YAML file merged with built-in defaults.

    Args:
        path: Explicit config file path. If None, uses ~/.chatmap/config.yaml.

    Returns:
        Merged configuration dict. Returns defaults if the file doesn't exist
        or PyYAML is not installed.
    """
    import copy

    config = copy.deepcopy(DEFAULTS)

    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not config_path.is_file():
        return config

    try:
        import yaml
    except ImportError:
        return config

    try:
        data = yaml.safe_load(config_path.read_text())
    except Exception:
        return config

    if not isinstance(data, dict):
        return config

    return _deep_merge(config, data)
