"""Scoped desktop operations for the opt-in conversation controller."""

from functools import cached_property
import ctypes
from ctypes import wintypes
import os
import re
import time
from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

from core.action_gateway import ActionInvocationResult, GatewayResult, LocalActionExecutionGateway, TrustedActionRegistry
from core.embodiment import EmbodimentStatus


_APPS = {
    "Spotify": ("spotify.exe",), "Notepad": ("notepad.exe",),
    "Calculator": ("calculatorapp.exe", "calculator.exe", "calc.exe"),
    "File Explorer": ("explorer.exe",), "Edge": ("msedge.exe",), "Chrome": ("chrome.exe",),
    "Firefox": ("firefox.exe",), "VS Code": ("code.exe",), "Paint": ("mspaint.exe",),
}
_ALIASES = {"microsoft edge": "Edge", "google chrome": "Chrome", "visual studio code": "VS Code",
            "explorer": "File Explorer", "calc": "Calculator"}
_MEDIA_IDS = {
    "Spotify": {"spotify.exe", "spotify", "spotifyab.spotifymusic_zpdnekdrzrea0!spotify"},
    "VLC": {"vlc.exe", "vlc"}, "Chrome": {"chrome.exe", "chrome"},
    "Edge": {"msedge.exe", "microsoft.microsoftedge.stable_8wekyb3d8bbwe!microsoftedge"},
    "Firefox": {"firefox.exe", "mozilla.firefox"},
}
_APP_CONTEXT_TTL_S = 8.0


@dataclass(frozen=True)
class AppObservation:
    """One known app label, without window text, URLs or screen content."""
    app: str
    sampled_at: float

    def shareable_label(self, *, authorized):
        age = time.monotonic() - self.sampled_at
        return self.app if authorized and self.app in _APPS and 0 <= age <= _APP_CONTEXT_TTL_S else None


@dataclass(frozen=True)
class ChatOrigin:
    hwnd: int
    pid: int
    created: float
    sampled_at: float

    def matches(self, window):
        return (0 <= time.monotonic() - self.sampled_at <= _APP_CONTEXT_TTL_S
                and (self.hwnd, self.pid, self.created) == (window["hwnd"], window["pid"], window["created"]))


def observe_chat_origin():
    """Remember an external foreground window identity before chat takes focus."""
    try:
        import psutil
        import pywintypes
        import win32gui
        import win32process
    except ImportError:
        return None

    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not pid or pid == os.getpid():
            return None
        created = psutil.Process(pid).create_time()
        if win32gui.GetForegroundWindow() == hwnd and win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
            return ChatOrigin(hwnd, pid, created, time.monotonic())
    except (psutil.Error, pywintypes.error, OSError):
        pass
    return None


def observe_foreground_app(previous=None):
    """Resolve only the current process identity, reusing a fresh WorldState sample."""
    try:
        import psutil
        import pywintypes
        import win32gui
        import win32process
        from core.world_state import get_world_state
    except ImportError:
        return None

    try:
        window = win32gui.GetForegroundWindow()
        if not window:
            return None
        _, pid = win32process.GetWindowThreadProcessId(window)
        if not pid:
            return None
        if pid == os.getpid():
            # The chat takes focus from the app it was opened over. Retain
            # that reading only while Jarvis owns focus and the reading is fresh.
            if (previous and previous.shareable_label(authorized=True)
                    and win32gui.GetForegroundWindow() == window):
                return previous
            return None
        state = get_world_state()
        cached_pid, cached_exe, observed_at = state.active_app_identity() if state else (0, "", 0.)
        now = time.monotonic()
        if cached_pid == pid and 0 <= now - observed_at <= 1.:
            exe = cached_exe.casefold()
        else:
            exe = psutil.Process(pid).name().casefold()
            observed_at = time.monotonic()
        if win32gui.GetForegroundWindow() != window:
            return None
        name = next((name for name, executables in _APPS.items() if exe in executables), None)
        return AppObservation(name, observed_at) if name else None
    except (psutil.Error, pywintypes.error, OSError):
        return None

CAPABILITIES = (
    "I can check battery and volume, identify open or active apps, show a local primary-screen snapshot, "
    "report Black Prince’s renderer status, and read Windows media-session state when Windows exposes it. "
    "On request I can open registered apps, focus or minimize "
    "unambiguous windows, change volume, and explicitly play or pause a Windows media session. "
    "I can inspect accessible controls and scroll a uniquely identifiable area in the current or named window. "
    "I ask before closing a window because it can affect unsaved work. "
    "Registered launch targets: " + ", ".join(_APPS) + "."
)


