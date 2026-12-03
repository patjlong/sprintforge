//! kitlint command line. See README.md and src/lib.rs.
//!
//!   kitlint <kit-folder>
//! Prints one line per check, `PASS <name>` or `FAIL <name>: <detail>`, then `KITLINT PASS` or `KITLINT FAIL (n)`.
//! Exit codes: 0 every check passed, 1 a check failed, 2 usage. It reads the kit and writes nothing.

use std::path::Path;
use std::process::ExitCode;

const USAGE: &str = "usage: kitlint <kit-folder>
  Checks a finished SprintForge release kit folder (the app archive, SHA256SUMS, first-run.py, field-test.py and,
  when it is there, the PINS table of field-probe.py) before a Pi courier trip. Reads only. Exit 0 all checks pass, 1 a check failed, 2 usage.";

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [folder] = args.as_slice() else {
        eprintln!("{USAGE}");
        return ExitCode::from(2);
    };
    if folder == "-h" || folder == "--help" {
        println!("{USAGE}");
        return ExitCode::SUCCESS;
    }
    let kit = Path::new(folder);
    if !kit.is_dir() {
        eprintln!("kitlint: not a folder: {folder}\n{USAGE}");
        return ExitCode::from(2);
    }
    let (lines, ok) = kitlint::render(&kitlint::lint(kit));
    for line in lines {
        println!("{line}");
    }
    if ok {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}
