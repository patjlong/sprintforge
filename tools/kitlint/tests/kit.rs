//! End to end with the real kitlint binary on throwaway kit folders: a synthetic app archive with migrations 001
//! to 004 and a start.sh, SHA256SUMS, and minimal first-run.py and field-test.py text that holds the same literals
//! the real runner files hold; some kits also get a field-probe.py with a RELEASE and a PINS table. Nothing here
//! touches a real kit.

use kitlint::{build, hex, sha256};
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

const VERSION: &str = "2026.11.10-9";

/// What goes into a synthetic kit. Each test changes one thing.
struct Kit {
    migrations: u32,
    extra_entries: Vec<Vec<u8>>,
    start_mode: u32,
    literal_migrations: u32,
    table_count: usize,
    release_in_field_test: String,
    with_archive: bool,
    probe: Probe,
}

/// The field-probe.py of a synthetic kit. It pins the two fixed files of the synthetic archive.
#[derive(Clone, Copy, PartialEq)]
enum Probe {
    /// No field-probe.py in the kit.
    Absent,
    /// RELEASE and both pins agree with the archive.
    Current,
    /// The pin of controller/gateway.py is the hash of other bytes (the file changed, the table did not).
    StaleHash,
    /// RELEASE still names the release before.
    StaleRelease,
    /// One more pin, for a hashed asset name that this archive does not hold.
    GonePath,
}

impl Default for Kit {
    fn default() -> Kit {
        Kit {
            migrations: 4,
            extra_entries: Vec::new(),
            start_mode: 0o755,
            literal_migrations: 4,
            table_count: 4,
            release_in_field_test: VERSION.to_string(),
            with_archive: true,
            probe: Probe::Absent,
        }
    }
}

fn one_to(n: u32) -> String {
    (1..=n)
        .map(|i| i.to_string())
        .collect::<Vec<_>>()
        .join(", ")
}

impl Kit {
    fn archive(&self) -> Vec<u8> {
        let mut out = Vec::new();
        out.extend(build::file("BUILD-INFO.json", 0o644, b"{}"));
        out.extend(build::file(
            "controller/gateway.py",
            0o644,
            b"print('invented')\n",
        ));
        for n in 1..=self.migrations {
            let sql = format!("-- migration {n}\nCREATE TABLE Invented{n}_T (X INTEGER);\n");
            out.extend(build::file(
                &format!("db/migrations/{n:03}_invented.sql"),
                0o644,
                sql.as_bytes(),
            ));
        }
        out.extend(build::file(
            "deploy/project/start.sh",
            self.start_mode,
            b"#!/bin/sh\n",
        ));
        for entry in &self.extra_entries {
            out.extend(entry.clone());
        }
        out.extend(build::end());
        out
    }