def _app_name(value):
    value = value.casefold().strip()
    return _ALIASES.get(value) or next((app for app in _APPS if app.casefold() == value), None)


def _media_app(source):
    value = re.split(r"[\\/]", source.casefold())[-1]
    return next((app for app, ids in _MEDIA_IDS.items() if value in ids), None)


def _windows():
    import psutil
    import pywintypes
    import win32gui
    import win32process
    from actions.window_manager import get_all_windows

    rows = []
    for row in get_all_windows():
        hwnd = row["hwnd"]
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid or pid == os.getpid():
                continue
            process = psutil.Process(pid)
            exe = process.name().casefold()
            name = next((app for app, executables in _APPS.items() if exe in executables), exe)
            placement = win32gui.GetWindowPlacement(hwnd)
            rows.append({**row, "app": name, "pid": pid, "created": process.create_time(),
                         "minimized": bool(win32gui.IsIconic(hwnd)), "maximized": placement[1] == 3})
        except (psutil.Error, pywintypes.error, OSError):
            continue
    return rows


class DesktopTools:
    def __init__(self, state, confirm, show_screen, *, embodiment_status=None, embodiment_stance=None, chat_origin=None):
        self._state = state
        self._confirm = confirm
        self._show_screen = show_screen
        self._embodiment_status = embodiment_status or EmbodimentStatus
        self._embodiment_stance = embodiment_stance
        self._chat_origin = chat_origin or (lambda: None)
        self._session_id = str(uuid4())
        self._approvals = {}
        self._turn_id = None
        self._approve_voice = None

    @cached_property
    def _engine(self):
        from core.engine import JarvisEngine

        return JarvisEngine(SimpleNamespace(set_state=lambda _state, _text: None))

    def battery(self):
        return self._engine.read_battery_status()

    def handle(self, kind, target, cancel, *, turn_id=None, approve_voice=None):
        self._turn_id, self._approve_voice = turn_id, approve_voice
        try:
            return self._handle(kind, target, cancel)
        finally:
            self._turn_id = self._approve_voice = None

    def _handle(self, kind, target, cancel):
        self._state.set_state("OBSERVING", "Observing")
        if kind == "capabilities":
            if self._embodiment_status().mode == "live_3d":
                return CAPABILITIES + " Try “take a step forward 5 cm” or “stop moving” with live Black Prince."
            return CAPABILITIES
        if kind == "embodiment_status":
            return self._embodiment_status().describe()
        if kind == "body_stance":
            if cancel.is_set():
                return "The standing movement request was cancelled."
            if self._embodiment_stance is None:
                return "Standing control requires the live Black Prince preview."
            return self._embodiment_stance(target)
        if kind == "unsupported":
            return "That action is outside this desktop build. " + CAPABILITIES
        if kind == "clarify":
            return "Which app or media session should I use? For example, “resume Spotify.”"
        if kind == "battery":
            return self.battery()
        if kind == "screen":
            from actions.screen_vision import capture_screen

            image = capture_screen()
            if image is None:
                return "Screen capture is unavailable."
            if not cancel.is_set():
                self._show_screen(image)
            return "Primary-screen snapshot shown locally."
        if kind == "volume" or kind.startswith("volume_"):
            return self._volume(kind, target, cancel)
        if kind in {"media_status", "play", "pause"}:
            return self._media(kind, target, cancel)
        if kind in {"apps", "active", "app_status"}:
            return self._observe(kind, target)
        if kind in {"inspect_ui", "scroll_up", "scroll_down"}:
            return self._accessible(kind, target, cancel)
        if kind in {"open_play", "open_pause"}:
            if _app_name(target) not in _MEDIA_IDS:
                return "Which supported media application should I open and control?"
            opened = self._window_action("open", target, cancel)
            if not isinstance(opened, GatewayResult):
                return opened
            return f"{opened.value} {self._media(kind[5:], _app_name(target), cancel)}"
        result = self._window_action(kind, target, cancel)
        return str(result.value) if isinstance(result, GatewayResult) else result

    def _execute(self, operation, params, label, action, cancel):
        from core.approval import DurableApprovalProvider

        def gateway_factory(store, scope=None):
            registry = TrustedActionRegistry()
            level = registry.permission_level(operation, params)
            if scope is not None and level in {"L0", "L1", "L3"}:
                return LocalActionExecutionGateway(store, registry=registry, owner_command=scope)

            voice = self._approve_voice if level == "L2" else None
            source = "trusted_voice_handler" if voice else "trusted_desktop_panel"
            if source not in self._approvals:
                self._approvals[source] = DurableApprovalProvider(store, self._session_id, decision_source=source)
            approvals = self._approvals[source]

            def confirm(request):
                self._state.set_state("AWAITING_APPROVAL", "Awaiting approval")
                decision = self._confirm(request.request_id, label, cancel)
                return None if cancel.is_set() else decision

            return LocalActionExecutionGateway(
                store, registry=registry, durable_approvals=approvals, owner_command=scope, confirm=confirm,
                voice_approval=(lambda request: voice(approvals, request, label)) if voice else None,
            )

        if cancel.is_set():
            raise InterruptedError

        def invoke():
            self._state.set_state("EXECUTING", "Executing")
            if cancel.is_set():
                return ActionInvocationResult("Cancelled before the desktop change.", False)
            return action()

        return self._engine._execute_tool_local(
            operation, params, invoke=invoke, gateway_factory=gateway_factory, desktop_turn_id=self._turn_id,
        )

    def _observe(self, kind, target):
        import psutil
        import pywintypes
        import win32gui
        import win32process

        foreground = win32gui.GetForegroundWindow()
        windows = _windows()
        if kind == "apps":
            names = list(dict.fromkeys(row["app"] for row in windows))
            return "Apps with visible windows: " + ", ".join(names[:16]) if names else "No app windows were visible."
        if kind == "app_status":
            app = _app_name(target)
            if app:
                names = _APPS[app]
                running = any((proc.info.get("name") or "").casefold() in names for proc in psutil.process_iter(["name"]))
                visible = sum(row["app"] == app for row in windows)
                return f"{app}: {'running' if running else 'not detected'}, {visible} visible window(s)."
            candidates = [row for row in windows if row["app"].casefold() == target.casefold()]
            return f"{len(candidates)} visible window(s) for {target}." if candidates else "I couldn't identify that app."
        active = next((row for row in windows if row["hwnd"] == foreground), None)
        prefix = "Active window"
        try:
            if win32gui.GetForegroundWindow() != foreground:
                return "Foreground focus changed during the check."
            pid = win32process.GetWindowThreadProcessId(foreground)[1] if foreground else None
            if active and (pid != active["pid"] or psutil.Process(pid).create_time() != active["created"]):
                return "The foreground window changed identity during the check."
            if active is None and pid == os.getpid():
                previous = self._chat_origin()
                active = next((row for row in windows if previous and previous.matches(row)), None)
                if active is None:
                    from core.assistant_identity import assistant_name
                    return f"{assistant_name()} has focus. I don’t have a recent, verified window from before chat opened."
                prefix = "Foreground window before chat"
        except (psutil.Error, pywintypes.error, OSError):
            return "The foreground window became unavailable during the check."
        if active is None:
            return "No active app window was identified."
        placement = "minimized" if active["minimized"] else "maximized" if active["maximized"] else "windowed"
        return f"{prefix}: {active['app']} — {active['title'][:160]} ({placement})."

    def _window_action(self, kind, target, cancel):
        import win32con
        import win32gui

        app = _app_name(target) or _app_name(target.removesuffix(" window"))
        windows = _windows()
        if app:
            candidates = [row for row in windows if row["app"] == app]
        else:
            candidates = [row for row in windows if row["title"].casefold() == target.casefold()]
            if not candidates:
                candidates = [row for row in windows if row["app"].casefold() == target.casefold()]
        if len(candidates) > 1:
            return "More than one window matched. Ask to switch to the exact window title."
        if candidates:
            row = candidates[0]
            app = row["app"]
            hwnd = row["hwnd"]
            verb = {"minimize": "Minimize", "close": "Close"}.get(kind, "Switch to")

            def identity_matches(*fields):
                current = next((w for w in _windows() if w["hwnd"] == hwnd), None)
                return current is not None and all(current[key] == row[key] for key in fields)

            def change():
                if not identity_matches("pid", "created", "title"):
                    return ActionInvocationResult("The selected window changed.", False)
                if kind == "close":
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                    verified = self._wait_for(lambda: not win32gui.IsWindow(hwnd), cancel, timeout=2)
                    return ActionInvocationResult(f"Closed {app}.", verified)
                if kind == "minimize":
                    ctypes.windll.user32.ShowWindowAsync(wintypes.HWND(hwnd), win32con.SW_MINIMIZE)
                    verified = self._wait_for(lambda: bool(win32gui.IsIconic(hwnd)), cancel, timeout=1)
                else:
                    if win32gui.IsIconic(hwnd):
                        ctypes.windll.user32.ShowWindowAsync(wintypes.HWND(hwnd), win32con.SW_RESTORE)
                    win32gui.SetForegroundWindow(hwnd)
                    verified = self._wait_for(lambda: win32gui.GetForegroundWindow() == hwnd, cancel, timeout=1)
                return ActionInvocationResult(f"{verb} {app}: verified.", verified and identity_matches("pid", "created"))

            operation = {"minimize": "desktop_minimize_window", "close": "desktop_close_window"}.get(
                kind, "desktop_focus_window",
            )
            return self._execute(operation, {key: row[key] for key in ("hwnd", "pid", "created", "title")},
                                 f"{verb} {row['title'][:160]}", change, cancel)
        if kind != "open":
            return "I couldn't find a matching open window."
        if app is None:
            return "I couldn't find an existing window. I can launch these registered apps: " + ", ".join(_APPS) + "."

        def launch():
            from actions.app_launcher import open_registered_desktop_app

            open_registered_desktop_app(app)
            verified = self._wait_for(lambda: any(w["app"] == app for w in _windows()), cancel, timeout=5)
            return ActionInvocationResult(f"{app} has a visible window.", verified)

        return self._execute("desktop_open_app", {"app": app}, f"Open {app}", launch, cancel)

    @staticmethod
    def _wait_for(check, cancel, *, timeout):
        deadline = time.monotonic() + timeout
        while not cancel.is_set():
            if check():
                return True
            if time.monotonic() >= deadline:
                break
            cancel.wait(.1)
        return False

    def _select_window(self, target):
        import psutil
        import pywintypes
        import win32gui
        import win32process

        if not target:
            try:
                hwnd = win32gui.GetForegroundWindow()
                if not hwnd:
                    return None
                windows = _windows()
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                if win32gui.GetForegroundWindow() != hwnd:
                    return None
                if pid == os.getpid():
                    previous = self._chat_origin()
                    return next((row for row in windows if previous and previous.matches(row)), None)
                active = next((row for row in windows if row["hwnd"] == hwnd and row["pid"] == pid), None)
                return active if active and psutil.Process(pid).create_time() == active["created"] else None
            except (psutil.Error, pywintypes.error, OSError):
                return None
        name = _app_name(target) or target
        matches = [row for row in _windows() if name.casefold() in {row["app"].casefold(), row["title"].casefold()}]
        return matches[0] if len(matches) == 1 else None

    def _accessible(self, kind, target, cancel):
        from actions.desktop_accessibility import request_uia

        window = self._select_window(target)
        if window is None:
            return "Which visible window should I use? Name the app or its exact window title."
        if kind == "inspect_ui":
            observation = request_uia(window, "inspect")
            items = observation.get("items")
            return (f"Accessible controls in {window['app']}: " + "; ".join(items)
                    if observation.get("status") == "ok" and items else "No accessible controls were found.")
        direction = kind.removeprefix("scroll_")

        def change():
            result = request_uia(window, "scroll", direction=direction)
            return ActionInvocationResult(f"Scrolled {direction} in {window['app']}.", result.get("status") == "confirmed")

        scope = {key: window[key] for key in ("hwnd", "pid", "created")}
        result = self._execute("desktop_scroll", {**scope, "direction": direction},
                               f"Scroll {direction} in {window['app']}", change, cancel)
        return str(result.value) if isinstance(result, GatewayResult) else result

    def _media_via_ui(self, kind, target, cancel):
        from actions.desktop_accessibility import request_uia

        # A UI label alone is insufficient to choose a media target.
        app = next((name for name in _MEDIA_IDS if name.casefold() == target.casefold()), None)
        window = self._select_window(app) if app else None
        if window is None or window["app"] != app or cancel.is_set():
            return "Windows media-session state is unavailable. A unique named player window is needed."
        observation = request_uia(window, "playback_probe")
        if observation.get("status") != "ok":
            return f"I couldn't identify one playback control in {app}."
        current = observation.get("state")
        if current not in {"Playing", "Paused"}:
            return f"{app}'s playback state could not be verified."
        if kind == "media_status":
            return f"{app}'s accessible playback control indicates {current.lower()}."
        wanted = "Playing" if kind == "play" else "Paused"
        if current == wanted:
            return f"{app}'s playback control already indicates {wanted.lower()}."
        control = observation.get("control")
        if not control:
            return f"{app}'s playback state could not be verified."

        def change():
            result = request_uia(window, "playback_change", action=kind, control=control)
            return ActionInvocationResult(
                f"{app}'s playback control now indicates {wanted.lower()}.",
                result.get("status") == "confirmed" and result.get("state") == wanted,
            )

        scope = {key: window[key] for key in ("hwnd", "pid", "created")}
        result = self._execute("desktop_media", {"action": kind, **scope, "control": control},
                               f"{kind.title()} {app} playback", change, cancel)
        return str(result.value) if isinstance(result, GatewayResult) else result

    def _media(self, kind, target, cancel):
        from actions.media_session import media_request

        if cancel.is_set():
            return "Playback step cancelled."
        listed = media_request("list")
        if listed.get("status") != "ok" or listed.get("truncated"):
            if target:
                return self._media_via_ui(kind, target, cancel)
            return f"Windows media-session state is unavailable ({listed.get('status', 'unknown')})."
        sessions = listed.get("sessions") or []
        matched = [row for row in sessions if not target or (_media_app(row["source"]) or "").casefold() == target.casefold()]
        if not matched:
            if target:
                return self._media_via_ui(kind, target, cancel)
            return "No matching Windows media session is visible. Open the player and select something to play first."
        if kind == "media_status":
            return "Windows media: " + ", ".join(
                f"{_media_app(row['source']) or 'Other app'} ({row['state']})" for row in matched[:12]
            ) + "."
        if len(matched) != 1:
            return "More than one media session matched. Which app should I control?"
        row = matched[0]
        label = _media_app(row["source"])
        if label is None:
            return "Windows returned an unidentified media session. Name the playback app to continue."
        wanted = "Playing" if kind == "play" else "Paused"
        if row["state"] == wanted:
            return f"{label} is already {wanted.lower()}."
        if row["state"] not in {"Playing", "Paused", "Stopped"}:
            return f"{label} playback state is unknown. No playback command was sent."

        def change():
            result = media_request(kind, row["source"])
            verified = result.get("status") in {"confirmed", "already"} and result.get("state") == wanted
            return ActionInvocationResult(f"{label} is {wanted.lower()} (verified by Windows).", verified)

        result = self._execute("desktop_media", {"action": kind, "source": row["source"]},
                               f"{'Resume' if kind == 'play' else 'Pause'} {label} playback", change, cancel)
        return str(result.value) if isinstance(result, GatewayResult) else result

    def _volume(self, kind, target, cancel):
        from comtypes import CoInitialize, CoUninitialize
        from pycaw.pycaw import AudioUtilities
        from actions.system_control import _get_volume_interface

        CoInitialize()
        try:
            device = AudioUtilities.GetSpeakers()
            endpoint = _get_volume_interface(device)
            current = round(endpoint.GetMasterVolumeLevelScalar() * 100)
            if kind == "volume":
                return f"Windows volume is {current}%{' (muted)' if endpoint.GetMute() else ''}."
            mute = (kind == "volume_mute") if kind in {"volume_mute", "volume_unmute"} else None
            level = int(target) if kind == "volume_set" else min(100, max(0, current + (10 if kind == "volume_up" else -10)))
            label = ("Mute" if mute else "Unmute") + " default audio output" if mute is not None else f"Set Windows volume to {level}%"

            def change():
                active = AudioUtilities.GetSpeakers()
                if active.id != device.id:
                    return ActionInvocationResult("The default audio device changed.", False)
                output = _get_volume_interface(active)
                if mute is not None:
                    output.SetMute(int(mute), None)
                    verified = bool(output.GetMute()) == mute
                else:
                    output.SetMasterVolumeLevelScalar(level / 100, None)
                    verified = abs(output.GetMasterVolumeLevelScalar() * 100 - level) <= 1
                return ActionInvocationResult(f"{label}: verified.", verified)

            result = self._execute("system_control", {"action": "volume_mute" if mute is not None else "volume_set",
                                                    "device": device.id, "value": mute if mute is not None else level},
                                   label, change, cancel)
            return str(result.value) if isinstance(result, GatewayResult) else result
        finally:
            CoUninitialize()
