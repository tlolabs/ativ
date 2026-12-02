#!/usr/bin/env python3
"""Stage a locally signed app package and dispatch its private notarization run."""

import argparse
import base64
import http.client
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import quote, urlencode

from contract import (
    MAX_CANDIDATE_BYTES,
    OWNER,
    candidate_tag,
    digest,
    load_config,
    marketing_versions,
    parse_tag,
    validate_receipt,
    write_receipt,
)
from package import verify_candidate


SHA_PATTERN = re.compile(r"[0-9a-f]{40}")


class StageError(Exception):
    """A validation failure or an unsuccessful staging operation."""


def run(command, *, cwd=None, data=None):
    result = subprocess.run(
        command,
        cwd=cwd,
        input=data,
        text=True,
        capture_output=True,
        env={**os.environ, "GH_PROMPT_DISABLED": "1"},
        check=False,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise StageError(f"{command[0]}: {detail}")
    return result.stdout.strip()


def github(path, *, method=None, data=None, paginate=False):
    command = ["gh", "api", "--hostname", "github.com", path]
    if method:
        command.extend(["--method", method, "--input", "-"])
    if paginate:
        command.extend(["--paginate", "--slurp"])
    result = json.loads(run(command, data=json.dumps(data) if method else None))
    if paginate:
        if not isinstance(result, list) or any(not isinstance(page, list) for page in result):
            raise StageError("GitHub returned an invalid paginated list")
        return [row for page in result for row in page]
    if not isinstance(result, dict):
        raise StageError("GitHub returned an invalid response")
    return result


def require_staging_access(repository):
    if github("user").get("login") != OWNER:
        raise StageError(f"GitHub CLI must be authenticated as {OWNER} on github.com")
    info = github(f"repos/{repository}")
    if (
        not isinstance(info.get("full_name"), str)
        or info["full_name"].lower() != repository
        or info.get("owner", {}).get("login") != OWNER
        or info.get("default_branch") != "main"
        or info.get("archived") is not False
        or info.get("disabled") is True
    ):
        raise StageError(f"Expected an active {OWNER} repository with main as its default branch.")


def remote_config(repository):
    workflow = github(f"repos/{repository}/actions/workflows/macos-release.yml")
    if workflow.get("path") != ".github/workflows/macos-release.yml" or workflow.get("state") != "active":
        raise StageError(f"The macOS release workflow is unavailable in {repository}.")
    path = ".github/mac-release.json"
    file = github(f"repos/{repository}/contents/{path}?ref=refs%2Fheads%2Fmain")
    if (file.get("type") != "file" or file.get("path") != path
            or file.get("encoding") != "base64" or type(file.get("size")) is not int
            or not 0 < file["size"] <= 65536 or not isinstance(file.get("content"), str)):
        raise StageError(f"GitHub did not return a valid {path} from main.")
    contents = base64.b64decode(file["content"].replace("\n", ""), validate=True)
    if len(contents) != file["size"]:
        raise StageError(f"The macOS release config from {repository} is incomplete.")
    with tempfile.TemporaryDirectory(prefix="macos-release-config-") as directory:
        config = Path(directory) / "mac-release.json"
        config.write_bytes(contents)
        return load_config(config)


def local_source(path):
    source = Path(run(["git", "rev-parse", "--show-toplevel"], cwd=path))
    origin = run(["git", "remote", "get-url", "origin"], cwd=source)
    match = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([A-Za-z0-9-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?",
        origin,
        flags=re.IGNORECASE,
    )
    repository = match.group(1).lower() if match else ""
    if not repository.startswith(f"{OWNER}/"):
        raise StageError(f"Source origin must be a github.com repository owned by {OWNER}.")
    if run(["git", "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=none"], cwd=source):
        raise StageError("Source checkout has staged or unstaged tracked changes")
    head = run(["git", "rev-parse", "--verify", "HEAD^{commit}"], cwd=source)
    if not SHA_PATTERN.fullmatch(head):
        raise StageError("Source checkout did not resolve to a Git commit")
    return repository, head


def resolve_source_tag(repository, requested):
    versions = {}
    for row in github(f"repos/{repository}/tags?per_page=100", paginate=True):
        name = row.get("name")
        if not isinstance(name, str):
            raise StageError("GitHub returned a tag without a name")
        try:
            version, prerelease = parse_tag(name)
        except ValueError:
            continue
        if name in versions:
            raise StageError(f"GitHub returned a duplicate tag {name}")
        commit = row.get("commit", {}).get("sha", "")
        if not SHA_PATTERN.fullmatch(commit):
            raise StageError(f"GitHub did not identify a commit for {name}")
        versions[name] = (version, prerelease, commit)

    if requested is not None:
        try:
            _, prerelease = parse_tag(requested)
        except ValueError as error:
            raise StageError(f"Invalid source version tag {requested!r}") from error
        if requested not in versions:
            raise StageError(f"Source tag {requested} is absent from GitHub")
        if prerelease is not None:
            return requested, versions[requested][2]

    stable = [(version, tag, commit) for tag, (version, prerelease, commit) in versions.items() if prerelease is None]
    if not stable:
        raise StageError("GitHub has no stable vMAJOR.MINOR.PATCH tag. Select a prerelease explicitly with --tag.")
    highest = max(version for version, _, _ in stable)
    latest = [(tag, commit) for version, tag, commit in stable if version == highest]
    if len(latest) != 1:
        raise StageError("GitHub has multiple tags for the newest stable version")
    tag, commit = latest[0]
    if requested is not None and requested != tag:
        raise StageError(f"Requested {requested}, but {tag} is the newest stable GitHub tag")
    return tag, commit


def verify_remote_commit(repository, tag, expected):
    base = f"repos/{repository}/git"
    ref = github(f"{base}/ref/tags/{quote(tag, safe='')}")
    if ref.get("ref") != f"refs/tags/{tag}":
        raise StageError("GitHub did not return the requested version ref")
    target = ref.get("object", {})
    seen = set()
    for _ in range(9):
        commit = target.get("sha", "")
        if not SHA_PATTERN.fullmatch(commit) or commit in seen:
            break
        if target.get("type") == "commit":
            if commit != expected:
                raise StageError(f"GitHub tag {tag} moved while selecting the candidate")
            return
        if target.get("type") != "tag":
            break
        annotation = github(f"{base}/tags/{commit}")
        if annotation.get("sha") != commit:
            break
        seen.add(commit)
        target = annotation.get("object", {})
    raise StageError(f"GitHub tag {tag} could not be verified against an immutable commit")


def local_package(package):
    metadata = package.lstat()
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size < MAX_CANDIDATE_BYTES:
        raise StageError("Package must be a nonempty regular file smaller than 2 GiB")
    suffix = package.suffix.lower()
    if suffix not in (".zip", ".dmg"):
        raise StageError("Package must be a ZIP or DMG")
    return f"candidate{suffix}"


def matching_release(repository, tag):
    releases = github(f"repos/{repository}/releases?per_page=100", paginate=True)
    matches = [release for release in releases if release.get("tag_name") == tag]
    if len(matches) > 1:
        raise StageError(f"Multiple staging releases use {tag}")
    return matches[0] if matches else None


def verify_release(repository, release, tag, notes, expected_assets):
    release_id = release.get("id")
    if (
        type(release_id) is not int
        or release_id <= 0
        or release.get("tag_name") != tag
        or release.get("name") != tag
        or release.get("body") != notes
        or release.get("target_commitish") != "main"
        or release.get("prerelease") is not True
        or release.get("draft") is not True
    ):
        raise StageError(f"Expected {tag} to be a separate unpublished intake draft.")
    assets = {}
    for asset in github(f"repos/{repository}/releases/{release_id}/assets?per_page=100", paginate=True):
        name = asset.get("name")
        if name not in expected_assets or name in assets:
            raise StageError(f"Staging release {tag} contains unexpected or duplicate assets")
        size, sha256 = expected_assets[name]
        if asset.get("digest") != f"sha256:{sha256}" or asset.get("size") != size or asset.get("state") != "uploaded":
            raise StageError(f"Staging asset {name} does not match the locally verified file")
        assets[name] = asset
    return release_id, set(assets)


def upload_asset(repository, release_id, file, size, token):
    endpoint = f"/repos/{repository}/releases/{release_id}/assets?{urlencode({'name': file.name})}"
    connection = http.client.HTTPSConnection("uploads.github.com", timeout=90)
    try:
        with file.open("rb") as stream:
            connection.request("POST", endpoint, stream, {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size),
                "User-Agent": "tlolabs-macos-notarization",
            })
            with connection.getresponse() as response:
                if response.status != 201:
                    raise StageError(f"GitHub rejected asset {file.name} with HTTP {response.status}.")
    except (OSError, http.client.HTTPException) as error:
        raise StageError(f"Could not confirm upload of {file.name} to GitHub.") from error
    finally:
        connection.close()


def dispatch_arguments(repository, release_id, receipt_sha256):
    return [
        "gh", "workflow", "run", "macos-release.yml", "--repo", f"github.com/{repository}", "--ref", "main",
        "--raw-field", f"draft_id={release_id}", "--raw-field", f"receipt_sha256={receipt_sha256}",
    ]


def stage_release(repository, tag, asset_paths, expected_assets, receipt_sha256, recheck_source):
    notes = f"Private macOS notarization candidate.\n\nReceipt SHA-256: {receipt_sha256}"
    releases_path = f"repos/{repository}/releases"
    release = matching_release(repository, tag)
    created = False
    if release is None:
        try:
            release = github(releases_path, method="POST", data={
                "tag_name": tag,
                "name": tag,
                "body": notes,
                "target_commitish": "main",
                "draft": True,
                "prerelease": True,
                "make_latest": "false",
            })
            created = True
        except StageError:
            release = matching_release(repository, tag)
            if release is None:
                raise
    release_id, _ = verify_release(repository, release, tag, notes, expected_assets)
    release_path = f"{releases_path}/{release_id}"

    def check_draft():
        current_id, present = verify_release(repository, github(release_path), tag, notes, expected_assets)
        if current_id != release_id:
            raise StageError("The intake draft changed during staging.")
        return present

    missing = set(asset_paths) - check_draft()
    if missing:
        token = run(["gh", "auth", "token", "--hostname", "github.com"])
        if not token:
            raise StageError("GitHub CLI did not provide the owner's upload credential.")
        for name in sorted(missing):
            if name in check_draft():
                continue
            try:
                upload_asset(repository, release_id, asset_paths[name], expected_assets[name][0], token)
            except StageError:
                # Another attempt may have finished uploading the same bytes.
                if name not in check_draft():
                    raise
    if check_draft() != set(asset_paths):
        raise StageError("GitHub did not confirm both files in the intake draft.")

    recheck_source()
    dispatch = dispatch_arguments(repository, release_id, receipt_sha256)
    if not created:
        print(f"Both assets match in unpublished intake draft {release_id}.")
        print("Keep the intake release as a draft. If Actions shows no run for it, dispatch it with:")
        print(shlex.join(dispatch))
        return

    require_staging_access(repository)
    try:
        output = run(dispatch)
    except StageError as error:
        raise StageError(
            f"Candidate {release_id} is staged, but dispatch was not confirmed. Check Actions before retrying.\n"
            f"{shlex.join(dispatch)}\n{error}"
        ) from error
    print(f"Staged unpublished intake draft {release_id} and dispatched notarization.")
    print(output or f"https://github.com/{repository}/actions/workflows/macos-release.yml")


def stage(args):
    package = args.package.expanduser()
    source = args.source.expanduser()
    candidate_filename = local_package(package)
    repository, head = local_source(source)
    require_staging_access(repository)
    config = remote_config(repository)
    bundles = config["bundles"]
    bundle_id = args.bundle_id
    if bundle_id is None and len(bundles) == 1:
        bundle_id = next(iter(bundles))
    if bundle_id not in bundles:
        raise StageError(f"Select an allowed --bundle-id for {repository}: {', '.join(bundles)}")
    tag, expected = resolve_source_tag(repository, args.tag)
    verify_remote_commit(repository, tag, expected)
    if head != expected:
        raise StageError(f"Local HEAD is {head}; build and package from {repository} {tag} ({expected})")

    candidate_sha256 = digest(package)
    receipt = {
        "source_repository": repository,
        "source_tag": tag,
        "source_commit": expected,
        "bundle_id": bundle_id,
        "candidate_sha256": candidate_sha256,
        "candidate_filename": candidate_filename,
        "original_filename": package.name,
    }
    validate_receipt(receipt, repository=repository, config=config)
    staging_tag = candidate_tag(receipt)

    def recheck_source():
        current = resolve_source_tag(repository, args.tag)
        if current != (tag, expected) or local_source(source) != (repository, head):
            raise StageError("The source tag or checkout changed during staging. Rebuild and verify the package before retrying.")
        verify_remote_commit(repository, tag, expected)
        if remote_config(repository) != config:
            raise StageError("The macOS release config changed during staging. Check the new config before retrying.")

    with tempfile.TemporaryDirectory(prefix="macos-notarization-") as temporary:
        storage = Path(temporary)
        candidate = storage / candidate_filename
        shutil.copyfile(package, candidate)
        local_package(candidate)
        if digest(candidate) != candidate_sha256:
            raise StageError("Package changed while copying. Stage the finished file again.")
        verify_candidate(candidate, storage, bundle_id, marketing_versions(tag))
        print(f"{repository} {tag} ({expected})")
        print(f"{package.name} · {bundle_id}\nSHA-256 {candidate_sha256}")
        if args.dry_run:
            print(f"Dry run verified the signature, source, and unpublished intake target {repository} {staging_tag}.")
            return

        receipt_path = storage / "receipt.json"
        write_receipt(receipt_path, receipt)
        receipt_sha256 = digest(receipt_path)
        print(f"Receipt SHA-256 {receipt_sha256}")
        asset_paths = {path.name: path for path in (receipt_path, candidate)}
        expected_assets = {
            receipt_path.name: (receipt_path.stat().st_size, receipt_sha256),
            candidate.name: (candidate.stat().st_size, candidate_sha256),
        }
        require_staging_access(repository)
        recheck_source()
        stage_release(repository, staging_tag, asset_paths, expected_assets, receipt_sha256, recheck_source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Developer ID-signed ZIP or DMG tested on your Mac")
    parser.add_argument("--source", type=Path, default=Path.cwd(), help="Git checkout used to build the app")
    parser.add_argument("--tag", help="source version tag (default: newest stable GitHub tag)")
    parser.add_argument("--bundle-id", help="app bundle ID, required if the repo has multiple apps")
    parser.add_argument("--dry-run", action="store_true", help="verify source and intake access without uploading")
    try:
        stage(parser.parse_args())
    except (StageError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Staging failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