    /// Write the kit into a new folder and return it.
    fn write(&self, tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("kitlint-test-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(dir.join("project")).unwrap();
        let archive_name = format!("sprintforge-{VERSION}.tar");
        let archive = self.archive();
        let archive_sum = hex(&sha256(&archive));
        let n = self.literal_migrations;
        let first_run = format!(
            "ARCHIVE = \"{archive_name}\"\nSHA256 = \"{archive_sum}\"\nRELEASE = \"{VERSION}\"\n\
             def rehearsal():\n    assert db.migrate(sample) == [{list}]\n    \
             assert len(counts) == {tables} and unseeded <= set(counts)\n    \
             return {{\"integrity\": \"passed\", \"schema_version\": {n},\n            \"box_ports\": 1}}\n\
             def prepare():\n    if version not in ({list}) or not known:\n        raise RuntimeError\n\
             def activate():\n    ready = (conn.execute(\"PRAGMA user_version\").fetchone()[0] == {n}\n             and True)\n",
            list = one_to(n),
            tables = self.table_count,
        );
        let field_test = format!(
            "RELEASE='{release}'\nRELEASE_ID='{id}'  # first 12 hex\n\
             isolated=(f.get('integrity')=='passed' and\n          f.get('schema_version')=={n} and True)\n",
            release = self.release_in_field_test,
            id = &archive_sum[..12],
        );
        let mut files: Vec<(&str, Vec<u8>)> = vec![
            ("first-run.py", first_run.into_bytes()),
            ("field-test.py", field_test.into_bytes()),
            ("project/start.sh", b"#!/bin/sh\n".to_vec()),
        ];
        if self.probe != Probe::Absent {
            let gateway: &[u8] = if self.probe == Probe::StaleHash {
                b"print('the release before')\n"
            } else {
                b"print('invented')\n"
            };
            let gone = if self.probe == Probe::GonePath {
                format!(", 'dist/assets/index-OLDNAME.js': '{}'", "1".repeat(64))
            } else {
                String::new()
            };
            let release = if self.probe == Probe::StaleRelease {
                "2026.11.10-8"
            } else {
                VERSION
            };
            // the shape of the 2026.11.10-4 kit: the table on one line, then RELEASE
            let probe = format!(
                "import hashlib\nPINS = {{'controller/gateway.py': '{}', 'deploy/project/start.sh': '{}'{gone}}}\n\
                 RELEASE = '{release}'\n",
                hex(&sha256(gateway)),
                hex(&sha256(b"#!/bin/sh\n")),
            );
            files.push(("field-probe.py", probe.into_bytes()));
        }
        if self.with_archive {
            files.push((archive_name.as_str(), archive));
        }
        let mut sums = String::new();
        for (name, bytes) in &files {
            std::fs::write(dir.join(name), bytes).unwrap();
            sums.push_str(&format!("{}  {name}\n", hex(&sha256(bytes))));
        }
        std::fs::write(dir.join("SHA256SUMS"), sums).unwrap();
        dir
    }
}

fn kitlint(args: &[&Path]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_kitlint"))
        .args(args)
        .output()
        .unwrap()
}

/// Run kitlint on a kit; return the exit code and stdout lines, and remove the folder.
fn lint(kit: &Kit, tag: &str) -> (Option<i32>, Vec<String>) {
    let dir = kit.write(tag);
    let before = listing(&dir);
    let output = kitlint(&[&dir]);
    assert_eq!(listing(&dir), before, "kitlint must not write into the kit");
    std::fs::remove_dir_all(&dir).unwrap();
    let lines = String::from_utf8_lossy(&output.stdout)
        .lines()
        .map(str::to_string)
        .collect();
    (output.status.code(), lines)
}

fn listing(dir: &Path) -> Vec<(String, u64)> {
    let mut found = Vec::new();
    let mut stack = vec![dir.to_path_buf()];
    while let Some(folder) = stack.pop() {
        for entry in std::fs::read_dir(folder).unwrap().flatten() {
            if entry.path().is_dir() {
                stack.push(entry.path());
            } else {
                found.push((
                    entry.path().display().to_string(),
                    entry.metadata().unwrap().len(),
                ));
            }
        }
    }
    found.sort();
    found
}

fn line_for<'a>(lines: &'a [String], name: &str) -> &'a str {
    lines
        .iter()
        .find(|l| l.starts_with(&format!("PASS {name}")) || l.starts_with(&format!("FAIL {name}:")))
        .unwrap_or_else(|| panic!("no line for {name}: {lines:?}"))
}

#[test]
fn a_clean_kit_passes_every_check() {
    let (code, lines) = lint(&Kit::default(), "clean");
    assert_eq!(code, Some(0), "{lines:?}");
    assert_eq!(
        lines,
        [
            "PASS sums",
            "PASS archive",
            "PASS tar-readable",
            "PASS hygiene",
            "PASS migrations",
            "PASS schema-literals",
            "PASS version",
            "PASS scripts",
            "KITLINT PASS",
        ]
    );
}

#[test]
fn an_added_migration_fails_the_schema_literals_and_names_first_run() {
    let (code, lines) = lint(
        &Kit {
            migrations: 5,
            table_count: 5,
            ..Kit::default()
        },
        "fifth",
    );
    assert_eq!(code, Some(1));
    assert_eq!(line_for(&lines, "migrations"), "PASS migrations");
    let literals = line_for(&lines, "schema-literals");
    assert!(
        literals.starts_with("FAIL schema-literals: first-run.py: "),
        "{literals}"
    );
    assert!(
        literals.contains("db.migrate(sample) == [1, 2, 3, 4, 5]"),
        "{literals}"
    );
    assert!(literals.contains("and 2 more"), "{literals}"); // five literals disagree; three are shown
    assert_eq!(lines.last().unwrap(), "KITLINT FAIL (1)");
    // the runner files updated to five: clean again
    let (code, lines) = lint(
        &Kit {
            migrations: 5,
            literal_migrations: 5,
            table_count: 5,
            ..Kit::default()
        },
        "fifth-ok",
    );
    assert_eq!(code, Some(0), "{lines:?}");
}

