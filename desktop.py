"""omniTop as a desktop app: the same view in its own window.

    omniTop.exe          live capture (Windows asks for administrator rights)
    omniTop.exe --demo   simulated traffic
    omniTop.exe --agent  no window: lets OmniTOP on other PCs watch this one (see agent.py);
                         --install-agent and --uninstall-agent make it start with Windows or not

The window runs with your normal rights. Capture needs administrator rights,
so it runs in a second, elevated copy of this program that has no window of
its own and quits when the window closes. If you start the app as
administrator, capture runs in the window's own process instead.

Run from source with:  python desktop.py [--demo]   (needs pywebview)

On macOS the elevated helper starts through passwordless sudo once its rule
is installed — the first launch still asks, via osascript's administrator
prompt, but that prompt also installs the rule, so it appears once and not
per launch. The helper runs from the app data folder (elevated processes
can't always see the user's Documents folder).
"""
from __future__ import annotations

import os
import sys

if os.environ.get("OMNITOP_ASKPASS") == "1":   # ssh asking for a password, for pushinstall.py: answer, and stop
    import pushinstall
    sys.exit(pushinstall.askpass(sys.argv[1:]))

import argparse
import ctypes
import getpass
import html
import json
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.request

import agent
import server
import settings

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

if IS_WIN:
    import winreg
    from ctypes import wintypes
else:
    import fcntl
    import shlex

TITLE = "OmniTOP"
# The app was called omniTop and Port traffic before; their windows count as this app's too.
TITLES = (TITLE, "omniTop", "Port traffic")
FROZEN = getattr(sys, "frozen", False)
if IS_WIN:
    APP_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "PortTrafficViz")
elif IS_MAC:
    APP_DIR = os.path.expanduser("~/Library/Application Support/PortTrafficViz")
else:
    APP_DIR = os.path.join(os.path.expanduser("~/.local/share"), "PortTrafficViz")
ERROR_FILE = os.path.join(APP_DIR, "capture-error.txt")
THEME_FILE = os.path.join(APP_DIR, "theme.txt")     # auto, light or dark: the page's last pick, to open in it
THEMES = ("auto", "light", "dark")

SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0 = 0
ERROR_ALREADY_EXISTS = 183
ERROR_CANCELLED = 1223
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_NOASYNC = 0x00000100
SEE_MASK_FLAG_NO_UI = 0x00000400       # errors come back to us, not in a box of the shell's
SW_HIDE, SW_SHOWNORMAL, SW_RESTORE = 0, 1, 9
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
SWP_FRAMECHANGED = 0x0020
SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0002, 0x0001, 0x0004, 0x0010
MB_ICONERROR, MB_ICONINFORMATION = 0x10, 0x40

if IS_WIN:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)


    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
                    ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR),
                    ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
                    ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]

# Talk to our own local server directly, never through a configured proxy.
_local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ---------------------------------------------------------------------------
# Platform helpers
# ---------------------------------------------------------------------------

def system_dark() -> bool:
    if IS_WIN:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return False
    if IS_MAC:
        try:
            out = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"],
                                 capture_output=True, timeout=5)
            return out.stdout.strip() == b"Dark"
        except OSError:
            return False
    return False


def saved_theme() -> str:
    """Auto, light or dark, as last picked at the top right of the page (theme.js)."""
    try:
        with open(THEME_FILE, encoding="utf-8") as f:
            choice = f.read().strip()
    except OSError:
        return "auto"
    return choice if choice in THEMES else "auto"


def app_windows(pid: int | None = None) -> list[int]:
    """Visible top-level windows of this app, optionally only those of one process."""
    found: list[int] = []

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            cls = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            user32.GetClassNameW(hwnd, cls, 256)
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if (title.value.startswith(TITLES) and cls.value.startswith("WindowsForms")
                    and (pid is None or owner.value == pid)):
                found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(visit), 0)
    return found


_lock_file = None


def already_running() -> bool:
    """True if another window is open; that window is brought to the front."""
    global _lock_file
    if IS_WIN:
        global _mutex
        ctypes.set_last_error(0)
        _mutex = kernel32.CreateMutexW(None, False, "Local\\PortTrafficViz.Window")
        if ctypes.get_last_error() != ERROR_ALREADY_EXISTS:
            return False
        for hwnd in app_windows():
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            break
        return True
    # macOS and elsewhere: an exclusive lock file, best effort.
    os.makedirs(APP_DIR, exist_ok=True)
    _lock_file = open(os.path.join(APP_DIR, "window.lock"), "w")
    try:
        fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lock_file.close()
        _lock_file = None
        _frontmost_running()
        return True
    _lock_file.write(str(os.getpid()))
    _lock_file.flush()
    return False


