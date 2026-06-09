from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    desc,
    insert,
    select,
    update,
)
from sqlalchemy.engine import Engine, RowMapping


metadata = MetaData()
calibration_jobs = Table(
    "calibration_jobs",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("underlying", String(24), nullable=False),
    Column("market", String(8), nullable=False),
    Column("source", String(24), nullable=False),
    Column("valuation_date", String(10), nullable=False),
    Column("status", String(16), nullable=False),
    Column("progress", Integer, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
    Column("error", Text),
    Column("result_json", Text),
)

versioned_objects = Table(
    "versioned_objects",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("object_type", String(24), nullable=False),
    Column("status", String(24), nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("created_by", String(128), nullable=False),
    Column("payload_json", Text, nullable=False),
)


class JobStore:
    def __init__(self, database_url: str):
        if "://" not in database_url:
            database_url = f"sqlite:///{database_url}"
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        self.engine: Engine = create_engine(
            database_url, pool_pre_ping=True, connect_args=connect_args
        )
        metadata.create_all(self.engine)

    def create(self, job: dict) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        record = {
            **job,
            "created_at": now,
            "updated_at": now,
            "error": None,
            "result_json": None,
        }
        with self.engine.begin() as connection:
            connection.execute(insert(calibration_jobs).values(**record))
        return {key: value for key, value in record.items() if key != "result_json"}

    def update(self, job_id: str, **changes) -> None:
        allowed = {"status", "progress", "error", "result"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"unsupported job fields: {unknown}")
        values = {
            ("result_json" if key == "result" else key): (
                json.dumps(value) if key == "result" else value
            )
            for key, value in changes.items()
        }
        values["updated_at"] = datetime.now(timezone.utc).isoformat()
        with self.engine.begin() as connection:
            connection.execute(
                update(calibration_jobs)
                .where(calibration_jobs.c.id == job_id)
                .values(**values)
            )

    def get(self, job_id: str) -> dict | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                select(calibration_jobs).where(calibration_jobs.c.id == job_id)
            ).mappings().first()
        return self._deserialize(row) if row else None

    def list(self, limit: int = 20) -> list[dict]:
        statement = (
            select(calibration_jobs)
            .order_by(desc(calibration_jobs.c.created_at))
            .limit(min(max(limit, 1), 100))
        )
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [self._deserialize(row) for row in rows]

    def create_object(
        self,
        object_id: str,
        object_type: str,
        payload: dict,
        *,
        created_by: str,
        status: str = "ready",
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "id": object_id,
            "object_type": object_type,
            "status": status,
            "created_at": now,
            "created_by": created_by,
            "payload_json": json.dumps(payload),
        }
        with self.engine.begin() as connection:
            connection.execute(insert(versioned_objects).values(**record))
        return {**record, "payload": payload} | {"payload_json": None}

    def update_object(
        self,
        object_id: str,
        *,
        status: str | None = None,
        payload: dict | None = None,
    ) -> None:
        values: dict[str, str] = {}
        if status is not None:
            values["status"] = status
        if payload is not None:
            values["payload_json"] = json.dumps(payload)
        if values:
            with self.engine.begin() as connection:
                connection.execute(
                    update(versioned_objects)
                    .where(versioned_objects.c.id == object_id)
                    .values(**values)
                )

    def find_object(self, object_type: str, predicate) -> dict | None:
        for row in self.list_objects(object_type, limit=100):
            if predicate(row):
                return row
        return None

    def get_object(self, object_id: str, object_type: str | None = None) -> dict | None:
        statement = select(versioned_objects).where(versioned_objects.c.id == object_id)
        if object_type:
            statement = statement.where(versioned_objects.c.object_type == object_type)
        with self.engine.connect() as connection:
            row = connection.execute(statement).mappings().first()
        return self._deserialize_object(row) if row else None

    def list_objects(self, object_type: str, limit: int = 50) -> list[dict]:
        statement = (
            select(versioned_objects)
            .where(versioned_objects.c.object_type == object_type)
            .order_by(desc(versioned_objects.c.created_at))
            .limit(min(max(limit, 1), 100))
        )
        with self.engine.connect() as connection:
            rows = connection.execute(statement).mappings().all()
        return [self._deserialize_object(row) for row in rows]

    @staticmethod
    def _deserialize(row: RowMapping) -> dict:
        value = dict(row)
        raw_result = value.pop("result_json")
        value["result"] = json.loads(raw_result) if raw_result else None
        return value

    @staticmethod
    def _deserialize_object(row: RowMapping) -> dict:
        value = dict(row)
        value["payload"] = json.loads(value.pop("payload_json"))
        return value