#[test]
fn a_wrong_table_count_fails_the_schema_literals() {
    let (code, lines) = lint(
        &Kit {
            table_count: 22,
            ..Kit::default()
        },
        "tables",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "schema-literals"),
        "FAIL schema-literals: first-run.py: the table count is 22, the migrations in the archive create 4"
    );
}

#[test]
fn a_bytecode_file_fails_hygiene() {
    let extra = vec![build::file(
        "controller/__pycache__/gateway.cpython-312.pyc",
        0o644,
        b"\0\0",
    )];
    let (code, lines) = lint(
        &Kit {
            extra_entries: extra,
            ..Kit::default()
        },
        "pyc",
    );
    assert_eq!(code, Some(1));
    let hygiene = line_for(&lines, "hygiene");
    assert!(
        hygiene.contains("controller/__pycache__/gateway.cpython-312.pyc"),
        "{hygiene}"
    );
    assert_eq!(lines.last().unwrap(), "KITLINT FAIL (1)");
    let escape = vec![build::file("../outside.py", 0o644, b"x")];
    let (code, lines) = lint(
        &Kit {
            extra_entries: escape,
            ..Kit::default()
        },
        "escape",
    );
    assert_eq!(code, Some(1));
    assert!(line_for(&lines, "hygiene").contains("leaves the folder"));
}

#[test]
fn a_changed_byte_in_a_summed_file_fails_the_sums() {
    let dir = Kit::default().write("changed");
    let path = dir.join("project").join("start.sh");
    let mut bytes = std::fs::read(&path).unwrap();
    bytes[0] ^= 1;
    std::fs::write(&path, bytes).unwrap();
    let output = kitlint(&[&dir]);
    let text = String::from_utf8_lossy(&output.stdout).to_string();
    assert_eq!(output.status.code(), Some(1));
    assert!(
        text.contains("FAIL sums: project/start.sh does not match its sum"),
        "{text}"
    );
    assert!(text.contains("PASS version") && text.contains("KITLINT FAIL (1)"));
    // a listed file that is gone
    std::fs::remove_file(&path).unwrap();
    let text = String::from_utf8_lossy(&kitlint(&[&dir]).stdout).to_string();
    assert!(
        text.contains("FAIL sums: project/start.sh is missing"),
        "{text}"
    );
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_script_without_an_execute_bit_fails_scripts() {
    let (code, lines) = lint(
        &Kit {
            start_mode: 0o644,
            ..Kit::default()
        },
        "noexec",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "scripts"),
        "FAIL scripts: no execute bit: deploy/project/start.sh (mode 644)"
    );
}

#[test]
fn a_runner_file_for_another_release_fails_version() {
    let (code, lines) = lint(
        &Kit {
            release_in_field_test: "2026.11.10-8".into(),
            ..Kit::default()
        },
        "version",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "version"),
        format!("FAIL version: field-test.py: RELEASE does not name sprintforge-{VERSION}.tar")
    );
}

