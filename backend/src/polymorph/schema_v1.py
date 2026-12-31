"""Frozen metadata for revision 001. Create a new revision for future edits."""

from sqlalchemy import JSON, Column, ForeignKey, Index, Integer, MetaData, String, Table

metadata = MetaData()


def record(name: str, *links: str) -> Table:
    t = Table(
        name,
        metadata,
        Column("id", String(36), primary_key=True),
        *[
            Column(k, String(36), ForeignKey(k + ".id"), index=True, nullable=False)
            for k in links
        ],
        Column("created", String(40), index=True, nullable=False),
        Column("status", String(50), index=True, nullable=False),
        Column("version", Integer, nullable=False),
        Column("digest", String(64), index=True),
        Column("body", JSON, nullable=False),
    )
    return t


record("projects")
record("snapshots", "projects")
record("files", "snapshots")
record("analyses", "snapshots")
record("modules", "analyses")
record("dependencies", "analyses")
record("plans", "projects", "analyses")
record("jobs", "projects", "snapshots")
record("candidates", "jobs")
record("attempts", "candidates")
record("requests", "attempts")
record("results", "requests")
record("decisions", "jobs")
record("assemblies", "jobs")
record("rollbacks", "jobs")
record("reports", "jobs")
events = Table(
    "events",
    metadata,
    Column("event_id", Integer, primary_key=True),
    Column("job_id", ForeignKey("jobs.id")),
    Column("body", JSON),
)
Index("ix_replay", events.c.job_id, events.c.event_id)
