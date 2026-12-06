import importlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

NOT_CONFIGURED = {
    "success": False,
    "warning": "OCR service not configured",
    "message": "Document uploaded but OCR is not available. Please enter data manually.",
    "extracted_data": {"amount": None, "purchase_date": None},
    "filename": "receipt.pdf",
}


class OcrRoutesWithoutCredentialsTests(unittest.TestCase):
    """The expense submission OCR endpoints must degrade gracefully when AZURE_FORM_RECOGNIZER_KEY is unset."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        env = {
            "DATABASE_URL": f"sqlite:///{cls.tmp.name}/test.db",
            "FLASK_ENV": "development",
        }
        cls.env_patch = mock.patch.dict(os.environ, env)
        cls.env_patch.start()
        os.environ.pop("AZURE_FORM_RECOGNIZER_KEY", None)
        with mock.patch("dotenv.load_dotenv"):
            sys.modules.pop("app", None)
            sys.modules.pop("config", None)
            cls.app_module = importlib.import_module("app")
        cls.app = cls.app_module.app
        cls.app.config.update(TESTING=True, LOGIN_DISABLED=True, UPLOAD_FOLDER=os.path.join(cls.tmp.name, "uploads"))

    @classmethod
    def tearDownClass(cls):
        cls.env_patch.stop()
        cls.tmp.cleanup()

    def post_document(self, url):
        client = self.app.test_client()
        return client.post(
            url,
            data={"document": (io.BytesIO(b"%PDF-1.4 fake"), "receipt.pdf")},
            content_type="multipart/form-data",
        )

    def test_app_starts_without_ocr_client(self):
        self.assertIsNone(self.app_module.processor.document_analysis_client)
        self.assertEqual(self.app.test_client().get("/health").status_code, 200)

    def test_typed_ocr_endpoints_return_not_configured_warning(self):
        for url in ("/api/expense/process-expense", "/api/expense/process-receipt", "/api/expense/process-quote"):
            with self.subTest(url=url):
                response = self.post_document(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json(), NOT_CONFIGURED)
                self.assertFalse(os.path.exists(os.path.join(self.app.config["UPLOAD_FOLDER"], "temp", "receipt.pdf")))

    def test_generic_endpoint_returns_skipped_status(self):
        response = self.post_document("/api/expense/process-document")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "success": True,
            "extracted_data": {
                "amount": None,
                "purchase_date": None,
                "document_type": None,
                "confidence": 0,
                "processing_status": "skipped_no_service",
            },
            "filename": "receipt.pdf",
        })


if __name__ == "__main__":
    unittest.main()
