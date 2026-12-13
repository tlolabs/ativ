#!/usr/bin/env python3
# SPDX-FileCopyrightText: Thomas Lothian
# SPDX-License-Identifier: GPL-3.0-or-later
"""Collect locked Rust dependency license texts and Qt LGPL/GPL texts for the build target."""
import argparse
import json
from pathlib import Path
import subprocess
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent

p = argparse.ArgumentParser()
p.add_argument('destination', type=Path)
p.add_argument('--target')
a = p.parse_args()

command = ['cargo', 'metadata', '--format-version', '1', '--locked']
if a.target:
    command += ['--filter-platform', a.target]
metadata = json.loads(subprocess.check_output(command, cwd=ROOT))
a.destination.mkdir(parents=True, exist_ok=True)
index = []

# The optional Apple silicon helper has a separate, fully pinned SDK graph and
# model notices. Its build step collects actual upstream license texts; mirror
# those into the application's ordinary license directory for discoverability.
helper_licenses = a.destination.parent.parent / 'Helpers/ATIVTranscriptionHelper.app/Contents/Resources/licenses'
if helper_licenses.is_dir():
    shutil.copytree(helper_licenses, a.destination / 'avid-transcription', dirs_exist_ok=True)
    transcription_source = json.loads((ROOT / 'vendor/avid-transcription/AVID_CORE_TRANSCRIPTION_SOURCE_MANIFEST.json').read_text())
    index.append(dict(name='AVID transcription helper',
                      version=transcription_source['source_release_tag'] + '-' + transcription_source['source_revision'],
                      license='GPL-3.0-or-later and bundled dependency notices',
                      repository='vendor/avid-transcription',
                      files=[str(p.relative_to(helper_licenses)) for p in sorted(helper_licenses.rglob('*')) if p.is_file()]))

for package in metadata['packages']:
    if package['source'] is None:
        continue
    root = Path(package['manifest_path']).parent
    if package['name'] == 'avid-core':
        (a.destination.parent / 'AVID_CORE_LICENSE.txt').write_bytes((root / 'LICENSE').read_bytes())
    folder = a.destination / (package['name'] + '-' + package['version'])
    folder.mkdir(exist_ok=True)
    texts = []
    for source in sorted(root.iterdir()):
        if source.is_file() and source.name.upper().startswith(('LICENSE', 'COPYING', 'COPYRIGHT', 'NOTICE')):
            (folder / source.name).write_bytes(source.read_bytes())
            texts.append(source.name)
    if package['name'] == 'avid-core':
        # Core's source-built image codecs carry native notices below the crate
        # root; wrapper licenses alone do not cover libjpeg-turbo/libdeflate.
        notices = root / 'THIRD_PARTY_NOTICES.md'
        (folder / notices.name).write_bytes(notices.read_bytes())
        texts.append(notices.name)
        codec_notices = root / 'licenses/image-optimization'
        shutil.copytree(codec_notices, folder / 'licenses/image-optimization', dirs_exist_ok=True)
        texts.extend(str(source.relative_to(root)) for source in sorted(codec_notices.rglob('*'))
                     if source.is_file())
    index.append(dict(
        name=package['name'],
        version=package['version'],
        license=package['license'],
        repository=package.get('repository'),
        files=texts,
    ))

# Linux uses the distribution's Qt. Windows uses the SDK selected for its native build.
qt_dir = ROOT / 'licenses' / 'qt'
target = a.target or sys.platform
if qt_dir.is_dir() and ('linux' in target or 'windows' in target or target == 'win32'):
    qmake = shutil.which('qmake6' if 'linux' in target else 'qmake')
    qt_version = subprocess.check_output([qmake, '-query', 'QT_VERSION'], text=True).strip() if qmake else '6'
    qt_dest = a.destination / 'qt'
    qt_dest.mkdir(exist_ok=True)
    qt_files = []
    for f in sorted(qt_dir.iterdir()):
        if f.is_file():
            (qt_dest / f.name).write_bytes(f.read_bytes())
            qt_files.append(f.name)
            (a.destination.parent / f"QT_{f.name}.txt").write_bytes(f.read_bytes())
    index.append(dict(
        name='Qt 6',
        version=qt_version if qt_version.startswith('6.') else '6',
        license='LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only',
        repository='https://code.qt.io/cgit/qt/qtbase.git',
        files=qt_files,
    ))

(a.destination / 'index.json').write_text(json.dumps(index, indent=2) + '\n')
