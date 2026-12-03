import os
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BRIDGE_DIR = Path(__file__).resolve().parent


class BridgeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BRIDGE_DIR / ".env", env_file_encoding="utf-8", extra="ignore")

    serial_port: str = "COM3" if os.name == "nt" else "/dev/ttyUSB0"  # "-" = stdin
    serial_baud: int = 115200

    api_base_url: str = "https://localhost:8443"
    ca_file: Path
    client_id: str
    client_secret: SecretStr

    queue_max: int = 1000
    http_timeout: float = 10.0
    reconnect_delay: float = 2.0
    max_backoff: float = 30.0
    token_refresh_margin: float = 60.0  # refresh this many seconds before expiry
    max_line_bytes: int = 256 * 1024
    log_level: str = "INFO"

    @field_validator("api_base_url")
    @classmethod
    def https_only(cls, v: str) -> str:
        if not v.startswith("https://"):
            raise ValueError("API_BASE_URL must be https:// (the bridge always verifies TLS)")
        return v.rstrip("/")

    @field_validator("ca_file")
    @classmethod
    def ca_relative_to_bridge(cls, v: Path) -> Path:
        path = v if v.is_absolute() else (BRIDGE_DIR / v)
        if not path.is_file():
            raise ValueError(f"CA_FILE not found: {path}")
        return path.resolve()
