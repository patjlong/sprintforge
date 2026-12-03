//! sfopen: open SprintForge as Student or Professor from Pat's Windows laptop (docs/launcher.md).
//!
//! Two targets:
//! - `local`: the prototype on this laptop (Start-SprintForge.ps1, page on 127.0.0.1:38111). It has no
//!   professor sign-in at all; it is a single-user development copy.
//! - `room`: the Room 2011 server (https://192.0.2.254:8600, box profile, started by ~/project/start.sh over
//!   SSH). Professor signs in with a one-time ticket from `sprintforge prof-ticket` (controller/prof_ticket.py):
//!   fetched over SSH into memory, written only into a short-lived local form page that POSTs it to
//!   /prof/ticket, then deleted. The ticket is never printed, logged, put in a URL, or on a command line.
//!
//! Security rules this crate keeps (and tests/no_leak.rs checks):
//! - Never open or embed `/prof?token=`; never read the token file over SSH.
//! - Remote output is never echoed: start.sh runs with its output sent to /dev/null on the server, and only
//!   fixed marker lines are read back. The ticket command's stdout is parsed for the ticket and dropped.
//! - Nothing secret goes on the ssh, browser or PowerShell command line.
//! - The ticket goes to a browser only after the server's HTTPS port presents the server's own leaf certificate
//!   (its SHA-256 comes over the authenticated ssh login with the ticket) and Windows trusts it (`room trust`
//!   imported the name-constrained room CA). So a certificate warning in the browser is never routine.

use std::fmt::Write as _;
use std::path::{Path, PathBuf};

pub const DEFAULT_ROOM_HOST: &str = "192.0.2.254";
/// The box profile's HTTPS edge (controller/station_ports.py BOX["SF_EDGE_PORT"]; a test keeps them equal).
pub const DEFAULT_ROOM_PORT: u16 = 8600;
pub const DEFAULT_ROOM_USER: &str = "sprintforge";
/// Start-SprintForge.ps1 $FrontendPort (the laptop's Vite page; a test keeps them equal).
pub const DEFAULT_LOCAL_PORT: u16 = 38111;
pub const TICKET_LEN: usize = 43;
pub const HANDOFF_KEEP_SECS: u64 = 15;
pub const START_EXIT_MARKER: &str = "SFOPEN-START-EXIT ";
pub const HOLD_MARKER: &str = "SFOPEN-HOLDING";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Role {
    Chooser,
    Student,
    Professor,
}

impl Role {
    pub fn parse(text: &str) -> Option<Role> {
        match text {
            "chooser" => Some(Role::Chooser),
            "student" => Some(Role::Student),
            "professor" => Some(Role::Professor),
            _ => None,
        }
    }
    pub fn name(self) -> &'static str {
        match self {
            Role::Chooser => "chooser",
            Role::Student => "student",
            Role::Professor => "professor",
        }
    }
    fn hash(self) -> &'static str {
        match self {
            Role::Chooser => "",
            Role::Student => "#/student",
            Role::Professor => "#/professor",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Config {
    pub room_host: String,
    pub room_port: u16,
    pub room_ssh: String,
    pub local_port: u16,
    pub repo: Option<PathBuf>,
    pub state_dir: PathBuf,
    pub ssh_exe: String,
    /// Only for tests: a program run as `<exe> <host> <port>` instead of the PowerShell certificate probe, and as
    /// `<exe> <host> <port> health` instead of the PowerShell health request of `sfopen room check`.
    pub tls_probe_exe: Option<String>,
}

/// A host name or IP address: letters, digits, dots, hyphens and (for IPv6) colons only.
pub fn valid_host(host: &str) -> bool {
    !host.is_empty()
        && host.len() <= 253
        && !host.starts_with('-')
        && host
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-' || c == ':')
}

/// An ssh destination `user@host` or an ssh config alias: never an option, never shell syntax.
pub fn valid_ssh_target(target: &str) -> bool {
    !target.is_empty()
        && target.len() <= 300
        && !target.starts_with('-')
        && target
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "._@-:".contains(c))
}

impl Config {
    /// Read the settings from a lookup (the environment in main). Every field has a safe default.
    pub fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Result<Config, String> {
        let text = |key: &str| {
            get(key)
                .map(|v| v.trim().to_string())
                .filter(|v| !v.is_empty())
        };
        let port = |key: &str, default: u16| -> Result<u16, String> {
            match text(key) {
                None => Ok(default),
                Some(v) => v
                    .parse::<u16>()
                    .ok()
                    .filter(|p| *p > 0)
                    .ok_or(format!("{key} is not a port number: {v}")),
            }
        };
        let room_host = text("SF_ROOM_HOST").unwrap_or_else(|| DEFAULT_ROOM_HOST.to_string());
        if !valid_host(&room_host) {
            return Err(format!(
                "SF_ROOM_HOST is not a host name or address: {room_host}"
            ));
        }
        let room_ssh =
            text("SF_ROOM_SSH").unwrap_or_else(|| format!("{DEFAULT_ROOM_USER}@{room_host}"));
        if !valid_ssh_target(&room_ssh) {
            return Err(format!("SF_ROOM_SSH is not an ssh destination: {room_ssh}"));
        }
        let state_dir = match text("SF_LAUNCHER_STATE") {
            Some(dir) => PathBuf::from(dir),
            None => {
                let base = text("LOCALAPPDATA")
                    .or_else(|| text("XDG_STATE_HOME"))
                    .or_else(|| text("HOME").map(|h| format!("{h}/.local/state")))
                    .ok_or("neither LOCALAPPDATA nor HOME is set")?;
                Path::new(&base).join("SprintForge").join("launcher")
            }
        };
        Ok(Config {
            room_port: port("SF_ROOM_PORT", DEFAULT_ROOM_PORT)?,
            room_host,
            room_ssh,
            local_port: port("SF_LOCAL_PORT", DEFAULT_LOCAL_PORT)?,
            repo: text("SF_REPO").map(PathBuf::from),
            state_dir,
            ssh_exe: text("SF_SSH_EXE").unwrap_or_else(|| "ssh".to_string()),
            tls_probe_exe: text("SF_TLS_PROBE_EXE"),
        })
    }

