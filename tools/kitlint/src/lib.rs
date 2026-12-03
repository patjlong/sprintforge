//! kitlint: read a finished SprintForge release kit folder and fail early, on the laptop, for the mistakes that
//! are otherwise found only on the Pi at install time. std only. It reads; it never writes and never prints the
//! contents of a file. README.md in this folder lists the checks and how each was calibrated.
//!
//! A kit folder (built outside git) holds the app archive `sprintforge-<version>.tar`, `SHA256SUMS`, and the
//! runner files `first-run.py` and `field-test.py`, which carry hardcoded schema numbers. A kit may also hold
//! `field-probe.py`, which carries its own RELEASE and a PINS table of SHA-256 values for files in the archive.

use std::io::Read;
use std::path::Path;

// ------------------------------------------------------------------------------------------- SHA-256 (FIPS 180-4)
const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// SHA-256 fed in pieces, so a large file is hashed while it is read in chunks.
pub struct Sha256 {
    state: [u32; 8],
    block: [u8; 64],
    filled: usize,
    length: u64,
}

impl Default for Sha256 {
    fn default() -> Self {
        Sha256::new()
    }
}

impl Sha256 {
    pub fn new() -> Sha256 {
        Sha256 {
            state: [
                0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
                0x5be0cd19,
            ],
            block: [0; 64],
            filled: 0,
            length: 0,
        }
    }

    fn compress(&mut self, block: &[u8; 64]) {
        let mut w = [0u32; 64];
        for (i, word) in block.chunks_exact(4).enumerate() {
            w[i] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = self.state;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ (!e & g);
            let t1 = h
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            h = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (slot, value) in self.state.iter_mut().zip([a, b, c, d, e, f, g, h]) {
            *slot = slot.wrapping_add(value);
        }
    }

    pub fn update(&mut self, mut data: &[u8]) {
        self.length = self.length.wrapping_add(data.len() as u64);
        if self.filled > 0 {
            let take = (64 - self.filled).min(data.len());
            self.block[self.filled..self.filled + take].copy_from_slice(&data[..take]);
            self.filled += take;
            data = &data[take..];
            if self.filled < 64 {
                return;
            }
            let block = self.block;
            self.compress(&block);
            self.filled = 0;
        }
        let mut chunks = data.chunks_exact(64);
        for chunk in &mut chunks {
            let mut block = [0u8; 64];
            block.copy_from_slice(chunk);
            self.compress(&block);
        }
        let rest = chunks.remainder();
        self.block[..rest.len()].copy_from_slice(rest);
        self.filled = rest.len();
    }

    pub fn finish(mut self) -> [u8; 32] {
        let bits = self.length.wrapping_mul(8);
        let mut tail = [0u8; 72];
        tail[0] = 0x80;
        // pad to 56 bytes modulo 64, then the length in bits as 8 big-endian bytes
        let pad = if self.filled < 56 {
            56 - self.filled
        } else {
            120 - self.filled
        };
        tail[pad..pad + 8].copy_from_slice(&bits.to_be_bytes());
        let length = self.length;
        self.update(&tail[..pad + 8]);
        self.length = length;
        let mut out = [0u8; 32];
        for (chunk, word) in out.chunks_exact_mut(4).zip(self.state) {
            chunk.copy_from_slice(&word.to_be_bytes());
        }
        out
    }
}

pub fn sha256(bytes: &[u8]) -> [u8; 32] {
    let mut hash = Sha256::new();
    hash.update(bytes);
    hash.finish()
}

/// Lower-case hex.
pub fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        out.push(DIGITS[(byte >> 4) as usize] as char);
        out.push(DIGITS[(byte & 15) as usize] as char);
    }
    out
}

/// Read a whole file in 64 KiB chunks, hashing as it goes. Returns the bytes and their SHA-256 in hex.
pub fn read_and_hash(path: &Path) -> std::io::Result<(Vec<u8>, String)> {
    let mut file = std::fs::File::open(path)?;
    let mut bytes = Vec::new();
    let mut hash = Sha256::new();
    let mut chunk = vec![0u8; 64 * 1024];
    loop {
        let n = file.read(&mut chunk)?;
        if n == 0 {
            break;
        }
        hash.update(&chunk[..n]);
        bytes.extend_from_slice(&chunk[..n]);
    }
    Ok((bytes, hex(&hash.finish())))
}

// ------------------------------------------------------------------------------------------- tar
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    File,
    Directory,
    /// Any other entry (a link, a device): its type flag byte.
    Other(u8),
}

/// One entry of a tar archive. `offset` is where its data starts in the archive bytes.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Entry {
    pub path: String,
    pub mode: u32,
    pub kind: Kind,
    pub size: u64,
    pub offset: usize,
}

const BLOCK: usize = 512;

fn text(field: &[u8]) -> String {
    let end = field.iter().position(|b| *b == 0).unwrap_or(field.len());
    String::from_utf8_lossy(&field[..end]).into_owned()
}

/// A number field of a tar header: octal digits padded with spaces or NULs, or (GNU) base 256 when the first
/// byte has its top bit set.
fn number(field: &[u8], at: usize) -> Result<u64, String> {
    if field.first().is_some_and(|b| b & 0x80 != 0) {
        let mut value: u64 = 0;
        for (i, byte) in field.iter().enumerate() {
            let byte = if i == 0 { byte & 0x7f } else { *byte };
            value = value
                .checked_mul(256)
                .and_then(|v| v.checked_add(byte as u64))
                .ok_or(format!("a number in the header at byte {at} is too large"))?;
        }
        return Ok(value);
    }
    let mut value: u64 = 0;
    let mut seen = false;
    for byte in field {
        match byte {
            b'0'..=b'7' => {
                seen = true;
                value = value
                    .checked_mul(8)
                    .and_then(|v| v.checked_add((byte - b'0') as u64))
                    .ok_or(format!("a number in the header at byte {at} is too large"))?;
            }
            b' ' | 0 if !seen => {}
            b' ' | 0 => break,
            _ => {
                return Err(format!(
                    "the header at byte {at} holds a number that is not octal"
                ))
            }
        }
    }
    Ok(value)
}

