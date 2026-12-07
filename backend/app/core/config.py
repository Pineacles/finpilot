import ipaddress
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import model_validator
from pydantic_settings import BaseSettings

ENVIRONMENTS = ("production", "development", "test")
LOOPBACK_BIND_HOSTS = ("127.0.0.1", "::1", "localhost")


class ConfigProblems(ValueError):
    """Raised by the settings validator; `problems` holds one message per bad variable."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


# Database passwords nobody should run with: example values from tutorials and from this repo.
PLACEHOLDER_DB_PASSWORDS = frozenset(
    {
        "changeme",
        "change-me",
        "change_me",
        "password",
        "passw0rd",
        "postgres",
        "finpilot",
        "finpilot_dev",
        "secret",
        "example",
        "admin",
        "123456",
        "12345678",
    }
)


def db_password_problem(database_url: str) -> str | None:
    """Why the password inside `database_url` is a known placeholder, or None."""
    try:
        password = urlsplit(database_url).password
    except ValueError:
        return None
    if password is None:
        return None
    lowered = password.lower()
    if lowered in PLACEHOLDER_DB_PASSWORDS or lowered.startswith(("changeme", "change-me", "your-")):
        return "DATABASE_URL (POSTGRES_PASSWORD) is a placeholder: generate a random one"
    return None


def fernet_keys_problem(keys: str) -> str | None:
    """Why `keys` (comma-separated Fernet keys) is unusable, or None when every key parses."""
    parts = [k.strip() for k in keys.split(",") if k.strip()]
    if not parts:
        return "it is empty"
    for part in parts:
        try:
            Fernet(part.encode())
        except (ValueError, TypeError):
            return "it contains a value that is not a valid Fernet key (32 url-safe base64 bytes)"
    return None


def _bad_origin(origin: str) -> bool:
    parts = urlsplit(origin.strip())
    return parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/")


def is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://finpilot:finpilot_dev@localhost:5432/finpilot"
    # production (default), development or test. Anything else refuses to start.
    ENVIRONMENT: str = "production"
    # Echo SQL statements to the log. Refused in production. Bound parameters are never logged.
    SQL_ECHO: bool = False

    # The most different counterparties one categorization rule may match (a rule for one merchant
    # matches one). A rule that would catch more is refused when it is saved; raise this only if
    # you want broader rules.
    RULE_MAX_COUNTERPARTIES: int = 1

    # ISO 4217 code used for new accounts and users when nothing else is given.
    DEFAULT_CURRENCY: str = "CHF"
    # IANA timezone used for "today" and month boundaries when a user has none.
    APP_TIMEZONE: str = "Europe/Zurich"

    # --- Authentication and sessions (P1-07) ---
    # Comma-separated origins the browser app is served from, for the CSRF
    # Origin check (e.g. "https://finpilot.example.com"). Required in production
    # and there every origin must be https. Empty = no browser origin is accepted,
    # so cookie-authenticated writes fail closed.
    APP_ORIGINS: str = ""
    # Secure cookie with the `__Host-` prefix. May be false only when ENVIRONMENT=development.
    COOKIE_SECURE: bool = True
    SESSION_IDLE_DAYS: int = 7
    SESSION_TTL_DAYS: int = 30
    # Failed logins for one account across ALL client IPs within an hour that lock the account
    # for everyone (15 minutes). Far above the per-(account, IP) limit of 5, so a stranger who
    # knows the e-mail address cannot keep the owner out, but a distributed guesser is throttled.
    LOGIN_ACCOUNT_CEILING: int = 50
    # --- end authentication block ---

    # Fernet key(s) (comma-separated; the first encrypts, all decrypt) used to
    # encrypt mail, AI and agent credentials at rest. Required in production;
    # there is no plaintext mode. Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Losing the key makes the encrypted settings unreadable (re-enter them).
    TOKEN_ENCRYPTION_KEY: str = ""

    # Hostnames that user-supplied AI/search URLs may reach even though they
    # resolve to private addresses (e.g. "ollama,searxng,host.docker.internal").
    # Everything else must resolve to a public address (SSRF guard). Empty by default.
    # DANGEROUS on a public deployment: every listed host is exempt from the guard.
    ALLOWED_PRIVATE_HOSTS: str = ""

    # TLS ports the mail reader may connect to (comma separated). 993 is IMAP over TLS.
    MAIL_ALLOWED_PORTS: str = "993"

    # Honour CF-Connecting-IP / X-Forwarded-For for rate limiting. Off by
    # default: only enable when every request reaches the app through a proxy
    # that sets or overwrites those headers (e.g. a Cloudflare tunnel in front
    # of the web container). Otherwise a client can pick its own rate bucket.
    TRUST_PROXY_HEADERS: bool = False
    # Address the published API port is bound to on the host (docker-compose passes BIND_HOST).
    # Only used for the startup warning about TRUST_PROXY_HEADERS; empty = unknown.
    BIND_HOST: str = ""

    # --- Request body limits (enforced before routing and auth, see core/body_limit.py) ---
    # JSON and form routes, the phone notification endpoint, and the two file upload caps (the
    # latter apply only to the exact upload paths; multipart is refused everywhere else).
    MAX_BODY_BYTES: int = 64 * 1024
    MAX_INGEST_BODY_BYTES: int = 8 * 1024
    MAX_STATEMENT_UPLOAD_BYTES: int = 20 * 1024 * 1024
    MAX_BROKER_UPLOAD_BYTES: int = 10 * 1024 * 1024
    # Parts (fields and files) a multipart upload may contain.
    MAX_MULTIPART_PARTS: int = 20

    # PDF text extraction runs in a child process with these limits (address space in MB, and
    # a wall-clock/CPU timeout in seconds); a PDF that exceeds them is refused as unreadable.
    PDF_PARSE_MEMORY_MB: int = 1024
    PDF_PARSE_TIMEOUT_SECONDS: int = 30

    # Comma-separated connector codes to hide (for example "postfinance_pdf,generic_csv").
    # Disabled connectors are not offered by the API and are never picked when sniffing files.
    CONNECTORS_DISABLED: str = ""

    # Keep the encrypted original of every imported file (needs TOKEN_ENCRYPTION_KEY), so a statement
    # can be parsed again after a parser fix. Set false to store no raw files.
    IMPORT_KEEP_RAW: bool = True

    # --- Background jobs (P2-05) ---
    # Run the in-process job runner (snapshots, quotes, cleanup, backup check). On in the api
    # container; tests turn it off. Only one runner executes at a time (Postgres advisory lock).
    JOBS_ENABLED: bool = True
    # How often the runner looks for due jobs, and the random delay (up to this many seconds)
    # added to each due time so jobs do not all fire together.
    JOBS_TICK_SECONDS: int = 15
    JOBS_JITTER_SECONDS: int = 30
    # Raw bank-notification text kept for unparsed messages is cleared after this many days.
    RAW_PAYLOAD_RETENTION_DAYS: int = 90
    # File the backup service writes after each successful dump (docker compose mounts the
    # backup volume read-only at /backups). Empty = backups are not configured, which is not a failure.
    BACKUP_STATUS_FILE: str = ""
    # A backup older than this many hours is reported as stale.
    BACKUP_STALE_HOURS: int = 36
    # --- end background jobs block ---

    # AI Analysis
    ANTHROPIC_API_KEY: str = ""
    ANALYSIS_MODEL: str = "claude-haiku-4-5-20251001"

    model_config = {"env_file": ".env", "extra": "ignore"}

    @model_validator(mode="after")
    def _check_environment_rules(self) -> "Settings":
        """Refuse to start with a configuration that is unsafe for the environment.

        Every problem is collected so one start attempt names all of them.
        """
        if self.ENVIRONMENT not in ENVIRONMENTS:
            raise ConfigProblems(
                [f"ENVIRONMENT={self.ENVIRONMENT!r} is not valid: use one of {', '.join(ENVIRONMENTS)}"]
            )
        problems: list[str] = []
        production = self.ENVIRONMENT == "production"
        if not self.COOKIE_SECURE and self.ENVIRONMENT != "development":
            problems.append("COOKIE_SECURE=false is allowed only with ENVIRONMENT=development")
        placeholder = db_password_problem(self.DATABASE_URL) if production else None
        if placeholder:
            problems.append(placeholder)
        if production and self.SQL_ECHO:
            problems.append("SQL_ECHO=true is not allowed with ENVIRONMENT=production")
        key = self.TOKEN_ENCRYPTION_KEY.strip()
        if key or production:
            reason = fernet_keys_problem(key)
            if reason:
                problems.append(
                    f"TOKEN_ENCRYPTION_KEY is unusable: {reason}. Generate one with: "
                    'python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
                )
        if production:
            origins = [o for o in self.APP_ORIGINS.split(",") if o.strip()]
            if not origins:
                problems.append(
                    "APP_ORIGINS is required in production: set it to the https origin(s) the app is "
                    "served from, e.g. https://finpilot.example.com"
                )
            elif any(_bad_origin(o) for o in origins):
                problems.append("APP_ORIGINS must contain only https origins (scheme and host, no path)")
        if problems:
            raise ConfigProblems(problems)
        return self

    def startup_warnings(self) -> list[str]:
        """Non-fatal configuration problems, logged at startup."""
        warnings: list[str] = []
        if self.TRUST_PROXY_HEADERS and self.BIND_HOST and not is_loopback_host(self.BIND_HOST):
            warnings.append(
                f"TRUST_PROXY_HEADERS=true while BIND_HOST={self.BIND_HOST} is not loopback: anything that "
                "can reach the port directly can forge its client IP and dodge rate limits. "
                "Bind to 127.0.0.1 and put the trusted proxy in front."
            )
        if self.TRUST_PROXY_HEADERS and self.ENVIRONMENT == "production" and not self.BIND_HOST:
            warnings.append(
                "TRUST_PROXY_HEADERS=true: make sure the only path to the app is a trusted reverse "
                "proxy and the ports are bound to loopback (set BIND_HOST to let this check run)."
            )
        if not self.TRUST_PROXY_HEADERS and any(
            o.strip().lower().startswith("https://") for o in self.APP_ORIGINS.split(",")
        ):
            warnings.append(
                "APP_ORIGINS is https but TRUST_PROXY_HEADERS=false: behind a reverse proxy or tunnel every "
                "visitor shares the proxy's address, so rate limits and the login lockout see one client. "
                "Set TRUST_PROXY_HEADERS=true (and HSTS_ENABLED=true) when the only way in is that proxy."
            )
        if self.ALLOWED_PRIVATE_HOSTS.strip() and self.ENVIRONMENT == "production":
            warnings.append(
                "ALLOWED_PRIVATE_HOSTS is set: those hosts bypass the SSRF guard. "
                "Dangerous on a public deployment."
            )
        if not self.TOKEN_ENCRYPTION_KEY.strip():
            warnings.append("TOKEN_ENCRYPTION_KEY is empty: storing credentials (secret settings) will fail.")
        return warnings


settings = Settings()
