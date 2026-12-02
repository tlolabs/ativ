"""Offline checks for owner-only, same-repository draft intake."""

import argparse
import base64
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import stage


REPOSITORY = "tlolabs/ativ"
RELEASES = f"repos/{REPOSITORY}/releases"
DRAFT_ID = 83
DRAFT_PATH = f"{RELEASES}/{DRAFT_ID}"
CANDIDATE_TAG = "candidate-ativ-f6fa"
COMMIT = "3" * 40
BUNDLE = "com.tlolabs.ativ"
CONFIG = {"bundles": {BUNDLE: {"zip": {"arm64": "ATIV-{version}-macos-arm64.zip"}}}}


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name)
        self.files = {name: self.path / name for name in ("candidate.zip", "receipt.json")}
        for name, path in self.files.items():
            path.write_text(name, encoding="ascii")
        self.expected = {name: (path.stat().st_size, stage.digest(path)) for name, path in self.files.items()}
        self.sha256 = self.expected["receipt.json"][1]
        self.assets = {}
        self.release = None
        self.writes = []

    def github(self, endpoint, *, method=None, data=None, paginate=False):
        if endpoint == f"{RELEASES}?per_page=100" and paginate:
            return [self.release] if self.release else []
        if endpoint == f"{DRAFT_PATH}/assets?per_page=100" and paginate:
            return list(self.assets.values())
        if endpoint == RELEASES and method == "POST":
            self.writes.append((endpoint, data))
            self.release = {"id": DRAFT_ID, **data}
            return self.release
        if endpoint == DRAFT_PATH and method is None:
            return self.release
        raise AssertionError(f"Unexpected GitHub call {method} {endpoint}")

    def upload(self, repository, draft_id, path, size, _):
        self.assertEqual((repository, draft_id), (REPOSITORY, DRAFT_ID))
        self.assertTrue(self.release["draft"])
        self.assets[path.name] = {"name": path.name, "state": "uploaded", "size": size,
                                  "digest": f"sha256:{stage.digest(path)}"}

    def intake(self):
        recheck = Mock()
        with (patch.object(stage, "github", side_effect=self.github),
              patch.object(stage, "upload_asset", side_effect=self.upload),
              patch.object(stage, "require_staging_access"),
              patch.object(stage, "run", return_value="mock only") as run,
              redirect_stdout(io.StringIO()) as output):
            stage.stage_release(REPOSITORY, CANDIDATE_TAG, self.files, self.expected, self.sha256, recheck)
        return run, output.getvalue(), recheck

    def test_new_intake_stays_draft_and_dispatches_only_after_both_verified_files(self):
        run, _, recheck = self.intake()
        recheck.assert_called_once_with()
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0][0], RELEASES)
        self.assertTrue(self.release["draft"])
        self.assertEqual(set(self.assets), set(self.files))
        run.assert_called_with(stage.dispatch_arguments(REPOSITORY, DRAFT_ID, self.sha256))
        self.assertIn("macos-release.yml", run.call_args.args[0])
        self.assertIn(f"draft_id={DRAFT_ID}", run.call_args.args[0])

    def test_resume_incomplete_draft_without_publishing_or_redispatching_it(self):
        self.intake()
        self.assets.pop("candidate.zip")
        self.writes.clear()
        run, output, _ = self.intake()
        self.assertTrue(self.release["draft"])
        self.assertEqual(set(self.assets), set(self.files))
        self.assertEqual(self.writes, [])
        run.assert_called_once_with(["gh", "auth", "token", "--hostname", "github.com"])
        self.assertIn("Keep the intake release as a draft", output)

    def test_candidate_tag_that_is_already_public_cannot_receive_unverified_bytes(self):
        self.intake()
        self.release["draft"] = False
        self.assets.clear()
        self.writes.clear()
        with self.assertRaisesRegex(stage.StageError, "unpublished intake draft"):
            self.intake()
        self.assertEqual(self.writes, [])
        self.assertEqual(self.assets, {})

    def test_dry_run_uses_main_config_and_verifies_the_selected_tagged_package(self):
        def github(endpoint):
            if endpoint.endswith("/actions/workflows/macos-release.yml"):
                return {"path": ".github/workflows/macos-release.yml", "state": "active"}
            self.assertEqual(endpoint, f"repos/{REPOSITORY}/contents/.github/mac-release.json?ref=refs%2Fheads%2Fmain")
            contents = json.dumps(CONFIG).encode()
            return {"type": "file", "path": ".github/mac-release.json", "size": len(contents),
                    "encoding": "base64", "content": base64.b64encode(contents).decode()}

        args = argparse.Namespace(package=self.files["candidate.zip"], source=self.path,
                                  bundle_id=None, tag=None, dry_run=True)
        with (patch.object(stage, "github", side_effect=github),
              patch.object(stage, "local_source", return_value=(REPOSITORY, COMMIT)),
              patch.object(stage, "require_staging_access"),
              patch.object(stage, "resolve_source_tag", return_value=("v1.2.3", COMMIT)),
              patch.object(stage, "verify_remote_commit"),
              patch.object(stage, "verify_candidate") as native,
              patch.object(stage, "stage_release") as write, redirect_stdout(io.StringIO())):
            stage.stage(args)
        self.assertEqual(native.call_args.args[2:], (BUNDLE, stage.marketing_versions("v1.2.3")))
        write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
