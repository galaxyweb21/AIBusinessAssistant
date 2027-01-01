"""Run the tests the easy way (works the same on Windows, macOS and Linux).

    python run_tests.py            quick: everything except the browser tests (about 20 seconds)
    python run_tests.py full       everything, including the browser tests (about 4 minutes)
    python run_tests.py browser    only the browser tests
    python run_tests.py <anything else>   passed straight to "manage.py test" (a module, a class, -v 2 ...)

Run "full" before you deliver a change; "quick" is for every small edit while you work.
"""
import subprocess
import sys
from pathlib import Path

# The label pins discovery to the project's own tests, so an old "tests" folder left over from an earlier copy of the
# project (a very common result of copying new files over old ones) cannot break the run.
SUITE = "AIBusinessAssistant.tests"
MODES = {"quick": [SUITE, "--exclude-tag=browser"], "full": [SUITE], "browser": [SUITE, "--tag=browser"]}


def stale_tests_folder(root=None):
    """A "tests" folder next to manage.py is left over from an older copy of the project (the tests live in
    AIBusinessAssistant/tests); it makes a plain "manage.py test" fail with "module incorrectly imported"."""
    here = Path(root) if root else Path(__file__).resolve().parent
    old = here / "tests"
    return old if old.is_dir() else None


def main(argv):
    old = stale_tests_folder()
    if old:
        print(f"NOTE: found an old folder '{old}'. The project's tests are in AIBusinessAssistant/tests, so this one is a leftover "
              "from an earlier copy. If it is not yours, delete it (and any __pycache__ inside) so tests run cleanly.\n")
    mode = argv[0] if argv else "quick"
    extra = MODES.get(mode, argv)
    command = [sys.executable, "manage.py", "test", *extra]
    print("Running:", " ".join(command))
    return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
