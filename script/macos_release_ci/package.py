"""Validate signed Mac candidates and staple Apple's ticket to their final package."""

from collections import deque
from contextlib import contextmanager
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zipfile

from contract import TEAM_ID


MAX_ZIP_ENTRIES = 100_000
MAX_EXPANDED_BYTES = 4 * 1024**3
DEVELOPER_ID = (
    '=anchor apple generic and certificate 1[field.1.2.840.113635.100.6.2.6] exists '
    'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
    f'and certificate leaf[subject.OU] = "{TEAM_ID}"'
)


def native(*command, capture=False):
    return subprocess.run(command, check=True, stdin=subprocess.DEVNULL, capture_output=capture)


def path_key(parts):
    # APFS commonly folds case, and macOS also normalizes Unicode filenames.
    return tuple(unicodedata.normalize('NFD', part.casefold()) for part in parts)


def zip_entry_name(item):
    name = item.orig_filename
    if name != item.filename or any(character in name for character in '\\:\x00'):
        raise ValueError('Unsafe ZIP entry name')
    parts = tuple((name[:-1] if item.is_dir() else name).split('/'))
    if any(part in ('', '.', '..') for part in parts):
        raise ValueError('Unsafe ZIP entry path')
    return parts


def link_target(target):
    if not target or target.startswith('/') or any(char in target for char in '\\:\x00'):
        raise ValueError('Unsafe ZIP link target')
    return target.split('/')


def check_link(path, target, links):
    path = list(path[:-1])
    pending = deque(target)
    redirects = 0
    while pending:
        part = pending.popleft()
        if part == '..':
            if not path:
                raise ValueError('ZIP link escapes the extraction directory')
            path.pop()
        elif part and part != '.':
            path.append(part)
            destination = links.get(tuple(path))
            if destination is not None:
                redirects += 1
                if redirects > 40:
                    raise ValueError('ZIP contains a symbolic link cycle or excessive redirects')
                path.pop()
                pending.extendleft(reversed(destination))


def preflight_zip(candidate):
    entries = {}
    links = {}
    spellings = {}
    apple_double_paths = []
    expanded_size = 0
    with zipfile.ZipFile(candidate) as archive:
        members = archive.infolist()
        if not members or len(members) > MAX_ZIP_ENTRIES:
            raise ValueError('ZIP entry count is outside supported limits')
        for item in members:
            parts = zip_entry_name(item)
            key = path_key(parts)
            if key in entries:
                raise ValueError('Duplicate ZIP entry')
            for length in range(1, len(parts) + 1):
                spelling = parts[:length]
                if spellings.setdefault(key[:length], spelling) != spelling:
                    raise ValueError('ZIP paths collide on macOS')

            kind = stat.S_IFMT(item.external_attr >> 16)
            if (kind not in (0, stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK)
                    or (kind == stat.S_IFDIR and not item.is_dir())
                    or (item.is_dir() and kind not in (0, stat.S_IFDIR))):
                raise ValueError('ZIP contains a special file or mismatched directory')
            if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError('ZIP uses encryption or unsupported compression')
            expanded_size += item.file_size
            if expanded_size > MAX_EXPANDED_BYTES:
                raise ValueError('Expanded ZIP exceeds supported size')
            entries[key] = 'directory' if item.is_dir() else 'file'

            # Opening the entry checks its local header against the preflighted name.
            with archive.open(item) as payload:
                if kind == stat.S_IFLNK:
                    if item.file_size > 4096:
                        raise ValueError('ZIP link exceeds supported length')
                    links[key] = path_key(link_target(payload.read().decode('utf-8')))
                    entries[key] = 'link'
            # ditto may apply AppleDouble metadata to the matching real path.
            if key[0] == '__macosx' and parts[-1].startswith('._') and len(parts) > 1:
                apple_double_paths.append(path_key(parts[1:-1] + (parts[-1][2:],)))

    for key in (*entries, *apple_double_paths):
        if any(entries.get(key[:length], 'directory') != 'directory' for length in range(1, len(key))):
            raise ValueError('ZIP entry writes through a symbolic link or non-directory')
    for key, target in links.items():
        check_link(key, target, links)


def check_tree(root):
    root = root.resolve(strict=True)
    for entry in root.rglob('*'):
        if entry.is_symlink():
            try:
                target = entry.resolve()
            except (OSError, RuntimeError) as error:
                raise ValueError('Package has an invalid symbolic link') from error
            if not target.is_relative_to(root):
                raise ValueError('Symbolic link escapes its directory tree')
        elif not (entry.is_dir() or entry.is_file()):
            raise ValueError('Package contains a special file')


def extract_zip(candidate, destination):
    preflight_zip(candidate)
    destination.mkdir()
    native('/usr/bin/ditto', '-x', '-k', str(candidate), str(destination))
    check_tree(destination)


def app_identity(root, bundle_id, marketing_version):
    apps = [path for path in root.iterdir() if path.suffix.casefold() == '.app']
    if len(apps) != 1 or apps[0].is_symlink() or not apps[0].is_dir():
        raise ValueError('Expected exactly one top-level Mac application bundle')
    app = apps[0]
    check_tree(app)
    contents = app / 'Contents'
    info = contents / 'Info.plist'
    if contents.is_symlink() or info.is_symlink() or not info.is_file() or info.stat().st_size > 1024**2:
        raise ValueError('App Info.plist must be a regular, bounded file inside Contents')
    with info.open('rb') as stream:
        metadata = plistlib.load(stream)
    versions = (marketing_version,) if isinstance(marketing_version, str) else marketing_version
    if (not isinstance(metadata, dict) or metadata.get('CFBundleIdentifier') != bundle_id
            or metadata.get('CFBundleShortVersionString') not in versions):
        raise ValueError('App bundle identifier or marketing version does not match the candidate')
    executable_name = metadata.get('CFBundleExecutable')
    if (not isinstance(executable_name, str) or executable_name in ('', '.', '..')
            or any(character in executable_name for character in '/\\:\x00')):
        raise ValueError('Invalid CFBundleExecutable name')
    executable = contents / 'MacOS' / executable_name
    if executable.parent.is_symlink() or executable.is_symlink() or not executable.is_file():
        raise ValueError('Expected the real application executable in Contents/MacOS')
    return app, executable


