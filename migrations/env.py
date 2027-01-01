from __future__ import annotations

from alembic import context

import tokenplatform.storage.database.models
from tokenplatform.storage.database.migration import MigrationEnvironment


MigrationEnvironment(context.config).run()