/// The `path=` record of a pax extended header, when it has one. Records are "<length> <key>=<value>\n".
fn pax_path(data: &[u8]) -> Option<String> {
    let mut rest = data;
    while !rest.is_empty() {
        let space = rest.iter().position(|b| *b == b' ')?;
        let length: usize = std::str::from_utf8(&rest[..space]).ok()?.parse().ok()?;
        if length <= space + 1 || length > rest.len() {
            return None;
        }
        let record = &rest[space + 1..length];
        let record = record.strip_suffix(b"\n").unwrap_or(record);
        if let Some(value) = record.strip_prefix(b"path=") {
            return Some(String::from_utf8_lossy(value).into_owned());
        }
        rest = &rest[length..];
    }
    None
}

/// Every entry of a tar archive held in memory: ustar headers with their checksum verified, name and prefix
/// joined, pax extended headers (`x`: its path applies to the next entry; `g`: skipped) and GNU long names (`L`).
/// Stops at the two empty blocks that end an archive. An archive that ends before them is an error.
pub fn read_tar(bytes: &[u8]) -> Result<Vec<Entry>, String> {
    let mut entries = Vec::new();
    let mut offset = 0usize;
    let mut long_path: Option<String> = None;
    loop {
        let Some(header) = bytes.get(offset..offset + BLOCK) else {
            return Err(format!(
                "the archive ends at byte {} without its end marker (truncated)",
                bytes.len()
            ));
        };
        if header.iter().all(|b| *b == 0) {
            return match bytes.get(offset + BLOCK..offset + 2 * BLOCK) {
                Some(next) if next.iter().all(|b| *b == 0) => Ok(entries),
                _ => Err(format!(
                    "the archive ends at byte {} after half an end marker (truncated)",
                    bytes.len()
                )),
            };
        }
        let stored = number(&header[148..156], offset)?;
        let computed: u64 = header
            .iter()
            .enumerate()
            .map(|(i, b)| {
                if (148..156).contains(&i) {
                    32u64
                } else {
                    *b as u64
                }
            })
            .sum();
        if stored != computed {
            return Err(format!("the header at byte {offset} fails its checksum"));
        }
        let size = number(&header[124..136], offset)?;
        let mode = number(&header[100..108], offset)? as u32;
        let flag = header[156];
        let data = offset + BLOCK;
        let padded = usize::try_from(size)
            .ok()
            .and_then(|s| s.checked_add(BLOCK - 1))
            .map(|s| s / BLOCK * BLOCK)
            .ok_or(format!("the entry at byte {offset} is too large"))?;
        if data + padded > bytes.len() {
            return Err(format!(
                "the entry at byte {offset} runs past the end of the archive (truncated)"
            ));
        }
        let content = &bytes[data..data + size as usize];
        match flag {
            b'x' => long_path = pax_path(content).or(long_path),
            b'g' | b'K' => {}
            b'L' => long_path = Some(text(content)),
            _ => {
                let name = text(&header[0..100]);
                let prefix = if &header[257..262] == b"ustar" {
                    text(&header[345..500])
                } else {
                    String::new()
                };
                let joined = if prefix.is_empty() {
                    name
                } else {
                    format!("{prefix}/{name}")
                };
                entries.push(Entry {
                    path: long_path.take().unwrap_or(joined),
                    mode,
                    kind: match flag {
                        b'0' | 0 => Kind::File,
                        b'5' => Kind::Directory,
                        other => Kind::Other(other),
                    },
                    size,
                    offset: data,
                });
            }
        }
        offset = data + padded;
    }
}

/// Test helpers: build archive bytes. kitlint itself never writes a file; these only return bytes.
#[doc(hidden)]
pub mod build {
    /// One ustar header block plus the padded data. `flag` is the type flag byte (b'0' file, b'5' directory, ...).
    pub fn entry(path: &str, mode: u32, flag: u8, data: &[u8]) -> Vec<u8> {
        let mut header = [0u8; 512];
        let bytes = path.as_bytes();
        assert!(
            bytes.len() <= 100,
            "use pax_entry or gnu_long_entry for a long path"
        );
        header[..bytes.len()].copy_from_slice(bytes);
        header[100..108].copy_from_slice(format!("{mode:07o}\0").as_bytes());
        header[108..116].copy_from_slice(b"0000000\0");
        header[116..124].copy_from_slice(b"0000000\0");
        header[124..136].copy_from_slice(format!("{:011o}\0", data.len()).as_bytes());
        header[136..148].copy_from_slice(b"00000000000\0");
        header[148..156].copy_from_slice(b"        ");
        header[156] = flag;
        header[257..263].copy_from_slice(b"ustar\0");
        header[263..265].copy_from_slice(b"00");
        let sum: u32 = header.iter().map(|b| *b as u32).sum();
        header[148..156].copy_from_slice(format!("{sum:06o}\0 ").as_bytes());
        let mut out = header.to_vec();
        out.extend_from_slice(data);
        out.resize(512 + data.len().div_ceil(512) * 512, 0);
        out
    }

    pub fn file(path: &str, mode: u32, data: &[u8]) -> Vec<u8> {
        entry(path, mode, b'0', data)
    }

    /// A pax extended header carrying `path`, then the entry itself under a short stand-in name.
    pub fn pax_entry(path: &str, mode: u32, data: &[u8]) -> Vec<u8> {
        let body = format!(" path={path}\n");
        let mut length = body.len() + 1;
        while format!("{length}{body}").len() != length {
            length = format!("{length}{body}").len();
        }
        let mut out = entry(
            "PaxHeader/long",
            0o644,
            b'x',
            format!("{length}{body}").as_bytes(),
        );
        out.extend(entry("long-name-stand-in", mode, b'0', data));
        out
    }

    /// A GNU long name entry (`L`), then the entry itself under a short stand-in name.
    pub fn gnu_long_entry(path: &str, mode: u32, data: &[u8]) -> Vec<u8> {
        let mut name = path.as_bytes().to_vec();
        name.push(0);
        let mut out = entry("././@LongLink", 0o644, b'L', &name);
        out.extend(entry("long-name-stand-in", mode, b'0', data));
        out
    }

    /// The two empty blocks that end an archive.
    pub fn end() -> Vec<u8> {
        vec![0u8; 1024]
    }
}

// ------------------------------------------------------------------------------------------- the checks
/// One line of the report.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Check {
    pub name: &'static str,
    pub ok: bool,
    /// Why it failed (file names, entry paths and numbers only, never the contents of a file). Empty on a pass.
    pub detail: String,
}

fn pass(name: &'static str) -> Check {
    Check {
        name,
        ok: true,
        detail: String::new(),
    }
}

