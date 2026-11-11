from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://finpilot:finpilot_dev@localhost:5432/finpilot"
    ENVIRONMENT: str = "development"

    # ISO 4217 code used for new accounts and users when nothing else is given.
    DEFAULT_CURRENCY: str = "CHF"
    # IANA timezone used for "today" and month boundaries when a user has none.
    APP_TIMEZONE: str = "Europe/Zurich"

    # --- Authentication and sessions (P1-07) ---
    # Comma-separated origins the browser app is served from, for the CSRF
    # Origin check (e.g. "http://localhost:3000,https://app.example.com").
    # Empty = no browser origin is accepted, so cookie-authenticated writes fail closed.
    APP_ORIGINS: str = ""
    # Secure cookie with the `__Host-` prefix. May be false only when ENVIRONMENT=development.
    COOKIE_SECURE: bool = True
    SESSION_IDLE_DAYS: int = 7
    SESSION_TTL_DAYS: int = 30
    # --- end authentication block ---

    # Fernet key(s) (comma-separated; the first encrypts, all decrypt) used to
    # encrypt Gmail, AI and agent credentials at rest. Empty = they
    # are stored in plaintext. Generate with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Losing the key makes the encrypted settings unreadable (re-enter them).
    TOKEN_ENCRYPTION_KEY: str = ""

    # Hostnames that user-supplied AI/search URLs may reach even though they
    # resolve to private addresses (e.g. "ollama,searxng,host.docker.internal").
    # Everything else must resolve to a public address (SSRF guard).
    ALLOWED_PRIVATE_HOSTS: str = ""

    # Honour CF-Connecting-IP / X-Forwarded-For for rate limiting. Off by
    # default: only enable when every request reaches the app through a proxy
    # that sets or overwrites those headers (e.g. a Cloudflare tunnel in front
    # of the web container). Otherwise a client can pick its own rate bucket.
    TRUST_PROXY_HEADERS: bool = False

    # AI Analysis
    ANTHROPIC_API_KEY: str = ""
    ANALYSIS_MODEL: str = "claude-haiku-4-5-20251001"

    model_config = {"env_file": ".env", "extra": "ignore"}

    @model_validator(mode="after")
    def _cookie_secure_only_relaxed_in_development(self) -> "Settings":
        if not self.COOKIE_SECURE and self.ENVIRONMENT != "development":
            raise ValueError("COOKIE_SECURE=false is allowed only with ENVIRONMENT=development")
        return self


settings = Settings()
