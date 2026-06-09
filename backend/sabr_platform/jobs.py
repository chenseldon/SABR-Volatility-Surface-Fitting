from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from time import sleep
from uuid import uuid4

from .cleaning import apply_put_call_parity_forwards, clean_quotes
from .providers import (
    AlpacaProvider,
    ImportedSnapshotProvider,
    SnapshotProvider,
    TushareProvider,
    YahooProvider,
)
from .settings import get_settings
from .store import JobStore
from .surface import calibrate_surface


class CalibrationService:
    def __init__(
        self,
        store: JobStore,
        *,
        job_mode: str = "thread",
        redis_url: str = "",
        alpaca_api_key: str = "",
        alpaca_api_secret: str = "",
    ):
        self.store = store
        self.job_mode = job_mode
        self.redis_url = redis_url
        self.alpaca_api_key = alpaca_api_key
        self.alpaca_api_secret = alpaca_api_secret
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="calibration")

    def submit(
        self,
        *,
        underlying: str,
        market: str,
        source: str,
        valuation_date: date,
        beta: float,
        market_snapshot_id: str | None = None,
    ) -> dict:
        job_id = f"CAL-{valuation_date:%Y%m%d}-{uuid4().hex[:8].upper()}"
        job = self.store.create(
            {
                "id": job_id,
                "underlying": underlying,
                "market": market,
                "source": source,
                "valuation_date": valuation_date.isoformat(),
                "status": "queued",
                "progress": 0,
            }
        )
        if self.job_mode == "redis":
            from redis import Redis
            from rq import Queue

            connection = Redis.from_url(self.redis_url)
            Queue("curve-lab", connection=connection).enqueue(
                execute_calibration_job_from_environment,
                job_id,
                underlying,
                source,
                valuation_date.isoformat(),
                beta,
                market_snapshot_id,
                job_timeout=300,
                result_ttl=600,
                failure_ttl=86400,
            )
        else:
            self.executor.submit(
                execute_calibration_job_with_store,
                self.store,
                job_id,
                underlying,
                source,
                valuation_date.isoformat(),
                beta,
                market_snapshot_id,
                self.alpaca_api_key,
                self.alpaca_api_secret,
            )
        return job


def execute_calibration_job_from_environment(
    job_id: str,
    underlying: str,
    source: str,
    valuation_date_text: str,
    beta: float,
    market_snapshot_id: str | None,
) -> None:
    execute_calibration_job(
        get_settings().resolved_database_url,
        job_id,
        underlying,
        source,
        valuation_date_text,
        beta,
        market_snapshot_id,
    )


def execute_calibration_job(
    database_url: str,
    job_id: str,
    underlying: str,
    source: str,
    valuation_date_text: str,
    beta: float,
    market_snapshot_id: str | None = None,
) -> None:
    execute_calibration_job_with_store(
        JobStore(database_url),
        job_id,
        underlying,
        source,
        valuation_date_text,
        beta,
        market_snapshot_id,
    )


def execute_calibration_job_with_store(
    store: JobStore,
    job_id: str,
    underlying: str,
    source: str,
    valuation_date_text: str,
    beta: float,
    market_snapshot_id: str | None = None,
    alpaca_api_key: str = "",
    alpaca_api_secret: str = "",
) -> None:
    valuation_date = date.fromisoformat(valuation_date_text)
    try:
        store.update(job_id, status="running", progress=10)
        if source == "imported":
            if not market_snapshot_id:
                raise ValueError("market_snapshot_id is required for imported data")
            provider = ImportedSnapshotProvider(store, market_snapshot_id)
        else:
            provider = (
                AlpacaProvider(
                    api_key=alpaca_api_key or None,
                    api_secret=alpaca_api_secret or None,
                )
                if source == "alpaca"
                else {
                    "snapshot": SnapshotProvider,
                    "yahoo": YahooProvider,
                    "tushare": TushareProvider,
                }[source]()
            )
        chain = provider.option_chain(underlying, valuation_date)
        raw = chain.quotes
        raw, parity_forwards = apply_put_call_parity_forwards(
            raw, allow_parity=raw[0].market == "CN"
        )
        store.update(job_id, progress=35)
        cleaned, rejection_reasons = clean_quotes(raw)
        if not cleaned:
            raise ValueError("all quotes were rejected by data-quality rules")
        store.update(job_id, progress=60)
        result = calibrate_surface(cleaned, beta=beta)
        result["quotes"] = [quote.to_dict() for quote in cleaned]
        result["data_quality"] = {
            "raw_count": len(raw),
            "clean_count": len(cleaned),
            "rejections": rejection_reasons,
        }
        result["metadata"] = {
            "underlying": underlying,
            "source": source,
            "valuation_date": valuation_date.isoformat(),
            "beta": beta,
            "forward_source": (
                "put-call parity"
                if parity_forwards
                else "spot-rate-dividend fallback"
            ),
            "parity_forwards": parity_forwards,
            "market_snapshot_id": market_snapshot_id,
            "provider_diagnostics": chain.diagnostics.to_dict(),
        }
        sleep(0.15)
        store.update(job_id, status="completed", progress=100, result=result)
    except Exception as exc:
        store.update(job_id, status="failed", progress=100, error=str(exc))
