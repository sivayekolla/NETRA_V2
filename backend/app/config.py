"""Runtime configuration, read once from the environment."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    site_id: str = "NETRA-3-DEMO"
    site_name: str = "Demo Concourse"
    tz: str = "Asia/Kolkata"

    # Site geo-coordinates, used by the LMS solar scheduler to work out
    # local sunrise/sunset. Defaults to Hyderabad.
    site_lat: float = 17.3850
    site_lon: float = 78.4867

    database_url: str = "postgresql+asyncpg://netra:netra@postgres:5432/netra"
    redis_url: str = "redis://redis:6379/0"

    mqtt_host: str = "mosquitto"
    mqtt_port: int = 8883
    mqtt_username: str = "netra_edge"
    mqtt_password: str = ""
    mqtt_tls_enabled: bool = True
    mqtt_ca_cert: str = "/certs/ca.crt"

    minio_endpoint: str = "minio:9000"
    minio_root_user: str = "netra"
    minio_root_password: str = ""
    minio_bucket_clips: str = "netra-clips"
    minio_bucket_faces: str = "netra-faces"
    minio_secure: bool = False

    qdrant_url: str = "http://qdrant:6333"
    qdrant_collection: str = "netra_faces"

    jwt_secret: str = "insecure-dev-secret"
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 30
    refresh_token_ttl_days: int = 7
    bootstrap_admin_email: str = "admin@netra.local"
    bootstrap_admin_password: str = ""

    frs_enabled: bool = False
    frs_match_threshold: float = 0.42
    frs_watchlist_only: bool = True

    retention_event_clip_days: int = 90

    cors_origins: list[str] = ["http://localhost:3000"]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
