"""SprintForge box setup (sfsetup). Stdlib only. Runs under whatever python3 the box has: Ubuntu 26.04's
3.13 or 3.14 (contract 10e), or 3.10 and 3.12 on older releases. Nothing removed since 3.11 is used
(no distutils, imp, pipes, cgi, asynchat, telnetlib, ...); a unit test checks every file.

Entry points:
  bash <stick>/setup.sh [options]           from the mounted stick (passes --stick)
  ~/sprintforge/tools/sfsetup resume        the SSD copy, after a reboot, a fix, or the box owner's root steps
  bash <stick>/setup.sh --collect           a diagnostic bundle for the laptop (diag.py; also sfctl collect)

Phases: PROBE, PLAN, INSTALL, VERIFY, LAUNCH. There is no staging copy: INSTALL verifies each payload
file on the stick and writes it once to its final place (80 GB quota per team). Every step is check /
apply / verify, so a re-run only does what is missing. The binding layout, ports and environment are
in deploy/ubuntu/CONTRACT.md (sections 2-4, 10, 10c, 10e and 10f).
"""

VERSION = "2026-10-20.1"
PHASES = ("probe", "plan", "install", "verify", "launch")
