from datetime import UTC, datetime
from uuid import uuid4

from alembic.config import Config
from sqlalchemy import create_engine, event, func, select

from alembic import command

from .config import ROOT
from .schema_v1 import events, metadata


def uid() -> str:
    return str(uuid4())


def now() -> str:
    return datetime.now(UTC).isoformat()


class Problem(Exception):
    def __init__(self, message: str, code: int = 422):
        self.message = message
        self.code = code
        super().__init__(message)


class Store:
    def __init__(self, url: str):
        cfg = Config(str(ROOT / "backend/alembic.ini"))
        cfg.attributes["url"] = url
        command.upgrade(cfg, "head")
        self.engine = create_engine(url)
        if self.engine.dialect.name == "sqlite":

            @event.listens_for(self.engine, "connect")
            def configure(db, rec):
                db.execute("pragma foreign_keys=on")
                db.execute("pragma busy_timeout=5000")

    def transaction(self):
        return self.engine.begin()


class Repo:
    def __init__(self, conn):
        self.conn = conn

    def put(self, name: str, body: dict, **links) -> dict:
        t = metadata.tables[name]
        obj = {
            "id": uid(),
            "created": now(),
            "status": "CREATED",
            "version": 1,
            **body,
            **links,
        }
        self.conn.execute(
            t.insert().values(
                body=obj, **{k: v for k, v in obj.items() if k in t.c and k != "body"}
            )
        )
        return obj

    def update(self, table_name: str, obj: dict, **changes) -> dict:
        t = metadata.tables[table_name]
        new = {**obj, **changes, "version": obj["version"] + 1}
        res = self.conn.execute(
            t.update()
            .where(t.c.id == obj["id"], t.c.version == obj["version"])
            .values(body=new, version=new["version"], status=new["status"])
        )
        if not res.rowcount:
            raise Problem("Concurrent update", 409)
        return new

    def get(self, name: str, key: str) -> dict:
        t = metadata.tables[name]
        row = self.conn.scalar(select(t.c.body).where(t.c.id == key))
        if row is None:
            raise Problem("Resource not found", 404)
        return row

    def rows(
        self, name: str, limit=None, offset=0, latest=False, **filters
    ) -> list[dict]:
        t = metadata.tables[name]
        q = (
            select(t.c.body)
            .filter_by(**filters)
            .order_by(t.c.created.desc() if latest else t.c.created, t.c.id)
        )
        return list(self.conn.scalars(q.offset(offset).limit(limit)))

    def one(self, name: str, **filters) -> dict | None:
        return next(iter(self.rows(name, 1, latest=True, **filters)), None)

    def count(self, name: str, **filters) -> int:
        return self.conn.scalar(
            select(func.count()).select_from(metadata.tables[name]).filter_by(**filters)
        )

    def emit(self, job: dict, kind: str, **details):
        self.conn.execute(
            events.insert().values(
                job_id=job["id"],
                body=dict(
                    job_id=job["id"],
                    type=kind,
                    stage=job["status"],
                    timestamp=now(),
                    **details,
                ),
            )
        )

    def replay(self, key: str, last: int):
        return [
            dict(body, event_id=i)
            for i, body in self.conn.execute(
                select(events.c.event_id, events.c.body)
                .where(events.c.job_id == key, events.c.event_id > last)
                .order_by(events.c.event_id)
                .limit(100)
            )
        ]
