//! sfopen command line. See docs/launcher.md and src/lib.rs for the rules.
//!
//!   sfopen local [chooser|student|professor]      the laptop copy (starts it when it is not running)
//!   sfopen room  [chooser|student|professor]      the Room 2011 server (professor: one-time ticket over ssh)
//!   sfopen room start [--open ROLE]               run ~/project/start.sh over ssh and keep the login open
//!   sfopen room trust                             import the room CA (name-constrained) for this Windows user
//!   sfopen room check                             before a demo: does the server answer, is it trusted, is it ready
//!   sfopen shortcuts [--dir DIR]                  write the desktop shortcuts
//!   sfopen urls                                   print the addresses that are safe to bookmark
//! Options anywhere: --dry-run (print the plan, run nothing), --no-browser (do the work, do not open a browser).
//! Exit codes: 0 done, 1 failed, 2 usage.

use sfopen::*;
use std::io::{BufRead, BufReader, IsTerminal, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode, Stdio};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const USAGE: &str = "usage: sfopen [--dry-run] [--no-browser] <command>
  local [chooser|student|professor]   open the laptop copy (starts it when needed)
  room  [chooser|student|professor]   open the Room 2011 server (professor signs in with a one-time ticket)
  room start [--open ROLE]            start SprintForge in Room 2011 over ssh and keep this login open
  room trust                          trust the Room 2011 certificate for this Windows user (once, and after renewals)
  room check                          before a demo: PASS or FAIL for the server answering, the certificate, voice and speech
  shortcuts [--dir DIR]               create the desktop shortcuts
  urls                                print the addresses that are safe to bookmark";

struct Opts {
    dry_run: bool,
    no_browser: bool,
}

/// Every line this tool prints goes through here. A line that could hold a credential is never printed.
fn say(line: &str) {
    if line_is_safe(line) {
        println!("{line}");
    } else {
        println!("(a line was withheld because it could contain a credential)");
    }
}

fn fail(line: &str) -> ExitCode {
    if line_is_safe(line) {
        eprintln!("sfopen: {line}");
    } else {
        eprintln!("sfopen: failed (details withheld because they could contain a credential)");
    }
    ExitCode::from(1)
}

fn open_in_browser(target: &str, opts: &Opts) -> Result<(), String> {
    if opts.dry_run || opts.no_browser {
        say(&format!("would open: {target}"));
        return Ok(());
    }
    let mut command = if cfg!(windows) {
        let mut c = Command::new("rundll32.exe");
        c.arg("url.dll,FileProtocolHandler").arg(target);
        c
    } else if cfg!(target_os = "macos") {
        let mut c = Command::new("open");
        c.arg(target);
        c
    } else {
        let mut c = Command::new("xdg-open");
        c.arg(target);
        c
    };
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("could not open the browser: {e}"))
}

fn seed() -> u128 {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let local = 0u8;
    nanos ^ ((std::process::id() as u128) << 64) ^ (&local as *const u8 as usize as u128)
}

/// Remove handoff pages older than a minute (an earlier run that was closed before it cleaned up).
fn sweep_handoffs(dir: &Path) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        let old = entry
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|t| t.elapsed().ok())
            .is_some_and(|age| age > Duration::from_secs(60));
        if name.starts_with("prof-") && name.ends_with(".html") && old {
            let _ = std::fs::remove_file(entry.path());
        }
    }
}

fn write_private(path: &Path, text: &str) -> std::io::Result<()> {
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    // Windows: the file inherits the ACL of %LOCALAPPDATA%, which only this user (and admins) can read.
    let mut file = options.open(path)?;
    file.write_all(text.as_bytes())
}

/// Run a PowerShell script fed on stdin (never on the command line). `capture`: return its stdout instead of
/// letting it print. Its stderr always reaches this window.
fn powershell(script: &str, capture: bool) -> Result<std::process::Output, String> {
    let mut child = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "-",
        ])
        .stdin(Stdio::piped())
        .stdout(if capture {
            Stdio::piped()
        } else {
            Stdio::inherit()
        })
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|e| format!("could not run powershell.exe: {e}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(script.as_bytes())
            .map_err(|e| format!("could not pass the script to PowerShell: {e}"))?;
    }
    child
        .wait_with_output()
        .map_err(|e| format!("PowerShell did not finish: {e}"))
}

