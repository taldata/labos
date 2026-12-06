import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.app_loader import import_app

LIMIT = 1024 * 1024


class UploadLimitTests(unittest.TestCase):
    """Uploads over MAX_CONTENT_LENGTH must surface as a 413 JSON error, not a 500."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app_module, cls.env_patch = import_app(f"sqlite:///{cls.tmp.name}/test.db")
        cls.app = cls.app_module.app
        cls.app.config.update(TESTING=True, MAX_CONTENT_LENGTH=LIMIT, UPLOAD_FOLDER=f"{cls.tmp.name}/uploads")
        m = cls.app_module
        with cls.app.app_context():
            m.db.create_all()
            dept = m.Department(name="Ops", budget=1000.0)
            m.db.session.add(dept)
            m.db.session.flush()
            user = m.User(username="admin", email="admin@example.com", is_admin=True, department_id=dept.id)
            category = m.Category(name="Office", department_id=dept.id)
            m.db.session.add_all([user, category])
            m.db.session.flush()
            sub = m.Subcategory(name="Paper", category_id=category.id)
            m.db.session.add(sub)
            m.db.session.flush()
            expense = m.Expense(amount=5.0, user_id=user.id, subcategory_id=sub.id)
            m.db.session.add(expense)
            m.db.session.commit()
            cls.user_id = user.id
            cls.expense_id = expense.id

    @classmethod
    def tearDownClass(cls):
        cls.env_patch.stop()
        cls.tmp.cleanup()

    def client(self):
        client = self.app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(self.user_id)
        return client

    def oversized_form(self):
        return {"amount": "10", "invoice": (io.BytesIO(b"x" * (LIMIT + 1)), "invoice.pdf")}

    def assert_413_json(self, response):
        self.assertEqual(response.status_code, 413)
        self.assertTrue(response.is_json)
        self.assertEqual(response.get_json(), {
            "error": "The uploaded files are too large. The maximum total upload size is 1 MB."
        })

    def test_submit_expense_over_limit_returns_413_json(self):
        response = self.client().post("/api/v1/expenses/submit", data=self.oversized_form(),
                                      content_type="multipart/form-data")
        self.assert_413_json(response)

    def test_admin_update_expense_over_limit_returns_413_json(self):
        response = self.client().put(f"/api/v1/admin/expenses/{self.expense_id}", data=self.oversized_form(),
                                     content_type="multipart/form-data")
        self.assert_413_json(response)

    def test_submit_expense_under_limit_still_validates(self):
        response = self.client().post("/api/v1/expenses/submit", data={"amount": "10"},
                                      content_type="multipart/form-data")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json(), {"error": "Missing required field: subcategory_id"})


if __name__ == "__main__":
    unittest.main()