fn fail(name: &'static str, detail: impl Into<String>) -> Check {
    Check {
        name,
        ok: false,
        detail: detail.into(),
    }
}

/// At most three names, then how many more: a failure line stays one line.
fn some(names: &[String]) -> String {
    let shown: Vec<&str> = names.iter().take(3).map(String::as_str).collect();
    if names.len() > 3 {
        format!("{} and {} more", shown.join(", "), names.len() - 3)
    } else {
        shown.join(", ")
    }
}

/// The version in an app archive's file name, `sprintforge-<YYYY.MM.DD-N>.tar`, or None for any other name.
pub fn archive_version(file_name: &str) -> Option<&str> {
    let version = file_name
        .strip_prefix("sprintforge-")?
        .strip_suffix(".tar")?;
    let (date, build) = version.split_once('-')?;
    let parts: Vec<&str> = date.split('.').collect();
    let digits = |text: &str, n: usize| text.len() == n && text.bytes().all(|b| b.is_ascii_digit());
    let ok = parts.len() == 3
        && digits(parts[0], 4)
        && digits(parts[1], 2)
        && digits(parts[2], 2)
        && !build.is_empty()
        && build.len() <= 6
        && build.bytes().all(|b| b.is_ascii_digit());
    ok.then_some(version)
}

/// A path that stays inside the folder it is joined to: relative, no `..`, no drive, no backslash tricks.
fn stays_inside(path: &str) -> bool {
    !path.is_empty()
        && !path.starts_with('/')
        && !path.starts_with('\\')
        && !path.contains(':')
        && !path.split(['/', '\\']).any(|part| part == "..")
}

/// K1: every line of SHA256SUMS names a file in the kit folder whose SHA-256 matches.
pub fn check_sums(kit: &Path) -> Check {
    const NAME: &str = "sums";
    let Ok(listing) = std::fs::read_to_string(kit.join("SHA256SUMS")) else {
        return fail(NAME, "SHA256SUMS is missing or unreadable");
    };
    let mut problems = Vec::new();
    let mut lines = 0;
    for line in listing.lines().filter(|l| !l.trim().is_empty()) {
        lines += 1;
        let parsed = line.split_once("  ").or_else(|| line.split_once(" *"));
        let Some((sum, name)) = parsed else {
            problems.push(format!("line {lines} is not '<sha256>  <name>'"));
            continue;
        };
        let name = name.trim();
        if sum.len() != 64 || !sum.bytes().all(|b| b.is_ascii_hexdigit()) || !stays_inside(name) {
            problems.push(format!("line {lines} is not '<sha256>  <name>'"));
            continue;
        }
        match read_and_hash(&kit.join(name)) {
            Err(_) => problems.push(format!("{name} is missing")),
            Ok((_, actual)) if !actual.eq_ignore_ascii_case(sum) => {
                problems.push(format!("{name} does not match its sum"))
            }
            Ok(_) => {}
        }
    }
    if lines == 0 {
        return fail(NAME, "SHA256SUMS lists no file");
    }
    if problems.is_empty() {
        pass(NAME)
    } else {
        fail(NAME, some(&problems))
    }
}

/// K2: exactly one file named sprintforge-<YYYY.MM.DD-N>.tar. Returns its file name on a pass.
pub fn check_archive(kit: &Path) -> (Check, Option<String>) {
    const NAME: &str = "archive";
    let Ok(listing) = std::fs::read_dir(kit) else {
        return (fail(NAME, "the kit folder cannot be read"), None);
    };
    let mut found: Vec<String> = listing
        .flatten()
        .filter(|e| e.path().is_file())
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .filter(|name| archive_version(name).is_some())
        .collect();
    found.sort();
    match found.len() {
        1 => (pass(NAME), found.pop()),
        0 => (
            fail(NAME, "no sprintforge-<YYYY.MM.DD-N>.tar in the kit folder"),
            None,
        ),
        n => (
            fail(
                NAME,
                format!("{n} app archives, expected one: {}", some(&found)),
            ),
            None,
        ),
    }
}

/// K4: no entry leaves the folder it is unpacked into, and no database, bytecode, git or node_modules entry.
pub fn check_hygiene(entries: &[Entry]) -> Check {
    const NAME: &str = "hygiene";
    let mut problems = Vec::new();
    for entry in entries {
        let path = entry.path.as_str();
        let lower = path.to_ascii_lowercase();
        let parts: Vec<&str> = path.split('/').collect();
        if !stays_inside(path) {
            problems.push(format!("{path} (leaves the folder)"));
        } else if [".db", ".sqlite", ".sqlite3", ".pyc"]
            .iter()
            .any(|end| lower.ends_with(end))
        {
            problems.push(format!("{path} (a database or bytecode file)"));
        } else if parts
            .iter()
            .any(|part| ["__pycache__", ".git", "node_modules"].contains(part))
        {
            problems.push(format!(
                "{path} (a folder that does not belong in a release)"
            ));
        }
    }
    if problems.is_empty() {
        pass(NAME)
    } else {
        fail(NAME, some(&problems))
    }
}

/// The migration number of an entry `db/migrations/NNN_name.sql` (at the top of the archive or under any folder).
pub fn migration_number(path: &str) -> Option<u32> {
    let rest = match path.strip_prefix("db/migrations/") {
        Some(rest) => rest,
        None => path.split_once("/db/migrations/")?.1,
    };
    if rest.contains('/') || !rest.ends_with(".sql") || rest.len() < 9 {
        return None;
    }
    let (digits, tail) = rest.split_at(3);
    if !digits.bytes().all(|b| b.is_ascii_digit()) || !tail.starts_with('_') {
        return None;
    }
    digits.parse().ok()
}

/// K5: the migration files are numbered 001 to N with no gap and no repeat. Returns N on a pass.
pub fn check_migrations(entries: &[Entry]) -> (Check, Option<u32>) {
    const NAME: &str = "migrations";
    let mut numbers: Vec<u32> = entries
        .iter()
        .filter(|e| e.kind == Kind::File)
        .filter_map(|e| migration_number(&e.path))
        .collect();
    numbers.sort_unstable();
    if numbers.is_empty() {
        return (
            fail(NAME, "the archive holds no db/migrations/NNN_name.sql"),
            None,
        );
    }
    let expected: Vec<u32> = (1..=numbers.len() as u32).collect();
    if numbers == expected {
        (pass(NAME), Some(numbers.len() as u32))
    } else {
        let shown: Vec<String> = numbers.iter().map(|n| format!("{n:03}")).collect();
        (
            fail(
                NAME,
                format!(
                    "numbered {}, expected 001 to {:03} with no gap",
                    shown.join(" "),
                    numbers.len()
                ),
            ),
            None,
        )
    }
}

