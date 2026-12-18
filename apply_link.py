"""Master Search - started by the "Apply now" button on a jobs page (mastersearch://apply/<candidate>).

Registered for this Windows user by setup_apply_link.ps1. The link goes straight to Python (no
batch file), so nothing in it can be read as a command. Only runs the apply for an active candidate.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")
if os.name == "nt":
    os.system("title Master Search - applying")

from jobhunter.__main__ import main  # noqa: E402

sys.argv = ["jobhunter", "apply-link", sys.argv[1] if len(sys.argv) > 1 else ""]
code = 1
try:
    code = main()
finally:
    done = "Finished. Refresh the jobs page to see what was applied." if code == 0 else "Nothing was applied."
    input(f"\n{done} Press Enter to close this window.")
sys.exit(code)
