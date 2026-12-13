# ATIV privacy policy

ATIV processes your images, audio and transcripts on your device. It never uploads them to TLO Labs or a transcription service. Preview and video export work offline after installation. ATIV has no account, analytics, hosted crash reporting, advertising or telemetry uploads. ATIV does not sell your data.

On macOS, choose **ATIV → Settings → Privacy Policy** to open this page on GitHub in your browser.

## Network activity

**Updates.** Direct downloads of ATIV can check GitHub Releases for updates. Sparkle manages the schedule on macOS. Windows and Linux check a signed update manifest on launch and approximately every 24 hours when enabled. You can turn off automatic checks in settings. A manual check still contacts GitHub. Update requests reveal your IP address and the requested feed to GitHub. They include no media or diagnostic logs. The updater verifies signed updates before installation. See [GitHub’s privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).

**Optional transcription models.** On Apple silicon with macOS 14 or later, choosing **Install / Resume** in Model Management can download model files over HTTPS. Hugging Face and its storage providers can see your IP address and which files you request. ATIV sends no account credentials, audio or transcripts with those requests. You can use **Import Folder** with compatible local files instead. Recognition and alignment run offline with installed models. See [Hugging Face’s privacy policy](https://huggingface.co/privacy).

Your operating system may contact its own services for software trust checks. Building from source downloads dependencies and tools. ATIV does not load remote fonts or artwork while running.

## Local files and deletion

You choose where to save videos, transcripts and subtitles. A saved transcript includes the text, caption preferences, model details and the original audio file’s size and SHA-256 digest. It can also include timing information and the file’s original path. Review these details before sharing the document. Delete saved files from the location you chose when you no longer need them.

ATIV and EnCAP share installed models and partial downloads in `~/Library/Application Support/AVID/Transcription/Models` by default. Canceling a download leaves partial files for later use. In **Model Management**, select the model and choose **Remove Model** to delete its managed installation and partial downloads for both apps. The original folder you imported stays intact.

## Preferences and diagnostics

ATIV saves preferences locally. Windows uses `%LOCALAPPDATA%\ATIV\preferences.json`. The media engine records operation stages, errors and sometimes local media paths in a diagnostic log.

| Platform | Default log location |
| --- | --- |
| macOS | `~/Library/Logs/ATIV/ativ-engine.log` |
| Windows | `%LOCALAPPDATA%\ATIV\Logs\ativ-engine.log` |
| Linux | `${XDG_STATE_HOME:-~/.local/state}/ativ/ativ-engine.log` |

`ATIV_LOG_PATH` overrides the default location. The engine rotates the log after it exceeds 1 MiB and keeps one previous `.log.old` file. Neither file expires on a schedule. Quit ATIV and delete both files to clear the engine logs. The macOS app may also use the system’s unified log. ATIV does not upload logs. Check for personal details before sharing logs yourself.

For privacy or security concerns, use [private GitHub vulnerability reporting](https://github.com/tlolabs/ativ/security/advisories/new).
