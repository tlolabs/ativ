// SPDX-FileCopyrightText: Thomas Lothian
// SPDX-License-Identifier: GPL-3.0-or-later
mod artwork;
mod media_tools;
mod worker;

use ativ_core::{
    AtivError, CancellationToken, Composition, EventSink, MediaTools, PRESETS, PreviewRequest,
    RenderMode, RenderProgress, RenderRequest, RenderSettings, Renderer, Stage,
};
use std::collections::{HashMap, HashSet};
use std::env;
use std::ffi::OsString;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Instant;

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            append_log(&format!("error [{}]: {error:?}", error.code()));
            println!(
                "{{\"event\":\"error\",\"code\":\"{}\",\"message\":\"{}\"}}",
                error.code(),
                escape(error.user_message())
            );
            eprintln!("{}", error.user_message());
            if error.code() == "cancelled" {
                ExitCode::from(130)
            } else {
                ExitCode::from(1)
            }
        }
    }
}

fn run() -> ativ_core::Result<()> {
    let mut arguments = env::args_os().skip(1);
    let command = arguments.next().unwrap_or_else(|| "help".into());
    let command = command.to_str().ok_or_else(|| {
        AtivError::InvalidInput("Command must be valid UTF-8. Run ativ-engine help.".into())
    })?;
    let parsed = Arguments::parse(arguments)?;
    let token = if matches!(
        command,
        "check" | "probe" | "inspect-image" | "preview" | "render"
    ) {
        stdin_cancellation()
    } else {
        CancellationToken::default()
    };
    // The GUI calls this process from application workers. A process-wide/user
    // permit also bounds multiple windows/instances and serializes destinations.
    let _worker = if matches!(
        command,
        "check" | "probe" | "inspect-image" | "preview" | "render"
    ) {
        Some(worker::acquire(&token)?)
    } else {
        None
    };
    match command {
        "help" | "--help" | "-h" => {
            print_help();
            Ok(())
        }
        "version" | "--version" | "-V" => {
            println!("ativ-engine {}", ativ_core::VERSION);
            Ok(())
        }
        "build-info" => {
            println!(
                "{}",
                serde_json::json!({
                    "ativ_version": ativ_core::VERSION,
                    "avid_core": {
                        "version": ativ_core::CORE_VERSION,
                        "revision": ativ_core::CORE_REVISION,
                        "source": ativ_core::CORE_SOURCE,
                    }
                })
            );
            Ok(())
        }
        "validate-core-runtime" => {
            let tools = MediaTools::from_core_directory(&parsed.required_path("runtime")?, &token)?;
            println!(
                "{}",
                serde_json::json!({"validated": true, "ffmpeg": tools.ffmpeg_version(), "ffprobe": tools.ffprobe_version()})
            );
            Ok(())
        }
        "presets" => {
            print_presets();
            Ok(())
        }
        "check" => {
            let tools = tools(&parsed, &token)?;
            println!(
                "{{\"event\":\"tools\",\"ffmpeg\":\"{}\",\"ffprobe\":\"{}\"}}",
                escape(tools.ffmpeg_version()),
                escape(tools.ffprobe_version())
            );
            Ok(())
        }
        "probe" => {
            let tools = tools(&parsed, &token)?;
            let duration = Renderer::new(tools)
                .probe_audio_duration(&parsed.required_path("audio")?, &token)?;
            println!(
                "{{\"event\":\"probe\",\"duration_seconds\":{}}}",
                number(duration)
            );
            Ok(())
        }
        "inspect-image" => {
            let renderer = Renderer::new(tools(&parsed, &token)?);
            if parsed.images.is_empty() {
                return Err(AtivError::InvalidInput("--image is required.".into()));
            }
            for image in &parsed.images {
                let (width, height) = renderer.inspect_image(image, &token)?;
                println!(
                    "{}",
                    serde_json::json!({"event": "image", "width": width, "height": height})
                );
            }
            Ok(())
        }
        "preview" => {
            let width = parsed.required_u32("width")?;
            let height = parsed.required_u32("height")?;
            let renderer = Renderer::new(tools(&parsed, &token)?);
            let events = JsonEvents::new();
            renderer.preview(
                &PreviewRequest {
                    image: parsed.required_path("image")?,
                    output: parsed.required_path("output")?,
                    settings: RenderSettings {
                        width,
                        height,
                        composition: Composition::Fitted,
                        flip_horizontal: parsed.flags.contains("flip-horizontal"),
                        flip_vertical: parsed.flags.contains("flip-vertical"),
                        ..Default::default()
                    },
                    protected_paths: protected_paths(&parsed, &renderer),
                },
                &token,
                &events,
            )?;
            events.flush_log();
            println!("{{\"event\":\"complete\",\"kind\":\"preview\"}}");
            Ok(())
        }
        "render" => {
            let started = Instant::now();
            let requested_mode = match parsed.text("render-mode")? {
                None | Some("auto") => None,
                Some("simple") => Some(RenderMode::Simple),
                Some("current") => Some(RenderMode::PerFrame),
                _ => {
                    return Err(AtivError::InvalidInput(
                        "--render-mode must be simple or current.".into(),
                    ));
                }
            };
            let width = parsed.required_u32("width")?;
            let height = parsed.required_u32("height")?;
            let renderer = Renderer::new(tools(&parsed, &token)?);
            let request = RenderRequest {
                image: parsed.required_path("image")?,
                audio: parsed.required_path("audio")?,
                output: parsed.required_path("output")?,
                width,
                height,
                audio_bitrate: parsed.text("audio-bitrate")?.unwrap_or("128k").to_owned(),
                fps: parsed.text("fps")?.map_or(Ok(30), |value| {
                    value.parse::<u32>().map_err(|_| {
                        AtivError::InvalidInput("FPS must be a positive integer.".into())
                    })
                })?,
                flip_horizontal: parsed.flags.contains("flip-horizontal"),
                flip_vertical: parsed.flags.contains("flip-vertical"),
            };
            // Container classification controls playback only. Core inspects and
            // validates artwork inside the normal stage/timing lifecycle below.
            let mode =
                requested_mode.unwrap_or_else(|| artwork::default_mode(&request.image, &token));
            let mut request = request.into_shared();
            request.protected_paths = protected_paths(&parsed, &renderer);
            let events = JsonEvents::new();
            let result = renderer.render_with_mode(&request, mode, &token, &events);
            let seconds = started.elapsed().as_secs_f64();
            events.log(&format!(
                "export wall time: {seconds:.6}s; mode: {mode:?}; success: {}",
                result.is_ok()
            ));
            events.flush_log();
            println!(
                "{{\"event\":\"timing\",\"wall_seconds\":{seconds},\"render_mode\":\"{}\",\"success\":{}}}",
                if mode == RenderMode::Simple {
                    "simple"
                } else {
                    "current"
                },
                result.is_ok()
            );
            result?;
            Ok(())
        }
        _ => Err(AtivError::InvalidInput(
            "Unknown command. Run ativ-engine help.".into(),
        )),
    }
}

