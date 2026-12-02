"""Publish the verified macOS package on its exact GitHub source tag."""

import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import quote

from contract import digest, parse_tag, validate_receipt
from stage import StageError, github, local_package, upload_asset, verify_remote_commit


def release_id_for(release, tag, prerelease):
    release_id = release.get("id")
    if (type(release_id) is not int or release_id <= 0
            or release.get("tag_name") != tag
            or type(release.get("draft")) is not bool
            or release.get("prerelease") is not prerelease):
        raise StageError(f"GitHub did not return the expected release for {tag}.")
    return release_id


def release_assets(release_path, files, *, draft):
    existing = set()
    for asset in github(f"{release_path}/assets?per_page=100", paginate=True):
        name = asset.get("name")
        if name not in files:
            if draft:
                raise StageError("The release draft contains unrelated assets; publishing stopped.")
            continue
        _, size, sha256 = files[name]
        if (name in existing or asset.get("state") != "uploaded" or asset.get("size") != size
                or asset.get("digest") != f"sha256:{sha256}"):
            raise StageError(f"Existing release asset {name} differs from the verified file.")
        existing.add(name)
    return existing


def current_release(release_path, release_id, tag, prerelease, commit, draft_body, *, draft):
    release = github(release_path)
    if release_id_for(release, tag, prerelease) != release_id or release["draft"] is not draft:
        raise StageError(f"The GitHub release for {tag} changed during publication.")
    if draft and (release.get("body") != draft_body or release.get("target_commitish") != commit):
        raise StageError(f"The draft for {tag} is not owned by this publication workflow.")
    return release


def publish_release(receipt, files, token):
    repository = receipt["source_repository"]
    tag = receipt["source_tag"]
    commit = receipt["source_commit"]
    _, suffix = parse_tag(tag)
    prerelease = suffix is not None
    releases_path = f"repos/{repository}/releases"
    draft_body = (f"Notarized macOS package for `{tag}`.\n\n"
                  f"<!-- tlolabs-macos-notarization {repository}@{commit} -->")

    def matching_releases():
        return [release for release in github(f"{releases_path}?per_page=100", paginate=True)
                if release.get("tag_name") == tag]

    verify_remote_commit(repository, tag, commit)
    exact = matching_releases()
    if not exact:
        verify_remote_commit(repository, tag, commit)
        try:
            exact = [github(releases_path, method="POST", data={
                "tag_name": tag, "target_commitish": commit, "name": tag, "body": draft_body,
                "draft": True, "prerelease": prerelease, "make_latest": "false",
            })]
        except StageError:
            exact = matching_releases()
            if not exact:
                raise
    if len(exact) != 1:
        raise StageError(f"Multiple releases match {tag}; publishing stopped.")

    release = exact[0]
    # Some existing releases deliberately use a prerelease channel with a stable-form Git tag.
    if release.get("draft") is False and type(release.get("prerelease")) is bool:
        prerelease = release["prerelease"]
    release_id = release_id_for(release, tag, prerelease)
    release_path = f"{releases_path}/{release_id}"
    draft = release["draft"]
    release = current_release(release_path, release_id, tag, prerelease, commit, draft_body, draft=draft)
    existing = release_assets(release_path, files, draft=draft)
    if release.get("immutable") is True and existing != files.keys():
        raise StageError(f"GitHub release {tag} is immutable; its assets cannot be changed.")

    for name, (file, size, _) in files.items():
        if name in existing:
            continue
        current_release(release_path, release_id, tag, prerelease, commit, draft_body, draft=draft)
        verify_remote_commit(repository, tag, commit)
        try:
            upload_asset(repository, release_id, file, size, token)
        except StageError:
            # Another attempt may already have completed this exact upload.
            if name not in release_assets(release_path, files, draft=draft):
                raise

    current_release(release_path, release_id, tag, prerelease, commit, draft_body, draft=draft)
    if release_assets(release_path, files, draft=draft) != files.keys():
        raise StageError("GitHub did not confirm both verified release assets.")
    verify_remote_commit(repository, tag, commit)
    if draft:
        published = github(release_path, method="PATCH", data={"draft": False, "make_latest": "false"})
        if release_id_for(published, tag, prerelease) != release_id or published["draft"] is not False:
            raise StageError("GitHub did not confirm publication of the verified release draft.")
        verify_remote_commit(repository, tag, commit)
    return f"https://github.com/{repository}/releases/tag/{quote(tag, safe='')}"


def publish(receipt: dict, package: Path, sha256: str) -> str:
    """Upload the named, already verified package and its SHA-256 sidecar."""
    repository = os.environ.get("GITHUB_REPOSITORY", "").lower()
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or not repository):
        raise StageError("Publication requires the source repository's GitHub Actions workflow on main.")
    receipt = validate_receipt(receipt, repository=repository)
    token = os.environ.get("GH_TOKEN")
    if not token:
        raise StageError("The source repository's GitHub Actions token is required for publication.")
    if (local_package(package) != receipt["candidate_filename"]
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,179}", package.name)
            or not re.fullmatch(r"[0-9a-f]{64}", sha256)):
        raise StageError("The verified release package must have a simple ZIP or DMG name and SHA-256.")

    with tempfile.TemporaryDirectory(prefix="macos-release-") as temporary:
        snapshot = Path(temporary) / package.name
        shutil.copyfile(package, snapshot)
        local_package(snapshot)
        if digest(snapshot) != sha256:
            raise StageError("The release package changed after verification.")
        checksum = snapshot.with_name(f"{snapshot.name}.sha256")
        checksum.write_text(f"{sha256}  {snapshot.name}\n", encoding="ascii")
        files = {
            checksum.name: (checksum, checksum.stat().st_size, digest(checksum)),
            snapshot.name: (snapshot, snapshot.stat().st_size, sha256),
        }
        return publish_release(receipt, files, token)
