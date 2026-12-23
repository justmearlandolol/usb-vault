"""Application settings.

All configuration is environment driven. Nothing here is ever hardcoded to a
specific drive letter or mount path.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Server (must stay loopback-only) ---
    host: str = "127.0.0.1"
    port: int = 8000

    # --- PostgreSQL (metadata only) ---
    database_url: str = "postgresql+psycopg://usbvault:usbvault@127.0.0.1:5432/usbvault"

    # --- Storage ---
    # Optional default USB root; a runtime registration (Settings -> Storage)
    # stored in the database takes precedence.
    storage_root: str = ""
    trash_dir_name: str = ".usb-vault-trash"

    # --- Limits ---
    max_upload_bytes: int = 10 * 1024 * 1024 * 1024  # 10 GiB
    max_path_depth: int = 64
    device_poll_seconds: int = 5
    sync_walk_cap: int = 200_000  # safety cap when counting/indexing

    # --- Security ---
    # Extra DNS-rebinding guard on the Host header. Off by default because the
    # server already binds to loopback only; enable for stricter hardening.
    strict_host_check: bool = False

    @property
    def is_loopback(self) -> bool:
        return self.host in ("127.0.0.1", "localhost", "::1")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
