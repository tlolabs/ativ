# App Store readiness

**2026-12-13 — Both stores are blocked.** This check covered the source, the existing 0.2.14 Apple silicon app bundle and the installed Xcode 27.2 SDKs. No build was submitted to App Store Connect or evaluated by App Review.

## Mac App Store

The [packaging script](../script/package_macos.sh) produces a Developer ID ZIP for direct download. The [app](../platform/macos/Sources/App/ATIVApp.swift) starts Sparkle and the [distribution metadata](../script/configure_distribution.py) points it at GitHub. The inspected app, engine, FFmpeg, ffprobe and transcription helper lacked App Sandbox entitlements.

- Create a separate Store archive with App Store distribution signing. Exclude Sparkle, its controls and its feed from that build. Preserve authenticated updates in the direct download. [Apple’s Mac App Store rules, section 2.4.5](https://developer.apple.com/app-store/review/guidelines/#hardware-compatibility)
- Enable App Sandbox and configure [sandbox inheritance for embedded command-line tools](https://developer.apple.com/documentation/xcode/embedding-a-helper-tool-in-a-sandboxed-app). Test user-selected media, temporary files, export and transcript replacement under the sandbox. Verify the transcription helper’s file and network access. Keep the [model cache](transcription-integration.md) in an authorized container and revisit sharing with EnCAP.

The [app metadata](../platform/macos/Info.plist) now sets the [Video category](https://developer.apple.com/documentation/bundleresources/information-property-list/lsapplicationcategorytype). [Settings](../platform/macos/Sources/Views/SettingsView.swift) links to the [privacy policy](../PRIVACY.md).

## iOS App Store

There is no iOS app target to archive or test. The [UI](../platform/macos/Package.swift) and [transcription helper](../platform/transcription-helper/Package.swift) target macOS. The UI uses AppKit. The [engine client](../platform/macos/Sources/Services/EngineClient.swift) and [transcription client](../platform/macos/Sources/Services/TranscriptionClient.swift) launch desktop processes.

An iOS port needs a device app target, touch and file-selection workflows, and an iOS-compatible media implementation such as an in-process library. Test import, export and cancellation on devices. Check [required reason APIs](https://developer.apple.com/documentation/bundleresources/describing-use-of-required-reason-api) in app code and SDKs before archiving.

## Before either submission

Review [ATIV’s license](../LICENSE), [third-party notices](../THIRD_PARTY_NOTICES.md) and the [applicable Apple agreements](https://developer.apple.com/support/terms/) for distribution rights, including GPL components and model terms. Licensing compatibility remains unresolved. Check privacy disclosures against each build and provide the policy URL in App Store Connect under [guideline 5.1.1](https://developer.apple.com/app-store/review/guidelines/#privacy). Validate each signed [distribution archive](https://developer.apple.com/documentation/xcode/distributing-your-app-for-beta-testing-and-releases) separately.
