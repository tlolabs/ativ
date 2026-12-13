# AVID Core 0.4.7 transcription source

This archive contains 41 unmodified files from the published
[AVID Core v0.4.7 commit](https://github.com/tlolabs/avid-core/tree/385b976ef9a7441ac88512b8d490933dd820ddf6).
It includes both Swift packages, their tests, the catalog and its tooling,
documentation, policy and licenses. ATIV pins the Rust media engine and
authenticated executable runtime separately.

The archive SHA-256 is
`25e36ee7d59d5119c2a3736370de792d70ffcdf74205248939f6a875136bb826`.

The original November 2 handoff archive, manifest, and report are retained under
[`history/2026-11-02`](history/2026-11-02/AVID_CORE_TRANSCRIPTION_CHANGE_REPORT.md).
Their completed upstream review covers that historical handoff only. It does not
certify this refreshed archive. The [refresh report](AVID_CORE_TRANSCRIPTION_CHANGE_REPORT.md)
describes the source changes; current ATIV validation is recorded separately.

`python3 script/transcription_runtime.py acquire` verifies the archive against the
hard-coded identity and every extracted file against the manifest, then atomically
materializes `build/transcription-core`. ATIV's separate helper uses local package
references into that controlled tree. A neighboring AVID Core checkout is never
required. The helper's own `Package.resolved` pins the engine SDK graph. Existing
extracted source from a different archive must be preserved or removed before
acquiring this version; source validation does not overwrite unexpected contents.

If you already have an older extraction, stop local builds and inspect
`build/transcription-core` first. From the ATIV root, preserve it in a fresh
backup directory before acquiring the new files.

```sh
backup="$(mktemp -d build/transcription-backup.XXXXXXXX)" &&
  mv build/transcription-core "$backup/" &&
  python3 -B script/transcription_runtime.py acquire
```

These commands leave installed model weights and the SwiftPM caches untouched.
For a clean checkout, only the `acquire` command is needed.

`stage` builds only on native Apple silicon, with deployment target macOS 14.0.
The helper is a separately signed app at
`Contents/Helpers/ATIVTranscriptionHelper.app`; its executable is under
`Contents/MacOS`, SwiftPM/Metal resource bundles and license notices are under
`Contents/Resources`, and required Swift compatibility libraries are under
`Contents/Frameworks`. An integrity manifest in the outer ATIV app's
`Contents/Resources/transcription-package.json` hashes the finalized helper app,
including its signatures. The enclosing ATIV UI remains macOS 13 compatible;
Intel packages omit the helper. Models are optional verified downloads after
installation and are not included in this source archive or the app bundle.