/// What the server's HTTPS port presents, and whether Windows trusts it (lib.rs tls_probe_script).
fn tls_probe(config: &Config) -> Result<Probe, String> {
    let output = match &config.tls_probe_exe {
        Some(exe) => Command::new(exe)
            .arg(&config.room_host)
            .arg(config.room_port.to_string())
            .stdin(Stdio::null())
            .stderr(Stdio::inherit())
            .output()
            .map_err(|e| format!("could not run {exe}: {e}"))?,
        None if cfg!(windows) => {
            powershell(&tls_probe_script(&config.room_host, config.room_port), true)?
        }
        None => return Err("the certificate check needs Windows PowerShell".into()),
    };
    if !output.status.success() {
        return Err(format!(
            "no TLS answer ({:?}). Is SprintForge running there?",
            output.status.code()
        ));
    }
    parse_probe(&String::from_utf8_lossy(&output.stdout))
        .ok_or_else(|| "the check printed no result".to_string())
}

/// True when this program is the only one attached to its console window: it was started by a shortcut or a
/// double-click, so the window closes the moment it exits.
fn owns_console() -> bool {
    #[cfg(windows)]
    {
        #[link(name = "kernel32")]
        extern "system" {
            fn GetConsoleProcessList(list: *mut u32, count: u32) -> u32;
        }
        let mut ids = [0u32; 4];
        // SAFETY: the buffer and its length match; the call only writes process ids into it.
        let attached = unsafe { GetConsoleProcessList(ids.as_mut_ptr(), ids.len() as u32) };
        attached == 1
    }
    #[cfg(not(windows))]
    {
        false
    }
}

/// Keep the window open until Enter when it would otherwise vanish with a message still unread.
fn hold_window(always: bool, code: ExitCode) -> ExitCode {
    if (always || code != ExitCode::SUCCESS) && std::io::stdin().is_terminal() && owns_console() {
        print!("\nPress Enter to close this window.");
        let _ = std::io::stdout().flush();
        let mut line = String::new();
        let _ = std::io::stdin().read_line(&mut line);
    }
    code
}

/// Ask Windows not to sleep on its own while the Room 2011 login is held (cleared when sfopen exits). It cannot
/// stop a closed lid or a manual Sleep.
fn keep_awake() {
    #[cfg(windows)]
    {
        #[link(name = "kernel32")]
        extern "system" {
            fn SetThreadExecutionState(flags: u32) -> u32;
        }
        const ES_CONTINUOUS: u32 = 0x8000_0000;
        const ES_SYSTEM_REQUIRED: u32 = 0x0000_0001;
        // SAFETY: a plain flag call with no pointers.
        unsafe {
            SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED);
        }
    }
}