def verify_signature(path, *options):
    native('/usr/bin/codesign', '--verify', '--strict', *options, '-R', DEVELOPER_ID, str(path))


def verify_signature_metadata(path, architecture=None):
    options = ('--architecture', architecture) if architecture else ()
    result = native('/usr/bin/codesign', '--display', '--verbose=4', *options, str(path), capture=True)
    details = result.stderr.decode('utf-8', errors='replace')
    if not re.search(r'^Timestamp=\S', details, re.MULTILINE):
        raise ValueError('Developer ID signature is missing a secure timestamp')
    if architecture:
        flags = re.search(r'\bflags=0x[0-9a-fA-F]+\(([^)]*)\)', details)
        if flags is None or 'runtime' not in flags[1].split(','):
            raise ValueError(f'Application does not use the hardened runtime on {architecture}')


def verify_app(root, bundle_id, marketing_version):
    app, executable = app_identity(root, bundle_id, marketing_version)
    verify_signature(app, '--all-architectures')
    # Check every nested signature and its sealed contents without imposing the
    # app owner's team requirement on separately signed nested components.
    native('/usr/bin/codesign', '--verify', '--strict', '--deep', '--all-architectures', str(app))
    result = native('/usr/bin/lipo', '-archs', str(executable), capture=True)
    architectures = result.stdout.decode('ascii').split()
    if not architectures or not set(architectures) <= {'arm64', 'x86_64', 'arm64e'}:
        raise ValueError('Expected a supported macOS executable architecture')
    for architecture in architectures:
        verify_signature_metadata(app, architecture)
    return app


@contextmanager
def mount_image(image, destination):
    destination.mkdir()
    result = native('/usr/bin/hdiutil', 'attach', '-readonly', '-nobrowse', '-noautoopen',
                    '-mountroot', str(destination), '-plist', str(image), capture=True)
    entities = plistlib.loads(result.stdout)['system-entities']
    devices = [entity['dev-entry'] for entity in entities if 'dev-entry' in entity]
    device = next((entry for entry in devices if re.fullmatch(r'/dev/disk[0-9]+', entry)), None)
    if device is None:
        raise ValueError('Could not identify the attached disk image device')
    try:
        volumes = [Path(entity['mount-point']).resolve() for entity in entities if 'mount-point' in entity]
        if len(volumes) != 1 or volumes[0].parent != destination.resolve():
            raise ValueError('Expected exactly one mounted volume inside the private directory')
        yield volumes[0]
    finally:
        native('/usr/bin/hdiutil', 'detach', device)


def verify_image(image):
    verify_signature(image)
    verify_signature_metadata(image)


def verify_candidate(candidate: Path, work: Path, bundle_id: str, marketing_version: str | tuple[str, ...]) -> None:
    candidate = candidate.resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        contents = Path(temporary) / 'contents'
        if candidate.suffix.casefold() == '.zip':
            extract_zip(candidate, contents)
            verify_app(contents, bundle_id, marketing_version)
        elif candidate.suffix.casefold() == '.dmg':
            verify_image(candidate)
            with mount_image(candidate, contents) as volume:
                verify_app(volume, bundle_id, marketing_version)
        else:
            raise ValueError('Candidate must be a ZIP or DMG')


def staple(path):
    native('/usr/bin/xcrun', 'stapler', 'staple', str(path))


def validate_ticket(path):
    native('/usr/bin/xcrun', 'stapler', 'validate', str(path))


def assess_application(app):
    native('/usr/sbin/spctl', '--assess', '--type', 'execute', '--verbose=2', str(app))


def finalize_candidate(candidate: Path, work: Path, output: Path, bundle_id: str,
                       marketing_version: str | tuple[str, ...]) -> None:
    candidate = candidate.resolve(strict=True)
    suffix = candidate.suffix.casefold()
    if suffix not in ('.zip', '.dmg') or output.suffix.casefold() != suffix:
        raise ValueError('Final package must retain the candidate archive format')
    with (tempfile.TemporaryDirectory(dir=work) as temporary,
          tempfile.TemporaryDirectory(dir=output.parent) as delivery):
        contents = Path(temporary) / 'contents'
        final = Path(delivery) / output.name
        if suffix == '.zip':
            extract_zip(candidate, contents)
            app = verify_app(contents, bundle_id, marketing_version)
            staple(app)
            native('/usr/bin/ditto', '-c', '-k', '--sequesterRsrc', str(contents), str(final))
            unpacked = Path(temporary) / 'unpacked'
            extract_zip(final, unpacked)
            app = verify_app(unpacked, bundle_id, marketing_version)
            validate_ticket(app)
            assess_application(app)
        else:
            shutil.copyfile(candidate, final)
            staple(final)
            verify_image(final)
            validate_ticket(final)
            native('/usr/sbin/spctl', '--assess', '--type', 'open', '--context',
                   'context:primary-signature', '--verbose=2', str(final))
            with mount_image(final, contents) as volume:
                assess_application(verify_app(volume, bundle_id, marketing_version))
        # Publish the local output only after all checks pass and without replacement.
        os.link(final, output)
