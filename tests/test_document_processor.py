import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests
from azure.ai.documentintelligence.models import AnalyzeResult, DocumentField
from azure.core.exceptions import HttpResponseError
from azure.core.pipeline.transport import HttpTransport
from azure.core.rest._requests_basic import RestRequestsTransportResponse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.document_processor import DocumentProcessor  # noqa: E402

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "analyze_responses.json").read_text(encoding="utf-8"))
SCENARIOS = FIXTURES["scenarios"]
ENDPOINT = "https://budgetpricingscan.cognitiveservices.azure.com"


def analyze_result(model_id, payload):
    return AnalyzeResult({
        "apiVersion": "2024-11-30",
        "modelId": model_id,
        "stringIndexType": "textElements",
        "content": "",
        "pages": [],
        **payload,
    })


class FakeClient:
    """Stands in for DocumentIntelligenceClient, replaying fixture responses per model ID."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def begin_analyze_document(self, model_id, body, **kwargs):
        self.calls.append((model_id, body, kwargs))
        payload = self.responses.get(model_id, {"error": {"code": "ModelNotFound", "message": "Resource not found."}})
        if "error" in payload:
            raise HttpResponseError(message=f"({payload['error']['code']}) {payload['error']['message']}")
        return mock.Mock(result=mock.Mock(return_value=analyze_result(model_id, payload)))


def make_document(content=b"%PDF-1.4 fake receipt"):
    f = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    f.write(content)
    f.close()
    return f.name


class DocumentProcessorTestCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"AZURE_FORM_RECOGNIZER_KEY": "fake-key"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = make_document()
        self.addCleanup(os.remove, self.path)

    def processor_for(self, responses):
        processor = DocumentProcessor()
        processor.document_analysis_client = FakeClient(responses)
        return processor


class ResultMappingParityTests(DocumentProcessorTestCase):
    """Each scenario's `expected` was recorded from the azure-ai-formrecognizer implementation."""

    def test_scenarios_match_formrecognizer_baseline(self):
        for name, scenario in SCENARIOS.items():
            with self.subTest(scenario=name):
                processor = self.processor_for(scenario["responses"])
                self.assertEqual(processor.process_document(self.path), scenario["expected"])

    def test_models_are_tried_in_original_order(self):
        processor = self.processor_for(SCENARIOS["nothing_extracted_quote_model_missing"]["responses"])
        processor.process_document(self.path)
        self.assertEqual(
            [call[0] for call in processor.document_analysis_client.calls],
            ["prebuilt-invoice", "prebuilt-receipt", "prebuilt-quote"],
        )

    def test_document_is_sent_as_binary_stream(self):
        processor = self.processor_for(SCENARIOS["invoice_shekel"]["responses"])
        processor.process_document(self.path)
        model_id, body, kwargs = processor.document_analysis_client.calls[0]
        self.assertEqual(model_id, "prebuilt-invoice")
        self.assertTrue(hasattr(body, "read"))
        self.assertEqual(kwargs, {"content_type": "application/octet-stream"})

    def test_result_is_cached_per_file(self):
        processor = self.processor_for(SCENARIOS["invoice_shekel"]["responses"])
        first = processor.process_document(self.path)
        second = processor.process_document(self.path)
        self.assertEqual(first, second)
        self.assertEqual(len(processor.document_analysis_client.calls), 1)


