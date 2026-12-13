# Dependencies

ATIV pins the Rust graph in `Cargo.lock` and its direct AVID Core Git revision in `Cargo.toml`. `docs/dependency-inventory.json` is the machine-readable source inventory. Release packages also carry exact license texts gathered by `script/collect_licenses.py`, FFmpeg source/build records and original notices; see [third-party notices](../THIRD_PARTY_NOTICES.md). Check the inventory whenever a dependency changes.

| Direct dependency | Purpose and source | License and distribution |
| --- | --- | --- |
| AVID Core 0.3.3 | Shared media model/rendering from `tlolabs/avid-core`, exact local Git commit with unmodified checked-in source replacement | GPL-3.0-or-later, linked into the engine. |
| AVID Core 0.4.7 Apple transcription snapshot | Immutable reviewed archive in `vendor/avid-transcription`, acquired under `build/transcription-core`; separate from the Rust pin | Core GPL-3.0-or-later plus preserved SDK/model notices; linked only into the optional Apple silicon/macOS-14 helper. |
| WhisperKit / Argmax OSS Swift | Revision `9f99b5cb6a907730543823ad271b82532782a899` | MIT; original license and adapted-tokenizer notice retained. |
| FluidAudio | Revision `a4a2679591e9c9c2fa73c417f60c5cdc1930bdfb` | Apache-2.0 SDK; model-weight licenses tracked separately. |
| MLX Audio Swift / MLX Swift | `ea001a1087a813abd1d73d7267fb9f807bddb319` / exact MLX `0.33.1`; transitive identities in helper `Package.resolved` | MIT SDKs; upstream licenses packaged. |
| TurboJPEG / OxiPNG | Core-owned JPEG/PNG implementation, transitively locked since 0.3.2; no independent ATIV optimizer | Original wrapper/native notices bundled by `collect_licenses.py`; see Core image notices. |
| FFmpeg 9.0.1 / ffprobe | Local media decode, composition and export; authenticated independent platform releases in `runtime/platform-runtimes.json`, with explicit legacy `ffmpeg-9.0.1-r7.1` compatibility selection | Configured GPL-2.0-or-later executable, bundled with corresponding source and notices. |
| x264 | H.264 encoder, pinned upstream source archive | GPL-2.0-or-later, statically linked into FFmpeg. |
| x265 | HEVC encoder in the shared Core runtime | GPL-2.0-or-later, statically linked into FFmpeg. |
| LAME | MP3 encoder in the shared Core runtime | LGPL-2.0-or-later, statically linked into FFmpeg. |
| zlib | Compression support, pinned upstream source archive | zlib license, statically linked into FFmpeg. |
| Sparkle 2.11.0 | macOS GitHub Release update checks | Permissive upstream license; framework and notice bundled. |
| Qt 6 Widgets | Windows 6.12.1, Linux distribution packages and internal macOS reference | LGPL-3.0 / GPL-3.0; dynamically linked libraries and plugins deployed with application. |
| Rust crates (`serde`, `reqwest`, `ring`, etc.) | Serialization, signed updates, TLS and local file handling from crates.io | Exact versions and checksums in `Cargo.lock`; package license files are copied into releases. |
| Python build requirements | Icon generation, update metadata signing and release tooling; pinned in `script/requirements-build.txt` | Build-time only; not shipped as an application runtime. |
| linuxdeploy, appimagetool and runtime | Linux AppImage creation from hash-verified downloads | Build tools and AppImage runtime retain their upstream terms. |

Windows and Apple operating-system frameworks are platform dependencies. CI and package scripts acquire additional compilers and tools; their versions should be recorded in build provenance. The inventory is exhaustive for the locked Rust graph and enumerates the direct native/source inputs; it does not substitute for a final scan of binary contents or final binary notice coverage. The [older Windows App SDK audit](WINDOWS_LICENSING.md) applies only to published legacy ZIPs.

## December 2026 compatibility constraints

The v0.4.7 [Apple transcription archive](../vendor/avid-transcription/README.md)
contains 41 files and uses the same 15 SwiftPM pins as the helper. Its SHA-256 is
`25e36ee7d59d5119c2a3736370de792d70ffcdf74205248939f6a875136bb826`.
The five optional models retain their existing identities. See
[transcription integration](transcription-integration.md) for details.

ATIV still uses the executable media interface in Core 0.3.3 and the authenticated
FFmpeg 9.0.1 platform builds. Core 0.4.7 requires a [linked SDK](https://github.com/tlolabs/avid-core/blob/v0.4.7/crates/avid-media-bridge/build.rs)
even with its legacy interface. The [upstream qualification record](https://github.com/tlolabs/avid-core/blob/v0.4.7/docs/linked-status.md)
does not establish a distributable replacement. The Rust snapshot also pins its
own image codecs, including TurboJPEG, OxiPNG, PNG, libdeflate and Zopfli.
Changing those pins independently would invalidate its source identity.

The Windows and Linux updater uses reqwest 0.13 with rustls, AWS-LC and the
existing WebPKI root set. It continues to verify Ed25519 signatures and SHA-256
digests. Windows uses a pinned aqtinstall revision for Qt 6.12.1 because
aqtinstall 3.3.0 cannot resolve the current x64 repository layout.
Linux uses the runner distribution’s Qt 6 development packages.
