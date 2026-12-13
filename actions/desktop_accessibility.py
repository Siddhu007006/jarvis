"""Bounded, local UI Automation for one verified desktop window."""

from pathlib import Path
import json
import subprocess
import sys
import sysconfig


_MEDIA_ACTIONS = {
    "play": {"resume", "resume playback"},
    "pause": {"pause", "pause playback"},
}


def request_uia(window, operation, **arguments):
    """Run the accessibility provider in a bounded, owned native Python child."""
    shortcut = {
        "hwnd": window["hwnd"], "pid": window["pid"], "created": window["created"],
        "operation": operation, **arguments,
    }
    entry = "import site,sys; site.addsitedir(sys.argv[1]); sys.path.insert(0,sys.argv[2]); from actions.desktop_accessibility import main; main()"
    try:
        result = subprocess.run(
            [sys._base_executable, "-I", "-B", "-c", entry, sysconfig.get_path("purelib"),
             str(Path(__file__).resolve().parent.parent)],
            input=json.dumps(shortcut).encode("ascii"), capture_output=True, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        response = json.loads(result.stdout)
        if isinstance(response, dict):
            return response
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except (OSError, ValueError):
        pass
    return {"status": "unavailable"}


def _walk(root):
    """Traverse a bounded subtree without reading edit buffers or text values."""
    pending = [(root, 0)]
    visited = 0
    while pending and visited < 220:
        node, depth = pending.pop()
        if node is None:
            continue
        visited += 1
        if depth:
            pending.append((node.GetNextSiblingControl(), depth))
        if depth < 14:
            pending.append((node.GetFirstChildControl(), depth + 1))
        elif node.GetFirstChildControl() is not None:
            raise ValueError("UI Automation subtree exceeds the depth bound")
        yield node
    if any(node is not None for node, _ in pending):
        raise ValueError("UI Automation subtree exceeds the node bound")


def _media_button(nodes):
    matched = []
    for node in nodes:
        if node.ControlTypeName != "ButtonControl" or not node.IsEnabled or node.IsOffscreen:
            continue
        name = (node.Name or "").strip().casefold()
        for verb, names in _MEDIA_ACTIONS.items():
            if name in names:
                matched.append((verb, node))
    return matched[0] if len(matched) == 1 else (None, None)


def _handle(request):
    import psutil
    import uiautomation as auto
    import win32gui
    import win32process

    hwnd = request["hwnd"]

    def same_window():
        return (win32gui.IsWindow(hwnd)
                and win32process.GetWindowThreadProcessId(hwnd)[1] == request["pid"]
                and psutil.Process(request["pid"]).create_time() == request["created"])

    if not same_window():
        return {"status": "target_changed"}
    with auto.UIAutomationInitializerInThread():
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return {"status": "unavailable"}
        operation = request["operation"]
        if operation == "inspect":
            items = []
            for node in _walk(root):
                role = node.ControlTypeName.removesuffix("Control")
                if role not in {"Button", "MenuItem", "TabItem", "CheckBox", "Slider"} or node.IsOffscreen:
                    continue
                name = (node.Name or "").strip()
                if name:
                    items.append(f"{role}: {name[:80]}")
                if len(items) == 12:
                    break
            return {"status": "ok", "items": items}
        if operation in {"playback_probe", "playback_change"}:
            verb, button = _media_button(_walk(root))
            if button is None:
                return {"status": "state_unknown"}
            state = "Paused" if verb == "play" else "Playing"
            control_id = list(button.GetRuntimeId())
            if operation == "playback_probe":
                return {"status": "ok", "state": state, "control": control_id}
            desired = request["action"]
            if desired not in _MEDIA_ACTIONS or verb != desired or not control_id or control_id != request["control"]:
                return {"status": "target_changed"}
            pattern = button.GetPattern(auto.PatternId.InvokePattern)
            if not same_window() or not pattern or not pattern.Invoke(waitTime=.25):
                return {"status": "unconfirmed"}
            opposite, _ = _media_button(_walk(root))
            if same_window() and opposite and opposite != verb:
                return {"status": "confirmed", "state": "Playing" if desired == "play" else "Paused"}
            return {"status": "unconfirmed"}
        if operation != "scroll" or request["direction"] not in {"up", "down"}:
            return {"status": "unavailable"}
        scrollable = []
        for node in _walk(root):
            if node.IsOffscreen:
                continue
            pattern = node.GetPattern(auto.PatternId.ScrollPattern)
            if pattern and pattern.VerticallyScrollable:
                scrollable.append(pattern)
                if len(scrollable) > 1:
                    return {"status": "ambiguous"}
        if not scrollable:
            return {"status": "unavailable"}
        pattern = scrollable[0]
        before = pattern.VerticalScrollPercent
        down = request["direction"] == "down"
        delta = auto.ScrollAmount.SmallIncrement if down else auto.ScrollAmount.SmallDecrement
        if not same_window() or not pattern.Scroll(auto.ScrollAmount.NoAmount, delta, waitTime=.2):
            return {"status": "unconfirmed"}
        after = pattern.VerticalScrollPercent
        moved = after > before if down else after < before
        return {"status": "confirmed" if moved and same_window() else "unconfirmed"}


def main():
    try:
        result = _handle(json.loads(sys.stdin.buffer.read(8192)))
    except Exception:
        result = {"status": "unavailable"}
    print(json.dumps(result), flush=True)
