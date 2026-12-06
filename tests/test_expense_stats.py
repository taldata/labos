import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import event

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.app_loader import import_app


def _sqlite_date_trunc(unit, value):
    # Postgres date_trunc('month', ts), enough for the stats query
    assert unit == "month"
    return value[:7] + "-01 00:00:00.000000"


class ExpenseStatsTests(unittest.TestCase):
    """GET /api/v1/expenses/stats used to 500 on an ambiguous join in the by-category query."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app_module, cls.env_patch = import_app(f"sqlite:///{cls.tmp.name}/test.db")
        cls.app = cls.app_module.app
        cls.app.config.update(TESTING=True)
        db = cls.app_module.db
        with cls.app.app_context():
            event.listen(db.engine, "connect", lambda conn, _: conn.create_function("date_trunc", 2, _sqlite_date_trunc))
            db.engine.dispose()
            db.create_all()
            cls.user_id = cls._seed(cls.app_module)

    @staticmethod
    def _seed(m):
        db = m.db
        dept = m.Department(name="Ops", budget=1000.0)
        db.session.add(dept)
        db.session.flush()
        user = m.User(username="alice", email="alice@example.com", department_id=dept.id)
        other = m.User(username="bob", email="bob@example.com", department_id=dept.id)
        travel = m.Category(name="Travel", department_id=dept.id)
        office = m.Category(name="Office", department_id=dept.id)
        db.session.add_all([user, other, travel, office])
        db.session.flush()
        flights = m.Subcategory(name="Flights", category_id=travel.id)
        paper = m.Subcategory(name="Paper", category_id=office.id)
        db.session.add_all([flights, paper])
        db.session.flush()
        now = datetime.now()

        def expense(owner, sub, amount, status="approved", days_ago=1, amount_ils=None):
            return m.Expense(amount=amount, amount_ils=amount_ils, user_id=owner.id, subcategory_id=sub.id,
                             status=status, date=now - timedelta(days=days_ago))

        db.session.add_all([
            expense(user, flights, 100.0, amount_ils=370.0),
            expense(user, flights, 30.0),
            expense(user, paper, 20.0),
            expense(user, paper, 999.0, status="pending"),
            expense(user, paper, 999.0, days_ago=400),
            expense(other, paper, 999.0),
        ])
        db.session.commit()
        return user.id

    @classmethod
    def tearDownClass(cls):
        cls.env_patch.stop()
        cls.tmp.cleanup()

    def get_stats(self):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(self.user_id)
        return client.get("/api/v1/expenses/stats")

    def test_stats_returns_monthly_and_category_totals(self):
        response = self.get_stats()
        self.assertEqual(response.status_code, 200, response.get_json())
        body = response.get_json()
        self.assertEqual(sorted(zip(body["by_category"]["labels"], body["by_category"]["data"])),
                         [("Office", 20.0), ("Travel", 400.0)])
        self.assertEqual(sum(body["monthly"]["data"]), 420.0)
        for label in body["monthly"]["labels"]:
            datetime.strptime(label, "%b %Y")

    def test_stats_requires_login(self):
        self.assertEqual(self.app.test_client().get("/api/v1/expenses/stats").status_code, 401)


if __name__ == "__main__":
    unittest.main()