    pub fn room_base(&self) -> String {
        let host = if self.room_host.contains(':') {
            format!("[{}]", self.room_host)
        } else {
            self.room_host.clone()
        };
        format!("https://{host}:{}", self.room_port)
    }

    /// A page address safe to bookmark: it never carries a credential.
    pub fn room_url(&self, role: Role) -> String {
        format!("{}/?mode=live{}", self.room_base(), role.hash())
    }

    pub fn local_url(&self, role: Role) -> String {
        format!(
            "http://127.0.0.1:{}/?mode=live{}",
            self.local_port,
            role.hash()
        )
    }

    pub fn ticket_action(&self) -> String {
        format!("{}/prof/ticket", self.room_base())
    }

    pub fn handoff_dir(&self) -> PathBuf {
        self.state_dir.join("handoff")
    }
}

/// The repository root holding Start-SprintForge.ps1: SF_REPO, else the nearest folder above `start` that has it.
pub fn find_repo(configured: Option<&Path>, start: &Path) -> Option<PathBuf> {
    if let Some(dir) = configured {
        return dir
            .join("Start-SprintForge.ps1")
            .is_file()
            .then(|| dir.to_path_buf());
    }
    start
        .ancestors()
        .find(|dir| dir.join("Start-SprintForge.ps1").is_file())
        .map(Path::to_path_buf)
}

// ------------------------------------------------------------------------------------------- remote commands
/// The server command that prints the HTTPS leaf's SHA-256 (`leaf-sha256 <hex>`), then one ticket: the installed
/// `sprintforge`, else the sfctl wrapper it points to.
pub const REMOTE_TICKET: &str = "sf=\"$HOME/.local/bin/sprintforge\"; [ -x \"$sf\" ] || sf=\"${SF_HOME:-$HOME/sprintforge}/bin/sfctl\"; exec \"$sf\" prof-ticket --pin </dev/null";

/// The server command that prints the room CA certificate (public, name-constrained to the lab subnet and the box).
pub const REMOTE_CA: &str =
    "exec cat \"${SF_TLS_DIR:-${SF_HOME:-$HOME/sprintforge}/tls}/ca.crt\" </dev/null";

pub const PIN_PREFIX: &str = "leaf-sha256 ";
pub const PROBE_ERRORS_MARKER: &str = "SFOPEN-TLS-ERRORS ";
pub const PROBE_LEAF_MARKER: &str = "SFOPEN-TLS-LEAF ";

fn is_sha256_hex(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| b.is_ascii_hexdigit())
}

/// The leaf certificate pin from the ticket command's stdout (`leaf-sha256 <64 hex>`), lower-case.
pub fn parse_pin(stdout: &str) -> Option<String> {
    stdout
        .lines()
        .filter_map(|l| l.trim().strip_prefix(PIN_PREFIX))
        .map(str::trim)
        .rfind(|h| is_sha256_hex(h))
        .map(str::to_ascii_lowercase)
}

/// What the certificate probe saw on the server's HTTPS port.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Probe {
    /// Windows' verdict on the chain and the name: "None" when this laptop trusts the certificate.
    pub errors: String,
    /// SHA-256 of the leaf certificate the port presented, lower-case hex.
    pub leaf: String,
}

pub fn parse_probe(stdout: &str) -> Option<Probe> {
    let mut errors = None;
    let mut leaf = None;
    for line in stdout.lines().map(str::trim) {
        if let Some(e) = line.strip_prefix(PROBE_ERRORS_MARKER) {
            errors = Some(e.trim().to_string());
        } else if let Some(h) = line.strip_prefix(PROBE_LEAF_MARKER) {
            leaf = Some(h.trim().to_ascii_lowercase()).filter(|h| is_sha256_hex(h));
        }
    }
    Some(Probe {
        errors: errors?,
        leaf: leaf?,
    })
}

/// The PowerShell script (fed on stdin) that opens TLS to the server the way a browser would, records Windows'
/// verdict on the certificate without failing on it, and prints the presented leaf's SHA-256. Nothing secret.
pub fn tls_probe_script(host: &str, port: u16) -> String {
    ps_guarded(&format!(
        "$h = {host}; $p = {port}
$tcp = New-Object Net.Sockets.TcpClient
$wait = $tcp.BeginConnect($h, $p, $null, $null)
if (-not $wait.AsyncWaitHandle.WaitOne(10000)) {{ throw ('no answer from ' + $h + ':' + $p) }}
$tcp.EndConnect($wait)
$net = $tcp.GetStream(); $net.ReadTimeout = 15000; $net.WriteTimeout = 15000
$script:verdict = 'unknown'
$check = [Net.Security.RemoteCertificateValidationCallback]{{ param($s, $c, $chain, $errors) $script:verdict = [string]$errors; $true }}
$tls = New-Object Net.Security.SslStream($net, $false, $check)
$tls.AuthenticateAsClient($h)
$leaf = New-Object Security.Cryptography.X509Certificates.X509Certificate2($tls.RemoteCertificate)
$hash = [Security.Cryptography.SHA256]::Create().ComputeHash($leaf.RawData)
'{errors}' + $script:verdict
'{leaf}' + (-join ($hash | ForEach-Object {{ $_.ToString('x2') }}))
$tls.Dispose(); $tcp.Close()",
        host = ps_quote(host),
        errors = PROBE_ERRORS_MARKER,
        leaf = PROBE_LEAF_MARKER,
    ))
}

pub const HEALTH_STATUS_MARKER: &str = "SFOPEN-HEALTH-STATUS ";
pub const HEALTH_BODY_MARKER: &str = "SFOPEN-HEALTH-BODY ";
/// The readiness flags `sfopen room check` reports from the gateway's health answer (controller/gateway.py,
/// GET /health, reached through the edge as /gw/health): the JSON key and what it is in plain words.
pub const HEALTH_FLAGS: [(&str, &str); 2] = [
    ("tts_ready", "the examiner voice"),
    ("asr_ready", "speech recognition"),
];