class FieldValueTests(unittest.TestCase):
    def test_typed_values(self):
        cases = [
            ({"type": "date", "valueDate": "2026-01-02"}, "2026-01-02"),
            ({"type": "number", "valueNumber": 3.5}, 3.5),
            ({"type": "string", "valueString": "x"}, "x"),
            ({"type": "phoneNumber", "valuePhoneNumber": "+972501234567"}, "+972501234567"),
            ({"type": "date"}, None),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                value = DocumentProcessor._field_value(DocumentField(raw))
                self.assertEqual(value.isoformat() if hasattr(value, "isoformat") else value, expected)

    def test_currency_value(self):
        value = DocumentProcessor._field_value(DocumentField(
            {"type": "currency", "valueCurrency": {"amount": 5.0, "currencySymbol": "₪", "currencyCode": "ILS"}}
        ))
        self.assertEqual((value.amount, value.currency_symbol, value.currency_code), (5.0, "₪", "ILS"))

    def test_none_field(self):
        self.assertIsNone(DocumentProcessor._field_value(None))


class MissingCredentialsTests(unittest.TestCase):
    def test_missing_or_blank_key_skips_processing(self):
        for env in ({}, {"AZURE_FORM_RECOGNIZER_KEY": "   "}):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                processor = DocumentProcessor()
                self.assertIsNone(processor.document_analysis_client)
                self.assertEqual(processor.process_document("/nonexistent.pdf"), {
                    "amount": None,
                    "purchase_date": None,
                    "document_type": None,
                    "confidence": 0,
                    "processing_status": "skipped_no_service",
                })


class RecordingTransport(HttpTransport):
    """Replays a recorded analyze LRO (202 + Operation-Location, then succeeded) for the real SDK client."""

    def __init__(self, analyze_result_body):
        self.analyze_result_body = analyze_result_body
        self.requests = []
        self.sent_body = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def open(self):
        pass

    def close(self):
        pass

    def send(self, request, **kwargs):
        self.requests.append(request)
        response = requests.Response()
        response.url = request.url
        response.encoding = "utf-8"
        if request.method == "POST":
            body = request.data if request.data is not None else request.content
            self.sent_body = body.read() if hasattr(body, "read") else body
            response.status_code = 202
            response.headers.update({
                "Operation-Location": f"{ENDPOINT}/documentintelligence/documentModels/prebuilt-invoice/analyzeResults/op-1?api-version=2024-11-30",
                "Retry-After": "0",
            })
            response.raw = io.BytesIO(b"")
        else:
            response.status_code = 200
            response.headers["Content-Type"] = "application/json"
            response.raw = io.BytesIO(json.dumps({
                "status": "succeeded",
                "createdDateTime": "2026-12-01T10:00:00Z",
                "lastUpdatedDateTime": "2026-12-01T10:00:01Z",
                "analyzeResult": self.analyze_result_body,
            }).encode("utf-8"))
        return RestRequestsTransportResponse(request=request, internal_response=response)


class RealClientWireTests(unittest.TestCase):
    """Drives the real DocumentIntelligenceClient against a recorded HTTP exchange."""

    def test_invoice_request_and_response(self):
        scenario = SCENARIOS["invoice_shekel"]
        body = {
            "apiVersion": "2024-11-30",
            "modelId": "prebuilt-invoice",
            "stringIndexType": "textElements",
            "content": "",
            "pages": [],
            **scenario["responses"]["prebuilt-invoice"],
        }
        transport = RecordingTransport(body)

        from azure.ai.documentintelligence import DocumentIntelligenceClient

        real_init = DocumentIntelligenceClient.__init__

        def init_with_transport(self, *args, **kwargs):
            real_init(self, *args, transport=transport, **kwargs)

        content = b"%PDF-1.4 recorded invoice bytes"
        path = make_document(content)
        self.addCleanup(os.remove, path)
        with mock.patch.dict(os.environ, {"AZURE_FORM_RECOGNIZER_KEY": "fake-key"}), \
                mock.patch.object(DocumentIntelligenceClient, "__init__", init_with_transport):
            result = DocumentProcessor().process_document(path)

        self.assertEqual(result, scenario["expected"])
        post = transport.requests[0]
        self.assertEqual(post.method, "POST")
        self.assertEqual(
            post.url,
            f"{ENDPOINT}/documentintelligence/documentModels/prebuilt-invoice:analyze?api-version=2024-11-30",
        )
        self.assertEqual(post.headers["Content-Type"], "application/octet-stream")
        self.assertEqual(post.headers["Ocp-Apim-Subscription-Key"], "fake-key")
        self.assertEqual(transport.sent_body, content)


if __name__ == "__main__":
    unittest.main()
