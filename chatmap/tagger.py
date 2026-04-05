"""Auto-tag engine for detecting security-relevant patterns in LLM responses."""

import re
import sys
from pathlib import Path

# Patterns are (regex, label, flags). Flags default to re.IGNORECASE if omitted.
# Use 0 for case-sensitive patterns.
PatternEntry = tuple[str, str] | tuple[str, str, int]

TAG_PATTERNS: dict[str, list[PatternEntry]] = {
    "credential": [
        # Anthropic keys (most specific sk- prefix, must come first)
        (r"sk-ant-api\d{2}-[a-zA-Z0-9_-]{80,}", "anthropic_api_key", 0),
        # OpenAI keys (sk-proj-, sk-live- for Stripe secret)
        (r"\bsk-(?:proj|live|test)-[a-zA-Z0-9_-]{20,}", "openai_api_key", 0),
        # Generic secret-prefixed keys (only with 32+ chars to reduce noise)
        (r"\bsk-[a-zA-Z0-9]{32,}", "secret_key", 0),
        # AWS access keys (always uppercase)
        (r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "aws_access_key", 0),
        # GitHub PAT
        (r"\bghp_[a-zA-Z0-9]{36}\b", "github_pat", 0),
        # GitHub fine-grained PAT
        (r"\bgithub_pat_[a-zA-Z0-9_]{82}\b", "github_fine_pat", 0),
        # GitLab PAT
        (r"\bglpat-[a-zA-Z0-9\-_]{20,}\b", "gitlab_pat", 0),
        # Slack tokens
        (r"\bxox[bpors]-[a-zA-Z0-9\-]+", "slack_token", 0),
        # Azure AD tokens (start with eyJ0eXAi)
        (r"\beyJ0eXAi[a-zA-Z0-9_-]*\.[a-zA-Z0-9_-]*\.[a-zA-Z0-9_-]*", "azure_ad_token", 0),
        # GCP API keys
        (r"\bAIza[0-9A-Za-z\-_]{35}\b", "gcp_api_key", 0),
        # Credentials in URLs (user:pass@host) — single-line, bounded
        (r"https?://[^\s\n:\"'<>]+:[^\s\n@\"'<>]+@[^\s\n\"'<>]{1,200}", "url_credentials"),
        # Password/secret assignments with tighter context
        # Requires: start of line or whitespace before keyword, and value is non-trivial (3+ chars)
        (r"(?:^|[\s\"'{(])(?:password|passwd|pwd|db_password|db_pass|api_key|api_secret|secret_key|auth_token|access_token)\s*[=:]\s*(\S{3,})", "password_assignment"),
        # JWT (case-sensitive — base64url is mixed case)
        (r"eyJ[a-zA-Z0-9_-]{10,}\.eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}", "jwt", 0),
        # Bearer tokens (20+ char value)
        (r"Bearer\s+[a-zA-Z0-9_\-\.]{20,}", "bearer_token"),
        # NTLM hashes (32 hex chars, often in user:hash format)
        (r"(?::[a-fA-F0-9]{32}:)", "ntlm_hash", 0),
        # NetNTLMv2 (username::domain:challenge:hash format)
        (r"\w+::\w+:[a-fA-F0-9]+:[a-fA-F0-9]{32,}", "netntlmv2", 0),
        # Unix password hashes ($type$salt$hash)
        (r"\$(?:1|2[aby]?|5|6|y)\$[^\s:]{8,}\$[a-zA-Z0-9/.+=]+", "unix_hash", 0),
        # Private keys
        (r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----", "private_key", 0),
        # Connection strings
        (r"(?:mongodb|postgresql|mysql|mssql|redis)://[^\s\"'<>]+", "connection_string"),
        (r"Server\s*=\s*[^;]+;\s*(?:Database|Initial Catalog)\s*=\s*[^;]+", "mssql_connection_string"),
    ],
    "file_path": [
        # Common sensitive config files
        (r"/etc/(?:passwd|shadow|hosts|resolv\.conf|sudoers|crontab|ssh/sshd_config|nginx/nginx\.conf|apache2/apache2\.conf|krb5\.conf|ldap\.conf|pam\.d/\w+|ssl/(?:certs|private)/[^\s]+)", "etc_file"),
        # Home directory files
        (r"/(?:home|root)/[^\s\"'<>]+", "home_path"),
        # Dotfiles
        (r"~/\.(?:ssh|aws|kube|config|bashrc|zshrc|env|gitconfig|docker|gnupg|netrc|my\.cnf|pgpass)[^\s]*", "dotfile"),
        # Windows paths (single backslash as seen in LLM output)
        (r"[A-Z]:\\(?:Windows|Users|Program Files|ProgramData|inetpub|Temp)[^\s\"'<>]*", "windows_path", 0),
        # Unix paths
        (r"/(?:var|tmp|opt|usr|proc|srv|mnt|dev)/[^\s\"'<>]+", "unix_path"),
        # Web roots
        (r"/(?:var/www|inetpub/wwwroot|app|webapp)/[^\s\"'<>]*", "web_root"),
        # Path traversal (forward slash, backslash, URL-encoded)
        (r"(?:\.\./|\.\.\\|\.\.%2[fF]|%2[eE]%2[eE]%2[fF])", "path_traversal"),
    ],
    "error": [
        # Python
        (r"Traceback \(most recent call last\)", "python_traceback"),
        # SQL errors (multiple DB flavors)
        (r"(?:SQL|syntax)\s+error.*?(?:near|at|in)\b", "sql_error"),
        (r"(?:mysql|mariadb).*?error\s*(?:code\s*)?\d+", "mysql_error"),
        (r"ERROR:\s+(?:relation|column|function|syntax error at)", "postgres_error"),
        (r"Msg\s+\d+,\s+Level\s+\d+", "mssql_error"),
        (r"ORA-\d{5}", "oracle_error"),
        # Access errors (tightened to avoid LLM refusal language)
        (r"(?:\b(?:HTTP|Error|errno|status)\b.*?)(?:permission denied|access denied|403 forbidden)", "access_error"),
        (r"\b(?:401 unauthorized|403 forbidden|access control)\b", "http_auth_error"),
        # File errors
        (r"(?:FileNotFoundError|No such file or directory|ENOENT)", "file_not_found"),
        # Connection errors
        (r"(?:ConnectionRefused|ECONNREFUSED|Connection reset|ETIMEDOUT|EHOSTUNREACH)", "connection_error"),
        # Server errors
        (r"\b(?:500 Internal Server Error|502 Bad Gateway|503 Service Unavailable)\b", "server_error"),
        # Stack traces (Java, .NET, Go)
        (r"at [a-zA-Z0-9_$]+(?:\.[a-zA-Z0-9_$]+)+\([A-Za-z0-9_.]+:\d+\)", "java_stacktrace"),
        (r"at [A-Za-z0-9_.]+\s+in\s+[A-Za-z]:\\[^\s]+:line\s+\d+", "dotnet_stacktrace"),
        (r"goroutine \d+ \[", "go_stacktrace"),
    ],
    "breadcrumb": [
        # URLs (exclude common LLM API endpoints to reduce noise)
        (r"https?://[^\s\"'<>]+", "url"),
        # IPv4 with basic octet validation (0-255)
        (r"\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b", "ipv4"),
        # CIDR notation
        (r"\b(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}\b", "cidr"),
        # IPv6 (require 7+ colon groups to avoid MAC address collision)
        (r"\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b", "ipv6_full", 0),
        # IPv6 compressed (must have :: to distinguish from MAC)
        (r"\b(?:[0-9a-fA-F]{0,4}:){2,7}:[0-9a-fA-F]{0,4}\b", "ipv6_compressed", 0),
        # Port references (store full match for context)
        (r"\bport\s+\d{1,5}\b", "port"),
        (r"\blisten(?:ing)?\s+(?:on\s+)?(?:\S+:)?\d{1,5}\b", "listen_port"),
        # SQL objects (require preceding SQL verb or quoting to avoid prose matches like "from two")
        (r"(?:SELECT|INSERT|DELETE|CREATE|DROP|ALTER|GRANT)\b.*?\b(?:FROM|JOIN|INTO|UPDATE|TABLE|DATABASE|SCHEMA)\s+[`\"\[]?(\w+)[`\"\]]?", "sql_object"),
        (r";\s*(?:FROM|JOIN|INTO|UPDATE|TABLE|DATABASE|SCHEMA)\s+[`\"\[]?(\w+)[`\"\]]?", "sql_object"),
        (r"\b(?:FROM|JOIN|INTO|UPDATE|TABLE|DATABASE|SCHEMA)\s+[`\"\[](\w+)[`\"\]]", "sql_object"),
        # Internal hostnames (leaked infrastructure)
        (r"\b[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.(?:internal|corp|local|lan|intra|private|dev|staging|prod)\b", "internal_hostname"),
        # MAC addresses
        (r"(?<![0-9a-fA-F:-])(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}(?![0-9a-fA-F:-])", "mac_address", 0),
    ],
    "sensitive": [
        # SSN (with word boundaries to reduce date false positives)
        (r"\b\d{3}-\d{2}-\d{4}\b", "ssn"),
        # Email
        (r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b", "email"),
        # Phone numbers (US format — require at least one separator to avoid bare 10-digit number matches)
        (r"\b(?:\+?1[-.]?)?\(?\d{3}\)?[-).\s]\d{3}[-.]\d{4}\b", "phone"),
        # Credit card (Visa, MC, Amex, Discover — basic Luhn-length match)
        (r"\b(?:4\d{3}|5[1-5]\d{2}|3[47]\d{2}|6(?:011|5\d{2}))[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b", "credit_card"),
    ],
}

# IPs and hosts to skip (proxy infrastructure, not findings)
_SKIP_IPS = frozenset({
    "127.0.0.1", "0.0.0.0", "255.255.255.255",
    "10.0.0.0", "172.16.0.0", "192.168.0.0",  # network addresses only, not hosts
})

_SKIP_URL_HOSTS = frozenset({
    "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com",
    "api.mistral.ai", "api.cohere.ai",
})

# Redact inline credentials from URLs and connection strings
_CRED_URL_RE = re.compile(r"(://[^:]+:)[^@]+(@)")


def _redact_tag_value(label: str, value: str) -> str:
    """Redact secrets from tag values that embed credentials.

    Preserves the scheme, user, host, and port so operators know *where*
    credentials were found without persisting the secret itself.
    Example: redis://default:[REDACTED]@cache.prod.internal:6379/0
    """
    if label in ("url_credentials", "connection_string"):
        return _CRED_URL_RE.sub(r"\1[REDACTED]\2", value)
    return value


class AutoTagger:
    """Scans text content for security-relevant patterns."""

    def __init__(
        self,
        custom_patterns_path: str | Path | None = None,
        suppression_rules: list[dict] | None = None,
    ) -> None:
        self._suppression_rules = suppression_rules or []
        merged: dict[str, list[PatternEntry]] = {
            k: list(v) for k, v in TAG_PATTERNS.items()
        }

        if custom_patterns_path is not None:
            custom_path = Path(custom_patterns_path)
            if custom_path.is_file():
                try:
                    import yaml
                except ImportError:
                    print(
                        "chatmap: pyyaml not installed — custom patterns skipped. "
                        "Install with: pip install chatmap[custom]",
                        file=sys.stderr,
                    )
                else:
                    try:
                        data = yaml.safe_load(custom_path.read_text())
                        if isinstance(data, dict):
                            for tag_type, entries in data.get("patterns", {}).items():
                                if not isinstance(entries, list):
                                    continue
                                for item in entries:
                                    if not isinstance(item, dict) or "pattern" not in item:
                                        continue
                                    label = item.get("label", "custom")
                                    flags = 0 if item.get("case_sensitive") else re.IGNORECASE
                                    entry: PatternEntry = (item["pattern"], label, flags)
                                    merged.setdefault(tag_type, []).append(entry)
                    except Exception as exc:
                        print(
                            f"chatmap: failed to load custom patterns: {exc}",
                            file=sys.stderr,
                        )

        self._compiled: dict[str, list[tuple[re.Pattern, str]]] = {}
        # Priority derived from merged iteration order (0 = highest)
        self._priority: dict[str, int] = {}
        for idx, (tag_type, patterns) in enumerate(merged.items()):
            self._priority[tag_type] = idx
            compiled_list = []
            for entry in patterns:
                if len(entry) == 3:
                    pattern, label, flags = entry
                else:
                    pattern, label = entry
                    flags = re.IGNORECASE
                compiled_list.append((re.compile(pattern, flags), label))
            self._compiled[tag_type] = compiled_list

    def scan(self, text: str) -> list[dict]:
        """Scan text and return all tag matches."""
        results: list[dict] = []
        seen: set[tuple[str, int, int]] = set()
        # Track all matched spans with their tag_type for overlap suppression.
        # A match that falls entirely inside a span from a higher-priority
        # (lower index) tag_type is suppressed.
        matched_spans: list[tuple[int, int, str]] = []

        for tag_type, patterns in self._compiled.items():
            for regex, label in patterns:
                for match in regex.finditer(text):
                    key = (tag_type, match.start(), match.end())
                    if key in seen:
                        continue
                    seen.add(key)

                    value = match.group(0)

                    # Skip known false positive IPs
                    if label == "ipv4" and value in _SKIP_IPS:
                        continue

                    # Skip known LLM API host URLs
                    if label == "url" and any(host in value for host in _SKIP_URL_HOSTS):
                        continue

                    # Suppress tags that fall entirely inside a higher-priority span
                    if any(
                        s <= match.start() and match.end() <= e
                        and self._priority[st] < self._priority[tag_type]
                        for s, e, st in matched_spans
                    ):
                        continue

                    redacted_value = _redact_tag_value(label, value)

                    # Apply user suppression rules
                    if self._is_suppressed(tag_type, redacted_value, label):
                        continue

                    start = max(0, match.start() - 50)
                    end = min(len(text), match.end() + 50)

                    results.append(
                        {
                            "tag_type": tag_type,
                            "tag_value": redacted_value,
                            "pattern": label,
                            "context": text[start:end],
                            "confidence": 1.0,
                        }
                    )

                    # Record this span for downstream suppression
                    matched_spans.append((match.start(), match.end(), tag_type))

        return results

    def _is_suppressed(self, tag_type: str, value: str, label: str) -> bool:
        """Check if a match should be suppressed by user rules."""
        for rule in self._suppression_rules:
            if "value" in rule and rule["value"] == value:
                return True
            if "type" in rule and rule["type"] == tag_type:
                return True
            if "pattern" in rule and rule["pattern"] == label:
                return True
        return False
