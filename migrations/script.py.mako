from __future__ import annotations

from collections.abc import Sequence
% if upgrades or downgrades:

import sqlalchemy as sa
from alembic import op
% if imports:
${imports}
% endif
% endif

revision: str = "${up_revision}"
% if down_revision is None:
down_revision: str | Sequence[str] | None = None
% elif isinstance(down_revision, str):
down_revision: str | Sequence[str] | None = "${down_revision}"
% else:
down_revision: str | Sequence[str] | None = ${repr(down_revision)}
% endif
% if branch_labels is None:
branch_labels: str | Sequence[str] | None = None
% elif isinstance(branch_labels, str):
branch_labels: str | Sequence[str] | None = "${branch_labels}"
% else:
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
% endif
% if depends_on is None:
depends_on: str | Sequence[str] | None = None
% elif isinstance(depends_on, str):
depends_on: str | Sequence[str] | None = "${depends_on}"
% else:
depends_on: str | Sequence[str] | None = ${repr(depends_on)}
% endif


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
