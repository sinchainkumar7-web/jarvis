"""Isolated, permission-gated ComputerUseAdapter for Windows 10.

ARCHITECTURE:
- Completely separate from the AI brain (no LLM / provider_client imports).
- Uses ONLY documented Windows APIs via stdlib `ctypes.windll.user32`:
    * EnumWindows, IsWindowVisible, GetWindowTextLengthW, GetWindowTextW
    * GetWindowRect, IsIconic, ShowWindow, SetForegroundWindow
  (Optionally reports if `pywinauto`, `playwright`, or `pyautogui` are installed.)
- Enforces:
    * test_mode=True dry-run preview without touching the OS
    * explicit confirmation requirement for consequential actions
    * cancellation via threading.Event
    * hard timeout guard per execution
    * FileGuard restriction for any filesystem path argument
    * AuditLogger execution logs
    * ZERO unrestricted terminal / shell=True access
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard

RISK_SAFE_READ = "SAFE_READ"
RISK_CONFIRM = "CONFIRM"
SW_RESTORE = 9


class ComputerUseError(RuntimeError):
    """Safe, meaningful error raised on blocked, invalid, or failed tasks."""


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)  # (left, top, right, bottom)
    minimized: bool = False


@dataclass(frozen=True)
class ComputerUseTask:
    task_type: str  # "list_windows" | "focus_window" | "open_app" | "open_url" | "read_approved_path"
    params: dict[str, Any] = field(default_factory=dict)
    timeout_sec: float = 8.0


@dataclass(frozen=True)
class TaskPreview:
    task_type: str
    risk_level: str
    summary: str
    params: dict[str, Any]
    reversible: bool
    backend: str


@dataclass(frozen=True)
class TaskExecutionResult:
    ok: bool
    status: str  # "executed" | "test_mode" | "confirmation_required" | "cancelled" | "timeout" | "blocked" | "error"
    task_type: str
    message: str
    data: Any = None
    elapsed_ms: int = 0
    test_mode: bool = False
    backend: str = "win32-documented"


def detect_backend_availability() -> dict[str, bool]:
    """Honestly report which automation libraries are currently installed."""
    return {
        "win32_ctypes_stdlib": sys.platform == "win32",
        "pywinauto": importlib.util.find_spec("pywinauto") is not None,
        "playwright": importlib.util.find_spec("playwright") is not None,
        "pyautogui": importlib.util.find_spec("pyautogui") is not None,
    }


def _configure_win32_user32():
    """Declare strict 64-bit-safe argtypes/restype on documented user32 APIs."""
    user32 = ctypes.windll.user32
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    return user32, EnumWindowsProc


def _safe_window_title(user32, hwnd: int, current_pid: int) -> str:
    """Read window title without deadlocking on same-process or hung windows."""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == current_pid:
        # Never send synchronous WM_GETTEXT back to our own GUI thread!
        return ""
    WM_GETTEXT = 0x000D
    SMTO_ABORTIFHUNG = 0x0002
    buf = ctypes.create_unicode_buffer(256)
    result = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(
        hwnd,
        WM_GETTEXT,
        len(buf),
        ctypes.cast(buf, ctypes.c_void_p).value or 0,
        SMTO_ABORTIFHUNG,
        150,  # Hard 150ms per-window guard against hung apps
        ctypes.byref(result),
    )
    if not ok:
        return ""
    return buf.value.strip()


def _default_win32_list_windows() -> list[WindowInfo]:
    """Enumerate visible titled top-level windows using documented Win32 APIs."""
    if sys.platform != "win32":
        return []
    user32, EnumWindowsProc = _configure_win32_user32()
    current_pid = os.getpid()
    found: list[WindowInfo] = []

    def _callback(hwnd: int, _lparam: int) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title = _safe_window_title(user32, hwnd, current_pid)
            if not title:
                return True
            rect_st = wintypes.RECT()
            rect = (0, 0, 0, 0)
            if user32.GetWindowRect(hwnd, ctypes.byref(rect_st)):
                rect = (rect_st.left, rect_st.top, rect_st.right, rect_st.bottom)
            minimized = bool(user32.IsIconic(hwnd))
            found.append(WindowInfo(hwnd=int(hwnd), title=title, rect=rect, minimized=minimized))
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    return found


def _default_win32_focus_window(hwnd: int) -> bool:
    """Restore (if minimized) and focus a window using documented Win32 APIs."""
    if sys.platform != "win32":
        return False
    user32, _ = _configure_win32_user32()
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    return bool(user32.SetForegroundWindow(hwnd))


_TASK_RISKS: dict[str, tuple[str, bool]] = {
    "list_windows": (RISK_SAFE_READ, True),
    "focus_window": (RISK_CONFIRM, True),
    "open_app": (RISK_CONFIRM, False),
    "open_url": (RISK_CONFIRM, False),
    "check_approved_path": (RISK_SAFE_READ, True),
}


class ComputerUseAdapter:
    """Safe, cancelable, timeout-guarded Windows computer-use execution adapter."""

    def __init__(
        self,
        *,
        file_guard: Optional[FileGuard] = None,
        audit_logger: Optional[AuditLogger] = None,
        window_lister: Callable[[], list[WindowInfo]] = _default_win32_list_windows,
        window_focuser: Callable[[int], bool] = _default_win32_focus_window,
        app_launcher: Optional[Callable[[str], None]] = None,
        url_opener: Optional[Callable[[str], None]] = None,
        test_mode: bool = False,
    ) -> None:
        self.file_guard = file_guard
        self.audit = audit_logger
        self._list_windows = window_lister
        self._focus_window = window_focuser
        self._app_launcher = app_launcher
        self._url_opener = url_opener
        self.test_mode = test_mode
        self.backend_name = "win32-documented"

    def _log(self, action: str, status: str, target: str, detail: str = "") -> None:
        if self.audit is not None:
            self.audit.record(action, status, target, detail[:220])

    def _validate_path_if_present(self, params: dict[str, Any]) -> None:
        if "path" not in params:
            return
        raw_path = str(params.get("path") or "").strip()
        if not raw_path:
            raise ComputerUseError("Path argument khali hai.")
        if self.file_guard is None:
            raise ComputerUseError("Filesystem access blocked: FileGuard configured nahi hai.")
        try:
            target_p = Path(raw_path)
            if target_p.is_file():
                self.file_guard.validate_file_read(target_p)
            else:
                self.file_guard.validate_folder_access(target_p)
        except FileAccessDeniedError as exc:
            raise ComputerUseError(f"Security block: {exc}") from exc

    def preview(self, task: ComputerUseTask) -> TaskPreview:
        """Build a clear human-readable preview BEFORE executing any task."""
        if task.task_type not in _TASK_RISKS:
            raise ComputerUseError(
                f"Task '{task.task_type}' supported nahi hai. Allowed: {', '.join(sorted(_TASK_RISKS))}."
            )
        risk, reversible = _TASK_RISKS[task.task_type]
        self._validate_path_if_present(task.params)

        if task.task_type == "list_windows":
            summary = "Open visible Windows top-level windows ki list read karega (read-only)."
        elif task.task_type == "focus_window":
            target = str(task.params.get("title") or "").strip()
            if not target:
                raise ComputerUseError("'focus_window' ke liye 'title' parameter zaroori hai.")
            summary = f"Title '{target}' match karne wali window ko restore karke foreground me layega."
        elif task.task_type == "open_app":
            app = str(task.params.get("app_name") or "").strip()
            summary = f"Allowlisted app '{app}' ko launch karega (shell=False)."
        elif task.task_type == "open_url":
            url = str(task.params.get("url") or "").strip()
            summary = f"Default browser me safe URL '{url}' open karega."
        else:
            path = str(task.params.get("path") or "").strip()
            summary = f"Approved folder policy ke under path '{path}' verify karega (read-only)."

        return TaskPreview(
            task_type=task.task_type,
            risk_level=risk,
            summary=summary,
            params=dict(task.params),
            reversible=reversible,
            backend=self.backend_name,
        )

    def execute(
        self,
        task: ComputerUseTask,
        *,
        confirmed: bool = False,
        stop_event: Optional[threading.Event] = None,
        test_mode: Optional[bool] = None,
    ) -> TaskExecutionResult:
        """Execute one task safely with preview validation, confirmation, cancel & timeout."""
        t0 = time.perf_counter()
        effective_test_mode = self.test_mode if test_mode is None else bool(test_mode)

        if stop_event is not None and stop_event.is_set():
            self._log("COMPUTER_USE", "CANCELLED", task.task_type, "Cancelled before start")
            return TaskExecutionResult(
                ok=False,
                status="cancelled",
                task_type=task.task_type,
                message="Task start hone se pehle cancel kar diya gaya.",
                test_mode=effective_test_mode,
                backend=self.backend_name,
            )

        try:
            prev = self.preview(task)
        except ComputerUseError as exc:
            self._log("COMPUTER_USE", "BLOCKED", task.task_type, str(exc))
            return TaskExecutionResult(
                ok=False,
                status="blocked",
                task_type=task.task_type,
                message=str(exc),
                test_mode=effective_test_mode,
                backend=self.backend_name,
            )

        if effective_test_mode:
            self._log("COMPUTER_USE", "OK", task.task_type, f"TEST_MODE preview: {prev.summary}")
            return TaskExecutionResult(
                ok=True,
                status="test_mode",
                task_type=task.task_type,
                message=f"[TEST MODE] {prev.summary}",
                data={"preview": prev},
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                test_mode=True,
                backend=self.backend_name,
            )

        if prev.risk_level == RISK_CONFIRM and not confirmed:
            self._log("COMPUTER_USE", "BLOCKED", task.task_type, "Confirmation required")
            return TaskExecutionResult(
                ok=False,
                status="confirmation_required",
                task_type=task.task_type,
                message=f"Confirmation zaroori hai: {prev.summary}",
                data={"preview": prev},
                backend=self.backend_name,
            )

        box: dict[str, Any] = {}
        err_box: dict[str, BaseException] = {}

        def _runner() -> None:
            try:
                if stop_event is not None and stop_event.is_set():
                    box["cancelled"] = True
                    return
                box["result"] = self._dispatch(task, stop_event)
            except BaseException as exc:  # noqa: BLE001
                err_box["err"] = exc

        worker = threading.Thread(target=_runner, daemon=True)
        worker.start()
        worker.join(timeout=max(0.2, float(task.timeout_sec)))
        elapsed = int((time.perf_counter() - t0) * 1000)

        if worker.is_alive():
            if stop_event is not None:
                stop_event.set()
            self._log("COMPUTER_USE", "ERROR", task.task_type, f"Timeout after {task.timeout_sec}s")
            return TaskExecutionResult(
                ok=False,
                status="timeout",
                task_type=task.task_type,
                message=f"Task '{task.task_type}' timeout ho gaya ({task.timeout_sec}s).",
                elapsed_ms=elapsed,
                backend=self.backend_name,
            )

        if box.get("cancelled") or (stop_event is not None and stop_event.is_set()):
            self._log("COMPUTER_USE", "CANCELLED", task.task_type, "Cancelled during run")
            return TaskExecutionResult(
                ok=False,
                status="cancelled",
                task_type=task.task_type,
                message=f"Task '{task.task_type}' cancel kar diya gaya.",
                elapsed_ms=elapsed,
                backend=self.backend_name,
            )

        if "err" in err_box:
            exc = err_box["err"]
            self._log("COMPUTER_USE", "ERROR", task.task_type, f"{exc.__class__.__name__}: {exc}")
            return TaskExecutionResult(
                ok=False,
                status="error",
                task_type=task.task_type,
                message=str(exc),
                elapsed_ms=elapsed,
                backend=self.backend_name,
            )

        msg, data = box["result"]
        self._log("COMPUTER_USE", "OK", task.task_type, f"{msg} ({elapsed}ms)")
        return TaskExecutionResult(
            ok=True,
            status="executed",
            task_type=task.task_type,
            message=msg,
            data=data,
            elapsed_ms=elapsed,
            backend=self.backend_name,
        )

    def _dispatch(
        self,
        task: ComputerUseTask,
        stop_event: Optional[threading.Event],
    ) -> tuple[str, Any]:
        if task.task_type == "list_windows":
            windows = self._list_windows()
            titles = [w.title for w in windows[:25]]
            if not titles:
                return "Abhi koi visible window nahi mili.", []
            return f"{len(windows)} open windows mili: " + "; ".join(titles[:10]), [
                {"hwnd": w.hwnd, "title": w.title, "rect": list(w.rect), "minimized": w.minimized}
                for w in windows[:25]
            ]

        if task.task_type == "focus_window":
            target = str(task.params.get("title") or "").strip().lower()
            windows = self._list_windows()
            if stop_event is not None and stop_event.is_set():
                raise ComputerUseError("Cancelled.")
            exact = [w for w in windows if w.title.lower() == target]
            partial = [w for w in windows if target in w.title.lower()]
            matches = exact or partial
            if not matches:
                raise ComputerUseError(f"'{task.params.get('title')}' naam ki koi open window nahi mili.")
            chosen = matches[0]
            ok = self._focus_window(chosen.hwnd)
            info = {"hwnd": chosen.hwnd, "title": chosen.title, "rect": list(chosen.rect), "focused": ok}
            if ok:
                return f"Window '{chosen.title}' ko foreground me la diya gaya hai.", info
            return (
                f"Window '{chosen.title}' mili, par Windows foreground lock ne focus block kar diya.",
                info,
            )

        if task.task_type == "open_app":
            from core.computer_control import default_process_launcher, resolve_allowed_app_executable

            app_name = str(task.params.get("app_name") or "").strip()
            exe = resolve_allowed_app_executable(app_name)
            launcher = self._app_launcher or default_process_launcher
            launcher(exe)
            return f"Allowlisted app '{app_name}' launch kar diya gaya hai.", {"app_name": app_name, "exe": exe}

        if task.task_type == "open_url":
            from core.computer_control import default_url_opener, validate_safe_url

            safe_url = validate_safe_url(str(task.params.get("url") or ""))
            opener = self._url_opener or default_url_opener
            opener(safe_url)
            return f"Browser me '{safe_url}' open kar diya gaya hai.", {"url": safe_url}

        if task.task_type == "check_approved_path":
            p = Path(str(task.params["path"])).resolve()
            return f"Path '{p}' approved folder policy ke under valid hai.", {"path": str(p)}

        raise ComputerUseError(f"Unsupported task '{task.task_type}'.")