/// How many CREATE TABLE statements the migration files hold (SQL `--` comments left out).
pub fn count_tables(bytes: &[u8], entries: &[Entry]) -> usize {
    let mut count = 0;
    for entry in entries
        .iter()
        .filter(|e| e.kind == Kind::File && migration_number(&e.path).is_some())
    {
        let sql = String::from_utf8_lossy(&bytes[entry.offset..entry.offset + entry.size as usize]);
        for line in sql.lines() {
            let code = line.split("--").next().unwrap_or("").to_ascii_uppercase();
            let words: Vec<&str> = code.split_whitespace().collect();
            count += words
                .windows(2)
                .filter(|w| w[0] == "CREATE" && w[1] == "TABLE")
                .count();
        }
    }
    count
}

/// "1, 2, ..., n"
fn one_to(n: u32) -> String {
    (1..=n)
        .map(|i| i.to_string())
        .collect::<Vec<_>>()
        .join(", ")
}

/// The schema literals the runner files must hold for N migrations: (file, what it is, the exact text).
/// The forms are those of the 2026.11.10-4 kit (first-run.py lines 39, 66, 134 and 284, field-test.py line 49).
pub fn schema_literals(n: u32) -> Vec<(&'static str, &'static str, String)> {
    vec![
        (
            "first-run.py",
            "the list a fresh migrate returns",
            format!("db.migrate(sample) == [{}]", one_to(n)),
        ),
        (
            "first-run.py",
            "the schema version in the rehearsal result",
            format!("\"schema_version\": {n},"),
        ),
        (
            "first-run.py",
            "the versions an existing database may have",
            format!("version not in ({})", one_to(n)),
        ),
        (
            "first-run.py",
            "the version the installed database must have",
            format!("PRAGMA user_version\").fetchone()[0] == {n}"),
        ),
        (
            "field-test.py",
            "the schema version the field test expects",
            format!("f.get('schema_version')=={n}"),
        ),
    ]
}

/// True when `body` holds `literal` and the character after it is not another digit ("== 4" is not "== 41").
pub fn holds(body: &str, literal: &str) -> bool {
    body.match_indices(literal).any(|(at, _)| {
        !body[at + literal.len()..]
            .chars()
            .next()
            .is_some_and(|c| c.is_ascii_digit())
    })
}

/// The number after `assert len(counts) == ` in first-run.py (line 45 of the 2026.11.10-4 kit): the table count.
pub fn table_count_literal(first_run: &str) -> Option<usize> {
    let rest = first_run.split_once("assert len(counts) == ")?.1;
    let digits: String = rest.chars().take_while(char::is_ascii_digit).collect();
    digits.parse().ok()
}

/// K6: first-run.py and field-test.py agree with the N migrations in the archive, and the table count literal
/// equals the number of CREATE TABLE statements in those migrations. field-probe.py is checked when it is there.
pub fn check_schema_literals(kit: &Path, n: u32, tables: usize) -> Check {
    const NAME: &str = "schema-literals";
    let read = |name: &str| std::fs::read_to_string(kit.join(name)).ok();
    let mut problems = Vec::new();
    let mut texts: Vec<(&str, Option<String>)> = Vec::new();
    for name in ["first-run.py", "field-test.py"] {
        let found = read(name);
        if found.is_none() {
            problems.push(format!("{name} is missing"));
        }
        texts.push((name, found));
    }
    for (file, what, literal) in schema_literals(n) {
        if let Some((_, Some(body))) = texts.iter().find(|(name, _)| *name == file) {
            if !holds(body, &literal) {
                problems.push(format!(
                    "{file}: {what} is not {literal} ({n} migrations in the archive)"
                ));
            }
        }
    }
    if let Some((_, Some(body))) = texts.first() {
        match table_count_literal(body) {
            None => problems.push("first-run.py: the table count (assert len(counts) == N) was not found".into()),
            Some(count) if count != tables => problems.push(format!(
                "first-run.py: the table count is {count}, the migrations in the archive create {tables}"
            )),
            Some(_) => {}
        }
    }
    if let Some(probe) = read("field-probe.py") {
        let literal = format!("PRAGMA user_version').fetchone()==({n},)");
        if probe.contains("PRAGMA user_version').fetchone()==(") && !probe.contains(&literal) {
            problems.push(format!(
                "field-probe.py: the schema version it accepts is not {n}"
            ));
        }
    }
    if problems.is_empty() {
        pass(NAME)
    } else {
        fail(NAME, some(&problems))
    }
}

/// K7: the runner files name this archive: ARCHIVE, RELEASE and the SHA256 pin in first-run.py, RELEASE and
/// RELEASE_ID (the first 12 hex of the archive's SHA-256) in field-test.py.
pub fn check_version(kit: &Path, archive: &str, archive_sha256: &str) -> Check {
    const NAME: &str = "version";
    let Some(version) = archive_version(archive) else {
        return fail(NAME, "the archive name holds no version");
    };
    let mut problems = Vec::new();
    let wanted: [(&str, &str, String); 5] = [
        (
            "first-run.py",
            "ARCHIVE",
            format!("ARCHIVE = \"{archive}\""),
        ),
        (
            "first-run.py",
            "RELEASE",
            format!("RELEASE = \"{version}\""),
        ),
        (
            "first-run.py",
            "the SHA256 pin",
            format!("SHA256 = \"{archive_sha256}\""),
        ),
        ("field-test.py", "RELEASE", format!("RELEASE='{version}'")),
        (
            "field-test.py",
            "RELEASE_ID",
            format!(
                "RELEASE_ID='{}'",
                &archive_sha256[..12.min(archive_sha256.len())]
            ),
        ),
    ];
    for name in ["first-run.py", "field-test.py"] {
        match std::fs::read_to_string(kit.join(name)) {
            Err(_) => problems.push(format!("{name} is missing")),
            Ok(body) => {
                for (_, what, literal) in wanted.iter().filter(|(file, _, _)| *file == name) {
                    if !body.contains(literal.as_str()) {
                        problems.push(format!("{name}: {what} does not name {archive}"));
                    }
                }
            }
        }
    }
    if problems.is_empty() {
        pass(NAME)
    } else {
        fail(NAME, some(&problems))
    }
}

