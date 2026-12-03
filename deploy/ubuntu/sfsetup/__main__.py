"""python3 -m sfsetup (setup.sh and the SSD wrapper), or python3 <dir>/sfsetup/__main__.py."""
import os
import sys

# Check before importing the potentially mixed installer package. The installed
# SSD copy has no updater journal; recovery applies only to the removable image.
_stick = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.exists(os.path.join(_stick, ".team-update.json")):
    print("SprintForge USB update is incomplete. Recover it on the teammate computer before installing.")
    sys.exit(1)

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sfsetup.flow import main
else:
    from .flow import main

if __name__ == "__main__":
    sys.exit(main())