/// The PowerShell script (fed on stdin) that asks the server's own health page the way a browser would, over
/// HTTPS with Windows' normal certificate check, and prints two marker lines: the HTTP status and the body on one
/// line. Nothing secret goes in or comes out: the health page is the one the student page polls without a sign-in.
pub fn health_script(host: &str, port: u16) -> String {
    let shown = if host.contains(':') {
        format!("[{host}]")
    } else {
        host.to_string()
    };
    ps_guarded(&format!(
        "$u = 'https://' + {host} + ':{port}/gw/health'
$status = 0; $body = ''
try {{
$r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 -Uri $u
$status = [int]$r.StatusCode
$body = $r.Content
if ($body -is [byte[]]) {{ $body = [Text.Encoding]::UTF8.GetString($body) }}
}} catch [Net.WebException] {{
if ($null -eq $_.Exception.Response) {{ throw }}
$status = [int]$_.Exception.Response.StatusCode
}}
'{status}' + $status
'{body}' + (([string]$body) -replace '[\\r\\n]', '')",
        host = ps_quote(&shown),
        status = HEALTH_STATUS_MARKER,
        body = HEALTH_BODY_MARKER,
    ))
}

/// The HTTP status and the body from the health script's stdout, or None when either marker line is missing or
/// the status is not a number.
pub fn parse_health(stdout: &str) -> Option<(u16, String)> {
    let mut status = None;
    let mut body = None;
    for line in stdout.lines().map(str::trim) {
        if let Some(s) = line.strip_prefix(HEALTH_STATUS_MARKER.trim_end()) {
            status = s.trim().parse::<u16>().ok();
        } else if let Some(b) = line.strip_prefix(HEALTH_BODY_MARKER.trim_end()) {
            body = Some(b.trim().to_string());
        }
    }
    Some((status?, body?))
}

/// The value of a true/false member of a JSON object, without a JSON library: `key` must be a whole member name
/// of the outermost object (so "x_tts_ready", a name inside a nested object, or the same text inside a string
/// value never counts), followed by a colon and the literal true or false. Anything else is None.
pub fn json_flag(body: &str, key: &str) -> Option<bool> {
    let bytes = body.as_bytes();
    let space = |b: u8| b == b' ' || b == b'\t' || b == b'\r' || b == b'\n';
    let mut depth = 0usize;
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'{' | b'[' => depth += 1,
            b'}' | b']' => depth = depth.saturating_sub(1),
            b'"' => {
                let start = i + 1;
                let mut end = start;
                let mut escaped = false;
                let mut plain = true;
                while end < bytes.len() {
                    if escaped {
                        escaped = false;
                    } else if bytes[end] == b'\\' {
                        escaped = true;
                        plain = false;
                    } else if bytes[end] == b'"' {
                        break;
                    }
                    end += 1;
                }
                if end >= bytes.len() {
                    return None; // a string that never ends: not JSON
                }
                let mut next = end + 1;
                while next < bytes.len() && space(bytes[next]) {
                    next += 1;
                }
                if depth == 1
                    && plain
                    && &bytes[start..end] == key.as_bytes()
                    && bytes.get(next) == Some(&b':')
                {
                    next += 1;
                    while next < bytes.len() && space(bytes[next]) {
                        next += 1;
                    }
                    let rest = &bytes[next..];
                    for (literal, value) in [(&b"true"[..], true), (&b"false"[..], false)] {
                        if rest.starts_with(literal) {
                            // the literal must end there: "truthy" is not true
                            let ends = match rest.get(literal.len()) {
                                None => true,
                                Some(&b) => b == b',' || b == b'}' || space(b),
                            };
                            if ends {
                                return Some(value);
                            }
                        }
                    }
                    return None; // the member holds something other than true or false
                }
                i = end;
            }
            _ => {}
        }
        i += 1;
    }
    None
}

/// One line of `sfopen room check` for a readiness flag: PASS when the health answer says true, FAIL in plain
/// words when it says false or does not report it.
pub fn flag_line(body: &str, key: &str, what: &str) -> (bool, String) {
    match json_flag(body, key) {
        Some(true) => (true, format!("PASS {what} is ready")),
        Some(false) => (false, format!("FAIL {what} is still starting")),
        None => (false, format!("FAIL {what} is not reported")),
    }
}

/// Ok when the browser can safely get the ticket: the port presents the server's own leaf (the pin fetched over
/// the authenticated ssh login), and Windows trusts it, so any certificate warning in the browser means trouble.
pub fn pin_verdict(pin: &str, probe: &Probe, base: &str) -> Result<(), String> {
    if !probe.leaf.eq_ignore_ascii_case(pin) {
        return Err(format!(
            "SECURITY: the certificate at {base} is not the server's own (the server says SHA-256 {pin}, the network \
             presented {}). Someone on the network may be intercepting it. Do not sign in as professor from this \
             network; tell the instructor.",
            probe.leaf
        ));
    }
    if probe.errors != "None" {
        return Err(format!(
            "this laptop does not trust the Room 2011 certificate yet ({}). Run the 'SprintForge Trust (Room 2011)' \
             shortcut (sfopen room trust) once, then try again. The server makes a new certificate authority every \
             30 days or after a room move, so this is needed again then.",
            probe.errors
        ));
    }
    Ok(())
}

/// The first PEM certificate in the CA command's stdout (only base64 lines between the markers), or None.
pub fn parse_ca_pem(stdout: &str) -> Option<String> {
    let mut lines = stdout.lines().map(str::trim);
    lines.find(|l| *l == "-----BEGIN CERTIFICATE-----")?;
    let mut body = Vec::new();
    for line in lines {
        if line == "-----END CERTIFICATE-----" {
            if body.is_empty() {
                return None;
            }
            return Some(format!(
                "-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n",
                body.join("\n")
            ));
        }
        if line.is_empty()
            || line.len() > 76
            || !line
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'+' || b == b'/' || b == b'=')
        {
            return None;
        }
        body.push(line);
    }
    None
}