/// K8: every *.sh in the archive can be run (an execute bit in its mode).
pub fn check_scripts(entries: &[Entry]) -> Check {
    const NAME: &str = "scripts";
    let problems: Vec<String> = entries
        .iter()
        .filter(|e| e.kind == Kind::File && e.path.ends_with(".sh") && e.mode & 0o111 == 0)
        .map(|e| format!("{} (mode {:o})", e.path, e.mode & 0o7777))
        .collect();
    if problems.is_empty() {
        pass(NAME)
    } else {
        fail(NAME, format!("no execute bit: {}", some(&problems)))
    }
}

/// The value of `RELEASE = '<version>'` in field-probe.py (either quote), or None. `RELEASE_ID` is another name.
pub fn probe_release(probe: &str) -> Option<&str> {
    probe.lines().find_map(|line| {
        let rest = line
            .trim_start()
            .strip_prefix("RELEASE")?
            .trim_start()
            .strip_prefix('=')?
            .trim_start();
        let quote = rest.chars().next().filter(|c| *c == '\'' || *c == '"')?;
        rest[1..].split_once(quote).map(|(value, _)| value)
    })
}

/// The `'path': '<sha256>'` pairs of the `PINS = {...}` table in field-probe.py, in order, or None when the file
/// holds no such table. A key without a value comes back with an empty value.
pub fn probe_pins(probe: &str) -> Option<Vec<(String, String)>> {
    let body = probe.match_indices("PINS").find_map(|(at, _)| {
        let line_start = probe[..at].rfind('\n').map_or(0, |i| i + 1);
        if !probe[line_start..at].trim().is_empty() {
            return None;
        }
        let rest = probe[at + 4..]
            .trim_start()
            .strip_prefix('=')?
            .trim_start()
            .strip_prefix('{')?;
        rest.split_once('}').map(|(body, _)| body)
    })?;
    let mut quoted: Vec<String> = Vec::new();
    let mut rest = body;
    while let Some(at) = rest.find(['\'', '"']) {
        let quote = rest[at..].chars().next()?;
        let Some((value, after)) = rest[at + 1..].split_once(quote) else {
            break;
        };
        quoted.push(value.to_string());
        rest = after;
    }
    Some(
        quoted
            .chunks(2)
            .map(|pair| (pair[0].clone(), pair.get(1).cloned().unwrap_or_default()))
            .collect(),
    )
}

/// What is wrong with field-probe.py for this archive (file names, entry paths and versions only).
pub fn probe_problems(probe: &str, version: &str, bytes: &[u8], entries: &[Entry]) -> Vec<String> {
    let mut problems = Vec::new();
    match probe_release(probe) {
        None => problems.push("field-probe.py: RELEASE was not found".to_string()),
        Some(release) if release != version => problems.push(format!(
            "field-probe.py: RELEASE is {release}, the archive is {version}"
        )),
        Some(_) => {}
    }
    let Some(pins) = probe_pins(probe) else {
        problems.push("field-probe.py: the PINS table was not found".to_string());
        return problems;
    };
    if pins.is_empty() {
        problems.push("field-probe.py: the PINS table is empty".to_string());
    }
    let mut stale = Vec::new();
    let mut absent = Vec::new();
    for (path, pin) in &pins {
        if pin.len() != 64 || !pin.bytes().all(|b| b.is_ascii_hexdigit()) {
            problems.push(format!(
                "field-probe.py: the pin for {path} is not 64 hex digits"
            ));
            continue;
        }
        // the last entry of a path is the one an unpack leaves on disk
        let entry = entries.iter().rev().find(|e| {
            e.kind == Kind::File && e.path.strip_prefix("./").unwrap_or(&e.path) == path.as_str()
        });
        match entry {
            None => absent.push(path.clone()),
            Some(e) => {
                let data = &bytes[e.offset..e.offset + e.size as usize];
                if !hex(&sha256(data)).eq_ignore_ascii_case(pin) {
                    stale.push(path.clone());
                }
            }
        }
    }
    if !stale.is_empty() {
        problems.push(format!(
            "field-probe.py: {} of {} pins do not match the archive: {}",
            stale.len(),
            pins.len(),
            some(&stale)
        ));
    }
    if !absent.is_empty() {
        problems.push(format!(
            "field-probe.py: {} of {} pins name a file that is not in the archive: {}",
            absent.len(),
            pins.len(),
            some(&absent)
        ));
    }
    problems
}

/// K9, only when field-probe.py is in the kit (None when it is not): its RELEASE is the archive's version, and
/// every SHA-256 in its PINS table is the SHA-256 of that entry in the archive. The probe compares these values
/// on the class server (its checks active_release and served_frontend), so a table left over from an earlier
/// release fails there, after the trip.
pub fn check_probe_pins(
    kit: &Path,
    archive: &str,
    bytes: &[u8],
    entries: &[Entry],
) -> Option<Check> {
    const NAME: &str = "probe-pins";
    let path = kit.join("field-probe.py");
    if !path.is_file() {
        return None;
    }
    let Ok(probe) = std::fs::read_to_string(&path) else {
        return Some(fail(NAME, "field-probe.py cannot be read as text"));
    };
    let Some(version) = archive_version(archive) else {
        return Some(fail(NAME, "the archive name holds no version"));
    };
    let problems = probe_problems(&probe, version, bytes, entries);
    Some(if problems.is_empty() {
        pass(NAME)
    } else {
        fail(NAME, problems.join("; "))
    })
}