def _frontmost_running() -> None:
    """Bring the window of the already running copy forward (best effort)."""
    try:
        with open(os.path.join(APP_DIR, "window.lock"), encoding="utf-8") as f:
            pid = int(f.read().strip() or 0)
    except (OSError, ValueError):
        return
    if pid:
        subprocess.run(["/usr/bin/osascript", "-e",
                        f'tell application "System Events" to set frontmost of '
                        f'(first process whose unix id is {pid}) to true'],
                       capture_output=True, timeout=10)


def dark_title_bar(dark: bool) -> None:
    """Match the title bar to the Windows theme (WinForms leaves it light)."""
    if not IS_WIN:
        return
    value = ctypes.c_int(1 if dark else 0)
    for hwnd in app_windows(os.getpid()):
        ctypes.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE,
                                                   ctypes.byref(value), ctypes.sizeof(value))
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE
                            | SWP_NOZORDER | SWP_NOACTIVATE)


def local_copy(src: str, dst: str) -> str:
    """Copy src to dst unless an identical copy is already there."""
    if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)):
        return dst
    try:
        s, d = os.stat(src), os.stat(dst)
        if s.st_size == d.st_size and int(s.st_mtime) == int(d.st_mtime):
            return dst
    except OSError:
        pass
    try:
        shutil.copy2(src, dst)
    except OSError:
        if not os.path.exists(dst):  # in use by a capture helper that's still running
            raise
    return dst


def helper_command(port: int) -> tuple[str, str]:
    """Program and arguments for the elevated capture helper (Windows).

    It runs from %LOCALAPPDATA% because elevated processes can't always see
    drive letters mounted in the user's session (Google Drive, mapped drives).
    """
    os.makedirs(APP_DIR, exist_ok=True)
    args = f'--capture --port {port} --parent {os.getpid()} --settings "{settings.PATH}"'
    if FROZEN:
        return local_copy(sys.executable, os.path.join(APP_DIR, os.path.basename(sys.executable))), args
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("desktop.py", "agent.py", "server.py", "settings.py", "sysmon.py", "perfmon.py", "gpumon.py", "netwatch.py"):
        local_copy(os.path.join(here, name), os.path.join(APP_DIR, name))
    for name in ("web", "linux"):
        shutil.copytree(os.path.join(here, name), os.path.join(APP_DIR, name), dirs_exist_ok=True)
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    return exe, f'"{os.path.join(APP_DIR, "desktop.py")}" {args}'


def helper_files() -> list[str]:
    """The modules the capture helper needs next to itself."""
    return ["desktop.py", "agent.py", "server.py", "settings.py", "sysmon.py", "perfmon.py", "gpumon.py",
            "netwatch.py", "pcapcap.py", "latency.py", "discover.py", "pushinstall.py"]


def _sudoers_rule() -> str:
    """The always-allow rule: passwordless sudo for exactly this app's
    interpreter running this app's helper in capture mode — nothing else."""
    def esc(p: str) -> str:
        return p.replace(" ", "\\ ")   # sudoers escapes spaces with backslashes
    return (f"{getpass.getuser() or 'root'} ALL=(root) NOPASSWD: {esc(sys.executable)} "
            f"{esc(os.path.join(APP_DIR, 'desktop.py'))} --capture --port * --parent *")


