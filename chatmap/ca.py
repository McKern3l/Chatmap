"""Proxy CA certificate management for mitmproxy HTTPS interception."""

import platform
import subprocess
import sys
from pathlib import Path


def get_mitmproxy_ca_path() -> Path:
    """Return the default mitmproxy CA certificate path."""
    return Path.home() / ".mitmproxy" / "mitmproxy-ca-cert.pem"


def ca_exists() -> bool:
    """Check if the mitmproxy CA certificate file exists."""
    return get_mitmproxy_ca_path().is_file()


def detect_platform() -> str:
    """Detect the current platform.

    Returns:
        One of 'macos', 'linux', or 'windows'.
    """
    system = platform.system().lower()
    if system == "darwin":
        return "macos"
    elif system == "linux":
        return "linux"
    elif system == "windows":
        return "windows"
    return "linux"  # fallback


def get_install_instructions(plat: str) -> str:
    """Return platform-specific manual CA install instructions.

    Args:
        plat: Platform string from detect_platform().

    Returns:
        Formatted multi-line instruction string.
    """
    ca_path = get_mitmproxy_ca_path()

    if plat == "macos":
        return (
            f"macOS — install mitmproxy CA into System keychain:\n"
            f"\n"
            f"  sudo security add-trusted-cert -d -r trustRoot \\\n"
            f"    -k /Library/Keychains/System.keychain \\\n"
            f"    {ca_path}\n"
            f"\n"
            f"This requires admin privileges. The cert will be trusted system-wide."
        )
    elif plat == "linux":
        return (
            f"Linux — install mitmproxy CA into system trust store:\n"
            f"\n"
            f"  sudo cp {ca_path} /usr/local/share/ca-certificates/mitmproxy-ca.crt\n"
            f"  sudo update-ca-certificates\n"
            f"\n"
            f"This requires root. The cert will be trusted by OpenSSL/curl/etc."
        )
    elif plat == "windows":
        return (
            f"Windows — install mitmproxy CA into certificate store:\n"
            f"\n"
            f"  certutil -addstore root {ca_path}\n"
            f"\n"
            f"Run as Administrator. The cert will be trusted system-wide."
        )
    return f"Unknown platform '{plat}'. Manually add {ca_path} to your system trust store."


def install_ca_macos(ca_path: Path) -> bool:
    """Install CA cert into macOS System keychain. Requires sudo.

    Args:
        ca_path: Path to the CA certificate PEM file.

    Returns:
        True on success, False on failure.
    """
    try:
        result = subprocess.run(
            [
                "sudo", "security", "add-trusted-cert",
                "-d", "-r", "trustRoot",
                "-k", "/Library/Keychains/System.keychain",
                str(ca_path),
            ],
            capture_output=True,
            text=True,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def install_ca_linux(ca_path: Path) -> bool:
    """Install CA cert into Linux system trust store. Requires sudo.

    Args:
        ca_path: Path to the CA certificate PEM file.

    Returns:
        True on success, False on failure.
    """
    dest = Path("/usr/local/share/ca-certificates/mitmproxy-ca.crt")
    try:
        cp_result = subprocess.run(
            ["sudo", "cp", str(ca_path), str(dest)],
            capture_output=True,
            text=True,
        )
        if cp_result.returncode != 0:
            return False
        update_result = subprocess.run(
            ["sudo", "update-ca-certificates"],
            capture_output=True,
            text=True,
        )
        return update_result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check_ca_trusted() -> bool:
    """Check if the mitmproxy CA is installed in the system trust store.

    Uses a simple heuristic: on macOS, checks the System keychain;
    on Linux, checks the ca-certificates directory.
    Falls back to checking if the CA file exists.

    Returns:
        True if the CA appears to be trusted.
    """
    plat = detect_platform()

    if plat == "macos":
        try:
            result = subprocess.run(
                [
                    "security", "find-certificate",
                    "-c", "mitmproxy",
                    "/Library/Keychains/System.keychain",
                ],
                capture_output=True,
                text=True,
            )
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    elif plat == "linux":
        return Path("/usr/local/share/ca-certificates/mitmproxy-ca.crt").is_file()

    # Fallback: just check if the CA file exists
    return ca_exists()


def setup_ca() -> None:
    """Orchestrate CA certificate setup.

    1. Check if CA exists
    2. Detect platform
    3. Offer auto-install with confirmation
    4. Print manual instructions on decline/failure
    5. Verify trust
    """
    if not ca_exists():
        print(
            "mitmproxy CA certificate not found at "
            f"{get_mitmproxy_ca_path()}\n\n"
            "Run `chatmap proxy` once briefly to generate the CA cert, "
            "then re-run `chatmap setup-ca`.",
            file=sys.stderr,
        )
        return

    ca_path = get_mitmproxy_ca_path()
    plat = detect_platform()
    print(f"Found CA cert: {ca_path}")
    print(f"Platform: {plat}")

    # Check if already trusted
    if check_ca_trusted():
        print("CA certificate is already trusted. No action needed.")
        return

    # Offer auto-install
    if plat in ("macos", "linux"):
        try:
            answer = input(
                f"\nAuto-install CA into system trust store? (requires sudo) [y/N]: "
            ).strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = "n"

        if answer.startswith("y"):
            print("Installing...")
            if plat == "macos":
                success = install_ca_macos(ca_path)
            else:
                success = install_ca_linux(ca_path)

            if success:
                print("CA certificate installed successfully.")
                if check_ca_trusted():
                    print("Verified: CA is now trusted.")
                return
            else:
                print("Auto-install failed.", file=sys.stderr)

    # Manual instructions
    print("\nManual installation instructions:\n")
    print(get_install_instructions(plat))
