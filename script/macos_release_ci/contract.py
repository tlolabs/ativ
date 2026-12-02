"""Validate the handoff receipt and this repository's trusted Mac release rules."""

import hashlib
import json
from pathlib import Path
import re


OWNER = 'tlolabs'
TEAM_ID = 'VR64M92P2M'
MAX_CANDIDATE_BYTES = 2 * 1024**3
MAX_RECEIPT_BYTES = 8192
MAX_CONFIG_BYTES = 65536
MAX_TAG_LENGTH = 64

FORMATS = {'zip', 'dmg'}
ARCHITECTURES = {'arm64', 'x86_64', 'universal'}
BUNDLE_ID = re.compile(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+')
REPOSITORY = re.compile(rf'{OWNER}/[a-zA-Z0-9_.-]{{1,100}}')
FILENAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9 ._()+-]{0,199}')
RELEASE_FILENAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,199}')
TAG = re.compile(
    r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
    r'(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?'
)
LONG_VERSION = '1' * (MAX_TAG_LENGTH - 1)
LONG_TAG = f'v{LONG_VERSION}'
RECEIPT_KEYS = {
    'source_repository', 'source_tag', 'source_commit', 'bundle_id',
    'candidate_sha256', 'candidate_filename', 'original_filename',
}


def parse_tag(tag):
    match = TAG.fullmatch(tag) if isinstance(tag, str) and len(tag) <= MAX_TAG_LENGTH else None
    if match is None:
        raise ValueError('Use a version tag such as v1.2.3 or v1.2.3-beta.1.')
    prerelease = match[4]
    if prerelease and any(part.isdigit() and part.startswith('0') and len(part) > 1
                          for part in prerelease.split('.')):
        raise ValueError('Numeric prerelease identifiers must not have leading zeros.')
    return tuple(int(match[i]) for i in range(1, 4)), prerelease


def marketing_versions(tag):
    numbers, prerelease = parse_tag(tag)
    numeric = '.'.join(map(str, numbers))
    return (numeric, tag[1:]) if prerelease else (numeric,)


def digest(path):
    sha256 = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            sha256.update(block)
    return sha256.hexdigest()


def bundle_id_is_valid(bundle_id):
    return isinstance(bundle_id, str) and len(bundle_id) <= 255 and BUNDLE_ID.fullmatch(bundle_id) is not None


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate key in Mac release configuration.')
        result[key] = value
    return result


def validate_config(config):
    if not isinstance(config, dict) or config.keys() != {'bundles'}:
        raise ValueError('Mac release configuration must contain a bundles object.')
    bundles = config['bundles']
    if not isinstance(bundles, dict) or not bundles:
        raise ValueError('Register at least one app bundle in the Mac release configuration.')
    for bundle_id, formats in bundles.items():
        if not bundle_id_is_valid(bundle_id):
            raise ValueError('Invalid configured app bundle identifier.')
        if not isinstance(formats, dict) or not formats or not formats.keys() <= FORMATS:
            raise ValueError(f'Configure a zip and/or dmg for {bundle_id}.')
        for package_format, architectures in formats.items():
            if not isinstance(architectures, dict) or not architectures or not architectures.keys() <= ARCHITECTURES:
                raise ValueError(f'Configure an arm64, x86_64, or universal filename for {bundle_id} {package_format}.')
            for template in architectures.values():
                if not isinstance(template, str) or not template or len(template) > 200:
                    raise ValueError(f'Invalid release filename for {bundle_id} {package_format}.')
                # Validate the longest supported substitutions and reject any other brace syntax.
                # Strip only the two supported fields so any other brace is invalid.
                sample = template.replace('{version}', LONG_VERSION).replace('{tag}', LONG_TAG)
                if not RELEASE_FILENAME.fullmatch(sample) or Path(sample).suffix != f'.{package_format}':
                    raise ValueError(f'Invalid release filename template for {bundle_id} {package_format}; '
                                     'use a simple filename and optional {version} or {tag}.')
    return config


def load_config(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Mac release configuration must be a regular file.')
    with path.open('rb') as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError('Mac release configuration is too large.')
    return validate_config(json.loads(raw.decode('utf-8'), object_pairs_hook=unique_fields))


def validate_receipt(receipt, repository=None, config=None):
    if not isinstance(receipt, dict) or receipt.keys() != RECEIPT_KEYS or any(
        not isinstance(value, str) for value in receipt.values()
    ):
        raise ValueError('Invalid release receipt fields.')
    source = receipt['source_repository']
    if (not REPOSITORY.fullmatch(source) or source.split('/')[-1] in ('.', '..')
            or (repository is not None and source != repository)):
        raise ValueError('The receipt must identify this source repository.')
    bundle_id = receipt['bundle_id']
    if not bundle_id_is_valid(bundle_id):
        raise ValueError('Invalid receipt app bundle identifier.')
    parse_tag(receipt['source_tag'])
    if not re.fullmatch(r'[0-9a-f]{40}', receipt['source_commit']):
        raise ValueError('A full source commit SHA is required.')
    if not re.fullmatch(r'[0-9a-f]{64}', receipt['candidate_sha256']):
        raise ValueError('A SHA-256 digest is required for the candidate.')
    filename = receipt['candidate_filename']
    original = receipt['original_filename']
    extension = Path(filename).suffix
    if (filename not in {'candidate.zip', 'candidate.dmg'} or not FILENAME.fullmatch(original)
            or Path(original).suffix.lower() != extension):
        raise ValueError('Use a ZIP or DMG with a simple package filename.')
    if config is not None and extension[1:] not in validate_config(config)['bundles'].get(bundle_id, {}):
        raise ValueError('The app bundle ID and package format are not registered for this repository.')
    return receipt


def write_receipt(path, receipt):
    Path(path).write_text(json.dumps(validate_receipt(receipt), sort_keys=True) + '\n', encoding='utf-8')


def candidate_tag(receipt):
    source = validate_receipt(receipt)['source_repository'].split('/')[-1]
    fingerprint = hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()[:24]
    return f'candidate-{source}-{fingerprint}'