def _start_sudo(port: int) -> subprocess.Popen | None:
    """Start the helper via passwordless sudo. None means the always-allow
    rule isn't installed and the administrator prompt should be tried; a
    quick exit without the password complaint is a helper failure that the
    caller reports like any other."""
    cmd = [sys.executable, os.path.join(APP_DIR, "desktop.py"),
           "--capture", "--port", str(port), "--parent", str(os.getpid())]
    proc = subprocess.Popen(["/usr/bin/sudo", "-n", "--", *cmd],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + 0.75
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if proc.poll() is None:
        return proc   # alive, and root: the helper itself, no prompt
    err = ""
    try:
        err = (proc.stderr.read() or b"").decode("utf-8", "replace")
    except OSError:
        pass
    return None if "password" in err.lower() else proc


def _elevated_script(port: int) -> str:
    """The root shell script the administrator prompt runs: install the
    always-allow rule (validated with visudo before it takes effect, removed
    again if the whole policy doesn't parse), then start the helper."""
    inner = (f"{sys.executable} {shlex.quote(os.path.join(APP_DIR, 'desktop.py'))} "
             f"--capture --port {port} --parent {os.getpid()}")
    return ("mkdir -p /etc/sudoers.d && "
            f"printf '%s\\n' '{_sudoers_rule()}' > /etc/sudoers.d/omnitop-capture.tmp && "
            "/usr/sbin/visudo -cf /etc/sudoers.d/omnitop-capture.tmp >/dev/null && "
            "chmod 0440 /etc/sudoers.d/omnitop-capture.tmp && "
            "mv /etc/sudoers.d/omnitop-capture.tmp /etc/sudoers.d/omnitop-capture && "
            "/usr/sbin/visudo -cf /etc/sudoers >/dev/null || "
            "{ rm -f /etc/sudoers.d/omnitop-capture; exit 1; }\n"
            f"exec {inner}")


def launch_elevated_mac(port: int) -> subprocess.Popen:
    """Start the capture helper as root: passwordless sudo when the
    always-allow rule is installed, otherwise osascript's administrator
    prompt — which also installs the rule, so the prompt appears once, not
    per launch. The helper is copied to the app data folder first: elevated
    processes can't always read the user's Documents folder. The returned
    process lives as long as the helper does.
    """
    os.makedirs(APP_DIR, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    for name in helper_files():
        local_copy(os.path.join(here, name), os.path.join(APP_DIR, name))
    shutil.copytree(server.WEB_DIR, os.path.join(APP_DIR, "web"), dirs_exist_ok=True)
    os.makedirs(os.path.join(APP_DIR, "linux"), exist_ok=True)
    local_copy(os.path.join(here, "linux", "omnitop-agent.py"), os.path.join(APP_DIR, "linux", "omnitop-agent.py"))
    proc = _start_sudo(port)
    if proc is not None:
        return proc
    # AppleScript string literals are double quoted; the shell sees the content as-is.
    literal = _elevated_script(port).replace("\\", "\\\\").replace('"', '\\"')
    ask = f'do shell script "{literal}" with administrator privileges'
    return subprocess.Popen(["/usr/bin/osascript", "-e", ask],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def launch_elevated(exe: str, params: str, show: int = SW_HIDE) -> int | None:
    """Start exe as administrator (Windows). Returns its process handle, or None if the user said no."""
    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(sei)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI
    sei.lpVerb = "runas"
    sei.lpFile = exe
    sei.lpParameters = params
    sei.lpDirectory = APP_DIR
    sei.nShow = show
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.get_last_error()
        if err == ERROR_CANCELLED:
            return None
        raise ctypes.WinError(err)
    return sei.hProcess


def wait_ready(url: str, proc, seconds: float) -> str:
    """'ready', 'exited' (the helper quit) or 'timeout'."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if IS_WIN:
            gone = kernel32.WaitForSingleObject(proc, 0) == WAIT_OBJECT_0
        else:
            gone = proc.poll() is not None
        if gone:
            return "exited"
        try:
            with _local.open(url + "api/info", timeout=1):
                return "ready"
        except OSError:
            time.sleep(0.2)
    return "timeout"


def helper_cancelled(proc) -> bool:
    """True if the macOS administrator prompt was answered with No."""
    try:
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    except OSError:
        err = ""
    return proc.returncode != 0 and ("cancel" in err.lower() or "-128" in err)


def describe(exc: BaseException) -> str:
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc) or type(exc).__name__


# ---------------------------------------------------------------------------
# Elevated capture helper (no window)
# ---------------------------------------------------------------------------

def run_capture(port: int, parent_pid: int, settings_path: str) -> int:
    try:
        srv = server.Server("live", port, exact_port=True, owner_pid=parent_pid or None, settings_path=settings_path)
    except BaseException as exc:  # noqa: BLE001 - reported to the window
        try:
            os.makedirs(APP_DIR, exist_ok=True)
            with open(ERROR_FILE, "w", encoding="utf-8") as f:
                f.write(describe(exc))
        except OSError:
            pass
        return 1

    def watch_parent():
        if IS_WIN:
            handle = kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid) if parent_pid else None
            if handle:
                kernel32.WaitForSingleObject(handle, INFINITE)
                kernel32.CloseHandle(handle)
            else:
                # Can't see the window's process (for example when a different
                # administrator account approved the prompt): quit once no window
                # has been connected for 30 seconds instead.
                while srv.hub.viewers() or time.monotonic() - srv.hub.last_change < 30:
                    time.sleep(1)
        else:
            # Same user, root can always see the window's process.
            while parent_pid:
                try:
                    os.kill(parent_pid, 0)
                except OSError:
                    break
                time.sleep(1)
            if not parent_pid:
                while srv.hub.viewers() or time.monotonic() - srv.hub.last_change < 30:
                    time.sleep(1)
        srv.shutdown()

    threading.Thread(target=watch_parent, name="watch-parent", daemon=True).start()
    srv.run()
    return 0


# ---------------------------------------------------------------------------
# The agent other PCs watch this one through (no window)
# ---------------------------------------------------------------------------

def console():
    """Something to print with, if this was started from a console; else None."""
    if not FROZEN:
        return print if sys.stdout else None
    if IS_WIN and not kernel32.AttachConsole(wintypes.DWORD(-1)):   # the parent's
        return None
    try:
        out = open("CONOUT$" if IS_WIN else "/dev/tty", "w", encoding="utf-8", buffering=1)   # noqa: SIM115 - for as long as this runs
    except OSError:
        return None
    return lambda text: print(text, file=out)


def run_agent(listen: str, port: int) -> int:
    echo = console()
    if echo:
        echo("Ctrl+C, or closing this window, stops the agent.")
    return agent.run(listen, port, server.VERSION, os.path.join(APP_DIR, "agent.log"), echo)


def manage_agent(action: str, port: int) -> int:
    """Install or uninstall the agent, asking for administrator rights if need be."""
    if not IS_WIN:
        if not server.is_admin():
            # Elevate a copy in the app data folder: elevated processes can't
            # always read the app's own folder (Documents needs permission).
            os.makedirs(APP_DIR, exist_ok=True)
            here = os.path.dirname(os.path.abspath(__file__))
            for name in helper_files():
                local_copy(os.path.join(here, name), os.path.join(APP_DIR, name))
            copy = os.path.join(APP_DIR, "desktop.py")
            inner = f"{sys.executable} {shlex.quote(copy)} --{action}-agent --agent-port {port}"
            literal = inner.replace("\\", "\\\\").replace('"', '\\"')
            ask = f'do shell script "{literal}" with administrator privileges'
            done = subprocess.run(["/usr/bin/osascript", "-e", ask], capture_output=True,
                                  text=True, errors="replace", timeout=300)
            out = (done.stdout or "").strip() or (done.stderr or "").strip()
            if done.returncode and not out:
                out = "Nothing was changed: the password dialog was cancelled, or the command failed."
            if out:
                if FROZEN and not sys.stdout:
                    error_dialog(out)
                else:
                    (console() or print)(out)
            return done.returncode
        text = agent.install(sys.executable, port, server.VERSION) if action == "install" else agent.uninstall()
        (console() or print)(text)
        return 0
    if not FROZEN:
        raise SystemExit("Installing the agent needs omniTop.exe. From source, run: python desktop.py --agent")
    if not server.is_admin():
        os.makedirs(APP_DIR, exist_ok=True)
        # A copy on a local drive: elevated processes can't always see mapped ones.
        exe = local_copy(sys.executable, os.path.join(APP_DIR, "omniTop-setup.exe"))
        try:
            proc = launch_elevated(exe, f"--{action}-agent --agent-port {port}", SW_SHOWNORMAL)
            if proc is None:
                raise SystemExit("This needs administrator rights, and Windows didn't grant them. Nothing was changed.")
            kernel32.WaitForSingleObject(proc, INFINITE)
            code = wintypes.DWORD(1)
            kernel32.GetExitCodeProcess(proc, ctypes.byref(code))
            kernel32.CloseHandle(proc)
        finally:
            try:
                os.remove(exe)
            except OSError:
                pass
        return int(code.value)                    # it has said what went wrong, if anything did
    try:
        text = agent.install(sys.executable, port, server.VERSION) if action == "install" else agent.uninstall()
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc) or type(exc).__name__) from None
    user32.MessageBoxW(None, text, TITLE, MB_ICONINFORMATION)
    return 0


def can_ask() -> bool:
    """Whether anyone could see a message: not the capture helper, and not a service's session."""
    return "--capture" not in sys.argv and not agent.in_services_session()


# ---------------------------------------------------------------------------
# Window
# ---------------------------------------------------------------------------

LIGHT = ("color-scheme: light; --bg:#fcfcfb; --text:#0b0b0b; --muted:#6b6a64; --brand:#0a8f4f; --btn:#f0efea; "
         "--bd:rgba(11,11,11,.16)")
DARK = ("color-scheme: dark; --bg:#1a1a19; --text:#f0efec; --muted:#a3a198; --brand:#46c987; --btn:#2a2a28; "
        "--bd:rgba(255,255,255,.18)")
INTRO_WAIT = 8          # seconds: the most the intro can hold up asking for administrator rights
POWER_OFF_WAIT = 1.4    # seconds: the most closing's effect can hold up closing the window

# The window's first page: the intro (web/index.html's, styled by web/intro.css), and under it what's
# happening and anything to choose. Live capture's administrator prompt waits for the intro to end,
# and the app's page opens at the intro's last frame, so it carries straight on.
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><style>
{colors}
html, body {{ height: 100%; margin: 0 }}
body {{ display: grid; place-items: center; background: var(--bg); color: var(--text);
       font: 15px/1.5 -apple-system, "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif }}
{intro}
.intro {{ animation: none; cursor: default }}       /* here it stays until the app's page replaces it */
.status {{ max-width: 520px; padding: 0 24px; text-align: center; opacity: 0; transition: opacity .3s }}
.intro .status {{ position: absolute; left: 50%; translate: -50% 0; width: min(520px, 100vw);
                 top: calc(50% + (var(--logo) + var(--gap) + var(--word-h)) / 2 + var(--gap) * 1.4) }}
.status.on {{ opacity: 1 }}
h1 {{ font-size: 18px; font-weight: 600; margin: 0 0 6px }}
p {{ margin: 0 0 6px; color: var(--muted) }}
.row {{ margin-top: 16px; display: flex; gap: 8px; flex-wrap: wrap; justify-content: center }}
button {{ font: inherit; color: inherit; background: var(--btn); border: 1px solid var(--bd);
         border-radius: 6px; padding: 6px 14px; cursor: pointer }}
button:first-child {{ font-weight: 600 }}
</style></head><body{rest}>{markup}<div id="status" class="status" role="status"></div><script>
'use strict';
const intro = document.getElementById('intro'), words = document.getElementById('status');
if (intro) {{                                // the words go under the intro, which they're part of
  intro.removeAttribute('aria-hidden');
  intro.querySelector('.intro-art').setAttribute('aria-hidden', 'true');
  intro.append(words);
  if (document.body.dataset.rest) intro.classList.add('rest');
}}
function say(html) {{
  words.innerHTML = html;
  words.classList.toggle('on', !!html);
}}
say({status});
// Once the intro is over (or a click or a key has ended it), the app may ask for administrator rights.
let over = false, told = false;
function tell() {{
  if (!over || told || !(window.pywebview && pywebview.api && pywebview.api.intro_done)) return;
  told = true;
  pywebview.api.intro_done();
}}
function end() {{ if (!over) {{ over = true; tell(); }} }}
window.addEventListener('pywebviewready', tell);
Promise.allSettled(document.getAnimations().map(a => a.finished)).then(end);
function skip(ev) {{
  if (over || !intro) return;
  ev.preventDefault();
  intro.classList.add('rest');
  end();
}}
window.addEventListener('keydown', skip, true);
window.addEventListener('click', skip, true);
</script></body></html>"""

BUTTONS = ('<div class="row"><button onclick="pywebview.api.try_live()">Try again</button>'
           '<button onclick="pywebview.api.show_demo()">Show simulated traffic</button></div>')

# Closing, like an old TV switched off: the picture collapses into a bright line across the middle,
# the line shrinks from both ends to a point in half a second, and the point flares and is gone.
# It runs on whichever page is showing, so it brings everything it needs.
POWER_OFF = r"""(() => {
  if (document.getElementById('tv-off')) return;
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const root = document.documentElement, body = document.body, r = body.getBoundingClientRect();
  const css = document.createElement('style');
  css.textContent = `
    html.tv-off { background: #000 !important; overflow: hidden !important; }
    html.tv-off dialog { display: none !important; }
    html.tv-off body { pointer-events: none; transform-origin: ${innerWidth / 2 - r.left}px ${innerHeight / 2 - r.top}px;
      animation: tv-collapse 260ms linear forwards, tv-gone 1ms linear 260ms forwards; }
    html.tv-off body::after { content: ''; position: absolute; inset: 0; z-index: 2147483647; background: #fff;
      animation: tv-white 260ms linear forwards; }
    #tv-off { position: fixed; inset: 0; z-index: 2147483647; pointer-events: none; }
    #tv-off .line { position: absolute; left: 0; right: 0; top: 50%; height: 3px; margin-top: -1.5px; border-radius: 2px;
      background: #fff; box-shadow: 0 0 6px 2px #fff, 0 0 24px 7px rgba(190, 225, 255, .7); opacity: 0;
      animation: tv-line 500ms cubic-bezier(.5, 0, .85, .5) 250ms forwards; }
    #tv-off .dot { position: absolute; left: 50%; top: 50%; width: 130px; height: 130px; margin: -65px 0 0 -65px;
      border-radius: 50%; opacity: 0;
      background: radial-gradient(circle, #fff 0 7%, rgba(255, 255, 255, .92) 13%, rgba(205, 232, 255, .5) 30%, rgba(160, 210, 255, 0) 68%);
      animation: tv-dot 380ms cubic-bezier(.2, .7, .3, 1) 710ms forwards; }
    @keyframes tv-collapse { 0% { transform: scale(1, 1); } 30% { transform: scale(1.005, .82); }
      55% { transform: scale(1.012, .55); } 75% { transform: scale(1.02, .28); } 90% { transform: scale(1.026, .08); }
      100% { transform: scale(1.03, .004); } }
    @keyframes tv-gone { to { opacity: 0; } }
    @keyframes tv-white { 0% { opacity: 0; } 40% { opacity: .15; } 70% { opacity: .5; } 90% { opacity: .9; } 100% { opacity: 1; } }
    @keyframes tv-line { from { opacity: 1; transform: scaleX(1.03); } to { opacity: 1; transform: scaleX(0); } }
    @keyframes tv-dot { 0% { opacity: 1; transform: scale(.06); } 28% { opacity: 1; transform: scale(1); }
                        100% { opacity: 0; transform: scale(.3); } }
    html.tv-off.still body { animation: tv-gone 300ms ease forwards; }
    html.tv-off.still body::after, html.tv-off.still #tv-off { display: none; }`;
  const fx = document.createElement('div');
  fx.id = 'tv-off';
  fx.innerHTML = '<div class="line"></div><div class="dot"></div>';
  root.append(css, fx);
  root.classList.add('tv-off');
  root.classList.toggle('still', still);
  const done = () => { try { pywebview.api.power_done(); } catch { /* the window closes anyway */ } };
  if (still) setTimeout(done, 320);
  else fx.querySelector('.dot').addEventListener('animationend', done);
})();"""


def intro_parts() -> tuple[str, str]:
    """The intro's markup (between index.html's "intro:" and "end of intro" notes) and its style."""
    try:
        with open(os.path.join(server.WEB_DIR, "index.html"), encoding="utf-8") as f:
            page = f.read()
        with open(os.path.join(server.WEB_DIR, "intro.css"), encoding="utf-8") as f:
            css = f.read()
        return page[page.index("<!-- intro:"):page.index("<!-- end of intro -->")], css
    except (OSError, ValueError):
        return "", ""                         # the first page just says what's happening

def show_file(path: str) -> None:
    """Open the file's folder with the file selected."""
    if IS_WIN:
        explorer = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
        subprocess.Popen(f'"{explorer}" /select,"{path}"')
    else:
        subprocess.Popen(["open", "-R", path])


class App:
    def __init__(self, demo: bool) -> None:
        self.demo = demo
        self.theme = saved_theme()
        self.dark = system_dark() if self.theme == "auto" else self.theme == "dark"
        self.srv: server.Server | None = None
        self.busy = threading.Lock()
        self.window = None
        self.intro = intro_parts()
        self.first = True                       # the first page is showing, not the app's
        self.intro_over = threading.Event()     # its intro has ended
        self.closing_now = False                # closing's effect is under way
        self.closed = False                     # and over: the window may close
        self.powered_off = threading.Event()

    def run(self) -> int:
        import webview  # only the window process needs it

        self.window = webview.create_window(
            TITLE, html=self.page(""), width=1380, height=900, min_size=(760, 560),
            background_color="#1a1a19" if self.dark else "#fcfcfb")
        self.window.expose(self.try_live, self.show_demo, self.set_on_top, self.set_theme, self.save_linux_agent,
                           self.show_program, self.intro_done, self.power_done)
        self.window.events.shown += lambda: dark_title_bar(self.dark)
        self.window.events.closing += self.on_closing
        # Not private mode, so the page's settings (sample rate, hiding own
        # traffic) are still there next time.
        webview.start(self.boot, gui="edgechromium" if IS_WIN else None, private_mode=False,
                      storage_path=os.path.join(APP_DIR, "webview") if IS_WIN else None)
        if self.srv:
            self.srv.shutdown()
        return 0

    def page(self, status: str, rest: bool = False) -> str:
        """The first page: the intro, playing or (rest) at its end, with `status` (HTML) under it."""
        if self.theme == "auto":
            colors = f":root {{ {LIGHT} }}\n@media (prefers-color-scheme: dark) {{ :root {{ {DARK} }} }}"
        else:
            colors = f":root {{ {DARK if self.dark else LIGHT} }}"
        markup, css = self.intro
        return PAGE.format(colors=colors, intro=css, markup=markup, rest=' data-rest="1"' if rest else "",
                           status=json.dumps(status).replace("</", "<\\/"))

    def show(self, title: str, *lines: str, buttons: bool = False) -> None:
        """Say what's happening, under the intro."""
        status = (f"<h1>{html.escape(title)}</h1>" + "".join(f"<p>{html.escape(x)}</p>" for x in lines)
                  + (BUTTONS if buttons else ""))
        if self.first:
            try:
                self.window.evaluate_js(f"say({json.dumps(status)})")
                return
            except Exception:  # noqa: BLE001 - the page is drawn again with it instead
                pass
        self.first = True
        self.window.load_html(self.page(status, rest=True))

    def open_app(self, url: str) -> None:
        """The app's page, once the intro has ended: it starts at the intro's last frame (intro.css)."""
        self.intro_over.wait(INTRO_WAIT)
        self.first = False
        self.window.load_url(url + "?intro=rest")

    def boot(self) -> None:
        # Let the first page finish loading, or it can land after (and hide)
        # whatever is loaded next.
        self.window.events.loaded.wait(15)
        if self.demo:
            self.start_here("demo")
        elif server.is_admin():
            self.start_here("live")
        else:
            self.intro_over.wait(INTRO_WAIT)       # the prompt would hide the intro
            self.start_helper()

    # The first page, when its intro has ended.
    def intro_done(self) -> None:
        self.intro_over.set()

    # Closing: the effect first (POWER_OFF), then the window closes. Called on the window's thread,
    # which the effect needs, so it runs on another; False keeps the window open meanwhile.
    def on_closing(self) -> bool:
        if self.closed:
            return True
        if not self.closing_now:
            self.closing_now = True
            threading.Thread(target=self.power_off, name="power-off", daemon=True).start()
        return False

    def power_off(self) -> None:
        # The script waits for its answer, which a stuck page would never give: it mustn't hold up closing.
        threading.Thread(target=self.run_power_off, daemon=True).start()
        self.powered_off.wait(POWER_OFF_WAIT)
        self.closed = True
        try:
            self.window.destroy()
        except Exception:  # noqa: BLE001 - already gone
            pass

    def run_power_off(self) -> None:
        try:
            self.window.run_js(POWER_OFF)
        except Exception:  # noqa: BLE001 - it just closes
            self.powered_off.set()

    # The effect, when it's over.
    def power_done(self) -> None:
        self.powered_off.set()

    # Called from the page's buttons. Return at once so the page's call settles
    # before the work below navigates the window away from it.
    def try_live(self) -> None:
        threading.Thread(target=self.start_helper, daemon=True).start()

    def show_demo(self) -> None:
        threading.Thread(target=self.start_here, args=("demo",), daemon=True).start()

    # The T key.
    def set_on_top(self, on) -> None:
        """Keep the window above others. Called from the page on a pywebview worker thread."""
        on = bool(on)
        if not IS_WIN:
            try:
                self.window.on_top = on      # pywebview marshals this to the GUI thread
            except Exception:
                pass
            return
        # pywebview's own `window.on_top` sets the form's TopMost property straight from
        # this thread. That property call keeps Python's lock while Windows waits on the
        # window's thread, which needs the lock for pywebview's event handlers: a deadlock
        # that freezes the window. Invoke runs the change on the window's thread instead,
        # and releases the lock while it waits.
        try:
            from System import Func, Type
            from webview.platforms.winforms import BrowserView
            form = BrowserView.instances.get(self.window.uid)
        except Exception:
            form = None
        if form is None:
            return

        def apply():
            form.TopMost = on

        if form.InvokeRequired:
            form.Invoke(Func[Type](apply))
        else:
            apply()

    # The page's Auto, Light and Dark buttons (theme.js), and each time a page loads.
    def set_theme(self, choice, dark) -> None:
        """Match the title bar to the page's colors, and open in them next time."""
        dark = bool(dark)
        if dark != self.dark:
            self.dark = dark
            dark_title_bar(dark)
        if choice in THEMES and choice != self.theme:
            self.theme = choice
            try:
                os.makedirs(APP_DIR, exist_ok=True)
                with open(THEME_FILE, "w", encoding="utf-8") as f:
                    f.write(choice)
            except OSError:
                pass                                # it opens in the system's colors next time, then follows

    # Add machine's instructions: the files the other machine needs.
    def save_linux_agent(self) -> dict:
        """Put omnitop-agent.py in the Downloads folder and show it there. {"path"} or {"error"}."""
        try:
            downloads = agent.known_folder(agent.DOWNLOADS) if IS_WIN else os.path.expanduser("~/Downloads")
            path = os.path.join(downloads, "omnitop-agent.py")
            shutil.copyfile(server.LINUX_AGENT, path)
            show_file(path)
        except OSError as exc:
            return {"error": describe(exc)}
        return {"path": path}

    def show_program(self) -> dict:
        """Show this program in its folder, to copy from there."""
        path = sys.executable if FROZEN else os.path.join(os.path.dirname(os.path.abspath(__file__)), "dist", "omniTop.exe")
        try:
            show_file(path)
        except OSError as exc:
            return {"error": describe(exc)}
        return {"path": path}

    def start_here(self, mode: str) -> None:
        with self.busy:
            try:
                if self.srv is None or self.srv.mode != mode:
                    if self.srv:
                        self.srv.shutdown()
                    self.srv = server.Server(mode, server.DEFAULT_PORT)
                    threading.Thread(target=self.srv.run, name="http", daemon=True).start()
                self.open_app(self.srv.url)
            except Exception as exc:  # noqa: BLE001 - shown in the window
                self.srv = None
                self.show("OmniTOP couldn't start.", describe(exc), buttons=mode == "live")

    def start_helper(self) -> None:
        if not self.busy.acquire(blocking=False):
            return
        try:
            self.show("Waiting for administrator permission…",
                      "Live capture reads the network traffic directly, which needs administrator "
                      "rights. Approve the " + ("Windows prompt" if IS_WIN else "macOS prompt") + " to continue.")
            port = server.free_port(server.DEFAULT_PORT)
            try:
                os.remove(ERROR_FILE)
            except OSError:
                pass
            proc = None
            try:
                if IS_WIN:
                    exe, params = helper_command(port)
                    proc = launch_elevated(exe, params)
                else:
                    proc = launch_elevated_mac(port)
            except OSError as exc:
                self.show("Live capture couldn't start.", describe(exc), buttons=True)
                return
            if proc is None:
                self.show("Live capture needs administrator rights.",
                          ("Windows" if IS_WIN else "macOS") + " didn't grant them, so nothing is being captured.",
                          buttons=True)
                return
            self.show("Starting live capture…")
            url = f"http://127.0.0.1:{port}/"
            state = wait_ready(url, proc, 60)
            if IS_WIN:
                kernel32.CloseHandle(proc)
            if state == "ready":
                self.open_app(url)
                return
            try:
                with open(ERROR_FILE, encoding="utf-8") as f:
                    reason = f.read().strip()
            except OSError:
                reason = ""
            if not IS_WIN and helper_cancelled(proc):
                self.show("Live capture needs administrator rights.",
                          "macOS didn't grant them, so nothing is being captured.", buttons=True)
            elif state == "exited":
                self.show("Live capture couldn't start.",
                          reason or "The capture process stopped before it was ready.", buttons=True)
            else:
                self.show("Live capture didn't respond.",
                          "The capture process started but hasn't answered after a minute.", buttons=True)
        finally:
            self.busy.release()


# ---------------------------------------------------------------------------

def error_dialog(text: str) -> None:
    """A windowed exe/app has no console to print to."""
    if IS_WIN:
        user32.MessageBoxW(None, text, TITLE, MB_ICONERROR)
    else:
        subprocess.run(["/usr/bin/osascript", "-e",
                        f'display dialog {shlex.quote(text)} with title "{TITLE}"'],
                       capture_output=True, timeout=30)


def main() -> int:
    ap = argparse.ArgumentParser(description="Live view of this PC and of remote machines.")
    ap.add_argument("--demo", action="store_true", help="show simulated traffic")
    ap.add_argument("--capture", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--port", type=int, default=server.DEFAULT_PORT, help=argparse.SUPPRESS)
    ap.add_argument("--parent", type=int, default=0, help=argparse.SUPPRESS)
    ap.add_argument("--settings", default=settings.PATH, help=argparse.SUPPRESS)
    ap.add_argument("--agent", action="store_true", help="let OmniTOP on other PCs watch this one")
    ap.add_argument("--install-agent", action="store_true", help="start the agent with Windows")
    ap.add_argument("--uninstall-agent", action="store_true", help="remove the agent")
    ap.add_argument("--agent-cleanup", action="store_true", help=argparse.SUPPRESS)   # run by --uninstall-agent
    ap.add_argument("--agent-port", type=int, default=0, help="the agent's TCP port (default 7820, or the one it was installed with)")
    ap.add_argument("--listen", default="", help="an address for --agent to listen on (default all)")
    args = ap.parse_args()

    if not 0 <= args.agent_port < 65536:
        raise SystemExit("--agent-port must be between 1 and 65535.")
    if args.agent_cleanup:
        return agent.cleanup(os.path.join(APP_DIR, "agent.log"))
    if args.agent:
        return run_agent(args.listen, args.agent_port or server.perfmon.AGENT_PORT)
    if args.install_agent or args.uninstall_agent:
        return manage_agent("install" if args.install_agent else "uninstall", args.agent_port)
    server.check_layouts()
    if args.capture:
        return run_capture(args.port, args.parent, args.settings)
    if already_running():
        return 0
    return App(args.demo).run()


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 1
        if isinstance(stop.code, str) and can_ask():
            error_dialog(stop.code)
    except BaseException:  # noqa: BLE001 - a windowed exe has no console to print to
        if can_ask():
            error_dialog(traceback.format_exc(limit=6))
        code = 1
    sys.exit(code)
