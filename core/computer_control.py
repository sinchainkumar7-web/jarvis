"""Allowlisted, permission-gated Windows computer-use actions for JARVIS.

SECURITY GUARANTEES:
- Strictly NO arbitrary shell commands, NO shell=True, NO eval/exec.
- Apps can ONLY be launched from the explicit static ALLOWED_APPS allowlist.
- URLs can ONLY use http:// or https:// schemes (blocks file://, javascript:, data:).
- Mutating/launching actions carry permission='CONFIRM' so the UI ALWAYS asks
  explicit user confirmation before execution (even when triggered by voice).
- GUI-independent module (uses ctypes/shutil/webbrowser only).
"""

from __future__ import annotations

import ctypes
import html as _html
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote_plus, urlparse

import httpx

from core.computer_use_adapter import ComputerUseAdapter, ComputerUseTask
from core.skill_router import ActionSpec, ParamSpec, SkillRouter

MAX_TYPE_CHARS = 500
_YT_VIDEO_RE = re.compile(
    r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"([^"]{1,160})"',
    re.DOTALL,
)
_YT_FALLBACK_ID_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')

# Canonical app_name -> list of safe executable candidates to resolve via PATH/Windows.
ALLOWED_APPS: dict[str, tuple[str, ...]] = {
    "notepad": ("notepad.exe",),
    "calculator": ("calc.exe",),
    "explorer": ("explorer.exe",),
    "paint": ("mspaint.exe",),
    "task_manager": ("taskmgr.exe",),
    "chrome": (
        "chrome.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ),
    "edge": (
        "msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ),
    "vscode": (
        "code.cmd",
        "code",
    ),
}

ALLOWED_APP_NAMES: tuple[str, ...] = tuple(sorted(ALLOWED_APPS.keys()))
ALLOWED_URL_SCHEMES = frozenset({"http", "https"})


class ComputerControlError(RuntimeError):
    """Safe, user-friendly error for refused or failed computer-use actions."""


def resolve_allowed_app_executable(app_name: str) -> str:
    key = (app_name or "").strip().lower()
    if key not in ALLOWED_APPS:
        raise ComputerControlError(
            f"App '{app_name}' allowlist me nahi hai. Allowed apps: {', '.join(ALLOWED_APP_NAMES)}."
        )
    for candidate in ALLOWED_APPS[key]:
        if "\\" in candidate:
            if Path(candidate).is_file():
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    raise ComputerControlError(f"App '{key}' is laptop par install ya PATH me nahi mila.")


def validate_safe_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        raise ComputerControlError("URL khali hai.")
    # Convenience: allow bare domain like "youtube.com" -> "https://youtube.com"
    if "://" not in raw and "." in raw and " " not in raw:
        raw = f"https://{raw}"
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ALLOWED_URL_SCHEMES or not parsed.netloc:
        raise ComputerControlError(
            f"Security block: Sirf http:// ya https:// URLs allowed hain (got '{parsed.scheme or 'unknown'}')."
        )
    return raw


def _read_ram_percent() -> int:
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return int(stat.dwMemoryLoad)
    except Exception:  # noqa: BLE001
        pass
    return 0


def _disk_free_gb(drive: str) -> Optional[float]:
    try:
        if not Path(drive).exists():
            return None
        return round(shutil.disk_usage(drive).free / (1024 ** 3), 1)
    except OSError:
        return None


def get_hardware_status_text() -> str:
    ram = _read_ram_percent()
    c_free = _disk_free_gb("C:\\")
    d_free = _disk_free_gb("D:\\")
    c_txt = f"{c_free} GB" if c_free is not None else "N/A"
    d_txt = f"{d_free} GB" if d_free is not None else "N/A"
    return f"Abhi RAM {ram}% use ho rahi hai. C drive me {c_txt} aur D drive me {d_txt} free hai."


def default_process_launcher(exe_path: str) -> None:
    subprocess.Popen([exe_path], shell=False)


def default_url_opener(safe_url: str) -> None:
    webbrowser.open(safe_url, new=2)


def build_google_search_url(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ComputerControlError("Google search query khali hai.")
    return f"https://www.google.com/search?q={quote_plus(clean)}"


def build_youtube_search_url(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ComputerControlError("YouTube search query khali hai.")
    return f"https://www.youtube.com/results?search_query={quote_plus(clean)}"


def find_top_youtube_video(
    query: str,
    timeout: float = 6.0,
    http_client: Optional[httpx.Client] = None,
) -> tuple[str, str]:
    """Fetch top YouTube watch URL + title for query, falling back to search results page."""
    search_url = build_youtube_search_url(query)
    owns_client = http_client is None
    client = http_client or httpx.Client(
        timeout=httpx.Timeout(connect=4.0, read=timeout, write=4.0, pool=3.0),
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
    )
    try:
        resp = client.get(search_url)
        if resp.status_code != 200:
            return search_url, ""
        body = resp.text
        match = _YT_VIDEO_RE.search(body)
        if match:
            vid = match.group(1)
            title = _html.unescape(match.group(2).replace("\\u0026", "&"))
            return f"https://www.youtube.com/watch?v={vid}", title
        fb = _YT_FALLBACK_ID_RE.search(body)
        if fb:
            return f"https://www.youtube.com/watch?v={fb.group(1)}", ""
    except (httpx.HTTPError, ValueError):
        pass
    finally:
        if owns_client:
            client.close()
    return search_url, ""


# ---- Documented Windows SendInput Unicode Structures (exact x64 layout) ----
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


def default_unicode_typer(text: str, delay_sec: float = 1.0) -> None:
    """Type Unicode text (English/Hinglish/Hindi) via documented Win32 SendInput."""
    if sys.platform != "win32":
        raise ComputerControlError("Auto-typing sirf Windows desktop par supported hai.")
    if delay_sec > 0:
        time.sleep(delay_sec)

    user32 = ctypes.windll.user32
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    encoded = text.encode("utf-16-le")
    code_units = [int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)]
    events = (_INPUT * (len(code_units) * 2))()
    idx = 0
    for unit in code_units:
        down = events[idx]
        down.type = _INPUT_KEYBOARD
        down.union.ki.wVk = 0
        down.union.ki.wScan = unit
        down.union.ki.dwFlags = _KEYEVENTF_UNICODE
        down.union.ki.time = 0
        down.union.ki.dwExtraInfo = 0
        idx += 1

        up = events[idx]
        up.type = _INPUT_KEYBOARD
        up.union.ki.wVk = 0
        up.union.ki.wScan = unit
        up.union.ki.dwFlags = _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP
        up.union.ki.time = 0
        up.union.ki.dwExtraInfo = 0
        idx += 1

    if events:
        sent = user32.SendInput(len(events), events, ctypes.sizeof(_INPUT))
        if sent != len(events):
            raise ComputerControlError("Windows SendInput ne poora text type nahi kiya (focus/UIPI check karein).")


def register_computer_use_actions(
    router: SkillRouter,
    *,
    adapter: Optional[ComputerUseAdapter] = None,
    process_launcher: Callable[[str], None] = default_process_launcher,
    url_opener: Callable[[str], None] = default_url_opener,
    youtube_finder: Callable[[str], tuple[str, str]] = find_top_youtube_video,
    text_typer: Callable[[str], None] = default_unicode_typer,
) -> ComputerUseAdapter:
    """Attach safe Windows computer-use actions onto an existing SkillRouter via ComputerUseAdapter."""
    cu_adapter = adapter or ComputerUseAdapter(
        app_launcher=process_launcher,
        url_opener=url_opener,
    )

    def _run_via_adapter(task_type: str, params: dict, *, confirmed: bool = True) -> str:
        res = cu_adapter.execute(ComputerUseTask(task_type=task_type, params=params), confirmed=confirmed)
        if not res.ok:
            raise ComputerControlError(res.message)
        return res.message

    def _open_app(app_name: str) -> str:
        return _run_via_adapter("open_app", {"app_name": app_name}, confirmed=True)

    def _open_url(url: str) -> str:
        return _run_via_adapter("open_url", {"url": url}, confirmed=True)

    def _list_windows() -> str:
        return _run_via_adapter("list_windows", {}, confirmed=False)

    def _focus_window(title: str) -> str:
        return _run_via_adapter("focus_window", {"title": title}, confirmed=True)

    def _youtube_play(query: str) -> str:
        url, title = youtube_finder(query)
        safe = validate_safe_url(url)
        url_opener(safe)
        if "/watch?v=" in safe:
            label = f"'{title}'" if title else f"'{query}'"
            return f"YouTube par top result {label} play kar diya gaya hai."
        return f"Direct video nahi mila, isliye YouTube par '{query}' ke search results open kar diye gaye hain."

    def _google_search(query: str) -> str:
        url = build_google_search_url(query)
        url_opener(url)
        return f"Google par '{query}' search open kar diya gaya hai."

    def _type_text(text: str, target_window: str = "") -> str:
        clean = text or ""
        if not clean.strip():
            raise ComputerControlError("Type karne ke liye text khali hai.")
        if len(clean) > MAX_TYPE_CHARS:
            raise ComputerControlError(f"Security limit: Ek baar me max {MAX_TYPE_CHARS} characters type ho sakte hain.")
        if target_window.strip():
            res = cu_adapter.execute(
                ComputerUseTask("focus_window", {"title": target_window.strip()}),
                confirmed=True,
            )
            if not res.ok:
                raise ComputerControlError(f"Window focus nahi hui: {res.message}")
        text_typer(clean)
        where = f"'{target_window}' me " if target_window.strip() else "active window me "
        return f"{where}{len(clean)} characters type kar diye gaye hain."

    router.register(
        ActionSpec(
            action_id="windows.list_windows",
            skill_id="computer",
            description="List currently visible top-level Windows applications (read-only).",
            permission="SAFE_READ",
            handler=_list_windows,
        )
    )
    router.register(
        ActionSpec(
            action_id="windows.focus_window",
            skill_id="computer",
            description="Restore and focus an open window by title (requires user confirmation).",
            params=(ParamSpec("title", "str", required=True, description="Window title or keyword"),),
            permission="CONFIRM",
            handler=_focus_window,
        )
    )
    router.register(
        ActionSpec(
            action_id="apps.open",
            skill_id="computer",
            description="Open an allowlisted desktop application (requires user confirmation).",
            params=(
                ParamSpec(
                    name="app_name",
                    param_type="str",
                    required=True,
                    description="Allowlisted app name",
                    choices=ALLOWED_APP_NAMES,
                ),
            ),
            permission="CONFIRM",
            handler=_open_app,
        )
    )
    router.register(
        ActionSpec(
            action_id="browser.open_url",
            skill_id="computer",
            description="Open a safe http/https URL in the default browser (requires user confirmation).",
            params=(
                ParamSpec(
                    name="url",
                    param_type="str",
                    required=True,
                    description="Full https:// URL or domain like youtube.com",
                ),
            ),
            permission="CONFIRM",
            handler=_open_url,
        )
    )
    router.register(
        ActionSpec(
            action_id="system.get_hardware_status",
            skill_id="system",
            description="Report live Windows RAM usage percent and free space on C: and D: drives.",
            permission="SAFE_READ",
            handler=get_hardware_status_text,
        )
    )
    router.register(
        ActionSpec(
            action_id="browser.youtube_play",
            skill_id="computer",
            description=(
                "Search YouTube for a song/video query and automatically open and play the TOP best result "
                "(requires user confirmation). Use this whenever user says yt/youtube khol kar song/video play karo."
            ),
            params=(ParamSpec("query", "str", required=True, description="Song or video search query"),),
            permission="CONFIRM",
            handler=_youtube_play,
        )
    )
    router.register(
        ActionSpec(
            action_id="browser.google_search",
            skill_id="computer",
            description=(
                "Open Google Search in the browser with the user's query "
                "(requires user confirmation). Use this whenever user asks to search something on Google."
            ),
            params=(ParamSpec("query", "str", required=True, description="Google search query"),),
            permission="CONFIRM",
            handler=_google_search,
        )
    )
    router.register(
        ActionSpec(
            action_id="input.type_text",
            skill_id="computer",
            description=(
                "Automatically type Unicode text (English/Hinglish/Hindi) into the active window or a named "
                "target window (requires user confirmation). Max 500 characters."
            ),
            params=(
                ParamSpec("text", "str", required=True, description="Exact text to type"),
                ParamSpec("target_window", "str", required=False, description="Optional window title to focus first"),
            ),
            permission="CONFIRM",
            handler=_type_text,
        )
    )
    return cu_adapter
