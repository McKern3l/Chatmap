"""Tests for proxy CA certificate management."""

from pathlib import Path
from unittest.mock import patch

import pytest

from chatmap.ca import (
    ca_exists,
    check_ca_trusted,
    detect_platform,
    get_install_instructions,
    get_mitmproxy_ca_path,
    setup_ca,
)


class TestGetMitmproxyCaPath:
    def test_returns_path_object(self):
        result = get_mitmproxy_ca_path()
        assert isinstance(result, Path)

    def test_path_ends_with_expected_name(self):
        result = get_mitmproxy_ca_path()
        assert result.name == "mitmproxy-ca-cert.pem"
        assert result.parent.name == ".mitmproxy"


class TestCaExists:
    def test_returns_false_when_missing(self, tmp_path):
        fake_home = tmp_path / "fakehome"
        fake_home.mkdir()
        with patch("chatmap.ca.Path.home", return_value=fake_home):
            assert ca_exists() is False

    def test_returns_true_when_present(self, tmp_path):
        fake_home = tmp_path / "fakehome"
        mitmproxy_dir = fake_home / ".mitmproxy"
        mitmproxy_dir.mkdir(parents=True)
        (mitmproxy_dir / "mitmproxy-ca-cert.pem").write_text("fake cert")
        with patch("chatmap.ca.Path.home", return_value=fake_home):
            assert ca_exists() is True


class TestDetectPlatform:
    def test_returns_valid_string(self):
        result = detect_platform()
        assert result in ("macos", "linux", "windows")

    def test_darwin_maps_to_macos(self):
        with patch("chatmap.ca.platform.system", return_value="Darwin"):
            assert detect_platform() == "macos"

    def test_linux_maps_to_linux(self):
        with patch("chatmap.ca.platform.system", return_value="Linux"):
            assert detect_platform() == "linux"

    def test_windows_maps_to_windows(self):
        with patch("chatmap.ca.platform.system", return_value="Windows"):
            assert detect_platform() == "windows"

    def test_unknown_falls_back_to_linux(self):
        with patch("chatmap.ca.platform.system", return_value="FreeBSD"):
            assert detect_platform() == "linux"


class TestGetInstallInstructions:
    def test_macos_instructions_nonempty(self):
        result = get_install_instructions("macos")
        assert len(result) > 0
        assert "security" in result
        assert "add-trusted-cert" in result

    def test_linux_instructions_nonempty(self):
        result = get_install_instructions("linux")
        assert len(result) > 0
        assert "ca-certificates" in result
        assert "update-ca-certificates" in result

    def test_windows_instructions_nonempty(self):
        result = get_install_instructions("windows")
        assert len(result) > 0
        assert "certutil" in result

    def test_unknown_platform_returns_fallback(self):
        result = get_install_instructions("haiku")
        assert len(result) > 0
        assert "trust store" in result


class TestSetupCa:
    def test_prints_guidance_when_ca_missing(self, capsys, tmp_path):
        fake_home = tmp_path / "fakehome"
        fake_home.mkdir()
        with patch("chatmap.ca.Path.home", return_value=fake_home):
            setup_ca()
        captured = capsys.readouterr()
        assert "not found" in captured.err
        assert "chatmap proxy" in captured.err
        assert "setup-ca" in captured.err

    def test_reports_already_trusted(self, capsys, tmp_path):
        fake_home = tmp_path / "fakehome"
        mitmproxy_dir = fake_home / ".mitmproxy"
        mitmproxy_dir.mkdir(parents=True)
        (mitmproxy_dir / "mitmproxy-ca-cert.pem").write_text("fake cert")
        with (
            patch("chatmap.ca.Path.home", return_value=fake_home),
            patch("chatmap.ca.check_ca_trusted", return_value=True),
        ):
            setup_ca()
        captured = capsys.readouterr()
        assert "already trusted" in captured.out

    def test_shows_manual_instructions_on_decline(self, capsys, tmp_path):
        fake_home = tmp_path / "fakehome"
        mitmproxy_dir = fake_home / ".mitmproxy"
        mitmproxy_dir.mkdir(parents=True)
        (mitmproxy_dir / "mitmproxy-ca-cert.pem").write_text("fake cert")
        with (
            patch("chatmap.ca.Path.home", return_value=fake_home),
            patch("chatmap.ca.check_ca_trusted", return_value=False),
            patch("chatmap.ca.detect_platform", return_value="macos"),
            patch("builtins.input", return_value="n"),
        ):
            setup_ca()
        captured = capsys.readouterr()
        assert "Manual installation" in captured.out


class TestCheckCaTrusted:
    def test_macos_calls_security(self):
        with (
            patch("chatmap.ca.detect_platform", return_value="macos"),
            patch("chatmap.ca.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 0
            assert check_ca_trusted() is True
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            assert "security" in args
            assert "find-certificate" in args

    def test_linux_checks_file(self, tmp_path):
        with (
            patch("chatmap.ca.detect_platform", return_value="linux"),
            patch("chatmap.ca.Path.is_file", return_value=False),
        ):
            assert check_ca_trusted() is False
