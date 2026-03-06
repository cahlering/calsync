"""Application configuration settings."""

from pathlib import Path
from pydantic_settings import BaseSettings

_ENV_FILE = Path(__file__).parent.parent / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Application
    app_name: str = "CalSync"
    debug: bool = False

    # Database
    database_url: str = "sqlite:///./calsync.db"

    # Google Calendar OAuth
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/auth/google/callback"

    # Microsoft Outlook OAuth
    ms_client_id: str = ""
    ms_client_secret: str = ""
    ms_redirect_uri: str = "http://localhost:8000/auth/microsoft/callback"

    # Apple Calendar (CalDAV)
    apple_caldav_url: str = "https://caldav.icloud.com"

    # File storage
    upload_dir: Path = Path("./uploads")

    # Scheduler
    sync_interval_minutes: int = 30
    auto_start_scheduler: bool = False

    # Logging
    log_level: str = "INFO"

    class Config:
        env_file = _ENV_FILE
        env_file_encoding = "utf-8"


settings = Settings()
