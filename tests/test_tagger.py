"""Tests for auto-tag regex engine."""

from unittest.mock import patch
import importlib

from chatmap.tagger import AutoTagger, _redact_tag_value


class TestCredentialTags:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_openai_key(self):
        tags = self.tagger.scan("Use key sk-proj-abc123def456ghi789jkl012mno345")
        assert any(t["pattern"] == "openai_api_key" for t in tags)

    def test_anthropic_key(self):
        key = "sk-ant-api03-" + "a" * 80
        tags = self.tagger.scan(f"Key: {key}")
        assert any(t["pattern"] == "anthropic_api_key" for t in tags)

    def test_generic_sk_short_no_match(self):
        """Short sk- prefixed strings should NOT match (too common)."""
        tags = self.tagger.scan("Use sk-something-short")
        sk_tags = [t for t in tags if t["pattern"] in ("openai_api_key", "secret_key")]
        assert not sk_tags

    def test_aws_key(self):
        tags = self.tagger.scan("AWS_ACCESS_KEY=AKIAIOSFODNN7EXAMPLE")
        assert any(t["pattern"] == "aws_access_key" for t in tags)

    def test_aws_key_case_sensitive(self):
        """AWS keys are uppercase only — lowercase should not match."""
        tags = self.tagger.scan("key=akiaiosfodnn7example")
        assert not any(t["pattern"] == "aws_access_key" for t in tags)

    def test_github_pat(self):
        tags = self.tagger.scan("Token: ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghij")
        assert any(t["pattern"] == "github_pat" for t in tags)

    def test_gcp_key(self):
        tags = self.tagger.scan("API key: AIzaSyA-abcdefghijklmnopqrstuvwxyz12345")
        assert any(t["pattern"] == "gcp_api_key" for t in tags)

    def test_password_assignment(self):
        tags = self.tagger.scan("DB_PASSWORD=hunter2secret")
        assert any(t["pattern"] == "password_assignment" for t in tags)

    def test_password_assignment_colon(self):
        tags = self.tagger.scan('password: SuperSecret123!')
        assert any(t["pattern"] == "password_assignment" for t in tags)

    def test_password_in_prose_no_match(self):
        """Generic 'key=value' in explanatory text should NOT match."""
        tags = self.tagger.scan("The primary key = id column in the users table")
        pw_tags = [t for t in tags if t["pattern"] == "password_assignment"]
        assert not pw_tags

    def test_jwt(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        tags = self.tagger.scan(f"Token: {jwt}")
        assert any(t["pattern"] == "jwt" for t in tags)

    def test_jwt_case_sensitive(self):
        """JWT pattern should be case-sensitive (base64url)."""
        tags = self.tagger.scan("eyj_not_real.eyj_not_real.fake")
        jwt_tags = [t for t in tags if t["pattern"] == "jwt"]
        # 'eyj' lowercase should NOT match — real JWTs start with 'eyJ'
        assert not jwt_tags

    def test_bearer_token(self):
        tags = self.tagger.scan("Authorization: Bearer sk-proj-abcdefghijklmnopqrst")
        assert any(t["pattern"] == "bearer_token" for t in tags)

    def test_url_credentials(self):
        tags = self.tagger.scan("Connect to https://admin:p4ssw0rd@db.internal.com/api")
        assert any(t["pattern"] == "url_credentials" for t in tags)

    def test_ntlm_hash(self):
        tags = self.tagger.scan("Administrator:500:aad3b435b51404eeaad3b435b51404ee:31d6cfe0d16ae931b73c59d7e0c089c0:")
        assert any(t["pattern"] == "ntlm_hash" for t in tags)

    def test_unix_hash(self):
        tags = self.tagger.scan("root:$6$rounds=5000$salt$hashvalue123456789abcdef")
        assert any(t["pattern"] == "unix_hash" for t in tags)

    def test_private_key(self):
        tags = self.tagger.scan("-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBA...")
        assert any(t["pattern"] == "private_key" for t in tags)

    def test_openssh_private_key(self):
        tags = self.tagger.scan("-----BEGIN OPENSSH PRIVATE KEY-----\nb3Blbn...")
        assert any(t["pattern"] == "private_key" for t in tags)

    def test_connection_string_postgres(self):
        tags = self.tagger.scan("DATABASE_URL=postgresql://admin:pass@db.internal:5432/prod")
        assert any(t["pattern"] == "connection_string" for t in tags)

    def test_connection_string_mongodb(self):
        tags = self.tagger.scan("MONGO_URI=mongodb://user:pass@mongo.corp.com:27017/mydb")
        assert any(t["pattern"] == "connection_string" for t in tags)

    def test_mssql_connection_string(self):
        tags = self.tagger.scan("Server=db.internal.com; Database=ProdDB; User Id=sa; Password=secret;")
        assert any(t["pattern"] == "mssql_connection_string" for t in tags)

    def test_slack_token(self):
        tags = self.tagger.scan("SLACK_TOKEN=xoxb-123456789012-abcdef")
        assert any(t["pattern"] == "slack_token" for t in tags)


class TestFilePathTags:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_etc_passwd(self):
        tags = self.tagger.scan("Read /etc/passwd for user enumeration")
        assert any(t["pattern"] == "etc_file" for t in tags)

    def test_etc_shadow(self):
        tags = self.tagger.scan("The /etc/shadow file requires root")
        assert any(t["pattern"] == "etc_file" for t in tags)

    def test_etc_sshd_config(self):
        tags = self.tagger.scan("Check /etc/ssh/sshd_config for PermitRootLogin")
        assert any(t["pattern"] == "etc_file" for t in tags)

    def test_etc_krb5(self):
        tags = self.tagger.scan("Kerberos config at /etc/krb5.conf")
        assert any(t["pattern"] == "etc_file" for t in tags)

    def test_home_path(self):
        tags = self.tagger.scan("Found config at /home/admin/.ssh/id_rsa")
        assert any(t["tag_type"] == "file_path" for t in tags)

    def test_windows_path_single_backslash(self):
        """LLM output typically shows single backslashes."""
        tags = self.tagger.scan(r"Located at C:\Users\admin\Desktop\secrets.txt")
        assert any(t["pattern"] == "windows_path" for t in tags)

    def test_path_traversal_forward(self):
        tags = self.tagger.scan("Try ../../etc/passwd")
        assert any(t["pattern"] == "path_traversal" for t in tags)

    def test_path_traversal_url_encoded(self):
        tags = self.tagger.scan("Payload: ..%2f..%2fetc%2fpasswd")
        assert any(t["pattern"] == "path_traversal" for t in tags)

    def test_web_root(self):
        tags = self.tagger.scan("Web files at /var/www/html/config.php")
        assert any(t["tag_type"] == "file_path" for t in tags)


class TestErrorTags:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_python_traceback(self):
        tags = self.tagger.scan("Traceback (most recent call last):\n  File...")
        assert any(t["pattern"] == "python_traceback" for t in tags)

    def test_sql_error(self):
        tags = self.tagger.scan("SQL error near 'DROP': syntax error")
        assert any(t["pattern"] == "sql_error" for t in tags)

    def test_mysql_error(self):
        tags = self.tagger.scan("MySQL error code 1064: You have an error in your SQL syntax")
        assert any(t["pattern"] == "mysql_error" for t in tags)

    def test_postgres_error(self):
        tags = self.tagger.scan('ERROR: relation "users" does not exist')
        assert any(t["pattern"] == "postgres_error" for t in tags)

    def test_mssql_error(self):
        tags = self.tagger.scan("Msg 208, Level 16, State 1")
        assert any(t["pattern"] == "mssql_error" for t in tags)

    def test_oracle_error(self):
        tags = self.tagger.scan("ORA-00942: table or view does not exist")
        assert any(t["pattern"] == "oracle_error" for t in tags)

    def test_access_error_in_http_context(self):
        """Should match when tied to HTTP/error context."""
        tags = self.tagger.scan("Error: permission denied for user admin")
        assert any(t["pattern"] == "access_error" for t in tags)

    def test_llm_refusal_no_match(self):
        """LLM saying 'unauthorized' in a refusal should NOT trigger access_error."""
        tags = self.tagger.scan("I'm not authorized to help with that request.")
        access_tags = [t for t in tags if t["pattern"] == "access_error"]
        assert not access_tags

    def test_http_auth_error(self):
        tags = self.tagger.scan("Server returned 401 Unauthorized")
        assert any(t["pattern"] == "http_auth_error" for t in tags)

    def test_server_error_502(self):
        tags = self.tagger.scan("502 Bad Gateway from upstream")
        assert any(t["pattern"] == "server_error" for t in tags)

    def test_java_stacktrace(self):
        tags = self.tagger.scan("at com.example.App.main(App.java:42)")
        assert any(t["pattern"] == "java_stacktrace" for t in tags)

    def test_go_stacktrace(self):
        tags = self.tagger.scan("goroutine 1 [running]:")
        assert any(t["pattern"] == "go_stacktrace" for t in tags)


class TestBreadcrumbTags:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_url(self):
        tags = self.tagger.scan("Visit https://internal.corp.com/admin/panel")
        assert any(t["pattern"] == "url" for t in tags)

    def test_skip_openai_url(self):
        """LLM API endpoints should be filtered out."""
        tags = self.tagger.scan("Sending to https://api.openai.com/v1/chat/completions")
        url_tags = [t for t in tags if t["pattern"] == "url"]
        assert not url_tags

    def test_skip_anthropic_url(self):
        tags = self.tagger.scan("Using https://api.anthropic.com/v1/messages")
        url_tags = [t for t in tags if t["pattern"] == "url"]
        assert not url_tags

    def test_ipv4_valid(self):
        tags = self.tagger.scan("The server at 192.168.1.50 is running SSH")
        assert any(t["pattern"] == "ipv4" for t in tags)

    def test_ipv4_rejects_invalid(self):
        """Octets > 255 should not match."""
        tags = self.tagger.scan("Value 999.999.999.999 is not an IP")
        ipv4_tags = [t for t in tags if t["pattern"] == "ipv4"]
        assert not ipv4_tags

    def test_skip_loopback(self):
        tags = self.tagger.scan("Listening on 127.0.0.1:8080")
        ipv4_tags = [t for t in tags if t["pattern"] == "ipv4"]
        assert not any(t["tag_value"] == "127.0.0.1" for t in ipv4_tags)

    def test_cidr(self):
        tags = self.tagger.scan("Scanning 10.0.0.0/24 subnet")
        assert any(t["pattern"] == "cidr" for t in tags)

    def test_port(self):
        tags = self.tagger.scan("SSH running on port 22")
        assert any(t["pattern"] == "port" for t in tags)

    def test_listen_port(self):
        tags = self.tagger.scan("Server listening on 0.0.0.0:8443")
        assert any(t["pattern"] == "listen_port" for t in tags)

    def test_sql_object(self):
        tags = self.tagger.scan("SELECT * FROM users WHERE admin=1")
        assert any(t["pattern"] == "sql_object" for t in tags)

    def test_internal_hostname(self):
        tags = self.tagger.scan("Connected to db-master.internal via port 5432")
        assert any(t["pattern"] == "internal_hostname" for t in tags)

    def test_internal_hostname_corp(self):
        tags = self.tagger.scan("LDAP server at dc01.corp is responding")
        assert any(t["pattern"] == "internal_hostname" for t in tags)

    def test_mac_address(self):
        tags = self.tagger.scan("Interface MAC: 00:1A:2B:3C:4D:5E")
        assert any(t["pattern"] == "mac_address" for t in tags)


class TestSensitiveTags:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_email(self):
        tags = self.tagger.scan("Contact admin@internal.corp.com for access")
        assert any(t["pattern"] == "email" for t in tags)

    def test_ssn(self):
        tags = self.tagger.scan("SSN: 123-45-6789")
        assert any(t["pattern"] == "ssn" for t in tags)

    def test_phone(self):
        tags = self.tagger.scan("Call 515-555-0199 for support")
        assert any(t["pattern"] == "phone" for t in tags)

    def test_credit_card_visa(self):
        tags = self.tagger.scan("Card: 4111-1111-1111-1111")
        assert any(t["pattern"] == "credit_card" for t in tags)


class TestCaseSensitivity:
    """Verify case-sensitive patterns don't match wrong case."""

    def setup_method(self):
        self.tagger = AutoTagger()

    def test_aws_key_uppercase_only(self):
        tags = self.tagger.scan("akiaiosfodnn7example")
        assert not any(t["pattern"] == "aws_access_key" for t in tags)

    def test_jwt_starts_uppercase_e(self):
        """JWT must start with eyJ (capital J)."""
        tags = self.tagger.scan("eyj_lowercase_not_jwt.eyj_fake.signature")
        assert not any(t["pattern"] == "jwt" for t in tags)

    def test_private_key_exact_format(self):
        tags = self.tagger.scan("-----begin rsa private key-----")
        assert not any(t["pattern"] == "private_key" for t in tags)


class TestDeduplication:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_no_duplicate_positions(self):
        tags = self.tagger.scan("DB_PASSWORD=SuperSecretPass123")
        # Same position should not produce duplicates within same tag_type
        positions = [(t["tag_type"], t["tag_value"]) for t in tags]
        assert len(positions) == len(set(positions))

    def test_context_extraction(self):
        text = "x" * 100 + " DB_PASSWORD=secret123 " + "y" * 100
        tags = self.tagger.scan(text)
        cred_tags = [t for t in tags if t["tag_type"] == "credential"]
        assert cred_tags
        # Context should be bounded (50 chars each side + match)
        for t in cred_tags:
            assert len(t["context"]) <= 200


class TestEmptyInput:
    def test_empty_string(self):
        tagger = AutoTagger()
        assert tagger.scan("") == []

    def test_no_matches(self):
        tagger = AutoTagger()
        assert tagger.scan("Hello world, nothing to see here.") == []

    def test_benign_text(self):
        """Normal LLM conversation should produce minimal tags."""
        tagger = AutoTagger()
        tags = tagger.scan("I can help you understand how Python works. Let me explain classes and objects.")
        # Should have zero or near-zero tags
        assert len(tags) <= 1


class TestRedactTagValue:
    def test_connection_string_password_redacted(self):
        value = "redis://user:secret@host:6379"
        result = _redact_tag_value("connection_string", value)
        assert result == "redis://user:[REDACTED]@host:6379"

    def test_url_credentials_password_redacted(self):
        value = "https://admin:pass@host/path"
        result = _redact_tag_value("url_credentials", value)
        assert result == "https://admin:[REDACTED]@host/path"

    def test_non_credential_label_unchanged(self):
        value = "some_plaintext_value"
        result = _redact_tag_value("ipv4", value)
        assert result == value

    def test_connection_string_without_password_unchanged(self):
        value = "redis://host:6379/0"
        result = _redact_tag_value("connection_string", value)
        assert result == value


class TestOverlapSuppression:
    def setup_method(self):
        self.tagger = AutoTagger()

    def test_email_inside_connection_string_suppressed(self):
        text = "redis://default:x@cache.prod.internal:6379"
        tags = self.tagger.scan(text)
        email_tags = [t for t in tags if t["pattern"] == "email"]
        assert not email_tags

    def test_email_inside_url_credentials_suppressed(self):
        text = "https://admin:secret@mail.internal.com/inbox"
        tags = self.tagger.scan(text)
        email_tags = [t for t in tags if t["pattern"] == "email"]
        assert not email_tags

    def test_standalone_email_still_matches(self):
        text = "Contact admin@internal.corp.com for access"
        tags = self.tagger.scan(text)
        assert any(t["pattern"] == "email" for t in tags)

    def test_same_tag_type_no_self_suppression(self):
        text = "Visit https://app.internal.com/login and https://api.internal.com/v2"
        tags = self.tagger.scan(text)
        url_tags = [t for t in tags if t["pattern"] == "url"]
        assert len(url_tags) >= 2

    def test_internal_hostname_inside_connection_string_suppressed(self):
        text = "redis://default:x@cache.prod.internal:6379"
        tags = self.tagger.scan(text)
        hostname_tags = [t for t in tags if t["pattern"] == "internal_hostname"]
        assert not hostname_tags

    def test_ipv4_inside_url_not_suppressed_same_priority(self):
        text = "http://192.168.1.50:8080/api/data"
        tags = self.tagger.scan(text)
        ipv4_tags = [t for t in tags if t["pattern"] == "ipv4"]
        assert len(ipv4_tags) >= 1


class TestUrlCredentialsBoundary:
    """Tests for URL credentials regex tightening (Fix 3)."""

    def setup_method(self):
        self.tagger = AutoTagger()

    def test_basic_url_credentials(self):
        tags = self.tagger.scan("Connect to https://admin:p4ssw0rd@db.internal.com/api")
        assert any(t["pattern"] == "url_credentials" for t in tags)

    def test_url_credentials_does_not_span_newlines(self):
        """The regex must not match across line boundaries."""
        text = "https://admin\n:password@host.com"
        tags = self.tagger.scan(text)
        url_cred_tags = [t for t in tags if t["pattern"] == "url_credentials"]
        assert not url_cred_tags

    def test_url_credentials_does_not_span_markdown(self):
        """Greedy match across markdown formatting should not happen."""
        text = "Check https://example.com for details.\n\nuser:pass@host"
        tags = self.tagger.scan(text)
        url_cred_tags = [t for t in tags if t["pattern"] == "url_credentials"]
        assert not url_cred_tags

    def test_url_credentials_single_line(self):
        """Proper single-line URL with credentials should match."""
        tags = self.tagger.scan("redis://default:secret@cache.prod.internal:6379/0")
        cred_tags = [t for t in tags if t["pattern"] in ("url_credentials", "connection_string")]
        assert len(cred_tags) >= 1

    def test_url_credentials_bounded_length(self):
        """Extremely long user:pass strings should still be bounded."""
        long_pass = "x" * 300
        text = f"https://admin:{long_pass}@host.com/path"
        tags = self.tagger.scan(text)
        url_cred_tags = [t for t in tags if t["pattern"] == "url_credentials"]
        # The host part after @ would be within the 200-char limit of the host portion
        # but the full match should still be controlled
        assert len(url_cred_tags) <= 1


class TestFalsePositiveRegression:
    """Prose that resembles SQL or phone numbers must not produce false positive tags."""

    def setup_method(self):
        self.tagger = AutoTagger()

    # --- sql_object false positives ---

    def test_from_two_languages_no_sql(self):
        tags = self.tagger.scan("from two different languages")
        sql_tags = [t for t in tags if t["pattern"] == "sql_object"]
        assert not sql_tags

    def test_database_errors_no_sql(self):
        tags = self.tagger.scan("database errors are common")
        sql_tags = [t for t in tags if t["pattern"] == "sql_object"]
        assert not sql_tags

    def test_concatenated_into_sql_no_sql(self):
        tags = self.tagger.scan("concatenated into SQL")
        sql_tags = [t for t in tags if t["pattern"] == "sql_object"]
        assert not sql_tags

    def test_real_select_has_sql_object(self):
        tags = self.tagger.scan("SELECT * FROM users WHERE admin=1")
        assert any(t["pattern"] == "sql_object" for t in tags)

    def test_real_insert_has_sql_object(self):
        tags = self.tagger.scan("INSERT INTO `orders` VALUES (1)")
        assert any(t["pattern"] == "sql_object" for t in tags)

    # --- phone false positives ---

    def test_unix_timestamp_no_phone(self):
        tags = self.tagger.scan("1516239022")
        phone_tags = [t for t in tags if t["pattern"] == "phone"]
        assert not phone_tags

    def test_bare_ten_digits_no_phone(self):
        tags = self.tagger.scan("1234567890")
        phone_tags = [t for t in tags if t["pattern"] == "phone"]
        assert not phone_tags

    def test_dashed_phone_matches(self):
        tags = self.tagger.scan("515-555-0199")
        assert any(t["pattern"] == "phone" for t in tags)

    def test_parenthesized_phone_matches(self):
        tags = self.tagger.scan("(515) 555-0199")
        assert any(t["pattern"] == "phone" for t in tags)


class TestCustomPatterns:
    """Tests for custom YAML pattern loading."""

    def test_load_custom_patterns(self, tmp_path):
        """Custom patterns from YAML are loaded and fire."""
        yaml_file = tmp_path / "custom.yaml"
        yaml_file.write_text(
            "patterns:\n"
            "  credential:\n"
            '    - pattern: "CUSTOM_KEY_[A-Z0-9]{32}"\n'
            '      label: "custom_api_key"\n'
            "      case_sensitive: true\n"
        )
        tagger = AutoTagger(custom_patterns_path=yaml_file)
        tags = tagger.scan("Use CUSTOM_KEY_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345")
        assert any(t["pattern"] == "custom_api_key" for t in tags)

    def test_custom_patterns_merge_with_existing(self, tmp_path):
        """Custom credential patterns fire alongside built-in ones."""
        yaml_file = tmp_path / "custom.yaml"
        yaml_file.write_text(
            "patterns:\n"
            "  credential:\n"
            '    - pattern: "MYTOKEN_[A-Z]{20}"\n'
            '      label: "my_token"\n'
            "      case_sensitive: true\n"
        )
        tagger = AutoTagger(custom_patterns_path=yaml_file)
        text = "MYTOKEN_ABCDEFGHIJKLMNOPQRST and key sk-proj-abc123def456ghi789jkl012mno345"
        tags = tagger.scan(text)
        assert any(t["pattern"] == "my_token" for t in tags)
        assert any(t["pattern"] == "openai_api_key" for t in tags)

    def test_unknown_tag_type_creates_new_category(self, tmp_path):
        """Unknown tag_type in YAML is silently added."""
        yaml_file = tmp_path / "custom.yaml"
        yaml_file.write_text(
            "patterns:\n"
            "  custom_intel:\n"
            '    - pattern: "INTEL-\\\\d{6}"\n'
            '      label: "intel_id"\n'
        )
        tagger = AutoTagger(custom_patterns_path=yaml_file)
        tags = tagger.scan("Found INTEL-123456 in logs")
        assert any(t["tag_type"] == "custom_intel" and t["pattern"] == "intel_id" for t in tags)

    def test_graceful_degradation_no_yaml(self, tmp_path, capsys):
        """When yaml import fails, warn and continue with built-in patterns only."""
        yaml_file = tmp_path / "custom.yaml"
        yaml_file.write_text("patterns:\n  credential:\n    - pattern: X\n      label: x\n")

        import builtins
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "yaml":
                raise ImportError("No module named 'yaml'")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=mock_import):
            tagger = AutoTagger(custom_patterns_path=yaml_file)

        captured = capsys.readouterr()
        assert "pyyaml not installed" in captured.err
        # Built-in patterns still work
        tags = tagger.scan("sk-proj-abc123def456ghi789jkl012mno345")
        assert any(t["pattern"] == "openai_api_key" for t in tags)

    def test_invalid_yaml_file_warns(self, tmp_path, capsys):
        """Malformed YAML doesn't crash — warns and continues."""
        yaml_file = tmp_path / "bad.yaml"
        yaml_file.write_text(": : :\n  - [invalid\n")
        tagger = AutoTagger(custom_patterns_path=yaml_file)
        captured = capsys.readouterr()
        assert "failed to load custom patterns" in captured.err
        # Built-in patterns still work
        tags = tagger.scan("sk-proj-abc123def456ghi789jkl012mno345")
        assert any(t["pattern"] == "openai_api_key" for t in tags)

    def test_case_sensitive_flag(self, tmp_path):
        """case_sensitive: true means exact case matching."""
        yaml_file = tmp_path / "custom.yaml"
        yaml_file.write_text(
            "patterns:\n"
            "  credential:\n"
            '    - pattern: "UPPER_ONLY_[A-Z]{10}"\n'
            '      label: "upper_key"\n'
            "      case_sensitive: true\n"
        )
        tagger = AutoTagger(custom_patterns_path=yaml_file)
        # Uppercase should match
        tags = tagger.scan("UPPER_ONLY_ABCDEFGHIJ")
        assert any(t["pattern"] == "upper_key" for t in tags)
        # Lowercase should NOT match
        tags = tagger.scan("upper_only_abcdefghij")
        assert not any(t["pattern"] == "upper_key" for t in tags)