fn stdin_cancellation() -> CancellationToken {
    let cancelled = Arc::new(AtomicBool::new(false));
    let input_cancelled = Arc::clone(&cancelled);
    thread::spawn(move || {
        for line in io::stdin().lock().lines().map_while(Result::ok) {
            if line.trim().eq_ignore_ascii_case("cancel") {
                input_cancelled.store(true, Ordering::SeqCst);
                break;
            }
        }
    });
    CancellationToken::from(cancelled)
}

fn tools(arguments: &Arguments, token: &CancellationToken) -> ativ_core::Result<MediaTools> {
    media_tools::resolve(
        arguments.values.get("ffmpeg").map(PathBuf::from),
        arguments.values.get("ffprobe").map(PathBuf::from),
        token,
    )
}

fn protected_paths(arguments: &Arguments, renderer: &Renderer) -> Vec<PathBuf> {
    let mut paths = arguments.protected.clone();
    paths.push(worker::lock_path());
    paths.extend([
        renderer.tools().ffmpeg().to_owned(),
        renderer.tools().ffprobe().to_owned(),
    ]);
    paths.extend(env::current_exe().ok());
    paths.extend(
        env::var_os("ATIV_LOG_PATH")
            .map(PathBuf::from)
            .or_else(default_diagnostic_log_path),
    );
    paths
}

