from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]

DEVICE_SCOPES = ("measurements:write", "ecg:write")
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "ambulance-backend"
JWT_AUDIENCE = "device-api"
MIN_JWT_SECRET_LEN = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "dev"
    database_url: str = f"sqlite+aiosqlite:///{BASE_DIR / 'data' / 'app.db'}"
    sql_echo: bool = False
    sqlite_busy_timeout_ms: int = 5000

    # Optional at import so migrations / seed / CLI run without it; the API refuses to start without it.
    jwt_secret: SecretStr | None = None
    jwt_ttl_minutes: int = 15

    # Browser origins allowed to call the API (CORS) and to open the live WebSocket.
    # In .env as JSON: CORS_ORIGINS=["https://localhost:5173"]
    cors_origins: list[str] = [
        "https://localhost:5173",
        "http://localhost:5173",
        "https://localhost:3000",
        "http://localhost:3000",
    ]

    page_default_limit: int = 20
    page_max_limit: int = 100

    def require_jwt_secret(self) -> str:
        secret = self.jwt_secret.get_secret_value() if self.jwt_secret else ""
        if len(secret) < MIN_JWT_SECRET_LEN:
            raise RuntimeError(
                f"JWT_SECRET must be set (>= {MIN_JWT_SECRET_LEN} chars) in .env. "
                'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        return secret


@lru_cache
def get_settings() -> Settings:
    return Settings()
