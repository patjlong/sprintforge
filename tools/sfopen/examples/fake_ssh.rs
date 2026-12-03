//! A stand-in for ssh used by tests/no_leak.rs (SF_SSH_EXE). It never connects anywhere.
//! It answers like the Room 2011 server would, and on purpose also prints the per-launch professor link and a
//! token-looking line, so the test can prove sfopen never echoes server output.
//!   prof-ticket command -> noise lines, `leaf-sha256 <FAKE_LEAF>` when asked with --pin, then the ticket from
//!                          FAKE_TICKET (or nothing when FAKE_TICKET is empty)
//!   ca.crt command      -> a PEM-shaped block (not a real certificate: tests never import it)
//!   start.sh command    -> noise, the start exit marker (FAKE_START_EXIT, default 0), then the hold marker
//! Every argument it got is appended to FAKE_SSH_ARGS_LOG when that is set.

use std::io::Write;

/// The leaf fingerprint this fake server reports (FAKE_LEAF overrides it; empty sends none), and fake_probe sees.
const LEAF: &str = "5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f5f0f";

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Ok(path) = std::env::var("FAKE_SSH_ARGS_LOG") {
        let mut file = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
            .unwrap();
        writeln!(file, "{}", args.join("\u{1f}")).unwrap();
    }
    let remote = args.last().cloned().unwrap_or_default();
    let secret = std::env::var("FAKE_TOKEN").unwrap_or_default();
    println!("Welcome to Ubuntu (fake)");
    println!("professor URL: https://192.0.2.254:8600/prof?token={secret}");
    eprintln!("fake ssh: connected");
    if remote.contains("prof-ticket") {
        let leaf = std::env::var("FAKE_LEAF").unwrap_or_else(|_| LEAF.into());
        if !leaf.is_empty() && remote.contains("--pin") {
            println!("leaf-sha256 {leaf}");
        }
        let ticket = std::env::var("FAKE_TICKET").unwrap_or_default();
        if !ticket.is_empty() {
            println!("{ticket}");
        }
    } else if remote.contains("ca.crt") {
        println!("-----BEGIN CERTIFICATE-----");
        println!("MIIBfakeCAforTests0123456789abcdefABCDEF+/==");
        println!("-----END CERTIFICATE-----");
    } else if remote.contains("start.sh") {
        let code = std::env::var("FAKE_START_EXIT").unwrap_or_else(|_| "0".into());
        println!("student URL:   https://192.0.2.254:8600/?mode=live#/student");
        println!("SFOPEN-START-EXIT {code}");
        if code == "0" {
            println!("SFOPEN-HOLDING");
        }
    }
}
