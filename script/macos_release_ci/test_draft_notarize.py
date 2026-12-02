import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from contract import candidate_tag, digest, write_receipt
import draft_notarize


class DraftNotarizationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / "job"
        self.bundle_id = "com.example.fixture"
        self.config = {"bundles": {self.bundle_id: {"zip": {"arm64": "Fixture-{version}-macos-arm64.zip"}}}}
        self.archive = self.root / "candidate.zip"
        self.archive.write_bytes(b"candidate")
        self.receipt = {
            "source_repository": "tlolabs/ativ", "source_tag": "v1.2.3", "source_commit": "5" * 40,
            "bundle_id": self.bundle_id, "candidate_sha256": digest(self.archive),
            "candidate_filename": self.archive.name, "original_filename": "Test.zip",
        }
        self.receipt_path = self.root / "receipt.json"
        write_receipt(self.receipt_path, self.receipt)
        approved_sha = digest(self.receipt_path)
        self.approved_sha = approved_sha
        tag = candidate_tag(self.receipt)
        self.release = {
            "id": 72, "draft": True, "prerelease": True, "tag_name": tag, "name": tag,
            "target_commitish": "main", "body": f"Private macOS notarization candidate.\n\nReceipt SHA-256: {approved_sha}",
        }
        self.assets = [
            {"name": f.name, "size": f.stat().st_size, "id": i, "digest": f"sha256:{digest(f)}", "state": "uploaded"}
            for i, f in enumerate((self.receipt_path, self.archive), 10)
        ]
        self.env = self.enterContext(patch.dict(os.environ, {
            "GITHUB_REPOSITORY": "tlolabs/ativ", "GITHUB_REF": "refs/heads/main", "GITHUB_ACTOR": "tlolabs",
            "GITHUB_OUTPUT": str(self.root / "output"),
        }))

    def download(self, args, stdout, check):
        self.assertTrue(check)
        self.assertIn("repos/tlolabs/ativ/releases/assets/", args[-1])
        path = self.receipt_path if args[-1].endswith("/10") else self.archive
        stdout.write(path.read_bytes())

    def test_reads_the_exact_draft_and_verifies_the_signed_candidate(self):
        with (patch.object(draft_notarize, "github", side_effect=[[self.release], self.assets]),
              patch.object(draft_notarize, "verify_remote_commit") as check_tag,
              patch.object(draft_notarize, "verify_candidate") as check_app,
              patch.object(draft_notarize.subprocess, "run", side_effect=self.download)):
            draft_notarize.prepare(self.work, self.config, 72, self.approved_sha)
        check_tag.assert_called_once_with("tlolabs/ativ", "v1.2.3", "5" * 40)
        check_app.assert_called_once_with(self.work / self.archive.name, self.work, self.bundle_id, ("1.2.3",))
        self.assertEqual(Path(self.env["GITHUB_OUTPUT"]).read_text(), "candidate=candidate.zip\n")

    def test_rejects_published_intake_before_downloading(self):
        self.release["draft"] = False
        with (patch.object(draft_notarize, "github", return_value=[self.release]),
              patch.object(draft_notarize.subprocess, "run") as download,
              self.assertRaisesRegex(ValueError, "private candidate draft")):
            draft_notarize.prepare(self.work, self.config, 72, self.approved_sha)
        download.assert_not_called()

    def test_apple_rejection_cannot_publish(self):
        self.work.mkdir()
        (self.work / "apple-result.json").write_text('{"status":"Invalid","id":"123"}')
        with (patch.object(draft_notarize, "publish") as publish,
              self.assertRaisesRegex(ValueError, "did not accept")):
            draft_notarize.finish(self.work, self.config)
        publish.assert_not_called()

    def test_only_the_final_verified_package_is_published(self):
        self.work.mkdir()
        (self.work / "receipt.json").write_bytes(self.receipt_path.read_bytes())
        (self.work / self.archive.name).write_bytes(self.archive.read_bytes())
        (self.work / "apple-result.json").write_text(json.dumps({"status": "Accepted", "id": "123"}))

        def finalize(candidate, work, delivered, *_):
            self.assertEqual(candidate.read_bytes(), b"candidate")
            delivered.write_bytes(b"stapled")

        name = "Fixture-1.2.3-macos-arm64.zip"
        with (patch.object(draft_notarize, "finalize_candidate", side_effect=finalize),
              patch.object(draft_notarize, "release_name", return_value=name),
              patch.object(draft_notarize, "publish", return_value="https://github.com/example") as publish):
            draft_notarize.finish(self.work, self.config)
        path = self.work / "verified" / name
        self.assertEqual(path.read_bytes(), b"stapled")
        publish.assert_called_once_with(self.receipt, path, digest(path))
