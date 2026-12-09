# ATIV release audit loop

Use this loop when a release calls for independent Gemini and Copilot audits. Codex owns the source, corrections, and release evidence. External review is diagnostic. The normal coding workflow remains the single Gemini audit described in the repository instructions. [Repository policy](../AGENTS.md)

## 1. Codex reviews the release candidate

Record the original HEAD, pre-existing changes, one task ID, and the original requirements outside the repository. Reconcile remote changes without dropping local work. Use the same baseline, task ID, requirements, and runner state for both audits. Keep the reviewed source frozen while each external audit runs.

| Area | Review and evidence |
| --- | --- |
| Security | Trace trust boundaries for media and paths, runtime acquisition, update signatures, release identities, and package publication. Check that invalid inputs fail safely and that cancellation or failure preserves user files. |
| Memory safety | Review Rust unsafe code and native interop, Swift task and process ownership, and Qt object ownership and queued signals. Exercise repeated preview, cancellation, and shutdown. Check that child processes, handles, and temporary resources are reclaimed. |
| Performance | Compare matching release builds using the same host, runtime, inputs, and settings. Record cold and warmed startup, preview and export latency, and memory footprint where relevant. Use repeated measurements and retain the fixture and build identities. |
| Platform quality | Check SwiftUI/AppKit on macOS and Qt on each supported Windows and Linux host. Exercise dialogs, drag and drop, keyboard and focus, accessible announcements, scaling, appearance, progress, cancellation, and error recovery. Record which behaviors were observed on each target. |

Run the locked Rust workspace checks, focused Python release and runtime suites, and the relevant native test suites. Use the acceptance matrix and benchmark procedures to record coverage. [Build and test commands](BUILDING.md) · [Platform acceptance matrix](acceptance-matrix.md) · [Benchmark procedure](ui-benchmark.md)

## 2. Gemini reviews the first snapshot

Use a fresh Antigravity CLI session through the installed read-only runner. The Gemini profile selects Gemini 4 Neon High. The runner may fall back to Gemini 4 Hydrogen High only on a recognized model availability failure. Use a JSON array of exact source paths in `audit_paths` and keep the inline request within the runner’s size limit. Include the changed code and supporting paths needed to evaluate the four areas. Record any scope that Codex covers locally.

```sh
codex-review review --repo "$PWD" --base "$baseline" --task-id "$task_id" \
  --requirements-file "$requirements" --review-paths-file "$audit_paths" \
  --reviewer antigravity --fallback-reviewer none --model-profile gemini
```

Set the variables to the recorded baseline, task ID, and absolute paths before running the command. Add a separate `--test 'COMMAND'` for each check that can run in the selected clean source copy. Run host-dependent checks separately. Read `result.json` and `review.md` in the returned run directory. Record CLI selection, any provider-reported model, scope, snapshot hash, findings, and test results.

## 3. Codex assesses and fixes Gemini findings

Trace each finding to the relevant behavior and record whether it was confirmed, fixed, or unresolved. Keep findings from partial reports. Re-run checks for every affected path. Give Copilot the updated source, including the fixes and their supporting code, under the same baseline, task ID, and original requirements.

## 4. Copilot reviews the updated snapshot

```sh
codex-review review --repo "$PWD" --base "$baseline" --task-id "$task_id" \
  --requirements-file "$requirements" --review-paths-file "$audit_paths" \
  --reviewer copilot --fallback-reviewer none
```

The runner considers Fusion Standard only when it can exclude Gemini 3.8 Flash. The approved sequence then permits MAI Code 2 Max, Claude Sonnet 5.5, and Grok 4.7 under the repository fallback rules. Keep the audit history and honor the configured completed-report limit. Record incomplete coverage and any model or attribution limitations. Read and assess the report even when the runner returns a failure.

## 5. Codex verifies and publishes

Assess Copilot’s findings and verify every accepted correction. Review the final diff against the requirements and record the full release commit and tree identity alongside the scoped audit hashes. Use the final native build to measure performance and confirm that the package still works after extraction. For each artifact, record the target, dependency and runtime identity, integrity checks, launch, representative probe, preview and export, and checksum. A standard macOS ZIP also needs Developer ID signing, Apple acceptance, a validated staple, and Gatekeeper acceptance of the extracted app.

Once publication is authorized, push the tested commit and an annotated tag matching the workspace version. Publish only qualified files and checksums to that release. Confirm the remote tag, asset digests, and download bytes. Preserve existing assets, the GitHub Latest designation, and authenticated feeds. The existing Monday job can independently qualify eligible Linux and Windows builds after a verified exact-version Mac asset is uploaded. Record any pending targets and verification gaps in the release notes. [Release procedure](RELEASING.md) · [Release checklist](release-checklist.md)