#[derive(Default)]
struct Arguments {
    values: HashMap<String, OsString>,
    flags: HashSet<String>,
    images: Vec<PathBuf>,
    protected: Vec<PathBuf>,
}

impl Arguments {
    fn parse(raw: impl IntoIterator<Item = OsString>) -> ativ_core::Result<Self> {
        let mut raw = raw.into_iter();
        let mut parsed = Self::default();
        while let Some(argument) = raw.next() {
            let key = argument
                .to_str()
                .and_then(|argument| argument.strip_prefix("--"))
                .ok_or_else(|| {
                    AtivError::InvalidInput("Unexpected argument. Run ativ-engine help.".into())
                })?
                .to_owned();
            if matches!(key.as_str(), "flip-horizontal" | "flip-vertical") {
                parsed.flags.insert(key);
            } else {
                let value = raw
                    .next()
                    .ok_or_else(|| AtivError::InvalidInput(format!("--{key} requires a value.")))?;
                match key.as_str() {
                    "image" => parsed.images.push(PathBuf::from(&value)),
                    "protected-path" => parsed.protected.push(PathBuf::from(&value)),
                    _ => {}
                }
                parsed.values.insert(key, value);
            }
        }
        Ok(parsed)
    }

    fn required_path(&self, name: &str) -> ativ_core::Result<PathBuf> {
        self.values
            .get(name)
            .map(PathBuf::from)
            .ok_or_else(|| AtivError::InvalidInput(format!("--{name} is required.")))
    }

    fn text(&self, name: &str) -> ativ_core::Result<Option<&str>> {
        self.values
            .get(name)
            .map(|value| {
                value.to_str().ok_or_else(|| {
                    AtivError::InvalidInput(format!("--{name} must be valid UTF-8."))
                })
            })
            .transpose()
    }

    fn required_u32(&self, name: &str) -> ativ_core::Result<u32> {
        self.text(name)?
            .ok_or_else(|| AtivError::InvalidInput(format!("--{name} is required.")))?
            .parse::<std::num::NonZeroU32>()
            .map(std::num::NonZeroU32::get)
            .map_err(|_| AtivError::InvalidInput(format!("--{name} must be a positive integer.")))
    }
}

struct JsonEvents {
    log: Mutex<Option<std::io::BufWriter<File>>>,
}

impl JsonEvents {
    fn new() -> Self {
        Self {
            log: Mutex::new(open_log().map(std::io::BufWriter::new)),
        }
    }

    fn log(&self, line: &str) {
        self.log_fmt(format_args!("{line}"));
    }

    fn log_fmt(&self, args: std::fmt::Arguments<'_>) {
        use std::io::Write;
        let Ok(mut guard) = self.log.lock() else {
            return;
        };
        if let Some(writer) = guard.as_mut()
            && let Err(error) = writeln!(writer, "{args}")
        {
            let _ = writeln!(
                io::stderr().lock(),
                "ATIV diagnostic log write failed: {error}"
            );
        }
    }

    fn flush_log(&self) {
        use std::io::Write;
        let Ok(mut guard) = self.log.lock() else {
            return;
        };
        if let Some(writer) = guard.as_mut()
            && let Err(error) = writer.flush()
        {
            let _ = writeln!(
                io::stderr().lock(),
                "ATIV diagnostic log flush failed: {error}"
            );
        }
    }
}

impl EventSink for JsonEvents {
    fn stage(&self, stage: Stage) {
        self.log_fmt(format_args!("stage: {}", stage.as_str()));
        self.flush_log();
        println!("{{\"event\":\"stage\",\"stage\":\"{}\"}}", stage.as_str());
    }
    fn progress(&self, progress: RenderProgress) {
        self.log_fmt(format_args!("progress: {progress:?}"));
        println!(
            "{{\"event\":\"progress\",\"elapsed_seconds\":{},\"duration_seconds\":{},\"fraction\":{},\"eta_seconds\":{}}}",
            number(progress.elapsed_seconds),
            number(progress.duration_seconds),
            number(progress.fraction),
            number(progress.eta_seconds)
        );
    }
    fn diagnostic(&self, line: &str) {
        self.log(line);
    }
}

fn append_log(line: &str) {
    use std::io::Write;
    if let Some(mut file) = open_log() {
        let _ = writeln!(file, "{line}");
    }
}

