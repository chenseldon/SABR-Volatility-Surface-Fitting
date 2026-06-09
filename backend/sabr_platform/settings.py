import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    app_name: str = "Curve Lab API"
    environment: str = "local"
    demo_mode: bool = True
    jwt_secret: str = "change-me-before-production"
    jwt_algorithm: str = "HS256"
    database_path: str = "curve_lab.db"
    database_url: str | None = None
    job_mode: str = "thread"
    redis_url: str = "redis://localhost:6379/0"
    allowed_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080"
    )
    max_import_bytes: int = 1_000_000
    max_import_rows: int = 10_000
    max_scenario_cells: int = 625
    alpaca_api_key: str = ""
    alpaca_api_secret: str = ""

    @property
    def origins(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite:///{self.database_path}"


@lru_cache
def get_settings() -> Settings:
    return Settings(
        app_name=os.getenv("CURVE_LAB_APP_NAME", "Curve Lab API"),
        environment=os.getenv("CURVE_LAB_ENVIRONMENT", "local"),
        demo_mode=os.getenv("CURVE_LAB_DEMO_MODE", "true").lower() in {"1", "true", "yes"},
        jwt_secret=os.getenv("CURVE_LAB_JWT_SECRET", "change-me-before-production"),
        jwt_algorithm=os.getenv("CURVE_LAB_JWT_ALGORITHM", "HS256"),
        database_path=os.getenv("CURVE_LAB_DATABASE_PATH", "curve_lab.db"),
        database_url=os.getenv("CURVE_LAB_DATABASE_URL"),
        job_mode=os.getenv("CURVE_LAB_JOB_MODE", "thread"),
        redis_url=os.getenv("CURVE_LAB_REDIS_URL", "redis://localhost:6379/0"),
        allowed_origins=os.getenv(
            "CURVE_LAB_ALLOWED_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080",
        ),
        max_import_bytes=int(os.getenv("CURVE_LAB_MAX_IMPORT_BYTES", "1000000")),
        max_import_rows=int(os.getenv("CURVE_LAB_MAX_IMPORT_ROWS", "10000")),
        max_scenario_cells=int(os.getenv("CURVE_LAB_MAX_SCENARIO_CELLS", "625")),
        alpaca_api_key=os.getenv("CURVE_LAB_ALPACA_API_KEY", ""),
        alpaca_api_secret=os.getenv("CURVE_LAB_ALPACA_API_SECRET", ""),
    )