// ------------------------------------------------------------------------------------------- room
/// Fetch the room CA over the authenticated ssh login and add it to this Windows user's Trusted Root store, so the
/// browser trusts the server without a warning and a stranger's certificate shows one.
fn room_trust(config: &Config, opts: &Opts) -> ExitCode {
    let args = ssh_args(config, REMOTE_CA);
    let saved = config.state_dir.join("room2011-ca.crt");
    if opts.dry_run {
        say(&format!(
            "would run: {} {} '<print ~/sprintforge/tls/ca.crt>'",
            config.ssh_exe,
            args[..args.len() - 1].join(" ")
        ));
        say(&format!("would save it as {}", saved.display()));
        say("would check it is a CA limited to the lab network and the server (critical name constraints), then run \
             certutil -user -addstore Root (this Windows user only; Windows asks to confirm)");
        return ExitCode::SUCCESS;
    }
    say(&format!(
        "Getting the Room 2011 certificate authority from {} ...",
        config.room_ssh
    ));
    let output = match Command::new(&config.ssh_exe)
        .args(&args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .output()
    {
        Ok(output) => output,
        Err(e) => {
            return fail(&format!(
                "could not run {}: {e}. Install the Windows OpenSSH client.",
                config.ssh_exe
            ))
        }
    };
    let Some(pem) = parse_ca_pem(&String::from_utf8_lossy(&output.stdout)) else {
        return fail("the server sent no CA certificate (~/sprintforge/tls/ca.crt). Run ~/project/start.sh there \
                     once (it makes the CA), then try again.");
    };
    if let Err(e) = std::fs::create_dir_all(&config.state_dir)
        .and_then(|_| std::fs::write(&saved, pem.as_bytes()))
    {
        return fail(&format!("could not save {}: {e}", saved.display()));
    }
    if !cfg!(windows) {
        say(&format!(
            "Saved {}. Import it into this system's trust store by hand.",
            saved.display()
        ));
        return ExitCode::SUCCESS;
    }
    match powershell(&trust_script(&saved), false) {
        Ok(out) if out.status.success() => {
            say("Done. Edge and Chrome use it now (restart the browser if it is open). Firefox uses it when \
                 security.enterprise_roots.enabled is true in about:config.");
            ExitCode::SUCCESS
        }
        Ok(out) => fail(&format!(
            "the certificate was not imported ({:?}); the reason is above",
            out.status.code()
        )),
        Err(e) => fail(&e),
    }
}

/// The health page's HTTP status and body, asked the way a browser would (lib.rs health_script).
fn health_probe(config: &Config) -> Result<(u16, String), String> {
    let output = match &config.tls_probe_exe {
        Some(exe) => Command::new(exe)
            .arg(&config.room_host)
            .arg(config.room_port.to_string())
            .arg("health")
            .stdin(Stdio::null())
            .stderr(Stdio::inherit())
            .output()
            .map_err(|e| format!("could not run {exe}: {e}"))?,
        None if cfg!(windows) => {
            powershell(&health_script(&config.room_host, config.room_port), true)?
        }
        None => return Err("the health check needs Windows PowerShell".into()),
    };
    if !output.status.success() {
        return Err("no answer".into());
    }
    parse_health(&String::from_utf8_lossy(&output.stdout))
        .ok_or_else(|| "the check printed no result".to_string())
}

/// `sfopen room check`: before a demo, from the laptop that will present. Does the server answer, does this laptop
/// trust its certificate, and have the examiner voice and speech recognition finished starting? No ssh, no secret:
/// it reads the server's public health page. Every line starts with PASS or FAIL; exit 0 only when all pass.
fn room_check(config: &Config, opts: &Opts) -> ExitCode {
    const NOTE: &str =
        "This check does not verify the certificate pin. Professor sign-in still does.";
    let place = format!("{}:{}", config.room_host, config.room_port);
    if opts.dry_run {
        say(&format!(
            "would check that {place} answers on its HTTPS port (a TLS connection, nothing sent)"
        ));
        say("would check that Windows trusts the certificate it presents");
        say(&format!(
            "would ask {}/gw/health and report whether the examiner voice and speech recognition are ready",
            config.room_base()
        ));
        say("would print one PASS or FAIL line per step, then SFOPEN CHECK PASS or SFOPEN CHECK FAIL");
        say(NOTE);
        return ExitCode::SUCCESS;
    }
    let mut problems = 0usize;
    let mut step = |ok: bool, line: String| {
        if !ok {
            problems += 1;
        }
        say(&line);
    };
    match tls_probe(config) {
        Err(_) => step(false, format!("FAIL the server did not answer on {place}")),
        Ok(probe) => {
            step(true, format!("PASS the server answered on {place}"));
            if probe.errors != "None" {
                step(
                    false,
                    "FAIL this laptop does not trust the server certificate yet: run sfopen room trust"
                        .to_string(),
                );
            } else {
                step(
                    true,
                    "PASS this laptop trusts the server certificate".to_string(),
                );
                match health_probe(config) {
                    Err(_) => step(false, "FAIL the health check did not answer".to_string()),
                    Ok((status, _)) if status != 200 => step(
                        false,
                        format!("FAIL the health check answered HTTP {status}"),
                    ),
                    Ok((_, body)) => {
                        step(
                            true,
                            "PASS the server answered the health check".to_string(),
                        );
                        for (key, what) in HEALTH_FLAGS {
                            let (ok, line) = flag_line(&body, key, what);
                            step(ok, line);
                        }
                    }
                }
            }
        }
    }
    say(NOTE);
    if problems == 0 {
        say("SFOPEN CHECK PASS");
        ExitCode::SUCCESS
    } else {
        say(&format!(
            "SFOPEN CHECK FAIL ({problems} problem{})",
            if problems == 1 { "" } else { "s" }
        ));
        ExitCode::from(1)
    }
}

fn room_professor(config: &Config, opts: &Opts) -> ExitCode {
    let args = ssh_args(config, REMOTE_TICKET);
    if opts.dry_run {
        say(&format!(
            "would run: {} {} '<prof-ticket command>'",
            config.ssh_exe,
            args[..args.len() - 1].join(" ")
        ));
        say(&format!(
            "would check that {} presents the server's own certificate (fingerprint from the same ssh call) and \
             that Windows trusts it, and stop if not",
            config.room_base()
        ));
        say(&format!(
            "would write a one-time sign-in page in {} that POSTs to {}",
            config.handoff_dir().display(),
            config.ticket_action()
        ));
        say("would open that page, wait a few seconds, then delete it");
        return ExitCode::SUCCESS;
    }
    say(&format!(
        "Getting a one-time professor sign-in from {} ...",
        config.room_ssh
    ));
    let output = match Command::new(&config.ssh_exe)
        .args(&args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit()) // ssh prompts and the server's own error message (it never holds the ticket)
        .output()
    {
        Ok(output) => output,
        Err(e) => {
            return fail(&format!(
                "could not run {}: {e}. Install the Windows OpenSSH client.",
                config.ssh_exe
            ))
        }
    };
    let stdout = String::from_utf8_lossy(&output.stdout);
    let Some(ticket) = parse_ticket(&stdout) else {
        let code = output.status.code().unwrap_or(-1);
        return fail(&format!(
            "the server gave no sign-in ticket (ssh exit {code}). Start SprintForge first (the 'SprintForge Start (Room 2011)' \
             shortcut). If it is running, the server's SprintForge may be older than the prof-ticket --pin command \
             (update it), or it has no HTTPS certificate (run ~/.local/bin/sprintforge fix on the server)."
        ));
    };
    let Some(pin) = parse_pin(&stdout) else {
        return fail("the server sent no certificate fingerprint with the ticket, so this laptop cannot check it is \
                     talking to the real server. Update SprintForge on the server. Not signing in.");
    };
    drop(stdout);
    // Before the ticket goes anywhere near a browser: the HTTPS port must present the server's own leaf (pin, from
    // the authenticated ssh login) and Windows must trust it, so a certificate warning in the browser is never routine.
    say(&format!(
        "Checking the certificate at {} ...",
        config.room_base()
    ));
    let probe = match tls_probe(config) {
        Ok(probe) => probe,
        Err(e) => {
            return fail(&format!(
                "could not check the certificate at {}: {e}",
                config.room_base()
            ))
        }
    };
    if let Err(e) = pin_verdict(&pin, &probe, &config.room_base()) {
        return fail(&e);
    }
    let dir = config.handoff_dir();
    if let Err(e) = std::fs::create_dir_all(&dir) {
        return fail(&format!("could not create {}: {e}", dir.display()));
    }
    sweep_handoffs(&dir);
    let page = match handoff_page(&config.ticket_action(), &ticket) {
        Ok(page) => page,
        Err(e) => return fail(&e),
    };
    let path = dir.join(handoff_name(seed()));
    if let Err(e) = write_private(&path, &page) {
        return fail(&format!("could not write the sign-in page: {e}"));
    }
    if let Err(e) = open_in_browser(&path.display().to_string(), opts) {
        let _ = std::fs::remove_file(&path);
        return fail(&e);
    }
    if opts.no_browser {
        say("The sign-in page was left in place (--no-browser). Its ticket expires 60 s after it was made.");
        return ExitCode::SUCCESS;
    }
    say("Opening Professor View. The certificate checked out, so the browser shows no warning. If it does warn, close \
         that tab and do not continue: something on the network is not the server.");
    std::thread::sleep(Duration::from_secs(HANDOFF_KEEP_SECS));
    let _ = std::fs::remove_file(&path);
    ExitCode::SUCCESS
}

fn room_start(config: &Config, opts: &Opts, then_open: Option<Role>) -> ExitCode {
    let args = ssh_args(config, REMOTE_START);
    if opts.dry_run {
        say(&format!(
            "would run: {} {} '<cd ~/project && ./start.sh, output kept on the server>'",
            config.ssh_exe,
            args[..args.len() - 1].join(" ")
        ));
        say("would keep that ssh login open until this window closes (the team account's services stop at logout)");
        if let Some(role) = then_open {
            say(&format!("would then open {}", role.name()));
        }
        return ExitCode::SUCCESS;
    }
    say(&format!(
        "Starting SprintForge on {} (the first start can take a few minutes) ...",
        config.room_ssh
    ));
    let mut child = match Command::new(&config.ssh_exe)
        .args(&args)
        .stdin(Stdio::piped()) // held open: closing this window ends the login
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit()) // ssh's own messages; start.sh's output never leaves the server
        .spawn()
    {
        Ok(child) => child,
        Err(e) => {
            return fail(&format!(
                "could not run {}: {e}. Install the Windows OpenSSH client.",
                config.ssh_exe
            ))
        }
    };
    let _hold = child.stdin.take();
    let stdout = child.stdout.take().expect("piped stdout");
    let mut started = None;
    for line in BufReader::new(stdout).lines() {
        let Ok(line) = line else { break };
        match start_line(&line) {
            StartLine::Exit(code) => started = Some(code),
            StartLine::Holding => {
                say("SprintForge is running in Room 2011.");
                say(&format!(
                    "  Student address (bookmark it):  {}",
                    config.room_url(Role::Student)
                ));
                say(&format!(
                    "  Chooser (bookmark it):          {}",
                    config.room_url(Role::Chooser)
                ));
                say("  Professor: use the 'SprintForge Professor (Room 2011)' shortcut (one-time sign-in).");
                say("");
                say("SprintForge runs on the server only while this window's login lasts. Until the exams end:");
                say("  - keep this window open;");
                say("  - keep this laptop plugged in and awake: do not close the lid or choose Sleep;");
                say(
                    "  - stay on the lab Wi-Fi. A network drop of about 90 seconds ends the login.",
                );
                say("If the login ends, SprintForge stops on the server for every student, mid-exam too. This window");
                say("keeps Windows from sleeping on its own, but it cannot stop a closed lid. It does not reconnect.");
                keep_awake();
                if let Some(role) = then_open {
                    let code = open_room(config, opts, role);
                    if code != ExitCode::SUCCESS {
                        say("Opening the page failed; SprintForge keeps running while this window is open.");
                    }
                }
            }
            StartLine::Other => {} // never shown: it is not ours to print
        }
    }
    let status = child.wait();
    match started {
        Some(0) => {
            say("The Room 2011 login ended (this window, the laptop sleeping, or the network), so SprintForge stops \
                 on the server now. Run 'SprintForge Start (Room 2011)' again to bring it back; professors then sign \
                 in again.");
            ExitCode::SUCCESS
        }
        Some(3) => fail("SprintForge started for the server only: laptops cannot reach it. On the server run ~/.local/bin/sprintforge fix, then start again."),
        Some(code) => fail(&format!("start.sh failed (exit {code}). Its output is in ~/project/logs/run.txt on the server.")),
        None => fail(&format!("the ssh login ended before start.sh finished ({:?}). Check the network and the ssh key.", status.ok().and_then(|s| s.code()))),
    }
}