fn open_log() -> Option<File> {
    if let Some(path) = env::var_os("ATIV_LOG_PATH") {
        return open_log_at(&PathBuf::from(path), false);
    }
    open_log_at(&default_diagnostic_log_path()?, true)
}

fn open_log_at(
    path: &Path,
    #[cfg_attr(not(unix), allow(unused_variables))] protect_parent: bool,
) -> Option<File> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).ok()?;
        #[cfg(unix)]
        if protect_parent {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(parent, fs::Permissions::from_mode(0o700)).ok()?;
        }
    }
    if fs::metadata(path).is_ok_and(|metadata| metadata.len() > 1_048_576) {
        let rotated = path.with_extension("log.old");
        let _ = fs::remove_file(&rotated);
        let _ = fs::rename(path, &rotated);
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&rotated, fs::Permissions::from_mode(0o600));
        }
    }
    let mut options = OpenOptions::new();
    options.create(true).append(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let file = options.open(path).ok()?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600)).ok()?;
    }
    Some(file)
}

#[cfg(target_os = "macos")]
fn default_diagnostic_log_path() -> Option<PathBuf> {
    env::var_os("HOME")
        .map(PathBuf::from)
        .map(|home| home.join("Library/Logs/ATIV/ativ-engine.log"))
}

#[cfg(target_os = "windows")]
fn default_diagnostic_log_path() -> Option<PathBuf> {
    env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .map(|root| root.join("ATIV/Logs/ativ-engine.log"))
}

#[cfg(all(unix, not(target_os = "macos")))]
fn default_diagnostic_log_path() -> Option<PathBuf> {
    if let Some(root) = env::var_os("XDG_STATE_HOME") {
        return Some(PathBuf::from(root).join("ativ/ativ-engine.log"));
    }
    env::var_os("HOME")
        .map(PathBuf::from)
        .map(|home| home.join(".local/state/ativ/ativ-engine.log"))
}

fn print_presets() {
    static PRESETS_PAYLOAD: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| {
        use std::fmt::Write as _;
        let mut payload = String::with_capacity(2048);
        payload.push_str("{\"event\":\"presets\",\"items\":[");
        for (index, preset) in PRESETS.iter().enumerate() {
            if index > 0 {
                payload.push(',');
            }
            let _ = write!(
                payload,
                "{{\"platform\":\"{}\",\"aspect\":\"{}\",\"width\":{},\"height\":{}}}",
                escape(preset.platform),
                escape(preset.aspect),
                preset.width,
                preset.height
            );
        }
        payload.push_str("]}");
        payload
    });
    println!("{}", *PRESETS_PAYLOAD);
}

fn number(value: Option<f64>) -> String {
    value
        .filter(|value| value.is_finite())
        .map_or_else(|| "null".into(), |value| value.to_string())
}

fn escape(value: &str) -> std::borrow::Cow<'_, str> {
    if !value
        .chars()
        .any(|c| matches!(c, '\\' | '"' | '\n' | '\r' | '\t') || c.is_control())
    {
        return std::borrow::Cow::Borrowed(value);
    }
    let mut out = String::with_capacity(value.len() + 8);
    for character in value.chars() {
        match character {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            value if value.is_control() => out.push('\u{FFFD}'),
            value => out.push(value),
        }
    }
    std::borrow::Cow::Owned(out)
}

