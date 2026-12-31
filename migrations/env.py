from __future__ import annotations

from alembic import context

from tokenplatform.storage.database.migration import MigrationEnvironment


MigrationEnvironment(context.config).run()
