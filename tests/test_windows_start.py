"""What tools/windows_start.py makes of a Windows start, and the manifest that decides it.

The starts themselves need Windows and a built executable, which the build workflow has.
"""

import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import windows_start  # noqa: E402  pylint: disable=wrong-import-position

WINDOW = {"how": "window", "windows_build": 26100, "opened": True, "still_open": True,
          "has_console": False, "exit_code": None}
CONSOLE = {"how": "console", "exit_code": 0, "screen": "  hawaii  Hawaii  (1, 2)   "}


@pytest.mark.parametrize("report", [WINDOW, CONSOLE,
                                    {**WINDOW, "windows_build": 22631, "has_console": True}])
def test_a_good_start_has_no_problems(report):
    assert not windows_start.problems(report, "hawaii  Hawaii")


@pytest.mark.parametrize("report, reason", [
    ({**WINDOW, "has_console": True}, "a terminal window opens beside its own"),
    ({**WINDOW, "opened": False, "still_open": False, "exit_code": 1}, "no window opened (exit code 1)"),
    ({**WINDOW, "still_open": False}, "closed on its own"),
    ({**CONSOLE, "screen": "     "}, "did not print"),
    ({**CONSOLE, "exit_code": 3}, "exit code 3"),
    ({"error": "Traceback"}, "the check itself failed"),
])
def test_a_wrong_start_is_reported(report, reason):
    found = windows_start.problems(report, "hawaii  Hawaii")
    assert len(found) == 1 and reason in found[0]


def test_the_manifest_opens_no_console_and_keeps_pyinstallers_settings():
    root = ElementTree.parse(ROOT / "packaging" / "windows.manifest").getroot()
    values = {e.tag.rsplit("}", 1)[-1]: e.text for e in root.iter()}
    assert values["consoleAllocationPolicy"] == "detached"
    assert values["longPathAware"] == "true"
    assert len([e for e in root.iter() if e.tag.endswith("}supportedOS")]) == 5