fn print_help() {
    println!(
        "A.T.I.V. shared engine\n\nCommands:\n  build-info  Report application and pinned AVID Core identity\n  check [--ffmpeg PATH --ffprobe PATH]\n  presets\n  probe --audio PATH\n  inspect-image --image PATH [--image PATH ...]\n  preview --image PATH --output PATH --width N --height N [--flip-horizontal] [--flip-vertical]\n  render --image PATH --audio PATH --output PATH --width N --height N [--audio-bitrate 128k] [--fps 30] [--render-mode auto|simple|current] [--flip-horizontal] [--flip-vertical]\n\nBy default, ATIV uses only its packaged runtime. The --ffmpeg and --ffprobe overrides must be supplied together and are for development/tests.\n\nPreview/render also accept repeatable --protected-path PATH for project and other source files. Auto uses Simple for verified single-image PNG/JPEG/BMP; potentially animated containers retain current (PerFrame) playback.\n\nDuring a media operation, write 'cancel' followed by a newline to standard input to stop safely."
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn json_escape_handles_control_characters() {
        assert_eq!(escape("a\"b\\c\n"), "a\\\"b\\\\c\\n");
        assert_eq!(escape("tab\there\r\n"), "tab\\there\\r\\n");
        assert_eq!(escape("null\0byte\x07bell"), "null\u{FFFD}byte\u{FFFD}bell");
        assert_eq!(escape("normal text 123"), "normal text 123");
    }
    #[test]
    fn protocol_numbers_preserve_null_for_unknown_or_nonfinite_values() {
        for value in [
            None,
            Some(f64::NAN),
            Some(f64::INFINITY),
            Some(f64::NEG_INFINITY),
        ] {
            assert_eq!(number(value), "null");
        }
        assert_eq!(number(Some(0.0)), "0");
        assert_eq!(number(Some(1.25)), "1.25");
    }

    #[test]
    fn parser_requires_positive_dimensions() {
        for value in ["0", "-1", "hello", "4294967296"] {
            let args = Arguments::parse(["--width", value].map(OsString::from)).unwrap();
            assert!(args.required_u32("width").is_err(), "accepted {value}");
        }
        let args = Arguments::parse(["--width", "1920"].map(OsString::from)).unwrap();
        assert_eq!(args.required_u32("width").unwrap(), 1920);
    }

    #[test]
    fn parser_preserves_paths_with_spaces() {
        let parsed = Arguments::parse(vec![
            "--image".into(),
            "/tmp/my image.png".into(),
            "--flip-horizontal".into(),
        ])
        .unwrap();
        assert_eq!(parsed.values["image"], "/tmp/my image.png");
        assert!(parsed.flags.contains("flip-horizontal"));
    }

    #[cfg(unix)]
    #[test]
    fn parser_preserves_native_path_bytes() {
        use std::os::unix::ffi::OsStringExt;

        let native = OsString::from_vec(b"artwork\xff.png".to_vec());
        let parsed = Arguments::parse([
            "--image".into(),
            "first.png".into(),
            "--image".into(),
            native.clone(),
            "--protected-path".into(),
            native.clone(),
        ])
        .unwrap();
        let path = PathBuf::from(native);
        assert_eq!(parsed.required_path("image").unwrap(), path);
        assert_eq!(parsed.images, [PathBuf::from("first.png"), path.clone()]);
        assert_eq!(parsed.protected, [path]);
    }

    #[test]
    fn explicit_log_flush_preserves_order_before_drop() {
        let path = env::temp_dir().join(format!(
            "ativ-flush-{}-{}.log",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let events = JsonEvents {
            log: Mutex::new(Some(std::io::BufWriter::new(
                open_log_at(&path, false).unwrap(),
            ))),
        };
        events.log("progress");
        events.log("final status");
        events.flush_log();
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "progress\nfinal status\n"
        );
        drop(events);
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn diagnostic_write_failure_is_nonfatal() {
        let path = env::temp_dir().join(format!(
            "ativ-readonly-log-{}-{}.log",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::write(&path, b"previous log").unwrap();
        let events = JsonEvents {
            log: Mutex::new(Some(std::io::BufWriter::new(File::open(&path).unwrap()))),
        };
        events.log("cannot write to a read-only handle");
        events.flush_log();
        drop(events);
        assert_eq!(fs::read(&path).unwrap(), b"previous log");
        fs::remove_file(path).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn diagnostic_logs_are_private() {
        use std::os::unix::fs::PermissionsExt;
        use std::time::{SystemTime, UNIX_EPOCH};

        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("clock")
            .as_nanos();
        let directory =
            env::temp_dir().join(format!("ativ-log-test-{}-{unique}", std::process::id()));
        let path = directory.join("ativ-engine.log");
        drop(open_log_at(&path, true).expect("open private log"));
        assert_eq!(
            fs::metadata(&directory)
                .expect("directory")
                .permissions()
                .mode()
                & 0o777,
            0o700
        );
        assert_eq!(
            fs::metadata(&path).expect("log").permissions().mode() & 0o777,
            0o600
        );
        fs::remove_dir_all(directory).expect("cleanup");
    }
}
