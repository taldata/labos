import sys
import tempfile
import unittest
from pathlib import Path

import flask_migrate
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.app_loader import import_app

MIGRATIONS = str(ROOT / "migrations")


class MigrationTests(unittest.TestCase):
    """Alembic owns the schema: app import must not create tables, and `flask db upgrade` must work from empty."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app_module, env_patch = import_app(f"sqlite:///{self.tmp.name}/test.db")
        self.addCleanup(env_patch.stop)
        self.app = self.app_module.app
        self.db = self.app_module.db
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.addCleanup(self.db.engine.dispose)

    def head(self):
        return ScriptDirectory(MIGRATIONS).get_current_head()

    def current_revision(self):
        with self.db.engine.connect() as conn:
            return MigrationContext.configure(conn).get_current_revision()

    def upgrade(self):
        flask_migrate.upgrade(directory=MIGRATIONS)

    def assert_schema_matches_models(self):
        with self.db.engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), self.db.metadata)
        self.assertEqual(diff, [])

    def test_single_head(self):
        self.assertEqual(len(ScriptDirectory(MIGRATIONS).get_heads()), 1)

    def test_import_does_not_create_schema(self):
        self.assertEqual(inspect(self.db.engine).get_table_names(), [])

    def test_upgrade_from_empty_database(self):
        self.upgrade()
        self.assertEqual(self.current_revision(), self.head())
        self.assert_schema_matches_models()

    def test_upgrade_at_head_is_a_no_op(self):
        self.upgrade()
        self.db.session.execute(text("INSERT INTO budget_year (year) VALUES (2026)"))
        self.db.session.commit()
        self.upgrade()
        self.assertEqual(self.current_revision(), self.head())
        self.assertEqual(self.db.session.execute(text("SELECT year FROM budget_year")).scalars().all(), [2026])

    def test_upgrade_unstamped_create_all_database(self):
        # Local databases built by the old import-time db.create_all() have the
        # full schema but no alembic_version row.
        self.db.create_all()
        self.db.session.execute(text("INSERT INTO budget_year (year) VALUES (2026)"))
        self.db.session.commit()
        self.upgrade()
        self.assertEqual(self.current_revision(), self.head())
        self.assertEqual(self.db.session.execute(text("SELECT year FROM budget_year")).scalars().all(), [2026])
        self.assert_schema_matches_models()


if __name__ == "__main__":
    unittest.main()