/// Run every check on a kit folder, in order K1 to K9 (K9, probe-pins, only when the kit holds field-probe.py).
/// A check that needs the archive fails with a short reason when the archive is missing or unreadable.
pub fn lint(kit: &Path) -> Vec<Check> {
    let mut report = vec![check_sums(kit)];
    let (archive_check, archive) = check_archive(kit);
    report.push(archive_check);
    let loaded = archive.as_ref().map(|name| {
        read_and_hash(&kit.join(name))
            .map_err(|e| format!("{name} cannot be read: {e}"))
            .and_then(|(bytes, sum)| read_tar(&bytes).map(|entries| (bytes, sum, entries)))
    });
    const NO_ARCHIVE: &str = "not checked: there is no readable archive";
    match (archive, loaded) {
        (Some(name), Some(Ok((bytes, sum, entries)))) => {
            report.push(pass("tar-readable"));
            report.push(check_hygiene(&entries));
            let (migrations, n) = check_migrations(&entries);
            report.push(migrations);
            report.push(match n {
                Some(n) => check_schema_literals(kit, n, count_tables(&bytes, &entries)),
                None => fail(
                    "schema-literals",
                    "not checked: the migrations are not 001 to N",
                ),
            });
            report.push(check_version(kit, &name, &sum));
            report.push(check_scripts(&entries));
            report.extend(check_probe_pins(kit, &name, &bytes, &entries));
        }
        (_, problem) => {
            let why = match problem {
                Some(Err(why)) => why,
                _ => NO_ARCHIVE.to_string(),
            };
            report.push(fail("tar-readable", why));
            for name in [
                "hygiene",
                "migrations",
                "schema-literals",
                "version",
                "scripts",
            ] {
                report.push(fail(name, NO_ARCHIVE));
            }
            if kit.join("field-probe.py").is_file() {
                report.push(fail("probe-pins", NO_ARCHIVE));
            }
        }
    }
    report
}

