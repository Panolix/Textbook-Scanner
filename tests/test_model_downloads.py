import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from scripts import models as cli
from textbook_scanner import models


class ModelDownloads(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.target = Path(directory) / "sample.onnx"
        self.target.write_bytes(b"previous")
        entry = dict(folder="layout", name=self.target.name, url="https://example.invalid",
                     sha256=hashlib.sha256(b"complete").hexdigest())
        self.enterContext(patch.object(models, "manifest", return_value={"files": [entry]}))
        self.enterContext(patch.object(models, "model_path", return_value=self.target))
        self.get = self.enterContext(patch.object(requests, "get"))
        self.delay = self.enterContext(patch.object(cli.time, "sleep"))

    def test_interrupted_stream_restarts_with_fresh_digest(self):
        def interrupted():
            yield b"incomplete"
            raise requests.ReadTimeout()

        response = MagicMock()
        response.__enter__.return_value.iter_content.side_effect = [interrupted(), [b"complete"]]
        self.get.side_effect = [requests.ReadTimeout(), response, response]
        cli.download_model("layout", self.target.name)
        self.assertEqual(self.target.read_bytes(), b"complete")
        self.assertEqual(self.delay.call_count, 2)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_retry_budget_and_permanent_failures(self):
        for code, attempts in [(503, 3), (404, 1)]:
            response = requests.Response()
            response.status_code = code
            self.get.reset_mock()
            self.get.side_effect = requests.HTTPError(response=response)
            with self.assertRaises(requests.HTTPError):
                cli.download_model("layout", self.target.name)
            self.assertEqual(self.get.call_count, attempts)
        self.get.reset_mock()
        self.get.side_effect = None
        self.get.return_value.__enter__.return_value.iter_content.return_value = [b"damaged"]
        with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
            cli.download_model("layout", self.target.name)
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual(self.target.read_bytes(), b"previous")
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