#[test]
fn a_corrupt_or_cut_archive_fails_tar_readable() {
    let dir = Kit::default().write("corrupt");
    let archive = dir.join(format!("sprintforge-{VERSION}.tar"));
    let good = std::fs::read(&archive).unwrap();
    let mut bad = good.clone();
    bad[3] ^= 0x20;
    std::fs::write(&archive, &bad).unwrap();
    let text = String::from_utf8_lossy(&kitlint(&[&dir]).stdout).to_string();
    assert!(
        text.contains("FAIL tar-readable: the header at byte 0 fails its checksum"),
        "{text}"
    );
    assert!(
        text.contains("FAIL scripts: not checked: there is no readable archive"),
        "{text}"
    );
    std::fs::write(&archive, &good[..good.len() - 1500]).unwrap();
    let output = kitlint(&[&dir]);
    let text = String::from_utf8_lossy(&output.stdout).to_string();
    assert_eq!(output.status.code(), Some(1));
    assert!(
        text.contains("FAIL tar-readable: ") && text.contains("(truncated)"),
        "{text}"
    );
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_probe_that_matches_the_archive_adds_a_passing_line() {
    let (code, lines) = lint(
        &Kit {
            probe: Probe::Current,
            ..Kit::default()
        },
        "probe-ok",
    );
    assert_eq!(code, Some(0), "{lines:?}");
    assert_eq!(
        lines[lines.len() - 3..],
        ["PASS scripts", "PASS probe-pins", "KITLINT PASS"]
    );
}

#[test]
fn a_probe_left_from_the_release_before_fails_probe_pins() {
    // one file changed since the table was made
    let (code, lines) = lint(
        &Kit {
            probe: Probe::StaleHash,
            ..Kit::default()
        },
        "probe-hash",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "probe-pins"),
        "FAIL probe-pins: field-probe.py: 1 of 2 pins do not match the archive: controller/gateway.py"
    );
    assert_eq!(lines.last().unwrap(), "KITLINT FAIL (1)");
    // RELEASE was not edited
    let (code, lines) = lint(
        &Kit {
            probe: Probe::StaleRelease,
            ..Kit::default()
        },
        "probe-release",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "probe-pins"),
        format!(
            "FAIL probe-pins: field-probe.py: RELEASE is 2026.11.10-8, the archive is {VERSION}"
        )
    );
    // a pinned asset name that this build no longer has
    let (code, lines) = lint(
        &Kit {
            probe: Probe::GonePath,
            ..Kit::default()
        },
        "probe-gone",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "probe-pins"),
        "FAIL probe-pins: field-probe.py: 1 of 3 pins name a file that is not in the archive: dist/assets/index-OLDNAME.js"
    );
    // every other check still passes: the sums cover field-probe.py as a file, not the table inside it
    assert_eq!(lines.iter().filter(|l| l.starts_with("PASS ")).count(), 8);
}

#[test]
fn a_probe_without_an_archive_is_not_checked() {
    let (code, lines) = lint(
        &Kit {
            with_archive: false,
            probe: Probe::Current,
            ..Kit::default()
        },
        "probe-noarchive",
    );
    assert_eq!(code, Some(1));
    assert_eq!(
        line_for(&lines, "probe-pins"),
        "FAIL probe-pins: not checked: there is no readable archive"
    );
    assert_eq!(lines.last().unwrap(), "KITLINT FAIL (8)");
}

#[test]
fn no_archive_exits_1() {
    let (code, lines) = lint(
        &Kit {
            with_archive: false,
            ..Kit::default()
        },
        "noarchive",
    );
    assert_eq!(code, Some(1));
    assert_eq!(line_for(&lines, "sums"), "PASS sums");
    assert_eq!(
        line_for(&lines, "archive"),
        "FAIL archive: no sprintforge-<YYYY.MM.DD-N>.tar in the kit folder"
    );
    assert_eq!(lines.last().unwrap(), "KITLINT FAIL (7)");
}

#[test]
fn no_argument_exits_2() {
    let none: [&Path; 0] = [];
    let output = kitlint(&none);
    assert_eq!(output.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&output.stderr).contains("usage: kitlint <kit-folder>"));
    assert!(output.stdout.is_empty());
    let missing = std::env::temp_dir().join("kitlint-test-no-such-folder");
    assert_eq!(kitlint(&[&missing]).status.code(), Some(2));
    assert_eq!(kitlint(&[&missing, &missing]).status.code(), Some(2));
}

#[test]
fn the_output_never_holds_file_contents() {
    let secret = "INVENTED-CONTENT-THAT-MUST-NOT-BE-PRINTED";
    let extra = vec![build::file("notes/secret.txt", 0o644, secret.as_bytes())];
    let dir = Kit {
        extra_entries: extra,
        start_mode: 0o644,
        literal_migrations: 3,
        ..Kit::default()
    }
    .write("contents");
    std::fs::write(
        dir.join("SHA256SUMS"),
        format!("{}  first-run.py\n", "0".repeat(64)),
    )
    .unwrap();
    let output = kitlint(&[&dir]);
    let shown = format!(
        "{}{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    assert_eq!(output.status.code(), Some(1));
    assert!(
        !shown.contains(secret) && !shown.contains("#!/bin/sh") && !shown.contains("def rehearsal"),
        "{shown}"
    );
    std::fs::remove_dir_all(&dir).unwrap();
}
