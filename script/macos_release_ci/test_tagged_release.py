"""Offline coverage for publishing only the verified asset to its exact tag."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import stage
import tagged_release


REPOSITORY = "tlolabs/ativ"
TAG = "v1.2.3"
COMMIT = "a" * 40
BASE = f"repos/{REPOSITORY}/releases"
RELEASE_ID = 171
RELEASE = f"{BASE}/{RELEASE_ID}"
UPLOADS = f"{RELEASE}/assets?per_page=100"
ASSET = "ATIV-1.2.3-macos-arm64.zip"
TOKEN = "local-mock-credential"
ACTIONS = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": REPOSITORY,
           "GITHUB_REF": "refs/heads/main", "GH_TOKEN": TOKEN}
RECEIPT = {
    "source_repository": REPOSITORY,
    "source_tag": TAG,
    "source_commit": COMMIT,
    "bundle_id": "com.tlolabs.ativ",
    "candidate_sha256": "b" * 64,
    "candidate_filename": "candidate.zip",
    "original_filename": "ATIV-1.2.3-macos-arm64-notarization-candidate.zip",
}


class Repository:
    def __init__(self, release=None, assets=()):
        self.release = release
        self.assets = {asset["name"]: asset for asset in assets}
        self.writes = []

    def github(self, endpoint, *, method=None, data=None, paginate=False):
        if endpoint == f"{BASE}?per_page=100" and paginate:
            return [dict(self.release)] if self.release else []
        if endpoint == UPLOADS and paginate:
            return list(self.assets.values())
        if method == "POST" and endpoint == BASE:
            self.writes.append((method, endpoint, data))
            self.release = {"id": RELEASE_ID, **data}
        elif method == "PATCH" and endpoint == RELEASE:
            self.writes.append((method, endpoint, data))
            self.release.update(data)
        elif endpoint != RELEASE or method is not None:
            raise AssertionError(f"Unexpected GitHub call {method} {endpoint}")
        return dict(self.release)

    def upload(self, repository, release_id, path, size, token):
        if (repository, release_id, token) != (REPOSITORY, RELEASE_ID, TOKEN):
            raise AssertionError("Upload was not bound to the expected release")
        content = path.read_bytes()
        self.writes.append(("UPLOAD", path.name, content))
        self.assets[path.name] = asset(path.name, size, tagged_release.digest(path))


def release(*, draft=False, prerelease=False, tag=TAG, body="Owner's release notes", **extra):
    return {"id": RELEASE_ID, "tag_name": tag, "draft": draft, "prerelease": prerelease,
            "body": body, "target_commitish": COMMIT, **extra}


def asset(name, size, sha256):
    return {"name": name, "size": size, "state": "uploaded", "digest": f"sha256:{sha256}"}


class PublicationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.package = Path(directory.name) / ASSET
        self.package.write_bytes(b"locally tested final Mac archive")
        self.sha256 = tagged_release.digest(self.package)

    def publish(self, remote, *, receipt=RECEIPT, sha256=None, verify=None):
        with (patch.dict(os.environ, ACTIONS),
              patch.object(tagged_release, "github", side_effect=remote.github),
              patch.object(tagged_release, "upload_asset", side_effect=remote.upload),
              patch.object(tagged_release, "verify_remote_commit", side_effect=verify) as check):
            result = tagged_release.publish(receipt, self.package, sha256 or self.sha256)
            check.assert_called_with(REPOSITORY, receipt["source_tag"], COMMIT)
            return result

    def test_existing_release_preserves_notes_and_other_assets_and_retries_idempotently(self):
        remote = Repository(release(), [asset("existing-win.zip", 14, "c" * 64)])
        self.assertEqual(self.publish(remote), f"https://github.com/{REPOSITORY}/releases/tag/{TAG}")
        self.assertEqual(remote.writes, [
            ("UPLOAD", f"{ASSET}.sha256", f"{self.sha256}  {ASSET}\n".encode()),
            ("UPLOAD", ASSET, self.package.read_bytes()),
        ])
        self.assertEqual(remote.release, release())
        self.assertIn("existing-win.zip", remote.assets)
        remote.writes.clear()
        self.publish(remote)
        self.assertEqual(remote.writes, [])

    def test_new_release_publishes_exact_id_after_both_verified_uploads(self):
        remote = Repository()
        self.publish(remote)
        create, checksum, package, publish = remote.writes
        self.assertEqual(create[:2], ("POST", BASE))
        self.assertEqual(create[2]["tag_name"], TAG)
        self.assertEqual(create[2]["target_commitish"], COMMIT)
        self.assertIs(create[2]["draft"], True)
        self.assertEqual(create[2]["make_latest"], "false")
        self.assertEqual(checksum[:2], ("UPLOAD", f"{ASSET}.sha256"))
        self.assertEqual(package[:2], ("UPLOAD", ASSET))
        self.assertEqual(publish, ("PATCH", RELEASE, {"draft": False, "make_latest": "false"}))

    def test_existing_unowned_draft_or_conflicting_asset_remains_untouched(self):
        for remote in (Repository(release(draft=True)),
                       Repository(release(), [asset(ASSET, self.package.stat().st_size, "c" * 64)])):
            with self.subTest(remote=remote), self.assertRaises(tagged_release.StageError):
                self.publish(remote)
            self.assertEqual(remote.writes, [])

    def test_new_draft_with_externally_added_asset_stays_unpublished(self):
        remote = Repository(assets=[asset("unexpected.zip", 3, "c" * 64)])
        with self.assertRaisesRegex(tagged_release.StageError, "unrelated assets"):
            self.publish(remote)
        self.assertTrue(remote.release["draft"])
        self.assertEqual([write[0] for write in remote.writes], ["POST"])

    def test_failed_package_upload_leaves_resumable_draft_and_does_not_publish(self):
        remote = Repository()
        original = remote.upload

        def fail_package(repository, release_id, path, size, token):
            if path.name == ASSET:
                raise tagged_release.StageError("mock upload failure")
            original(repository, release_id, path, size, token)

        remote.upload = fail_package
        with self.assertRaisesRegex(tagged_release.StageError, "mock upload failure"):
            self.publish(remote)
        self.assertTrue(remote.release["draft"])
        self.assertEqual([write[0] for write in remote.writes], ["POST", "UPLOAD"])
        remote.upload = original
        remote.writes.clear()
        self.publish(remote)
        self.assertEqual([write[0] for write in remote.writes], ["UPLOAD", "PATCH"])

    def test_prerelease_tag_keeps_its_channel(self):
        tag = "v1.2.3-beta.1"
        remote = Repository(release(tag=tag, prerelease=False))
        self.publish(remote, receipt={**RECEIPT, "source_tag": tag})
        self.assertIs(remote.release["prerelease"], False)
        self.assertEqual([write[0] for write in remote.writes], ["UPLOAD", "UPLOAD"])
        remote = Repository()
        self.publish(remote, receipt={**RECEIPT, "source_tag": tag})
        self.assertIs(remote.release["prerelease"], True)

    def test_caller_must_be_the_receipt_repository_main_workflow(self):
        with (patch.dict(os.environ, {**ACTIONS, "GITHUB_REPOSITORY": "tlolabs/yacht"}),
              patch.object(tagged_release, "github") as github):
            with self.assertRaises(ValueError):
                tagged_release.publish(RECEIPT, self.package, self.sha256)
            github.assert_not_called()
        with patch.dict(os.environ, {**ACTIONS, "GITHUB_REF": "refs/heads/feature"}):
            with self.assertRaisesRegex(tagged_release.StageError, "on main"):
                tagged_release.publish(RECEIPT, self.package, self.sha256)

    def test_package_digest_or_remote_commit_change_blocks_mutation(self):
        remote = Repository(release())
        with self.assertRaisesRegex(tagged_release.StageError, "changed after verification"):
            self.publish(remote, sha256="c" * 64)

        def moved(*_):
            raise tagged_release.StageError("expected tag moved")

        with self.assertRaisesRegex(tagged_release.StageError, "tag moved"):
            self.publish(remote, verify=moved)
        self.assertEqual(remote.writes, [])

    def test_new_draft_stays_private_if_github_reports_wrong_package_digest(self):
        remote = Repository()
        original = remote.upload

        def wrong_digest(repository, release_id, path, size, token):
            original(repository, release_id, path, size, token)
            if path.name == ASSET:
                remote.assets[ASSET]["digest"] = f"sha256:{'c' * 64}"

        remote.upload = wrong_digest
        with self.assertRaisesRegex(tagged_release.StageError, "differs from the verified file"):
            self.publish(remote)
        self.assertTrue(remote.release["draft"])
        self.assertNotIn("PATCH", [write[0] for write in remote.writes])

    def test_asset_transport_targets_the_exact_release_id_on_github(self):
        connection = MagicMock()
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 201

        def stream_upload(method, endpoint, stream, headers):
            self.assertEqual(method, "POST")
            self.assertEqual(endpoint, f"/repos/{REPOSITORY}/releases/{RELEASE_ID}/assets?name={ASSET}")
            self.assertEqual(stream.read(), self.package.read_bytes())
            self.assertEqual(headers["Content-Length"], str(self.package.stat().st_size))
            self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")

        connection.request.side_effect = stream_upload
        with patch.object(stage.http.client, "HTTPSConnection", return_value=connection) as https:
            tagged_release.upload_asset(REPOSITORY, RELEASE_ID, self.package, self.package.stat().st_size, TOKEN)
            https.assert_called_once_with("uploads.github.com", timeout=90)
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