/// The PowerShell script (fed on stdin) that checks the fetched file is the SprintForge room CA (a CA with critical
/// name constraints, so it can vouch only for the lab subnet and the box), then adds it to this Windows user's own
/// Trusted Root store with certutil. Windows asks to confirm and shows the thumbprint. Prints the removal line.
pub fn trust_script(ca: &Path) -> String {
    ps_guarded(&format!(
        "$path = {path}
$c = New-Object Security.Cryptography.X509Certificates.X509Certificate2($path)
$nc = $c.Extensions | Where-Object {{ $_.Oid.Value -eq '2.5.29.30' }}
$bc = $c.Extensions | Where-Object {{ $_.Oid.Value -eq '2.5.29.19' }}
if (-not $bc -or -not $bc.CertificateAuthority) {{ throw 'The server sent a certificate that is not a CA. Nothing was imported.' }}
if (-not $nc -or -not $nc.Critical) {{ throw 'The server sent a CA without critical name constraints, so it could vouch for any site. Nothing was imported.' }}
Write-Host ('Room 2011 CA:  ' + $c.Subject)
Write-Host ('Valid until:   ' + $c.NotAfter.ToString('yyyy-MM-dd HH:mm'))
Write-Host ('Thumbprint:    ' + $c.Thumbprint + '   (Windows shows the same one; answer Yes only if it matches)')
Write-Host ('Only vouches for: ' + ($nc.Format($false) -replace '\\s+', ' '))
& certutil.exe -user -addstore Root $path | Out-Null
if ($LASTEXITCODE -ne 0) {{ throw ('certutil did not add it (exit ' + $LASTEXITCODE + '). If Windows asked, the answer was No.') }}
Write-Host 'Added to your own Trusted Root store (this Windows user only, not the whole machine).'
Write-Host ('To remove it later:  certutil -user -delstore Root ' + $c.Thumbprint)",
        path = ps_quote(&ca.display().to_string()),
    ))
}

/// A script for `powershell -Command -` (stdin). That mode runs one statement at a time, so a `throw` alone would not
/// stop the statements after it. Inside one try block it does, and the process exits 1 with the message on stderr.
pub fn ps_guarded(body: &str) -> String {
    format!(
        "try {{\n$ErrorActionPreference = 'Stop'\n{}\n}} catch {{\n[Console]::Error.WriteLine('sfopen: ' + $_.Exception.Message)\nexit 1\n}}\n\n",
        body.trim_end()
    )
}

/// start.sh with every byte of its output kept on the server (releases before 2026-11-09 printed the professor link
/// there), then a marker
/// with its exit code, then (on success) hold the login open until this end closes, because the team account's
/// services stop when its last login ends.
pub const REMOTE_START: &str = "cd \"$HOME/project\" && ./start.sh </dev/null >/dev/null 2>&1; rc=$?; echo \"SFOPEN-START-EXIT $rc\"; if [ \"$rc\" -eq 0 ]; then echo SFOPEN-HOLDING; exec cat >/dev/null; fi; exit \"$rc\"";

/// ssh arguments: no tty (-T), so nothing on the server can write the professor link to this terminal.
pub fn ssh_args(config: &Config, remote: &str) -> Vec<String> {
    vec![
        "-T".into(),
        "-o".into(),
        "ConnectTimeout=15".into(),
        "-o".into(),
        "ServerAliveInterval=30".into(),
        "--".into(),
        config.room_ssh.clone(),
        remote.into(),
    ]
}

