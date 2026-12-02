"""Notarize an owner-uploaded draft candidate and publish the verified tag asset."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from contract import (
    MAX_CANDIDATE_BYTES, MAX_RECEIPT_BYTES, OWNER, candidate_tag, digest,
    load_config, marketing_versions, validate_receipt,
)
from package import finalize_candidate, verify_candidate
from release_names import release_name
from stage import github, verify_remote_commit
from tagged_release import publish


def source_repository():
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if (not re.fullmatch(fr"{OWNER}/[a-zA-Z0-9][a-zA-Z0-9._-]*", repository)
            or os.environ.get("GITHUB_REF") != "refs/heads/main"
            or os.environ.get("GITHUB_ACTOR") != OWNER):
        raise ValueError("This workflow must be dispatched by the owner from the app repository's main branch.")
    return repository


def read_receipt(path, repository, config):
    if not 0 < path.stat().st_size <= MAX_RECEIPT_BYTES:
        raise ValueError("Invalid candidate receipt size.")
    return validate_receipt(json.loads(path.read_text(encoding="utf-8")), repository=repository, config=config)


def get_draft(repository, release_id):
    releases = github(f"repos/{repository}/releases?per_page=100", paginate=True)
    exact = [release for release in releases if release.get("id") == release_id]
    if len(exact) != 1 or exact[0].get("draft") is not True or exact[0].get("prerelease") is not True:
        raise ValueError("The supplied ID must identify a private candidate draft in this app repository.")
    return exact[0]


def get_asset(repository, assets, destination, expected_sha256, max_bytes):
    matches = [asset for asset in assets if asset.get("name") == destination.name]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one {destination.name} staging asset.")
    asset = matches[0]
    if (asset.get("state") != "uploaded" or type(asset.get("id")) is not int
            or asset["id"] <= 0 or type(asset.get("size")) is not int
            or not 0 < asset["size"] <= max_bytes
            or asset.get("digest") != f"sha256:{expected_sha256}"):
        raise ValueError(f"Invalid size, state, or digest on the {destination.name} asset.")
    endpoint = f"repos/{repository}/releases/assets/{asset['id']}"
    with destination.open("xb") as stream:
        subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream", endpoint],
                       stdout=stream, check=True)
    if destination.stat().st_size != asset["size"] or digest(destination) != expected_sha256:
        raise ValueError(f"Downloaded {destination.name} does not match its approved digest and size.")


def prepare(work, config, release_id, receipt_sha256):
    if release_id <= 0 or not re.fullmatch(r"[0-9a-f]{64}", receipt_sha256):
        raise ValueError("Enter a positive draft release ID and the receipt's SHA-256.")
    repository = source_repository()
    draft = get_draft(repository, release_id)
    assets = github(f"repos/{repository}/releases/{release_id}/assets?per_page=100", paginate=True)
    if len(assets) != 2:
        raise ValueError("The private draft must contain exactly the receipt and candidate.")
    work.mkdir(mode=0o700)
    receipt_path = work / "receipt.json"
    get_asset(repository, assets, receipt_path, receipt_sha256, MAX_RECEIPT_BYTES)
    receipt = read_receipt(receipt_path, repository, config)
    expected_tag = candidate_tag(receipt)
    expected_notes = f"Private macOS notarization candidate.\n\nReceipt SHA-256: {receipt_sha256}"
    if (draft.get("tag_name") != expected_tag or draft.get("name") != expected_tag
            or draft.get("target_commitish") != "main" or draft.get("body") != expected_notes):
        raise ValueError("The draft does not match the approved candidate receipt.")
    verify_remote_commit(repository, receipt["source_tag"], receipt["source_commit"])
    candidate = work / receipt["candidate_filename"]
    get_asset(repository, assets, candidate, receipt["candidate_sha256"], MAX_CANDIDATE_BYTES)
    verify_candidate(candidate, work, receipt["bundle_id"], marketing_versions(receipt["source_tag"]))
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"candidate={candidate.name}\n")
    print(f"Verified {repository} {receipt['source_tag']} {receipt['source_commit']}")


def finish(work, config):
    repository = source_repository()
    result = json.loads((work / "apple-result.json").read_text(encoding="utf-8"))
    if result.get("status") != "Accepted" or not result.get("id"):
        raise ValueError("Apple did not accept the notarization submission.")
    receipt = read_receipt(work / "receipt.json", repository, config)
    candidate = work / receipt["candidate_filename"]
    if digest(candidate) != receipt["candidate_sha256"]:
        raise ValueError("The accepted candidate changed before final verification.")
    output = work / "verified"
    output.mkdir()
    delivered = output / candidate.name
    finalize_candidate(candidate, work, delivered, receipt["bundle_id"], marketing_versions(receipt["source_tag"]))
    name = release_name(delivered, receipt, config)
    package = delivered.with_name(name)
    if package != delivered:
        delivered.rename(package)
    url = publish(receipt, package, digest(package))
    print(f"Apple accepted submission {result['id']}. Verified release: {url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("config", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    preparation = commands.add_parser("prepare")
    preparation.add_argument("draft_id", type=int)
    preparation.add_argument("receipt_sha256")
    commands.add_parser("finish")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.command == "prepare":
        prepare(args.work, config, args.draft_id, args.receipt_sha256)
    else:
        finish(args.work, config)


if __name__ == "__main__":
    main()