/// The lines kitlint prints for a report, and whether everything passed.
pub fn render(report: &[Check]) -> (Vec<String>, bool) {
    let mut lines: Vec<String> = report
        .iter()
        .map(|c| {
            if c.ok {
                format!("PASS {}", c.name)
            } else {
                format!("FAIL {}: {}", c.name, c.detail)
            }
        })
        .collect();
    let failed = report.iter().filter(|c| !c.ok).count();
    lines.push(if failed == 0 {
        "KITLINT PASS".to_string()
    } else {
        format!("KITLINT FAIL ({failed})")
    });
    (lines, failed == 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha256_matches_the_published_vectors() {
        assert_eq!(
            hex(&sha256(b"")),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            hex(&sha256(b"abc")),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn sha256_of_a_million_bytes_matches_python_hashlib() {
        // computed once with the gateway venv's Python: hashlib.sha256(bytes(i % 251 for i in range(1000000)))
        let data: Vec<u8> = (0..1_000_000u32).map(|i| (i % 251) as u8).collect();
        assert_eq!(
            hex(&sha256(&data)),
            "2c030d49ec131bfbbb446ad21e7a2f12cdb4f2f4f3fda3ac709dd2e68a4646c7"
        );
        // hashlib.sha256(b"a" * 1000000), also a published vector
        assert_eq!(
            hex(&sha256(&vec![b'a'; 1_000_000])),
            "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
        );
    }

    #[test]
    fn sha256_is_right_at_the_padding_boundaries_and_in_pieces() {
        // hashlib.sha256(b"b" * n) for n = 55, 56 and 64: the lengths where the padding changes shape
        for (n, expected) in [
            (
                55,
                "eb2c86e932179f4ba13fe8715a26124b77d6bad290b9b4c1cc140cf633300c19",
            ),
            (
                56,
                "a5fc6e203a4c2b657d0d153885932414b2ffc6a93f0f8bf8b3183315e5a7212c",
            ),
            (
                64,
                "a0fab1377f49a759b57f63318262ebe89fabfc990e8e93ceac2984561482b9d4",
            ),
        ] {
            assert_eq!(hex(&sha256(&vec![b'b'; n])), expected, "{n}");
        }
        // fed in uneven pieces, the result is the same as in one piece
        let data: Vec<u8> = (0..1_000_000u32).map(|i| (i % 251) as u8).collect();
        let mut hash = Sha256::new();
        let mut rest = &data[..];
        for step in [1usize, 63, 64, 65, 7, 1000, 4096].iter().cycle() {
            if rest.is_empty() {
                break;
            }
            let take = (*step).min(rest.len());
            hash.update(&rest[..take]);
            rest = &rest[take..];
        }
        assert_eq!(hex(&hash.finish()), hex(&sha256(&data)));
    }

    fn archive(parts: &[Vec<u8>]) -> Vec<u8> {
        let mut out: Vec<u8> = parts.concat();
        out.extend(build::end());
        out
    }

    #[test]
    fn tar_reads_a_plain_file_and_a_directory() {
        let bytes = archive(&[
            build::entry("db/", 0o755, b'5', b""),
            build::file(
                "db/migrations/001_init.sql",
                0o644,
                b"CREATE TABLE A (X INTEGER);\n",
            ),
            build::file("start.sh", 0o755, b"#!/bin/sh\n"),
        ]);
        let entries = read_tar(&bytes).unwrap();
        assert_eq!(entries.len(), 3);
        assert_eq!(
            (entries[0].path.as_str(), entries[0].kind, entries[0].mode),
            ("db/", Kind::Directory, 0o755)
        );
        assert_eq!(entries[1].path, "db/migrations/001_init.sql");
        assert_eq!(
            (entries[1].kind, entries[1].mode, entries[1].size),
            (Kind::File, 0o644, 28)
        );
        assert_eq!(
            &bytes[entries[1].offset..entries[1].offset + 28],
            b"CREATE TABLE A (X INTEGER);\n"
        );
        assert_eq!(
            (entries[2].path.as_str(), entries[2].mode),
            ("start.sh", 0o755)
        );
        // an old header with a NUL type flag is a file too, and other flags are reported as they are
        let old = archive(&[
            build::entry("old", 0o600, 0, b"x"),
            build::entry("link", 0o777, b'2', b""),
        ]);
        let entries = read_tar(&old).unwrap();
        assert_eq!(
            (entries[0].kind, entries[1].kind),
            (Kind::File, Kind::Other(b'2'))
        );
        assert!(read_tar(&build::end()).unwrap().is_empty());
    }

    #[test]
    fn tar_joins_the_ustar_prefix_and_applies_long_names() {
        let long = format!(
            "upstream/{}/a-very-long-file-name.py",
            "deep/".repeat(30).trim_end_matches('/')
        );
        assert!(long.len() > 100);
        let bytes = archive(&[
            build::pax_entry(&long, 0o644, b"pax"),
            build::file("after-pax.txt", 0o644, b"1"),
            build::gnu_long_entry(&long, 0o755, b"gnu"),
            build::file("after-gnu.txt", 0o644, b"2"),
            build::entry(
                "pax_global_header",
                0o644,
                b'g',
                b"30 comment=never a file name\n",
            ),
        ]);
        let entries = read_tar(&bytes).unwrap();
        let paths: Vec<&str> = entries.iter().map(|e| e.path.as_str()).collect();
        assert_eq!(
            paths,
            [
                long.as_str(),
                "after-pax.txt",
                long.as_str(),
                "after-gnu.txt"
            ]
        );
        assert_eq!((entries[0].size, entries[2].mode), (3, 0o755));
        // a ustar prefix field is joined in front of the name
        let mut split = build::file("name.py", 0o644, b"x");
        split[345..345 + 9].copy_from_slice(b"some/deep");
        split[148..156].copy_from_slice(b"        ");
        let sum: u32 = split[..512].iter().map(|b| *b as u32).sum();
        split[148..156].copy_from_slice(format!("{sum:06o}\0 ").as_bytes());
        assert_eq!(
            read_tar(&archive(&[split])).unwrap()[0].path,
            "some/deep/name.py"
        );
    }

    #[test]
    fn tar_refuses_a_bad_checksum_and_a_truncated_archive() {
        let good = archive(&[build::file("a.txt", 0o644, b"hello")]);
        assert!(read_tar(&good).is_ok());
        let mut corrupt = good.clone();
        corrupt[0] ^= 1; // one flipped bit in the name
        assert!(read_tar(&corrupt).unwrap_err().contains("checksum"));
        // cut inside the data, inside a header, after the entry with no end marker, and after half an end marker
        for cut in [512 + 100, 300, 1024, 1024 + 512] {
            let error = read_tar(&good[..cut]).unwrap_err();
            assert!(error.contains("truncated"), "{cut}: {error}");
        }
        assert!(read_tar(b"").unwrap_err().contains("truncated"));
        let mut bad_size = build::file("a.txt", 0o644, b"hello");
        bad_size[124] = b'9';
        assert!(read_tar(&archive(&[bad_size])).is_err());
    }

    #[test]
    fn archive_names_and_migration_names() {
        assert_eq!(
            archive_version("sprintforge-2026.11.10-4.tar"),
            Some("2026.11.10-4")
        );
        assert_eq!(
            archive_version("sprintforge-2026.11.10-12.tar"),
            Some("2026.11.10-12")
        );
        for bad in [
            "sprintforge-2026.11.10.tar",
            "sprintforge-26.11.10-4.tar",
            "sprintforge-2026.11.10-4.tar.gz",
            "courier-field.tar.gz",
            "sprintforge-2026.11.10-x.tar",
            "sprintforge-.tar",
        ] {
            assert_eq!(archive_version(bad), None, "{bad}");
        }
        assert_eq!(migration_number("db/migrations/001_init.sql"), Some(1));
        assert_eq!(
            migration_number("sprintforge/db/migrations/012_more.sql"),
            Some(12)
        );
        for bad in [
            "db/migrations/1_init.sql",
            "db/migrations/001init.sql",
            "db/migrations/001_init.txt",
            "db/migrations/sub/001_init.sql",
            "db/seed/sample.sql",
            "xdb/migrations/001_init.sql",
        ] {
            assert_eq!(migration_number(bad), None, "{bad}");
        }
    }

    #[test]
    fn hygiene_migrations_and_scripts_on_entries() {
        let entry = |path: &str, mode: u32| Entry {
            path: path.into(),
            mode,
            kind: Kind::File,
            size: 0,
            offset: 0,
        };
        let clean = vec![
            entry("controller/gateway.py", 0o644),
            entry("db/migrations/001_init.sql", 0o644),
            entry("db/migrations/002_more.sql", 0o644),
            entry("deploy/project/start.sh", 0o755),
        ];
        assert!(check_hygiene(&clean).ok && check_scripts(&clean).ok);
        assert_eq!(check_migrations(&clean), (pass("migrations"), Some(2)));
        for bad in [
            "/etc/passwd",
            "../outside.py",
            "a/../../b",
            "runtime/sprintforge.db",
            "x.sqlite",
            "x.SQLITE3",
            "controller/__pycache__/gateway.cpython-312.pyc",
            "controller/gateway.pyc",
            ".git/config",
            "upstream/web/node_modules/vue/index.js",
            "C:/Users/someone/file.py",
        ] {
            let check = check_hygiene(&[entry(bad, 0o644)]);
            assert!(!check.ok && check.detail.contains(bad), "{bad}");
        }
        // names that only look similar are fine
        for fine in [
            "docs/database/notes.md",
            "controller/db.py",
            "gitignore.txt",
            "upstream/web/node_modules.md",
        ] {
            assert!(check_hygiene(&[entry(fine, 0o644)]).ok, "{fine}");
        }
        let gap = vec![
            entry("db/migrations/001_a.sql", 0o644),
            entry("db/migrations/003_c.sql", 0o644),
        ];
        let (check, n) = check_migrations(&gap);
        assert!(
            !check.ok && n.is_none() && check.detail.contains("001 003"),
            "{check:?}"
        );
        assert!(!check_migrations(&[entry("controller/db.py", 0o644)]).0.ok);
        let repeat = vec![
            entry("db/migrations/001_a.sql", 0o644),
            entry("x/db/migrations/001_b.sql", 0o644),
        ];
        assert!(!check_migrations(&repeat).0.ok);
        let script = check_scripts(&[
            entry("deploy/project/start.sh", 0o644),
            entry("notes.sh.txt", 0o644),
        ]);
        assert_eq!(
            script.detail,
            "no execute bit: deploy/project/start.sh (mode 644)"
        );
    }

    #[test]
    fn schema_literals_follow_the_number_of_migrations() {
        let four: Vec<String> = schema_literals(4)
            .into_iter()
            .map(|(_, _, text)| text)
            .collect();
        assert_eq!(
            four,
            [
                "db.migrate(sample) == [1, 2, 3, 4]",
                "\"schema_version\": 4,",
                "version not in (1, 2, 3, 4)",
                "PRAGMA user_version\").fetchone()[0] == 4",
                "f.get('schema_version')==4",
            ]
        );
        assert_eq!(
            schema_literals(5)[0].2,
            "db.migrate(sample) == [1, 2, 3, 4, 5]"
        );
        assert_eq!(
            table_count_literal("    assert len(counts) == 22 and unseeded"),
            Some(22)
        );
        assert_eq!(table_count_literal("nothing here"), None);
        assert!(holds("x == 4 and y", "== 4") && holds("ends == 4", "== 4"));
        assert!(!holds("x == 41 and y", "== 4") && !holds("x == 5", "== 4"));
        assert!(holds("a == 41, b == 4)", "== 4"));
        let sql = b"-- CREATE TABLE in a comment\nCREATE TABLE A (X INTEGER);\ncreate  table if not exists B (Y TEXT); -- CREATE TABLE again\nCREATE VIEW V AS SELECT 1;\n";
        let bytes = archive(&[
            build::file("db/migrations/001_init.sql", 0o644, sql),
            build::file("other.sql", 0o644, b"CREATE TABLE Z (Q INTEGER);"),
        ]);
        let entries = read_tar(&bytes).unwrap();
        assert_eq!(count_tables(&bytes, &entries), 2);
    }

    #[test]
    fn the_probe_release_and_pins_are_read_from_its_text() {
        let a = "a".repeat(64);
        let b = "b".repeat(64);
        // the shape of the 2026.11.10-4 kit: one long PINS line, then RELEASE
        let probe = format!(
            "import hashlib\nPINS = {{'controller/edge.py': '{a}', 'dist/index.html': '{b}'}}\nRELEASE = '2026.11.10-4'\nRELEASE_ID='abc'\n"
        );
        assert_eq!(probe_release(&probe), Some("2026.11.10-4"));
        assert_eq!(
            probe_pins(&probe),
            Some(vec![
                ("controller/edge.py".to_string(), a.clone()),
                ("dist/index.html".to_string(), b.clone())
            ])
        );
        // double quotes, no spaces, a table over several lines, and a use of PINS that is not the table
        let other = format!(
            "x = len(PINS)\nRELEASE_ID=\"abc\"\nRELEASE=\"2026.11.10-6\"\n  PINS={{\n  \"a/b.py\":\n    \"{a}\",\n}}\n"
        );
        assert_eq!(probe_release(&other), Some("2026.11.10-6"));
        assert_eq!(
            probe_pins(&other),
            Some(vec![("a/b.py".to_string(), a.clone())])
        );
        assert_eq!(
            probe_release("RELEASE_ID='abc'\nif RELEASE == 'x': pass\n"),
            None
        );
        assert_eq!(probe_pins("for k,h in PINS.items(): pass\n"), None);
        assert_eq!(probe_pins("PINS = {}\n"), Some(vec![]));
        assert_eq!(
            probe_pins("PINS = {'only/a/key.py'}\n"),
            Some(vec![("only/a/key.py".to_string(), String::new())])
        );
    }

    #[test]
    fn probe_pins_are_compared_with_the_archive_entries() {
        let bytes = archive(&[
            build::file("controller/edge.py", 0o644, b"print('edge')\n"),
            build::file("./dist/index.html", 0o644, b"<!doctype html>"),
            build::entry("docs/", 0o755, b'5', b""),
        ]);
        let entries = read_tar(&bytes).unwrap();
        let edge = hex(&sha256(b"print('edge')\n"));
        let index = hex(&sha256(b"<!doctype html>"));
        let probe = |release: &str, edge_pin: &str, more: &str| {
            format!(
                "PINS = {{'controller/edge.py': '{edge_pin}', 'dist/index.html': '{index}'{more}}}\nRELEASE = '{release}'\n"
            )
        };
        let version = "2026.11.10-6";
        assert_eq!(
            probe_problems(&probe(version, &edge, ""), version, &bytes, &entries),
            Vec::<String>::new()
        );
        // a hash in upper case is the same hash
        assert!(probe_problems(
            &probe(version, &edge.to_uppercase(), ""),
            version,
            &bytes,
            &entries
        )
        .is_empty());
        // the table of the release before: one file changed, and RELEASE was not edited
        let stale = probe_problems(
            &probe("2026.11.10-4", &"0".repeat(64), ""),
            version,
            &bytes,
            &entries,
        );
        assert_eq!(
            stale,
            [
                "field-probe.py: RELEASE is 2026.11.10-4, the archive is 2026.11.10-6",
                "field-probe.py: 1 of 2 pins do not match the archive: controller/edge.py",
            ]
        );
        // a pinned file that the archive does not hold (a hashed asset name of an earlier build), and a folder
        let gone = format!(
            ", 'dist/assets/index-OLDNAME.js': '{}', 'docs/': '{}'",
            "1".repeat(64),
            "2".repeat(64)
        );
        assert_eq!(
            probe_problems(&probe(version, &edge, &gone), version, &bytes, &entries),
            ["field-probe.py: 2 of 4 pins name a file that is not in the archive: dist/assets/index-OLDNAME.js, docs/"]
        );
        assert_eq!(
            probe_problems(&probe(version, "abc", ""), version, &bytes, &entries),
            ["field-probe.py: the pin for controller/edge.py is not 64 hex digits"]
        );
        assert_eq!(
            probe_problems("print('reworded')\n", version, &bytes, &entries),
            [
                "field-probe.py: RELEASE was not found",
                "field-probe.py: the PINS table was not found"
            ]
        );
        assert_eq!(
            probe_problems(
                &format!("PINS = {{}}\nRELEASE = '{version}'\n"),
                version,
                &bytes,
                &entries
            ),
            ["field-probe.py: the PINS table is empty"]
        );
        // the last entry of a path is the one an unpack leaves: a pin of the first one is stale
        let twice = archive(&[
            build::file("controller/edge.py", 0o644, b"old"),
            build::file("controller/edge.py", 0o644, b"print('edge')\n"),
            build::file("dist/index.html", 0o644, b"<!doctype html>"),
        ]);
        let twice_entries = read_tar(&twice).unwrap();
        assert!(
            probe_problems(&probe(version, &edge, ""), version, &twice, &twice_entries).is_empty()
        );
        assert_eq!(
            probe_problems(
                &probe(version, &hex(&sha256(b"old")), ""),
                version,
                &twice,
                &twice_entries
            )
            .len(),
            1
        );
    }

    #[test]
    fn the_report_is_one_line_per_check_and_a_verdict() {
        let (lines, ok) = render(&[
            pass("sums"),
            fail("scripts", "no execute bit: start.sh (mode 644)"),
        ]);
        assert_eq!(
            lines,
            [
                "PASS sums",
                "FAIL scripts: no execute bit: start.sh (mode 644)",
                "KITLINT FAIL (1)"
            ]
        );
        assert!(!ok);
        assert_eq!(
            render(&[pass("sums")]),
            (
                vec!["PASS sums".to_string(), "KITLINT PASS".to_string()],
                true
            )
        );
        let many: Vec<String> = (1..=5).map(|i| format!("f{i}")).collect();
        assert_eq!(some(&many), "f1, f2, f3 and 2 more");
    }
}
