"""Tests for chatmap config module."""

from chatmap.config import DEFAULTS, load_config, save_config


class TestLoadConfig:
    def test_defaults_when_no_file(self, tmp_path):
        """Returns defaults when config file doesn't exist."""
        config = load_config(tmp_path / "nonexistent.yaml")
        assert config["db_path"] is None
        assert config["proxy"]["host"] == "127.0.0.1"
        assert config["proxy"]["port"] == 8888
        assert config["proxy"]["max_db_size_mb"] is None
        assert config["patterns"] is None

    def test_defaults_when_none_path(self, tmp_path, monkeypatch):
        """Returns defaults when path is None and default file doesn't exist."""
        monkeypatch.setenv("HOME", str(tmp_path))
        config = load_config(None)
        assert config == DEFAULTS

    def test_merge_partial_config(self, tmp_path):
        """Partial config merges with defaults."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("db_path: /tmp/test.db\n")
        config = load_config(config_file)
        assert config["db_path"] == "/tmp/test.db"
        assert config["proxy"]["host"] == "127.0.0.1"
        assert config["proxy"]["port"] == 8888

    def test_merge_nested_config(self, tmp_path):
        """Nested proxy config merges correctly."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("proxy:\n  port: 9999\n  host: 0.0.0.0\n")
        config = load_config(config_file)
        assert config["proxy"]["port"] == 9999
        assert config["proxy"]["host"] == "0.0.0.0"
        assert config["proxy"]["max_db_size_mb"] is None

    def test_full_config(self, tmp_path):
        """Full config file with all fields."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "db_path: /data/chatmap.db\n"
            "patterns: /data/patterns.yaml\n"
            "proxy:\n"
            "  host: 0.0.0.0\n"
            "  port: 7777\n"
            "  max_db_size_mb: 1000\n"
        )
        config = load_config(config_file)
        assert config["db_path"] == "/data/chatmap.db"
        assert config["patterns"] == "/data/patterns.yaml"
        assert config["proxy"]["host"] == "0.0.0.0"
        assert config["proxy"]["port"] == 7777
        assert config["proxy"]["max_db_size_mb"] == 1000

    def test_invalid_yaml_returns_defaults(self, tmp_path):
        """Invalid YAML returns defaults gracefully."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("{{{{invalid yaml\n")
        config = load_config(config_file)
        assert config == DEFAULTS

    def test_non_dict_yaml_returns_defaults(self, tmp_path):
        """YAML that parses to non-dict returns defaults."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("- item1\n- item2\n")
        config = load_config(config_file)
        assert config == DEFAULTS

    def test_empty_file_returns_defaults(self, tmp_path):
        """Empty YAML file returns defaults."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("")
        config = load_config(config_file)
        assert config == DEFAULTS

    def test_does_not_mutate_defaults(self, tmp_path):
        """Loading config should not mutate the DEFAULTS constant."""
        import copy
        original = copy.deepcopy(DEFAULTS)
        config_file = tmp_path / "config.yaml"
        config_file.write_text("db_path: /tmp/mutate_test.db\nproxy:\n  port: 1234\n")
        load_config(config_file)
        assert DEFAULTS == original

    def test_defaults_include_suppress(self):
        """DEFAULTS should include suppress key."""
        assert "suppress" in DEFAULTS
        assert DEFAULTS["suppress"] == []

    def test_suppress_loads_from_config(self, tmp_path):
        """Suppress rules load correctly from config."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            'suppress:\n  - value: "192.168.1.10"\n  - type: "sensitive"\n'
        )
        config = load_config(config_file)
        assert len(config["suppress"]) == 2
        assert config["suppress"][0] == {"value": "192.168.1.10"}
        assert config["suppress"][1] == {"type": "sensitive"}


class TestSaveConfig:
    def test_save_and_reload(self, tmp_path):
        """Save config and reload it — should round-trip."""
        config_file = tmp_path / "config.yaml"
        config = {
            "db_path": "/tmp/test.db",
            "proxy": {"host": "127.0.0.1", "port": 8888, "max_db_size_mb": None},
            "patterns": None,
            "suppress": [{"value": "10.0.0.1"}, {"type": "sensitive"}],
        }
        save_config(config, config_file)
        reloaded = load_config(config_file)
        assert reloaded["suppress"] == config["suppress"]
        assert reloaded["db_path"] == "/tmp/test.db"

    def test_save_creates_directory(self, tmp_path):
        """Save should create parent directory if it doesn't exist."""
        config_file = tmp_path / "sub" / "config.yaml"
        save_config({"suppress": []}, config_file)
        assert config_file.exists()

    def test_save_empty_suppress(self, tmp_path):
        """Empty suppress list should save and reload cleanly."""
        config_file = tmp_path / "config.yaml"
        save_config({"suppress": [], "db_path": None, "patterns": None, "proxy": {"host": "127.0.0.1", "port": 8888, "max_db_size_mb": None}}, config_file)
        reloaded = load_config(config_file)
        assert reloaded["suppress"] == []
