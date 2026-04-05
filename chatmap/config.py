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
    "suppress": [],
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


def save_config(config: dict, path: str | Path | None = None) -> None:
    """Write configuration back to a YAML file.

    Args:
        config: Configuration dict to persist.
        path: Explicit config file path. If None, uses ~/.chatmap/config.yaml.
    """
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    config_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    try:
        import yaml
    except ImportError:
        # Fallback: write simple YAML by hand for the suppress list
        lines = []
        for key, value in config.items():
            if key == "suppress":
                if value:
                    lines.append("suppress:")
                    for rule in value:
                        for rk, rv in rule.items():
                            lines.append(f'  - {rk}: "{rv}"')
                else:
                    lines.append("suppress: []")
            elif isinstance(value, dict):
                lines.append(f"{key}:")
                for dk, dv in value.items():
                    lines.append(f"  {dk}: {dv}")
            elif value is None:
                lines.append(f"{key}:")
            else:
                lines.append(f"{key}: {value}")
        config_path.write_text("\n".join(lines) + "\n")
        return

    config_path.write_text(yaml.dump(config, default_flow_style=False))
