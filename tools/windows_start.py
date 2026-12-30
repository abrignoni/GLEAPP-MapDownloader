"""Start a Windows build the two ways people do, and report what happened.

tools/smoke_frozen.py runs this as a program of its own, because each start needs a parent
that the build's own log cannot have:

    pythonw windows_start.py window EXECUTABLE REPORT.json    a double-click: the parent has
                                                              no console and no output
    python windows_start.py console EXECUTABLE REPORT.json    a terminal: the parent has a
                                                              console and redirects nothing

It writes what it saw to REPORT.json. problems() says what is wrong with it.
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

TITLE = "Map Downloader for GLEAPP"
# The first Windows that reads consoleAllocationPolicy (packaging/windows.manifest).
CONSOLE_POLICY_BUILD = 26100
WINDOW_LIMIT = 120
STAYS_OPEN = 8


def problems(report: dict, expected: str) -> list[str]:
    """What is wrong with one start, given the text a terminal should show."""
    if "error" in report:
        return ["the check itself failed:\n" + report["error"]]
    if report["how"] == "console":
        if report["exit_code"] != 0:
            return [f"started from a terminal it ended with exit code {report['exit_code']}"]
        return [] if expected in report["screen"] else [
            f"started from a terminal it did not print {expected!r} there; the screen shows "
            + ascii(report["screen"].strip()[-300:])]
    found = []
    if not report["opened"]:
        found.append(f"no window opened (exit code {report['exit_code']})")
    elif not report["still_open"]:
        found.append("the window opened and then closed on its own")
    if report["has_console"] and report["windows_build"] >= CONSOLE_POLICY_BUILD:
        found.append("double-clicked it has a console, so a terminal window opens beside its own")
    return found


def windows_api():
    from ctypes import wintypes                     # pylint: disable=import-outside-toplevel
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    kernel32.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]
    kernel32.AttachConsole.argtypes = [wintypes.DWORD]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.ReadConsoleOutputCharacterW.argtypes = [
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes._COORD,
        ctypes.POINTER(wintypes.DWORD)]
    return user32, kernel32, wintypes


def has_console(kernel32, pid: int) -> bool:
    """Whether a process has a console, shown or hidden: only then can one attach to it."""
    if kernel32.AttachConsole(pid):
        kernel32.FreeConsole()
        return True
    if ctypes.get_last_error() != 6:                # ERROR_INVALID_HANDLE: it has none
        raise ctypes.WinError(ctypes.get_last_error())
    return False


def double_click(exe: str) -> dict:
    user32, kernel32, wintypes = windows_api()
    kernel32.FreeConsole()
    for number in (-10, -11, -12):                  # no input or output to pass on either
        kernel32.SetStdHandle(ctypes.c_uint32(number).value, None)
    report = {"windows_build": sys.getwindowsversion().build,  # pylint: disable=no-member
              "opened": False, "still_open": False, "has_console": False}
    if user32.FindWindowW("TkTopLevel", TITLE):
        raise RuntimeError(f"a window named {TITLE!r} was open before the start")
    # A new console is what Explorer asks for. stdin, stdout and stderr are not named on
    # purpose: naming them gives the program output that a double-click does not.
    proc = subprocess.Popen([exe], creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        deadline = time.monotonic() + WINDOW_LIMIT
        window = None
        while proc.poll() is None and time.monotonic() < deadline:
            window = user32.FindWindowW("TkTopLevel", TITLE)
            if window and user32.IsWindowVisible(window):
                report["opened"] = True
                break
            time.sleep(0.2)
        if proc.poll() is None:
            report["has_console"] = has_console(kernel32, proc.pid)
        if report["opened"]:
            # A one-file build is two processes: this one unpacks, its child has the window.
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
            report["has_console"] = report["has_console"] or has_console(kernel32, pid.value)
            time.sleep(STAYS_OPEN)
            report["still_open"] = proc.poll() is None and bool(user32.IsWindowVisible(window))
        report["exit_code"] = proc.poll()
        if report["still_open"]:
            user32.PostMessageW(window, 0x0010, 0, 0)       # WM_CLOSE, as the close button does
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if proc.poll() is None:                     # /T: the parent and its child
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], check=False,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return report


def from_a_terminal(exe: str) -> dict:
    """Run --list-regions in this process's console and read the text off its screen."""
    _, kernel32, wintypes = windows_api()
    code = subprocess.run([exe, "--list-regions"], check=False, timeout=300).returncode

    class ScreenInfo(ctypes.Structure):
        _fields_ = [("size", wintypes._COORD), ("cursor", wintypes._COORD), ("attributes", wintypes.WORD),
                    ("shown", wintypes.SMALL_RECT), ("largest", wintypes._COORD)]

    # GENERIC_READ | GENERIC_WRITE, shared for both, OPEN_EXISTING
    screen = kernel32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
    info, got = ScreenInfo(), wintypes.DWORD()
    if not kernel32.GetConsoleScreenBufferInfo(screen, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    rows = []
    for y in range(info.cursor.Y + 1):
        row = ctypes.create_unicode_buffer(info.size.X + 1)
        if not kernel32.ReadConsoleOutputCharacterW(screen, row, info.size.X, wintypes._COORD(0, y),
                                                    ctypes.byref(got)):
            raise ctypes.WinError(ctypes.get_last_error())
        rows.append(row.value)
    return {"exit_code": code, "screen": "".join(rows)}     # joined, so a wrapped line is whole


def check(exe: str, expected: str) -> None:
    """Start the build both ways and stop with the reasons if either went wrong."""
    hidden = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0)
    python = Path(sys.executable)
    found = []
    for how, runner, options in (
            ("window", python.with_name("pythonw.exe"), {}),
            ("console", python, {"creationflags": subprocess.CREATE_NEW_CONSOLE, "startupinfo": hidden})):
        report_file = Path(f"windows-start-{how}.json").resolve()
        report_file.unlink(missing_ok=True)
        subprocess.run([str(runner), __file__, how, exe, str(report_file)], check=False, timeout=420, **options)
        report = (json.loads(report_file.read_text(encoding="utf-8")) if report_file.is_file()
                  else {"error": "it wrote no report"})
        report_file.unlink(missing_ok=True)
        print(f"started as from a {'double-click' if how == 'window' else 'terminal'}:",
              ascii({k: v for k, v in report.items() if k != "screen"}))
        found += problems(report, expected)
        if report.get("windows_build", CONSOLE_POLICY_BUILD) < CONSOLE_POLICY_BUILD:
            print(f"SKIPPED, no terminal window: this Windows is older than build {CONSOLE_POLICY_BUILD}")
    if found:
        sys.exit("\n".join(found))
    print("a double-click opens the window, and a terminal shows what the command line prints")


def main(how: str, exe: str, report_file: str) -> int:
    try:
        report = {"how": how, **(double_click if how == "window" else from_a_terminal)(exe)}
    except Exception:                               # pylint: disable=broad-exception-caught
        report = {"error": traceback.format_exc()}  # pythonw has nowhere to print it
    Path(report_file).write_text(json.dumps(report), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
