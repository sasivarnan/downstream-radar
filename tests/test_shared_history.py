import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from downstream_radar.documents import InputError
from downstream_radar.shared_history import S3History, S3Location, check_shared_history


@unittest.skipUnless(importlib.util.find_spec("boto3"), "S3 tests require the s3 extra")
class S3HistoryTest(unittest.TestCase):
    def setUp(self):
        import boto3
        from botocore.stub import Stubber

        client = boto3.session.Session().client(
            "s3",
            aws_access_key_id="test",
            aws_secret_access_key="test",
            region_name="us-east-1",
        )
        self.stub = Stubber(client)
        self.stub.activate()
        self.addCleanup(self.stub.deactivate)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.address = S3Location.parse("s3://test-bucket/team/history.rl")
        with patch("boto3.client", return_value=client):
            self.history = S3History(self.address)
        self.object = {"Bucket": self.address.bucket, "Key": self.address.key}

    def test_publishing_rejects_a_stale_writer(self):
        from botocore.response import StreamingBody
        from botocore.stub import ANY

        graph = self.path / "history.rl"
        self.stub.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(b"graph"), 5), "ETag": '"observed"'},
            {**self.object, "ChecksumMode": "ENABLED"},
        )
        self.stub.add_client_error(
            "put_object",
            service_error_code="PreconditionFailed",
            http_status_code=412,
            expected_params={
                **self.object,
                "IfMatch": '"observed"',
                "Body": ANY,
                "ChecksumAlgorithm": "SHA256",
            },
        )
        etag = self.history.restore(graph, initialize=False)
        self.assertEqual(graph.read_bytes(), b"graph")
        with self.assertRaisesRegex(InputError, "changed during the check; rerun"):
            self.history.publish(graph, etag)
        self.stub.assert_no_pending_responses()

    def test_missing_history_requires_conditional_initialization(self):
        from botocore.stub import ANY

        graph = self.path / "history.rl"
        for _ in range(2):
            self.stub.add_client_error(
                "get_object",
                service_error_code="NoSuchKey",
                http_status_code=404,
                expected_params={**self.object, "ChecksumMode": "ENABLED"},
            )
        with self.assertRaisesRegex(InputError, "could not restore"):
            self.history.restore(graph, initialize=False)
        etag = self.history.restore(graph, initialize=True)
        self.assertIsNone(etag)
        graph.write_bytes(b"new graph")
        self.stub.add_response(
            "put_object",
            {"ETag": '"created"'},
            {**self.object, "IfNoneMatch": "*", "Body": ANY, "ChecksumAlgorithm": "SHA256"},
        )
        self.history.publish(graph, etag)
        self.stub.assert_no_pending_responses()

    def test_concurrent_publish_failure_preserves_existing_local_outputs(self):
        graph = self.path / "output.rl"
        report = self.path / "report.json"
        graph.write_bytes(b"local graph")
        report.write_bytes(b"local report")
        (self.path / "radar.json").write_text('{"version": 1, "catalog": {}}')

        def finish_check(bundle, stage_graph, stage_report):
            stage_graph.write_bytes(b"new graph")
            stage_report.write_bytes(b"new report")
            return {}

        with (
            patch("downstream_radar.shared_history.S3History", return_value=self.history),
            patch("downstream_radar.shared_history.check_bundle", side_effect=finish_check),
            patch.object(self.history, "restore", return_value='"observed"'),
            patch.object(self.history, "publish", side_effect=InputError("stale history")),
            self.assertRaisesRegex(InputError, "stale history"),
        ):
            check_shared_history(
                self.path, graph, report, self.address.url, publish=True, initialize=False
            )
        self.assertEqual(graph.read_bytes(), b"local graph")
        self.assertEqual(report.read_bytes(), b"local report")
