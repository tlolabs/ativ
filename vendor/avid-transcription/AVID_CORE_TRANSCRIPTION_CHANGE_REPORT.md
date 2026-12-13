# AVID Core 0.4.7 Apple source refresh

ATIV exports 41 files from the [v0.4.7 release](https://github.com/tlolabs/avid-core/releases/tag/v0.4.7)
at `385b976ef9a7441ac88512b8d490933dd820ddf6`. The upstream tag, local tag and
local origin tracking branch identified that same commit at integration time.
This export covers the Apple transcription helper only. The Rust renderer
and its FFmpeg runtime have separate contracts.

## Reproducing the source archive

Read the Git blobs from that commit in manifest order. The selection is
`AGENTS.md`, `LICENSE`, `README.md`, both complete Swift package directories
under `apple/`, `apple/README.md`, `apple/VERIFICATION.md`,
`script/{test,update}_transcription_catalog.py` and the shared test fixture
`tests/fixtures/transcript-provenance-v1.json`. Verify every blob against
the manifest's byte count and SHA-256. Use Python tarfile with PAX format
and prefix each filename with `avid-core-transcription/`. Write regular
files only, using the recorded modes, empty user and group names, zero
numeric IDs and zero timestamps. Compress with gzip level 9, an empty
filename and timestamp zero. The resulting archive's SHA-256 is
`25e36ee7d59d5119c2a3736370de792d70ffcdf74205248939f6a875136bb826`.

## Changes from 0.3.3

Core now includes Apple file-access privacy declarations, stronger model
directory checks, model and SDK provenance, batched corrections, source
clock validation, and fixes for locale and whitespace handling in captions.
The helper passes verified installations to Core during recognition and
alignment. Existing protocol v1 transcripts can still omit the new identity
fields. The five-model catalog and installation ID calculation are unchanged.
No weights are bundled.

The engine and helper SwiftPM locks use the same 15 SDK pins. Changes include
FluidAudio, MLX Audio, MLX Swift 0.33.1, EventSource, Swift ASN.1, Swift
Collections, Hugging Face, Jinja and Zstandard. The build compares these pins
before compiling. Packaging includes the Core privacy manifest and copies
component notices from SDK `ThirdPartyLicenses` directories alongside their
top-level licenses. The helper still requires Apple silicon, macOS 14, Swift
6.3 and the Metal toolchain.

The previous 0.3.3 archive remains in ATIV Git history. The original
[November 2 handoff](history/2026-11-02/AVID_CORE_TRANSCRIPTION_CHANGE_REPORT.md)
is retained with its own review scope. Its review evidence applies only to
that historical snapshot.