fn open_room(config: &Config, opts: &Opts, role: Role) -> ExitCode {
    match role {
        Role::Professor => room_professor(config, opts),
        role => match open_in_browser(&config.room_url(role), opts) {
            Ok(()) => ExitCode::SUCCESS,
            Err(e) => fail(&e),
        },
    }
}

// ------------------------------------------------------------------------------------------- local
fn local_running(config: &Config) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], config.local_port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(700)).is_ok()
}

fn open_local(config: &Config, opts: &Opts, role: Role) -> ExitCode {
    let url = config.local_url(role);
    if role == Role::Professor {
        say("Laptop copy: single-user development, no professor sign-in. Do not let a student use this session.");
    }
    if local_running(config) {
        return match open_in_browser(&url, opts) {
            Ok(()) => ExitCode::SUCCESS,
            Err(e) => fail(&e),
        };
    }
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf))
        .unwrap_or_default();
    let Some(repo) = find_repo(config.repo.as_deref(), &exe_dir) else {
        return fail("the laptop copy is not running and Start-SprintForge.ps1 was not found. Set SF_REPO to the SprintForge folder.");
    };
    let script = repo.join("Start-SprintForge.ps1");
    let mut args: Vec<String> = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
        .map(String::from)
        .to_vec();
    args.push(script.display().to_string());
    args.extend(["-Open".to_string(), role.name().to_string()]);
    if opts.no_browser || opts.dry_run {
        args.push("-NoBrowser".into());
    }
    if opts.dry_run {
        say(&format!("would run: powershell.exe {}", args.join(" ")));
        say(&format!("would open: {url}"));
        return ExitCode::SUCCESS;
    }
    say("Starting the laptop copy of SprintForge. The first start can take up to 5 minutes while the lip-sync \
         backend loads; the script reports progress below.");
    match Command::new("powershell.exe")
        .args(&args)
        .current_dir(&repo)
        .status()
    {
        Ok(status) if status.success() => ExitCode::SUCCESS,
        Ok(status) => fail(&format!(
            "Start-SprintForge.ps1 failed ({:?}). Its message is above.",
            status.code()
        )),
        Err(e) => fail(&format!("could not run powershell.exe: {e}")),
    }
}

