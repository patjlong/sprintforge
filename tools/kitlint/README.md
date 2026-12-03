# kitlint

A small checker for a finished SprintForge release kit folder, run on the laptop before a Pi courier trip.
Written 2026-11-11. Rust, standard library only: no dependencies, so it builds offline and there is nothing
third-party to vet.

## Why

A release kit is built outside git. Next to the app archive it holds two runner files, `first-run.py` and
`field-test.py`, that carry hardcoded schema numbers (how many migrations there are, the schema version, the table
count). When the app gains a migration and those numbers are not edited by hand, the mismatch is found today only
on the Pi, at install time, on the class server. kitlint reads the finished kit folder and fails early.

The kit also holds `field-probe.py`, which carries its own `RELEASE` and a `PINS` table: the SHA-256 of about
twenty files inside the release (controller files, two migrations, `deploy/project` files and the built page's
files with their hashed names). On the class server its checks `active_release` and `served_frontend` compare
those values. Every release changes some of those files and every asset name, so a `field-probe.py` that was not
regenerated reports both checks as failed on the server, after the trip. `SHA256SUMS` and the kit's own
`check_kit_pins.py` cover `field-probe.py` as a file, not the table inside it. The `probe-pins` check does.

It runs beside the kit's own `check_kit_pins.py` and replaces nothing. It is not wired into the release script.
The server release does not need it: it is a laptop tool.

## Use

```text
kitlint <kit-folder>
```

One line per check, `PASS <name>` or `FAIL <name>: <detail>`, then `KITLINT PASS` or `KITLINT FAIL (n)`.
Exit code 0 when every check passes, 1 when a check fails, 2 for a usage error. It only reads: it never writes
into the kit and never prints the contents of a file (a detail holds file names, entry paths and numbers).

Build and test, from this folder:

```powershell
cargo test --offline
cargo build --release --offline
.\target\release\kitlint.exe C:\path\to\SprintForge-2026.11.10-4
```

## The checks

| Name | What must hold |
|---|---|
| `sums` | Every line of `SHA256SUMS` (`<64 hex>  <name>`) names a file in the kit folder whose SHA-256 matches |
| `archive` | Exactly one file is named `sprintforge-<YYYY.MM.DD-N>.tar` |
| `tar-readable` | The archive parses to its end marker: every header passes its checksum and no entry runs past the end |
| `hygiene` | No entry path is absolute or holds `..`; none ends in .db, .sqlite, .sqlite3 or .pyc; no path component is `__pycache__`, `.git` or `node_modules` |
| `migrations` | The entries `db/migrations/NNN_name.sql` are numbered 001 to N with no gap and no repeat |
| `schema-literals` | `first-run.py` and `field-test.py` agree with that N, and the table count in `first-run.py` equals the number of CREATE TABLE statements in the archive's migrations |
| `version` | `first-run.py` names this archive (ARCHIVE, RELEASE and the SHA256 pin) and `field-test.py` names it too (RELEASE, and RELEASE_ID as the first 12 hex of the archive's SHA-256) |
| `scripts` | Every `*.sh` entry in the archive has an execute bit in its mode |
| `probe-pins` | Only when the kit holds `field-probe.py`: its `RELEASE` is the archive's version, and every `'path': '<64 hex>'` pair of its `PINS` table names a file entry of the archive whose SHA-256 is that value. A pinned path that is not in the archive is reported by name |

When the archive is missing or unreadable, the checks that need it fail with "not checked". A kit without
`field-probe.py` gets no `probe-pins` line.

For a new release, `field-probe.py` must be regenerated: its `RELEASE` and its whole `PINS` table. Editing
`ARCHIVE`, `SHA256`, `RELEASE` and `RELEASE_ID` in the two runner files is not enough.

### The schema literals

The exact text forms were taken from the 2026.11.10-4 kit. For N migrations, the files must hold:

| File | Text (N = 4 shown) | Line in the 2026.11.10-4 kit |
|---|---|---|
| `first-run.py` | `db.migrate(sample) == [1, 2, 3, 4]` | 39 |
| `first-run.py` | `assert len(counts) == 22` (the table count, compared with the CREATE TABLE count) | 45 |
| `first-run.py` | `"schema_version": 4,` | 66 |
| `first-run.py` | `version not in (1, 2, 3, 4)` | 134 |
| `first-run.py` | `PRAGMA user_version").fetchone()[0] == 4` | 284 |
| `field-test.py` | `f.get('schema_version')==4` | 49 |

One more file is checked when it is in the kit, although it is not one of the six above: `field-probe.py` holds
`PRAGMA user_version').fetchone()==(4,)` (line 41 of the 2026.11.10-4 kit), and that number must be N as well.

If a runner file is reworded, kitlint reports the literal as missing. That is a false alarm about wording, but a
visible one: update the template in `src/lib.rs` (`schema_literals`) in the same change.

Not checked: the list of migration file names in `first-run.py` (`verify_app`, line 28 of the 2026.11.10-4 kit).
It names each file, so a new migration needs a seventh hand edit there that kitlint does not look for.

## Calibration

The rule was that the unmodified 2026.11.10-4 kit must pass every check. On 2026-11-11 it did, with no rule
narrowed:

```text
PASS sums
PASS archive
PASS tar-readable
PASS hygiene
PASS migrations
PASS schema-literals
PASS version
PASS scripts
PASS probe-pins
KITLINT PASS
```

- The table count sub-check is kept: the archive's four migration files hold 22 CREATE TABLE statements (19, 0, 1
  and 2), the number `first-run.py` asserts.
- The archive in that kit is a plain ustar archive of 290 regular files with no folder entries, no pax headers and
  no long names. The pax (`x`, `g`) and GNU long name (`L`) paths of the reader are covered by unit tests on
  synthetic archives only.
- `probe-pins` (added later on 2026-11-11): the `PINS` table of that kit's `field-probe.py` is one line (line 6)
  of 20 pairs, with `RELEASE = '2026.11.10-4'` on line 7. All 20 pinned paths are file entries of the archive and
  all 20 values match. The stale cases (one changed file, a `RELEASE` of the release before, a pinned asset name
  that the archive no longer holds) are covered on synthetic kits only: no kit for a later release existed.
- Also run on the older kits in the same outputs folder: 2026.11.10-3 passes. 2026.11.10-1 fails two checks
  because that kit has no `field-test.py`. 2026.11.10-2 fails `sums`: its `field-test.py` was changed after
  `SHA256SUMS` was written (confirmed with Python's hashlib). Nothing was done about either; they are old kits.

## Limits

- Built and tested on Windows only. No Linux or Pi build is claimed.
- A pax header's `size=` record is not applied (only `path=`). Python's tarfile writes one only for a file of
  8 GiB or more.
- The whole archive is read into memory (in 64 KiB chunks, hashed as it is read). The 2026.11.10-4 archive is
  about 20 MB.
- SHA-256 is implemented here (FIPS 180-4) and tested against the published vectors for the empty input and
  "abc", a million bytes compared with Python's hashlib, and the padding boundaries at 55, 56 and 64 bytes.
