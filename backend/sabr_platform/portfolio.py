from __future__ import annotations

import csv
import io
import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal

from .store import JobStore


@dataclass(frozen=True)
class InstrumentSpec:
    instrument_id: str
    asset_class: Literal["equity", "etf", "index", "future", "option"]
    underlying: str
    exchange: str
    currency: str
    multiplier: float
    exercise_style: Literal["none", "european", "american"]
    settlement: Literal["cash", "physical"]
    option_type: Literal["call", "put"] | None = None
    strike: float | None = None
    expiry: str | None = None
    underlying_type: Literal["spot", "future"] = "spot"

    def to_dict(self) -> dict:
        return asdict(self)


INSTRUMENTS = {
    row.instrument_id: row
    for row in [
        InstrumentSpec("SPY", "etf", "SPY", "ARCA", "USD", 1, "none", "physical"),
        InstrumentSpec(
            "SPY-20261218-C-600", "option", "SPY", "CBOE", "USD", 100,
            "american", "physical", "call", 600, "2026-12-18",
        ),
        InstrumentSpec(
            "SPY-20261218-P-560", "option", "SPY", "CBOE", "USD", 100,
            "american", "physical", "put", 560, "2026-12-18",
        ),
        InstrumentSpec("510300", "etf", "510300", "SSE", "CNY", 1, "none", "physical"),
        InstrumentSpec(
            "510300-20261223-C-4.10", "option", "510300", "SSE", "CNY", 10000,
            "european", "physical", "call", 4.10, "2026-12-23",
        ),
        InstrumentSpec(
            "510300-20261223-P-3.90", "option", "510300", "SSE", "CNY", 10000,
            "european", "physical", "put", 3.90, "2026-12-23",
        ),
    ]
}

POSITION_COLUMNS = ("portfolio", "book", "instrument_id", "quantity", "cost_price")
MAX_CSV_BYTES = 1_000_000
MAX_POSITION_ROWS = 10_000
MAX_TEXT_LENGTH = 128
MAX_ABS_QUANTITY = 1_000_000_000


class InstrumentRepository:
    def __init__(self, store: JobStore):
        self.store = store

    def get(self, instrument_id: str) -> InstrumentSpec | None:
        built_in = INSTRUMENTS.get(instrument_id)
        if built_in:
            return built_in
        stored = self.store.get_object(instrument_id, "instrument")
        return InstrumentSpec(**stored["payload"]) if stored else None

    def list(self) -> list[InstrumentSpec]:
        dynamic = [
            InstrumentSpec(**row["payload"])
            for row in self.store.list_objects("instrument", limit=100)
        ]
        return list(INSTRUMENTS.values()) + dynamic

    def save(self, spec: InstrumentSpec, *, created_by: str) -> InstrumentSpec:
        existing = self.get(spec.instrument_id)
        if existing:
            if existing != spec:
                raise ValueError(f"instrument_id {spec.instrument_id} has conflicting terms")
            return existing
        self.store.create_object(
            spec.instrument_id,
            "instrument",
            spec.to_dict(),
            created_by=created_by,
        )
        return spec


def _resolve_instrument(repository, instrument_id: str) -> InstrumentSpec | None:
    if repository is None:
        return INSTRUMENTS.get(instrument_id)
    if isinstance(repository, dict):
        return repository.get(instrument_id)
    return repository.get(instrument_id)


def validate_positions(
    rows: list[dict],
    repository=None,
    *,
    first_line: int = 1,
) -> tuple[list[dict], list[dict]]:
    positions: list[dict] = []
    errors: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for offset, row in enumerate(rows):
        line_number = first_line + offset
        instrument_id = (row.get("instrument_id") or "").strip()
        key = (
            (row.get("portfolio") or "").strip(),
            (row.get("book") or "").strip(),
            instrument_id,
        )
        try:
            if not key[0] or not key[1]:
                raise ValueError("portfolio and book are required")
            if any(len(value) > MAX_TEXT_LENGTH for value in key):
                raise ValueError(f"text fields must be at most {MAX_TEXT_LENGTH} characters")
            if _resolve_instrument(repository, instrument_id) is None:
                raise ValueError("unknown instrument_id")
            if key in seen:
                raise ValueError("duplicate portfolio/book/instrument row")
            quantity = float(row["quantity"])
            cost_price = float(row["cost_price"])
            if not math.isfinite(quantity) or not math.isfinite(cost_price):
                raise ValueError("quantity and cost_price must be finite")
            if abs(quantity) > MAX_ABS_QUANTITY:
                raise ValueError("quantity exceeds the supported limit")
            if cost_price < 0:
                raise ValueError("cost_price cannot be negative")
            seen.add(key)
            positions.append(
                {
                    "portfolio": key[0],
                    "book": key[1],
                    "instrument_id": instrument_id,
                    "quantity": quantity,
                    "cost_price": cost_price,
                }
            )
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(
                {"line": line_number, "instrument_id": instrument_id, "error": str(exc)}
            )
    return positions, errors


def parse_positions_csv(
    content: str,
    repository=None,
) -> tuple[list[dict], list[dict]]:
    if len(content.encode("utf-8")) > MAX_CSV_BYTES:
        raise ValueError("portfolio CSV exceeds the 1 MB local import limit")
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    missing = [column for column in POSITION_COLUMNS if column not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"missing required columns: {', '.join(missing)}")

    rows: list[dict] = []
    for line_number, row in enumerate(reader, start=2):
        if line_number > MAX_POSITION_ROWS + 1:
            raise ValueError(f"portfolio CSV exceeds {MAX_POSITION_ROWS} data rows")
        rows.append(row)
    return validate_positions(rows, repository, first_line=2)


def maturity(expiry: str | None, valuation_date: date) -> float:
    if not expiry:
        return 0.0
    return max((date.fromisoformat(expiry) - valuation_date).days / 365.0, 0.0)
