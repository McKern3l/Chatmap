"""Tests for auto-tag regex engine."""

from chatmap.tagger import AutoTagger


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
