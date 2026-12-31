"""${message}"""
import sqlalchemy as sa
from alembic import op
${imports if imports else ""}
revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}

def upgrade() -> None:
    ${upgrades if upgrades else 'raise RuntimeError("Review migration before applying")'}

def downgrade() -> None:
    ${downgrades if downgrades else 'raise RuntimeError("Downgrade requires review")'}
