//! A stand-in for the PowerShell certificate probe used by tests/no_leak.rs (SF_TLS_PROBE_EXE). It never connects.
//! It prints what the probe prints: Windows' verdict (FAKE_PROBE_ERRORS, default None) and the presented leaf's
//! SHA-256 (FAKE_PROBE_LEAF, default the fingerprint examples/fake_ssh.rs reports). Its arguments go to
//! FAKE_PROBE_ARGS_LOG when that is set. FAKE_PROBE_FAIL=1 makes it exit 1 like a server that does not answer.
//! Called with a third argument `health` it stands in for the health request of `sfopen room check`: it prints the
//! two health marker lines with FAKE_HEALTH_STATUS (default 200) and FAKE_HEALTH_BODY (default: everything ready,
//! plus a ticket-shaped value and a token line the check must never print), or exits 1 with FAKE_HEALTH_FAIL=1.

use std::io::Write;

const LEAF: &str = "5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Ok(path) = std::env::var("FAKE_PROBE_ARGS_LOG") {
        let mut file = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
            .unwrap();
        writeln!(file, "{}", args.join(" ")).unwrap();
    }
    if args.get(2).map(String::as_str) == Some("health") {
        if std::env::var("FAKE_HEALTH_FAIL").is_ok_and(|v| v == "1") {
            std::process::exit(1);
        }
        let status = std::env::var("FAKE_HEALTH_STATUS").unwrap_or_else(|_| "200".into());
        let body = std::env::var("FAKE_HEALTH_BODY").unwrap_or_else(|_| {
            "{\"ok\": true, \"service\": \"sprintforge-gateway\", \"tts_ready\": true, \"asr_ready\": true, \
             \"voice\": \"am_michael\", \"note\": \"token=never-print-this TicketForTests_0123456789abcdefghijklmnopqr\"}"
                .into()
        });
        println!("SFOPEN-HEALTH-STATUS {status}");
        println!("SFOPEN-HEALTH-BODY {body}");
        return;
    }
    if std::env::var("FAKE_PROBE_FAIL").is_ok_and(|v| v == "1") {
        std::process::exit(1);
    }
    let errors = std::env::var("FAKE_PROBE_ERRORS").unwrap_or_else(|_| "None".into());
    let leaf = std::env::var("FAKE_PROBE_LEAF").unwrap_or_else(|_| LEAF.into());
    println!("SFOPEN-TLS-ERRORS {errors}");
    println!("SFOPEN-TLS-LEAF {leaf}");
}