// ------------------------------------------------------------------------------------------- shortcuts
fn shortcuts(config: &Config, opts: &Opts, dir: Option<PathBuf>) -> ExitCode {
    let exe = match std::env::current_exe() {
        Ok(exe) => exe,
        Err(e) => return fail(&format!("cannot find this program's path: {e}")),
    };
    let plan = shortcut_plan(config);
    let script = shortcut_script(&plan, &exe, dir.as_deref());
    if opts.dry_run {
        say(&format!(
            "would create these shortcuts in {}:",
            dir.map(|d| d.display().to_string())
                .unwrap_or("the Desktop".into())
        ));
        for item in &plan {
            say(&format!("  {}", shortcut_label(item)));
        }
        return ExitCode::SUCCESS;
    }
    say("Creating shortcuts:");
    let child = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "-",
        ])
        .stdin(Stdio::piped())
        .spawn();
    let mut child = match child {
        Ok(child) => child,
        Err(e) => return fail(&format!("could not run powershell.exe: {e}")),
    };
    if let Some(mut stdin) = child.stdin.take() {
        if let Err(e) = stdin.write_all(script.as_bytes()) {
            return fail(&format!("could not pass the script to PowerShell: {e}"));
        }
    }
    match child.wait() {
        Ok(status) if status.success() => {
            say("Done. Bookmark the chooser pages if you prefer browser favorites (sfopen urls lists them).");
            ExitCode::SUCCESS
        }
        Ok(status) => fail(&format!(
            "PowerShell could not create the shortcuts ({:?})",
            status.code()
        )),
        Err(e) => fail(&format!("PowerShell did not finish: {e}")),
    }
}

