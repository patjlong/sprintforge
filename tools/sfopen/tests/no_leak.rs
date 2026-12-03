//! End to end with the real sfopen binary and a fake ssh (examples/fake_ssh.rs): the professor credential never
//! reaches sfopen's stdout or stderr (the only "log" this tool has), nor any command line it runs, and the
//! one-time ticket travels only inside the private handoff page. No network, no browser (--no-browser).

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

const TOKEN: &str = "PER-LAUNCH-TOKEN-must-never-leak-0123456789";
const TICKET: &str = "TicketForTests_0123456789abcdefghijklmnopqr";

/// examples/<name>.rs built next to the test binary (fake_ssh, fake_probe).
fn fake(name: &str) -> PathBuf {
    let bin = PathBuf::from(env!("CARGO_BIN_EXE_sfopen"));
    let file = if cfg!(windows) {
        format!("{name}.exe")
    } else {
        name.to_string()
    };
    let path = bin.parent().unwrap().join("examples").join(file);
    if !path.is_file() {
        let status = Command::new(env!("CARGO"))
            .args(["build", "--examples", "--manifest-path"])
            .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml"))
            .status()
            .unwrap();
        assert!(status.success());
    }
    path
}

struct Run {
    output: Output,
    state: PathBuf,
    args_log: PathBuf,
}