pub fn is_ticket(text: &str) -> bool {
    text.len() == TICKET_LEN
        && text
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

/// The ticket from the ticket command's stdout: the last line that is exactly a ticket. Every other line is
/// ignored (and never shown), so noise, a banner or an old release's "Unknown command" cannot leak or confuse.
pub fn parse_ticket(stdout: &str) -> Option<String> {
    stdout
        .lines()
        .map(str::trim)
        .rfind(|l| is_ticket(l))
        .map(str::to_string)
}

#[derive(Debug, PartialEq, Eq)]
pub enum StartLine {
    Exit(i32),
    Holding,
    Other,
}

/// Only the two marker lines mean anything; any other line is dropped unread.
pub fn start_line(line: &str) -> StartLine {
    let line = line.trim();
    if line == HOLD_MARKER {
        return StartLine::Holding;
    }
    match line
        .strip_prefix(START_EXIT_MARKER)
        .and_then(|code| code.trim().parse::<i32>().ok())
    {
        Some(code) => StartLine::Exit(code),
        None => StartLine::Other,
    }
}

// ------------------------------------------------------------------------------------------- handoff page
fn html_attr(text: &str) -> String {
    text.chars()
        .map(|c| match c {
            '&' => "&amp;".to_string(),
            '"' => "&quot;".to_string(),
            '<' => "&lt;".to_string(),
            '>' => "&gt;".to_string(),
            '\'' => "&#39;".to_string(),
            c => c.to_string(),
        })
        .collect()
}

/// A local page that POSTs the ticket to the edge once: the ticket is in the form body, never in a URL.
pub fn handoff_page(action: &str, ticket: &str) -> Result<String, String> {
    if !is_ticket(ticket) {
        return Err("not a ticket".into());
    }
    Ok(format!(
        "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"referrer\" content=\"no-referrer\">\
<title>SprintForge Professor</title>\
<form method=\"post\" action=\"{action}\"><input type=\"hidden\" name=\"ticket\" value=\"{ticket}\">\
<p>Signing in to SprintForge Professor...</p>\
<noscript><button type=\"submit\">Sign in as Professor</button></noscript></form>\
<script>document.forms[0].submit()</script></html>\n",
        action = html_attr(action),
        ticket = html_attr(ticket),
    ))
}

/// A file name that is unique enough for one user's handoff folder (not a secret: the ticket is inside).
pub fn handoff_name(seed: u128) -> String {
    format!("prof-{seed:032x}.html")
}

// ------------------------------------------------------------------------------------------- shortcuts
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Shortcut {
    /// An Internet shortcut (.url) to an address that carries no credential.
    Url { name: String, url: String },
    /// A .lnk that runs this launcher with fixed arguments (never a credential).
    Launch {
        name: String,
        args: Vec<String>,
        note: String,
    },
}

pub fn shortcut_plan(config: &Config) -> Vec<Shortcut> {
    let launch = |name: &str, args: &[&str], note: &str| Shortcut::Launch {
        name: name.into(),
        args: args.iter().map(|a| a.to_string()).collect(),
        note: note.into(),
    };
    vec![
        Shortcut::Url {
            name: "SprintForge (Room 2011)".into(),
            url: config.room_url(Role::Chooser),
        },
        Shortcut::Url {
            name: "SprintForge Student (Room 2011)".into(),
            url: config.room_url(Role::Student),
        },
        launch(
            "SprintForge Professor (Room 2011)",
            &["room", "professor"],
            "One-time professor sign-in on the Room 2011 server",
        ),
        launch(
            "SprintForge Trust (Room 2011)",
            &["room", "trust"],
            "Once (and after the server renews its CA): trust the Room 2011 certificate for this Windows user",
        ),
        launch(
            "SprintForge Start (Room 2011)",
            &["room", "start"],
            "Start SprintForge on the Room 2011 server and keep the login open",
        ),
        launch(
            "SprintForge (Laptop)",
            &["local", "chooser"],
            "Start the laptop copy if needed, then open the chooser",
        ),
        launch(
            "SprintForge Student (Laptop)",
            &["local", "student"],
            "Start the laptop copy if needed, then open Student",
        ),
        launch(
            "SprintForge Professor (Laptop)",
            &["local", "professor"],
            "Laptop copy: single-user, no sign-in",
        ),
    ]
}

fn ps_quote(text: &str) -> String {
    format!("'{}'", text.replace('\'', "''"))
}

/// The PowerShell script (fed on stdin, never on the command line) that writes the shortcuts.
/// `dir` None means the user's Desktop as Windows reports it (OneDrive-redirected desktops included).
pub fn shortcut_script(plan: &[Shortcut], exe: &Path, dir: Option<&Path>) -> String {
    let mut s = String::new();
    match dir {
        Some(d) => {
            let _ = writeln!(s, "$dir = {}", ps_quote(&d.display().to_string()));
        }
        None => s.push_str("$dir = [Environment]::GetFolderPath('Desktop')\n"),
    }
    s.push_str("New-Item -ItemType Directory -Force -Path $dir | Out-Null\n$shell = New-Object -ComObject WScript.Shell\n");
    for item in plan {
        match item {
            Shortcut::Url { name, url } => {
                let _ = writeln!(
                    s,
                    "[IO.File]::WriteAllText((Join-Path $dir {}), \"[InternetShortcut]`r`nURL=\" + {} + \"`r`n\", [Text.Encoding]::ASCII)",
                    ps_quote(&format!("{name}.url")),
                    ps_quote(url)
                );
            }
            Shortcut::Launch { name, args, note } => {
                let _ = writeln!(
                    s,
                    "$l = $shell.CreateShortcut((Join-Path $dir {}))",
                    ps_quote(&format!("{name}.lnk"))
                );
                let _ = writeln!(
                    s,
                    "$l.TargetPath = {}",
                    ps_quote(&exe.display().to_string())
                );
                let _ = writeln!(s, "$l.Arguments = {}", ps_quote(&args.join(" ")));
                if let Some(parent) = exe.parent() {
                    let _ = writeln!(
                        s,
                        "$l.WorkingDirectory = {}",
                        ps_quote(&parent.display().to_string())
                    );
                }
                let _ = writeln!(s, "$l.Description = {}", ps_quote(note));
                s.push_str("$l.Save()\n");
            }
        }
        let _ = writeln!(s, "Write-Host ('  ' + {})", ps_quote(&shortcut_label(item)));
    }
    ps_guarded(&s)
}

pub fn shortcut_label(item: &Shortcut) -> String {
    match item {
        Shortcut::Url { name, url } => format!("{name}.url -> {url}"),
        Shortcut::Launch { name, args, .. } => format!("{name}.lnk -> sfopen {}", args.join(" ")),
    }
}

/// Lines for `sfopen urls`: the addresses that are safe to bookmark.
pub fn bookmark_lines(config: &Config) -> Vec<String> {
    vec![
        format!("Room 2011 chooser:  {}", config.room_url(Role::Chooser)),
        format!("Room 2011 Student:  {}", config.room_url(Role::Student)),
        format!("Laptop chooser:     {}", config.local_url(Role::Chooser)),
        format!("Laptop Student:     {}", config.local_url(Role::Student)),
        format!("Laptop Professor:   {}   (laptop copy: no sign-in, single user)", config.local_url(Role::Professor)),
        "Room 2011 Professor has no bookmark on purpose: use the 'SprintForge Professor (Room 2011)' shortcut,".to_string(),
        "which signs in with a one-time ticket. A bookmarked Professor page shows a sign-in step after a restart.".to_string(),
    ]
}

/// True when a line is safe to show or log: no professor token link and no ticket-shaped secret.
pub fn line_is_safe(line: &str) -> bool {
    !line.to_ascii_lowercase().contains("token=")
        && !line
            .split(|c: char| !(c.is_ascii_alphanumeric() || c == '-' || c == '_'))
            .any(is_ticket)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn config() -> Config {
        Config::from_lookup(|key| match key {
            "LOCALAPPDATA" => Some("C:\\Users\\pat\\AppData\\Local".into()),
            _ => None,
        })
        .unwrap()
    }

    #[test]
    fn defaults_point_at_room_2011_and_the_laptop() {
        let c = config();
        assert_eq!(
            c.room_url(Role::Chooser),
            "https://192.0.2.254:8600/?mode=live"
        );
        assert_eq!(
            c.room_url(Role::Student),
            "https://192.0.2.254:8600/?mode=live#/student"
        );
        assert_eq!(
            c.local_url(Role::Professor),
            "http://127.0.0.1:38111/?mode=live#/professor"
        );
        assert_eq!(c.ticket_action(), "https://192.0.2.254:8600/prof/ticket");
        assert_eq!(c.room_ssh, "sprintforge@192.0.2.254");
        assert!(c
            .state_dir
            .ends_with(Path::new("SprintForge").join("launcher")));
    }

    #[test]
    fn overrides_are_validated() {
        let with = |k: &'static str, v: &'static str| {
            Config::from_lookup(move |key| match key {
                "HOME" => Some("/home/example".into()),
                key if key == k => Some(v.into()),
                _ => None,
            })
        };
        assert_eq!(with("SF_ROOM_PORT", "8601").unwrap().room_port, 8601);
        assert!(with("SF_ROOM_PORT", "0").is_err());
        assert!(with("SF_ROOM_PORT", "x").is_err());
        assert!(with("SF_ROOM_HOST", "a;b").is_err());
        assert!(with("SF_ROOM_SSH", "-oProxyCommand=calc").is_err());
        assert!(with("SF_ROOM_SSH", "pat@box $(x)").is_err());
        assert_eq!(
            with("SF_ROOM_SSH", "room2011").unwrap().room_ssh,
            "room2011"
        );
        assert_eq!(
            with("SF_ROOM_HOST", "::1").unwrap().room_base(),
            "https://[::1]:8600"
        );
    }

    fn python_dict_value(source: &str, dict: &str, key: &str) -> u16 {
        let line = source
            .lines()
            .find(|l| l.starts_with(&format!("{dict} = {{")))
            .expect("dict line");
        let at = line.find(&format!("\"{key}\": ")).expect("key") + key.len() + 4;
        line[at..]
            .chars()
            .take_while(char::is_ascii_digit)
            .collect::<String>()
            .parse()
            .unwrap()
    }

    #[test]
    fn room_port_matches_the_box_profile() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let source = std::fs::read_to_string(root.join("controller/station_ports.py")).unwrap();
        assert_eq!(
            python_dict_value(&source, "BOX", "SF_EDGE_PORT"),
            DEFAULT_ROOM_PORT
        );
        let script = std::fs::read_to_string(root.join("Start-SprintForge.ps1")).unwrap();
        assert!(script.contains(&format!("$FrontendPort = {DEFAULT_LOCAL_PORT}")));
    }

    #[test]
    fn ticket_parsing_ignores_everything_else() {
        let t = "A".repeat(42) + "z";
        let noisy =
            format!("Welcome to Ubuntu\nprofessor URL: https://x:8600/prof?token=abc\n{t}\n");
        assert_eq!(parse_ticket(&noisy), Some(t.clone()));
        assert_eq!(
            parse_ticket("Unknown command: prof-ticket. Try sprintforge help\n"),
            None
        );
        assert_eq!(parse_ticket(""), None);
        assert!(!is_ticket(&("A".repeat(42) + "!")));
        assert!(!is_ticket(&"A".repeat(44)));
    }

    #[test]
    fn start_markers_only() {
        assert_eq!(start_line("SFOPEN-START-EXIT 0"), StartLine::Exit(0));
        assert_eq!(start_line("SFOPEN-START-EXIT 3\r"), StartLine::Exit(3));
        assert_eq!(start_line("SFOPEN-HOLDING"), StartLine::Holding);
        assert_eq!(
            start_line("professor URL: https://x/prof?token=abc"),
            StartLine::Other
        );
        assert_eq!(start_line("SFOPEN-START-EXIT x"), StartLine::Other);
    }

    #[test]
    fn remote_commands_never_touch_the_token() {
        for remote in [REMOTE_TICKET, REMOTE_START, REMOTE_CA] {
            assert!(!remote.contains("prof-token"));
            assert!(!remote.contains("token="));
            assert!(!remote.contains("cat $XDG"));
        }
        assert!(REMOTE_START.contains(">/dev/null 2>&1"));
        let args = ssh_args(&config(), REMOTE_TICKET);
        assert_eq!(args[0], "-T");
        assert_eq!(args[args.len() - 2], "sprintforge@192.0.2.254");
        assert_eq!(args[args.len() - 3], "--");
    }

    const LEAF: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    #[test]
    fn pin_and_probe_parsing() {
        let t = "B".repeat(43);
        let out = format!("Welcome\nleaf-sha256 {}\n{t}\n", LEAF.to_uppercase());
        assert_eq!(parse_pin(&out), Some(LEAF.to_string()));
        assert_eq!(parse_ticket(&out), Some(t));
        assert_eq!(parse_pin("leaf-sha256 abc\n"), None);
        assert_eq!(parse_pin(""), None);
        assert!(REMOTE_TICKET.contains("prof-ticket --pin"));
        let probe = parse_probe(&format!(
            "noise\nSFOPEN-TLS-ERRORS None\r\nSFOPEN-TLS-LEAF {LEAF}\n"
        ))
        .unwrap();
        assert_eq!(
            probe,
            Probe {
                errors: "None".into(),
                leaf: LEAF.into()
            }
        );
        assert_eq!(parse_probe("SFOPEN-TLS-ERRORS None\n"), None);
        assert_eq!(
            parse_probe("SFOPEN-TLS-ERRORS None\nSFOPEN-TLS-LEAF xyz\n"),
            None
        );
    }

    #[test]
    fn pin_verdicts() {
        let base = "https://192.0.2.254:8600";
        let trusted = Probe {
            errors: "None".into(),
            leaf: LEAF.into(),
        };
        assert!(pin_verdict(LEAF, &trusted, base).is_ok());
        assert!(pin_verdict(&LEAF.to_uppercase(), &trusted, base).is_ok());
        let other = Probe {
            errors: "None".into(),
            leaf: "f".repeat(64),
        };
        let e = pin_verdict(LEAF, &other, base).unwrap_err();
        assert!(e.starts_with("SECURITY"), "{e}");
        let untrusted = Probe {
            errors: "RemoteCertificateChainErrors".into(),
            leaf: LEAF.into(),
        };
        let e = pin_verdict(LEAF, &untrusted, base).unwrap_err();
        assert!(e.contains("sfopen room trust"), "{e}");
        // an interceptor that is also untrusted is reported as an interceptor first
        let both = Probe {
            errors: "RemoteCertificateChainErrors".into(),
            leaf: "e".repeat(64),
        };
        assert!(pin_verdict(LEAF, &both, base)
            .unwrap_err()
            .starts_with("SECURITY"));
    }

    #[test]
    fn scripts_quote_their_inputs() {
        let probe = tls_probe_script("192.0.2.254", 8600);
        assert!(probe.contains("$h = '192.0.2.254'; $p = 8600"));
        assert!(probe.contains("'SFOPEN-TLS-ERRORS ' + $script:verdict"));
        assert!(!probe.to_lowercase().contains("ticket"));
        let trust = trust_script(Path::new("C:\\Users\\Pat's\\ca.crt"));
        assert!(trust.contains("$path = 'C:\\Users\\Pat''s\\ca.crt'"));
        assert!(trust.contains("certutil.exe -user -addstore Root $path"));
        assert!(trust.contains("2.5.29.30"));
        assert!(trust.contains("certutil -user -delstore Root"));
        assert!(!trust.contains("LocalMachine"));
        assert!(REMOTE_CA.ends_with("/ca.crt\" </dev/null"));
        assert!(!REMOTE_CA.contains("key"));
    }

    #[test]
    fn ca_pem_parsing_takes_only_the_certificate() {
        let pem =
            "-----BEGIN CERTIFICATE-----\nMIIB+zCCAaGgAwIBAgIU\nAbC/9==\n-----END CERTIFICATE-----";
        let out = format!("Welcome to Ubuntu\n{pem}\n-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n");
        assert_eq!(parse_ca_pem(&out), Some(format!("{pem}\n")));
        assert_eq!(
            parse_ca_pem("cat: ca.crt: No such file or directory\n"),
            None
        );
        assert_eq!(
            parse_ca_pem("-----BEGIN CERTIFICATE-----\nnot base64!\n-----END CERTIFICATE-----\n"),
            None
        );
        assert_eq!(parse_ca_pem("-----BEGIN CERTIFICATE-----\nAAAA\n"), None);
        assert_eq!(
            parse_ca_pem("-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n"),
            None
        );
    }

    #[test]
    fn handoff_page_posts_the_ticket_in_the_body() {
        let t = "abcdefghijklmnopqrstuvwxyz0123456789_-ABCDE";
        let page = handoff_page(&config().ticket_action(), t).unwrap();
        assert!(page.contains("method=\"post\" action=\"https://192.0.2.254:8600/prof/ticket\""));
        assert!(page.contains(&format!("name=\"ticket\" value=\"{t}\"")));
        assert_eq!(page.matches(t).count(), 1);
        assert!(!page.contains("token="));
        assert!(!page.contains("?ticket"));
        assert!(page.contains("no-referrer"));
        assert!(handoff_page("x", "bad ticket").is_err());
    }

    #[test]
    fn shortcuts_hold_no_credential() {
        let c = config();
        let plan = shortcut_plan(&c);
        let script = shortcut_script(&plan, Path::new("C:\\Tools\\sfopen.exe"), None);
        for needle in ["token", "prof?", "ticket", "password"] {
            assert!(!script.to_lowercase().contains(needle), "{needle}");
        }
        let professor = plan
            .iter()
            .find(|s| matches!(s, Shortcut::Launch { name, .. } if name == "SprintForge Professor (Room 2011)"))
            .unwrap();
        assert_eq!(
            professor,
            &Shortcut::Launch {
                name: "SprintForge Professor (Room 2011)".into(),
                args: vec!["room".into(), "professor".into()],
                note: "One-time professor sign-in on the Room 2011 server".into(),
            }
        );
        assert!(!plan.iter().any(|s| matches!(s, Shortcut::Url { url, .. } if url.contains("professor") && url.contains("192.168"))));
        assert!(script.contains("$l.TargetPath = 'C:\\Tools\\sfopen.exe'"));
        assert!(script.contains("GetFolderPath('Desktop')"));
        let quoted = shortcut_script(
            &plan,
            Path::new("C:\\Pat's\\sfopen.exe"),
            Some(Path::new("D:\\x")),
        );
        assert!(quoted.contains("'C:\\Pat''s\\sfopen.exe'"));
    }

    #[test]
    fn safe_line_check() {
        assert!(line_is_safe(
            "Student: https://192.0.2.254:8600/?mode=live#/student"
        ));
        assert!(!line_is_safe("https://x/prof?token=abc"));
        assert!(!line_is_safe(&format!("ticket {}", "A".repeat(43))));
        for line in bookmark_lines(&config()) {
            assert!(line_is_safe(&line), "{line}");
        }
    }

    #[test]
    fn repo_lookup() {
        let dir = std::env::temp_dir().join(format!("sfopen-repo-{}", std::process::id()));
        let nested = dir.join("tools").join("sfopen");
        std::fs::create_dir_all(&nested).unwrap();
        std::fs::write(dir.join("Start-SprintForge.ps1"), "#").unwrap();
        assert_eq!(find_repo(None, &nested), Some(dir.clone()));
        assert_eq!(find_repo(Some(&nested), &nested), None);
        assert_eq!(find_repo(Some(&dir), Path::new("/")), Some(dir.clone()));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn health_script_asks_only_the_health_page() {
        let script = health_script("192.0.2.254", 8600);
        assert!(script.contains("'https://' + '192.0.2.254' + ':8600/gw/health'"));
        assert!(script.contains("-UseBasicParsing -TimeoutSec 10"));
        assert!(script.contains("'SFOPEN-HEALTH-STATUS ' + $status"));
        assert!(script.contains("'SFOPEN-HEALTH-BODY ' + "));
        assert!(script.contains("-replace '[\\r\\n]', ''"));
        assert!(script.starts_with("try {")); // one guarded block: a failure exits 1
        let lower = script.to_ascii_lowercase();
        assert!(!lower.contains("token") && !lower.contains("ticket"));
        assert!(!script.contains('\r'));
        // an IPv6 address is bracketed, and a quote in a host can never close the string
        assert!(
            health_script("fd00::1", 8600).contains("'https://' + '[fd00::1]' + ':8600/gw/health'")
        );
        assert!(health_script("a'b", 1).contains("'a''b'"));
    }

    #[test]
    fn health_output_is_parsed_strictly() {
        let body = "{\"ok\": true, \"tts_ready\": true, \"asr_ready\": false}";
        assert_eq!(
            parse_health(&format!(
                "noise\r\nSFOPEN-HEALTH-STATUS 200\r\nSFOPEN-HEALTH-BODY {body}\r\n"
            )),
            Some((200, body.to_string()))
        );
        assert_eq!(
            parse_health("SFOPEN-HEALTH-STATUS 503\nSFOPEN-HEALTH-BODY \n"),
            Some((503, String::new()))
        );
        assert_eq!(
            parse_health("SFOPEN-HEALTH-STATUS 503\nSFOPEN-HEALTH-BODY\n"),
            Some((503, String::new()))
        );
        assert_eq!(parse_health("SFOPEN-HEALTH-BODY {}\n"), None); // no status
        assert_eq!(parse_health("SFOPEN-HEALTH-STATUS 200\n"), None); // no body
        assert_eq!(parse_health(""), None);
        assert_eq!(
            parse_health("SFOPEN-HEALTH-STATUS OK\nSFOPEN-HEALTH-BODY {}\n"),
            None
        );
        assert_eq!(
            parse_health("SFOPEN-HEALTH-STATUS 99999\nSFOPEN-HEALTH-BODY {}\n"),
            None
        );
    }

    #[test]
    fn json_flag_reads_only_a_whole_top_level_true_or_false() {
        let body = "{\"ok\": true, \"service\": \"sprintforge-gateway\", \"tts_ready\": true, \"asr_ready\":false,\"voice\":\"am_michael\"}";
        assert_eq!(json_flag(body, "tts_ready"), Some(true));
        assert_eq!(json_flag(body, "asr_ready"), Some(false));
        assert_eq!(json_flag(body, "ok"), Some(true));
        assert_eq!(json_flag(body, "missing"), None);
        assert_eq!(json_flag(body, "voice"), None); // not a boolean
        assert_eq!(
            json_flag("{ \"tts_ready\"  :\n\t true }", "tts_ready"),
            Some(true)
        ); // extra whitespace
        assert_eq!(json_flag("{\"tts_ready\":true}", "tts_ready"), Some(true));
        // a name that only ends with the key is another member
        assert_eq!(json_flag("{\"x_tts_ready\": true}", "tts_ready"), None);
        assert_eq!(
            json_flag("{\"x_tts_ready\": true, \"tts_ready\": false}", "tts_ready"),
            Some(false)
        );
        assert_eq!(json_flag("{\"tts_ready_x\": true}", "tts_ready"), None);
        // values that are not the literals true or false
        for value in [
            "1",
            "\"true\"",
            "null",
            "truthy",
            "falsey",
            "True",
            "[true]",
            "{\"a\": true}",
        ] {
            assert_eq!(
                json_flag(&format!("{{\"tts_ready\": {value}}}"), "tts_ready"),
                None,
                "{value}"
            );
        }
        // the same text inside a string value, or inside a nested object or list, never counts
        assert_eq!(
            json_flag("{\"note\": \"\\\"tts_ready\\\": true\"}", "tts_ready"),
            None
        );
        assert_eq!(
            json_flag(
                "{\"note\": \"tts_ready\", \"asr_ready\": true}",
                "tts_ready"
            ),
            None
        );
        assert_eq!(
            json_flag(
                "{\"assist\": {\"tts_ready\": true}, \"tts_ready\": false}",
                "tts_ready"
            ),
            Some(false)
        );
        assert_eq!(
            json_flag("{\"assist\": [{\"tts_ready\": true}]}", "tts_ready"),
            None
        );
        // not JSON at all
        assert_eq!(json_flag("", "tts_ready"), None);
        assert_eq!(json_flag("<html>502 Bad Gateway</html>", "tts_ready"), None);
        assert_eq!(json_flag("{\"tts_ready", "tts_ready"), None);
        assert_eq!(json_flag("\"tts_ready\": true", "tts_ready"), None); // not inside an object
    }

    #[test]
    fn flag_lines_say_ready_starting_or_not_reported() {
        let body = "{\"tts_ready\": true, \"asr_ready\": false}";
        assert_eq!(
            flag_line(body, "tts_ready", "the examiner voice"),
            (true, "PASS the examiner voice is ready".into())
        );
        assert_eq!(
            flag_line(body, "asr_ready", "speech recognition"),
            (false, "FAIL speech recognition is still starting".into())
        );
        assert_eq!(
            flag_line("{}", "tts_ready", "the examiner voice"),
            (false, "FAIL the examiner voice is not reported".into())
        );
        // the keys are the ones the gateway's health handler sends
        let gateway = std::fs::read_to_string(
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../controller/gateway.py"),
        )
        .unwrap();
        for (key, what) in HEALTH_FLAGS {
            assert!(
                gateway.contains(&format!("\"{key}\": self.gateway.")),
                "{key}"
            );
            assert!(line_is_safe(&flag_line(body, key, what).1));
        }
    }
}