// ------------------------------------------------------------------------------------------- main
fn main() -> ExitCode {
    let mut opts = Opts {
        dry_run: false,
        no_browser: false,
    };
    let mut words: Vec<String> = Vec::new();
    for arg in std::env::args().skip(1) {
        match arg.as_str() {
            "--dry-run" => opts.dry_run = true,
            "--no-browser" => opts.no_browser = true,
            "-h" | "--help" | "help" => {
                println!("{USAGE}");
                return ExitCode::SUCCESS;
            }
            _ => words.push(arg),
        }
    }
    let config = match Config::from_lookup(|key| std::env::var(key).ok()) {
        Ok(config) => config,
        Err(e) => {
            eprintln!("sfopen: {e}");
            return ExitCode::from(2);
        }
    };
    let usage = || {
        eprintln!("{USAGE}");
        ExitCode::from(2)
    };
    let words: Vec<&str> = words.iter().map(String::as_str).collect();
    // A shortcut's console window closes when sfopen exits: keep it open after any failure, and after the commands
    // whose last message matters even on success (room start ends when its login ends; trust prints the removal line;
    // check prints its verdict).
    let always = !opts.dry_run
        && matches!(
            words.as_slice(),
            ["room", "start", ..] | ["room", "trust"] | ["room", "check"]
        );
    let code = run(&words, &config, &opts, usage);
    hold_window(always, code)
}

fn run(words: &[&str], config: &Config, opts: &Opts, usage: impl Fn() -> ExitCode) -> ExitCode {
    match words {
        ["urls"] => {
            for line in bookmark_lines(config) {
                say(&line);
            }
            ExitCode::SUCCESS
        }
        ["shortcuts"] => shortcuts(config, opts, None),
        ["shortcuts", "--dir", dir] => shortcuts(config, opts, Some(PathBuf::from(dir))),
        ["local"] => open_local(config, opts, Role::Chooser),
        ["local", role] => match Role::parse(role) {
            Some(role) => open_local(config, opts, role),
            None => usage(),
        },
        ["room"] => open_room(config, opts, Role::Chooser),
        ["room", "trust"] => room_trust(config, opts),
        ["room", "check"] => room_check(config, opts),
        ["room", "start"] => room_start(config, opts, None),
        ["room", "start", "--open", role] => match Role::parse(role) {
            Some(role) => room_start(config, opts, Some(role)),
            None => usage(),
        },
        ["room", role] => match Role::parse(role) {
            Some(role) => open_room(config, opts, role),
            None => usage(),
        },
        _ => usage(),
    }
}
