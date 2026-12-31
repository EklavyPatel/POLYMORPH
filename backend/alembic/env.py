from sqlalchemy import create_engine

from alembic import context
from polymorph.config import Settings
from polymorph.schema_v1 import metadata

engine = create_engine(context.config.attributes.get("url") or Settings.load().url)
with engine.connect() as conn:
    context.configure(connection=conn, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