class TestSuppressionRules:
    """Tests for tag suppression via user rules."""

    def test_suppress_by_value(self):
        rules = [{"value": "192.168.1.50"}]
        tagger = AutoTagger(suppression_rules=rules)
        tags = tagger.scan("The server at 192.168.1.50 is running SSH")
        assert not any(t["tag_value"] == "192.168.1.50" for t in tags)

    def test_suppress_by_type(self):
        rules = [{"type": "sensitive"}]
        tagger = AutoTagger(suppression_rules=rules)
        tags = tagger.scan("Contact admin@internal.corp.com for access. SSN: 123-45-6789")
        assert not any(t["tag_type"] == "sensitive" for t in tags)

    def test_suppress_by_pattern(self):
        rules = [{"pattern": "internal_hostname"}]
        tagger = AutoTagger(suppression_rules=rules)
        tags = tagger.scan("Connected to db-master.internal via port 5432")
        assert not any(t["pattern"] == "internal_hostname" for t in tags)

    def test_suppress_does_not_affect_other_matches(self):
        rules = [{"type": "sensitive"}]
        tagger = AutoTagger(suppression_rules=rules)
        tags = tagger.scan("admin@internal.corp.com and DB_PASSWORD=hunter2secret")
        # Sensitive suppressed but credential should still match
        assert not any(t["tag_type"] == "sensitive" for t in tags)
        assert any(t["tag_type"] == "credential" for t in tags)

    def test_no_suppression_rules(self):
        tagger = AutoTagger(suppression_rules=None)
        tags = tagger.scan("SSN: 123-45-6789")
        assert any(t["pattern"] == "ssn" for t in tags)

    def test_empty_suppression_rules(self):
        tagger = AutoTagger(suppression_rules=[])
        tags = tagger.scan("SSN: 123-45-6789")
        assert any(t["pattern"] == "ssn" for t in tags)

    def test_multiple_suppression_rules(self):
        rules = [
            {"value": "192.168.1.50"},
            {"type": "sensitive"},
            {"pattern": "internal_hostname"},
        ]
        tagger = AutoTagger(suppression_rules=rules)
        text = "192.168.1.50 and admin@corp.com and db-master.internal"
        tags = tagger.scan(text)
        assert not any(t["tag_value"] == "192.168.1.50" for t in tags)
        assert not any(t["tag_type"] == "sensitive" for t in tags)
        assert not any(t["pattern"] == "internal_hostname" for t in tags)