fn run(args: &[&str], extra: &[(&str, &str)], tag: &str) -> Run {
    let state = std::env::temp_dir().join(format!("sfopen-test-{tag}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&state);
    std::fs::create_dir_all(&state).unwrap();
    let args_log = state.join("ssh-args.log");
    let mut command = Command::new(env!("CARGO_BIN_EXE_sfopen"));
    command
        .args(args)
        .env("SF_SSH_EXE", fake("fake_ssh"))
        .env("SF_TLS_PROBE_EXE", fake("fake_probe"))
        .env("FAKE_PROBE_ARGS_LOG", state.join("probe-args.log"))
        .env("SF_LAUNCHER_STATE", &state)
        .env("FAKE_TOKEN", TOKEN)
        .env("FAKE_TICKET", TICKET)
        .env("FAKE_SSH_ARGS_LOG", &args_log);
    for (k, v) in extra {
        command.env(k, v);
    }
    Run {
        output: command.output().unwrap(),
        state,
        args_log,
    }
}

fn assert_clean(run: &Run) {
    let out = String::from_utf8_lossy(&run.output.stdout);
    let err = String::from_utf8_lossy(&run.output.stderr);
    for (name, text) in [("stdout", &out), ("stderr", &err)] {
        assert!(
            !text.to_lowercase().contains("token="),
            "{name} has token=: {text}"
        );
        assert!(!text.contains(TOKEN), "{name} has the token");
        assert!(!text.contains(TICKET), "{name} has the ticket");
    }
    let ssh_args = std::fs::read_to_string(&run.args_log).unwrap_or_default();
    assert!(
        !ssh_args.contains(TOKEN) && !ssh_args.contains(TICKET) && !ssh_args.contains("prof-token")
    );
    assert!(
        ssh_args
            .split('\n')
            .filter(|l| !l.is_empty())
            .all(|l| l.starts_with("-T\u{1f}")),
        "{ssh_args}"
    );
}

#[test]
fn professor_ticket_reaches_only_the_handoff_page() {
    let r = run(&["--no-browser", "room", "professor"], &[], "prof");
    assert!(
        r.output.status.success(),
        "{r:?}",
        r = String::from_utf8_lossy(&r.output.stderr)
    );
    assert_clean(&r);
    let pages: Vec<_> = std::fs::read_dir(r.state.join("handoff"))
        .unwrap()
        .flatten()
        .collect();
    assert_eq!(pages.len(), 1);
    let page = std::fs::read_to_string(pages[0].path()).unwrap();
    assert!(page.contains(&format!("name=\"ticket\" value=\"{TICKET}\"")));
    assert!(page.contains("action=\"https://192.0.2.254:8600/prof/ticket\""));
    assert!(!page.contains(TOKEN) && !page.contains("token="));
    let shown = String::from_utf8_lossy(&r.output.stdout);
    assert!(shown.contains("would open: "));
    std::fs::remove_dir_all(&r.state).unwrap();
}

/// review 2026-11-09: the ticket never reaches a browser unless the server's port presents the server's own
/// certificate (pin from the same ssh call) and Windows trusts it.
fn refused_before_any_page(extra: &[(&str, &str)], tag: &str, says: &str) {
    let r = run(&["--no-browser", "room", "professor"], extra, tag);
    assert_eq!(r.output.status.code(), Some(1), "{tag}");
    assert_clean(&r);
    let err = String::from_utf8_lossy(&r.output.stderr);
    assert!(err.contains(says), "{tag}: {err}");
    assert!(!String::from_utf8_lossy(&r.output.stdout).contains("would open"));
    assert!(
        !r.state.join("handoff").exists(),
        "{tag}: a page was written"
    );
    std::fs::remove_dir_all(&r.state).unwrap();
}

#[test]
fn an_interceptor_gets_no_ticket() {
    refused_before_any_page(
        &[("FAKE_PROBE_LEAF", &"a".repeat(64))],
        "mitm",
        "SECURITY: the certificate at https://192.0.2.254:8600 is not the server's own",
    );
}

#[test]
fn an_untrusted_certificate_gets_no_ticket() {
    refused_before_any_page(
        &[("FAKE_PROBE_ERRORS", "RemoteCertificateChainErrors")],
        "untrusted",
        "sfopen room trust",
    );
}

#[test]
fn a_server_without_a_pin_gets_no_ticket_handed_on() {
    refused_before_any_page(&[("FAKE_LEAF", "")], "nopin", "no certificate fingerprint");
}

#[test]
fn the_probe_gets_only_the_host_and_port() {
    let r = run(&["--no-browser", "room", "professor"], &[], "probeargs");
    assert!(r.output.status.success());
    let probe = std::fs::read_to_string(r.state.join("probe-args.log")).unwrap();
    assert_eq!(probe.trim(), "192.0.2.254 8600");
    std::fs::remove_dir_all(&r.state).unwrap();
}

#[test]
fn no_ticket_means_a_clear_failure_and_no_page() {
    let r = run(
        &["--no-browser", "room", "professor"],
        &[("FAKE_TICKET", "")],
        "noticket",
    );
    assert_eq!(r.output.status.code(), Some(1));
    assert_clean(&r);
    assert!(String::from_utf8_lossy(&r.output.stderr).contains("no sign-in ticket"));
    assert!(!r.state.join("handoff").exists());
    std::fs::remove_dir_all(&r.state).unwrap();
}

#[test]
fn start_never_echoes_server_output() {
    let r = run(
        &["--no-browser", "room", "start", "--open", "student"],
        &[],
        "start",
    );
    assert!(r.output.status.success());
    assert_clean(&r);
    let shown = String::from_utf8_lossy(&r.output.stdout);
    assert!(shown.contains("SprintForge is running in Room 2011."));
    // review 2026-11-09: the limits of the held login are stated in the window itself
    assert!(shown.contains("do not close the lid"));
    assert!(shown.contains("about 90 seconds"));
    assert!(shown.contains("for every student"));
    assert!(shown.contains("would open: https://192.0.2.254:8600/?mode=live#/student"));
    assert!(!shown.contains("Welcome to Ubuntu"));
    std::fs::remove_dir_all(&r.state).unwrap();
}

#[test]
fn start_then_professor_uses_a_ticket() {
    let r = run(
        &["--no-browser", "room", "start", "--open", "professor"],
        &[],
        "startprof",
    );
    assert!(r.output.status.success());
    assert_clean(&r);
    assert_eq!(
        std::fs::read_dir(r.state.join("handoff")).unwrap().count(),
        1
    );
    std::fs::remove_dir_all(&r.state).unwrap();
}

#[test]
fn failed_start_is_reported_without_server_output() {
    let r = run(
        &["--no-browser", "room", "start"],
        &[("FAKE_START_EXIT", "3")],
        "startfail",
    );
    assert_eq!(r.output.status.code(), Some(1));
    assert_clean(&r);
    assert!(String::from_utf8_lossy(&r.output.stderr).contains("server only"));
    std::fs::remove_dir_all(&r.state).unwrap();
}

#[test]
fn dry_runs_and_urls_hold_no_credential() {
    for args in [
        &["--dry-run", "room", "professor"][..],
        &["--dry-run", "room", "start"][..],
        &["--dry-run", "room", "trust"][..],
        &["--dry-run", "shortcuts"][..],
        &["--dry-run", "local", "professor"][..],
        &["urls"][..],
        &["--dry-run", "room", "student"][..],
    ] {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let r = run(
            args,
            &[("SF_LOCAL_PORT", "1"), ("SF_REPO", repo.to_str().unwrap())],
            "dry",
        );
        assert!(r.output.status.success(), "{args:?}");
        assert_clean(&r);
        assert!(!r.args_log.exists(), "a dry run must not run ssh: {args:?}");
        let shown = String::from_utf8_lossy(&r.output.stdout);
        assert!(!shown.contains("prof?"), "{args:?}");
        std::fs::remove_dir_all(&r.state).unwrap();
    }
}

#[test]
fn bad_usage_exits_2() {
    for args in [&["room", "teacher"][..], &["nowhere"][..], &[][..]] {
        let r = run(args, &[], "usage");
        assert_eq!(r.output.status.code(), Some(2), "{args:?}");
        std::fs::remove_dir_all(&r.state).unwrap();
    }
}

// ------------------------------------------------------------------------------------------- sfopen room check
/// Run `sfopen room check` against the fake probe and return (exit code, stdout lines, the probe's argument log).
fn check(extra: &[(&str, &str)], tag: &str) -> (Option<i32>, Vec<String>, String) {
    let r = run(&["room", "check"], extra, tag);
    assert_clean(&r);
    assert!(!r.args_log.exists(), "room check must not run ssh");
    let lines: Vec<String> = String::from_utf8_lossy(&r.output.stdout)
        .lines()
        .map(str::to_string)
        .collect();
    let probe = std::fs::read_to_string(r.state.join("probe-args.log")).unwrap_or_default();
    std::fs::remove_dir_all(&r.state).unwrap();
    (r.output.status.code(), lines, probe)
}

const NOTE: &str = "This check does not verify the certificate pin. Professor sign-in still does.";

#[test]
fn check_passes_when_everything_is_ready() {
    let (code, lines, probe) = check(&[], "check-ok");
    assert_eq!(code, Some(0), "{lines:?}");
    assert_eq!(
        lines,
        [
            "PASS the server answered on 192.0.2.254:8600",
            "PASS this laptop trusts the server certificate",
            "PASS the server answered the health check",
            "PASS the examiner voice is ready",
            "PASS speech recognition is ready",
            NOTE,
            "SFOPEN CHECK PASS",
        ]
    );
    // one certificate probe, then one health request; nothing from the body but the flags was printed
    assert_eq!(
        probe.trim().lines().collect::<Vec<_>>(),
        ["192.0.2.254 8600", "192.0.2.254 8600 health"]
    );
}

#[test]
fn check_fails_while_the_voice_is_still_starting() {
    let (code, lines, _) = check(
        &[(
            "FAKE_HEALTH_BODY",
            "{\"ok\": true, \"tts_ready\": false, \"asr_ready\": true}",
        )],
        "check-voice",
    );
    assert_eq!(code, Some(1));
    assert!(
        lines.contains(&"FAIL the examiner voice is still starting".to_string()),
        "{lines:?}"
    );
    assert!(lines.contains(&"PASS speech recognition is ready".to_string()));
    assert_eq!(lines.last().unwrap(), "SFOPEN CHECK FAIL (1 problem)");
    assert!(lines.contains(&NOTE.to_string()));
}

#[test]
fn check_says_when_a_flag_is_not_reported_or_the_page_is_not_ok() {
    let (code, lines, _) = check(
        &[("FAKE_HEALTH_BODY", "<html>an error page</html>")],
        "check-html",
    );
    assert_eq!(code, Some(1));
    assert!(
        lines.contains(&"FAIL the examiner voice is not reported".to_string()),
        "{lines:?}"
    );
    assert!(lines.contains(&"FAIL speech recognition is not reported".to_string()));
    assert_eq!(lines.last().unwrap(), "SFOPEN CHECK FAIL (2 problems)");
    assert!(!lines.iter().any(|l| l.contains("html")));
    let (code, lines, _) = check(&[("FAKE_HEALTH_STATUS", "502")], "check-502");
    assert_eq!(code, Some(1));
    assert!(
        lines.contains(&"FAIL the health check answered HTTP 502".to_string()),
        "{lines:?}"
    );
    assert!(!lines.iter().any(|l| l.contains("voice")));
    let (code, lines, _) = check(&[("FAKE_HEALTH_FAIL", "1")], "check-nohealth");
    assert_eq!(code, Some(1));
    assert!(
        lines.contains(&"FAIL the health check did not answer".to_string()),
        "{lines:?}"
    );
}

#[test]
fn check_with_an_untrusted_certificate_gives_the_trust_hint_and_asks_nothing_more() {
    let (code, lines, probe) = check(
        &[("FAKE_PROBE_ERRORS", "RemoteCertificateChainErrors")],
        "check-untrusted",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        lines,
        [
            "PASS the server answered on 192.0.2.254:8600",
            "FAIL this laptop does not trust the server certificate yet: run sfopen room trust",
            NOTE,
            "SFOPEN CHECK FAIL (1 problem)",
        ]
    );
    assert_eq!(probe.trim(), "192.0.2.254 8600"); // no health request was made
}

#[test]
fn check_stops_after_step_one_when_the_server_does_not_answer() {
    let (code, lines, probe) = check(&[("FAKE_PROBE_FAIL", "1")], "check-down");
    assert_eq!(code, Some(1));
    assert_eq!(
        lines,
        [
            "FAIL the server did not answer on 192.0.2.254:8600",
            NOTE,
            "SFOPEN CHECK FAIL (1 problem)"
        ]
    );
    assert_eq!(probe.trim(), "192.0.2.254 8600");
}

#[test]
fn check_dry_run_runs_no_child_process() {
    let r = run(&["--dry-run", "room", "check"], &[], "check-dry");
    assert!(r.output.status.success());
    assert_clean(&r);
    assert!(!r.args_log.exists());
    assert!(
        !r.state.join("probe-args.log").exists(),
        "a dry run must not run the probe"
    );
    let shown = String::from_utf8_lossy(&r.output.stdout);
    assert!(shown.contains("would ask https://192.0.2.254:8600/gw/health"));
    assert!(shown.contains(NOTE));
    // a plan only: no verdict line and no PASS or FAIL line
    assert!(!shown
        .lines()
        .any(|l| l == "SFOPEN CHECK PASS" || l.starts_with("PASS ") || l.starts_with("FAIL ")));
    std::fs::remove_dir_all(&r.state).unwrap();
}
