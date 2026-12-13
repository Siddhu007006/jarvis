"""Native transparent 3D companion driven by the desktop EventBus."""

from collections import Counter
from dataclasses import replace
import logging
from math import sin, sqrt
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory, gettempdir
from time import monotonic
from uuid import uuid4

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QRect, QSettings, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPixmap, QQuaternion, QSurfaceFormat, QVector3D
from PyQt6.QtQuick import QQuickView
from PyQt6.QtQml import QQmlListReference
from PyQt6.QtWidgets import QLabel, QMenu

from core.avatar_asset import BREATH_EXPRESSION, DEFAULT_AVATAR, LIVE_AVATAR, load_desktop_avatar
from core.embodiment import EmbodimentStatus
from core.events import Event
from core.resource_manager import MemoryPressure, get_resource_manager


log = logging.getLogger(__name__)
_SCENE = Path(__file__).with_name("avatar_scene.qml")
_PORTRAIT = DEFAULT_AVATAR.with_name("black-prince-portrait-v2.png")
_ASSET_LOAD_TIMEOUT_S = 10.0
_ACTIVE_POLL_MS = 2500
_RECOVERY_POLL_MS = 5000
_SIZES = {"Small": (214, 314), "Medium": (280, 410), "Large": (356, 518)}
_ANGLES = {"Front": 0., "Slight angle": -5., "Left three-quarter": -32., "Right three-quarter": 32.}
_QUALITY = {
    MemoryPressure.NORMAL: (33, 1.0),
    MemoryPressure.MODERATE: (66, 1.0),
    MemoryPressure.HIGH: (125, 1.0),
}
_POSE = {
    "IDLE": (0, 0, 0, 0),
    "LISTENING": (-6, 0, -5, 8),
    "PROCESSING": (-3, 10, 7, 12),
    "SPEAKING": (0, 0, -2, 13),
    "OBSERVING": (2, -10, 3, 5),
    "EXECUTING": (4, 4, 1, 18),
    "AWAITING_APPROVAL": (-3, -4, 5, 5),
    "ERROR": (4, 0, 3, 0),
}


class _AvatarInput:
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._grab_offset = event.globalPosition().toPoint() - self.position()
            self._drag_origin = self.position()
            event.accept()
        elif event.button() == Qt.MouseButton.RightButton:
            self._controller.show_menu(event.globalPosition().toPoint())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._grab_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.setPosition(event.globalPosition().toPoint() - self._grab_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._grab_offset is not None:
            self._grab_offset = None
            self._controller.remember_position()
            if self is self._controller._portrait and self._drag_origin == self.position():
                self._controller._open_chat()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


class AvatarWindow(_AvatarInput, QQuickView):
    def __init__(self, controller):
        super().__init__()
        self._controller = controller
        self._grab_offset = None
        from core.assistant_identity import assistant_name
        self.setTitle(f"{assistant_name()} desktop companion")
        self.setColor(QColor(0, 0, 0, 0))
        surface = QSurfaceFormat(self.format())
        surface.setAlphaBufferSize(8)
        self.setFormat(surface)
        self.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        self.setPersistentGraphics(False)
        self.setPersistentSceneGraph(False)


class AvatarPortrait(_AvatarInput, QLabel):
    """A raster fallback with no Quick scene, pose worker or animation timer."""

    def __init__(self, controller, image):
        super().__init__()
        self._controller = controller
        self._grab_offset = None
        self._image = image
        self.setWindowTitle("Black Prince")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setToolTip("Black Prince · live 3D paused · click to open chat")
        self._paused_label = QLabel("Live 3D paused", self)
        self._paused_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._paused_label.setStyleSheet("color: white; background: #38303d; border-radius: 8px; padding: 3px 9px;")
        self._paused_label.adjustSize()

    def position(self):
        return self.pos()

    def setPosition(self, *position):
        self.move(*position)

    def setFlags(self, flags):
        self.setWindowFlags(flags)

    def resizeEvent(self, event):
        self._paused_label.move((event.size().width() - self._paused_label.width()) // 2,
                                event.size().height() - self._paused_label.height() - 6)
        super().resizeEvent(event)

    def paintEvent(self, event):
        # Draw the original through Qt's device-pixel transform once, avoiding a
        # logical-size thumbnail that Windows must upscale again at fractional DPI.
        bounds = self.contentsRect()
        size = self._image.size().scaled(bounds.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRect(QPoint(), size)
        target.moveCenter(bounds.center())
        qpaint = QPainter(self)
        qpaint.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        qpaint.drawPixmap(target, self._image, self._image.rect())
        qpaint.end()


class AvatarController(QObject):
    click_through_changed = pyqtSignal(bool)
    status_changed = pyqtSignal(str)
    stance_requested = pyqtSignal(str)

    def __init__(self, island, bus, preferences, path=DEFAULT_AVATAR, *, report, open_chat, talk, cancel,
                 manager=None, static_pose=False, live_pose=False, asset_loader=load_desktop_avatar,
                 compact_start=False):
        super().__init__(island)
        self._app = QGuiApplication.instance()
        self._previous_quit_policy = self._app.quitOnLastWindowClosed()
        self._app.setQuitOnLastWindowClosed(False)
        self._bus = bus
        self._preferences = QSettings(str(preferences), QSettings.Format.IniFormat)
        self._manager = manager if manager is not None else get_resource_manager()
        self._path = Path(path)
        self._asset_loader = asset_loader
        self._static_pose = static_pose
        self._live_pose = live_pose
        self._compact_start = (
            compact_start and not static_pose and self._path.resolve() == LIVE_AVATAR.resolve()
            and sys.platform == "win32" and os.environ.get("OPENBLAS_NUM_THREADS") == "1"
            and os.environ.get("QSG_RENDER_LOOP", "basic") == "basic"
            and os.environ.get("QSG_RHI_BACKEND", "d3d11") == "d3d11"
            and os.environ.get("QT_QUICK_BACKEND", "") != "software"
            and os.environ.get("QSG_RHI_PREFER_SOFTWARE_RENDERER", "0") == "0"
        )
        self._startup_lease = None
        self._presence = None
        self._movement_interrupted = ""
        self._pose_bindings = ()
        self._hip_position = None
        self.stance_requested.connect(self._queue_stance, Qt.ConnectionType.QueuedConnection)
        self._quality_pressure = MemoryPressure.NORMAL
        self._report = report
        self._open_chat = open_chat
        self._talk = talk
        self._cancel = cancel
        self.view = None
        self._portrait = None
        self._portrait_supported = self._path.resolve() in (DEFAULT_AVATAR.resolve(), LIVE_AVATAR.resolve())
        self._subject = "Black Prince" if self._portrait_supported else "The desktop companion"
        self._status = EmbodimentStatus(subject=self._subject, phase="hidden")
        self._sample = None
        self._load_attempts = 0
        self._recovery_passes = 0
        self._interrupted = False
        self._temporary = None
        self._asset = None
        self._rig = None
        self._load_deadline = None
        self._morphs = []
        self._last_rotations = {}
        self._last_weights = {}
        self._pose_from = self._pose_to = None
        self._render_between_samples = False
        self._last_badge = None
        self._menu = None
        self._wanted = False
        self._closed = False
        self._suspended = False
        self._started_at = monotonic()
        self._previous_frame = self._started_at
        self._state = ("IDLE", "")
        self._level = 0.0
        self._mouth = 0.0
        self._head = [0.0, 0.0, 0.0]
        self._hair = {}
        self._subscriptions = [
            bus.on(Event.STATE_CHANGED, self._on_state),
            bus.on(Event.SPEECH_OUTPUT_LEVEL, self._on_speech_level),
        ]
        self._size = self._preferences.value("size", "Medium")
        if self._size not in _SIZES:
            self._size = "Medium"
        self._camera_angle = "Slight angle" if live_pose and not static_pose else "Front"
        self._always_on_top = self._preferences.value("onTop", True, type=bool)
        self._click_through = self._preferences.value("clickThrough", False, type=bool)
        self._frames = QTimer(self)
        self._frames.timeout.connect(self._animate)
        self._pressure = QTimer(self)
        self._pressure.setInterval(_ACTIVE_POLL_MS)
        self._pressure.timeout.connect(self.refresh_pressure)

    def _on_state(self, change):
        self._state = change["new"], change["text"]
        if change["new"] != "SPEAKING":
            self._level = 0.

    def _on_speech_level(self, level):
        self._level = float(level)

    def toggle(self):
        self.set_visible(not self._wanted)

    @property
    def available(self):
        return self.view is not None or self._portrait is not None

    def status(self):
        # One immutable value is published by the Qt thread. Chat never reads a Qt object.
        return self._status

    def _publish_status(self, phase, reason="", *, retry=False):
        sample = self._sample
        available = getattr(sample, "available_mib", None)
        commit = getattr(sample, "commit_headroom_bytes", None)
        movement = self._presence.stance_status if phase == "active" and self._presence is not None else ""
        status = EmbodimentStatus(
            subject=self._subject, phase=phase, reason=reason,
            loaded=phase == "active", renderer_active=phase == "active",
            portrait_visible=self._portrait is not None,
            mode=("static_3d" if self._static_pose else "live_3d") if phase == "active" else (
                "portrait" if self._portrait is not None else "none"
            ),
            asset_variant=self._asset.desktop_variant if phase == "active" and self._asset is not None else None,
            movement=movement or self._movement_interrupted,
            load_attempts=self._load_attempts, retry_seconds=_RECOVERY_POLL_MS / 1000. if retry else None,
            pressure=sample.pressure.value if sample else None, available_mib=available,
            commit_headroom_mib=commit / 2**20 if commit is not None else None,
        )
        previous = self._status
        self._status = status
        if status.describe() != previous.describe() or status.load_attempts != previous.load_attempts:
            log.info("Companion phase=%s pressure=%s available_mib=%s commit_headroom_mib=%s "
                     "load_attempts=%d retry_s=%s reason=%s", phase, status.pressure,
                     round(available, 1) if available is not None else None,
                     round(status.commit_headroom_mib, 1) if commit is not None else None,
                     status.load_attempts, status.retry_seconds, reason)
            self.status_changed.emit(status.describe())

    def request_stance(self, request):
        status = self.status()
        if status.mode != "live_3d" or status.asset_variant not in ("compact", "full"):
            return "Standing control requires an admitted live Black Prince view."
        order, _, amount = request.partition(" ")
        if order in ("turn-left", "turn-right"):
            if not amount.isdecimal() or len(amount) > 3 or not 1 <= int(amount) <= 12:
                return "The standing preview accepts turns from 1 to 12 degrees."
        elif request.startswith("step-"):
            from BlackPrince.runtime.locomotion import StepGoal

            try:
                StepGoal.from_request(request)
            except ValueError as error:
                return str(error)
        elif request not in ("shift-left", "shift-right", "lean-forward", "center", "stop-steps"):
            return "That standing movement is outside the supported preview."
        self.stance_requested.emit(request)
        if request.startswith("step-") or request == "stop-steps":
            return "Foot placement request submitted. Ask where Black Prince is for execution status."
        return "Standing movement requested. Ask where Black Prince is for execution status."

    def _queue_stance(self, request):
        if self._presence is None:
            self._report("The standing request ended because live 3D is unavailable.")
            return
        try:
            self._presence.request_stance(request)
        except ValueError as error:
            self._report(str(error))
            return
        self._movement_interrupted = ""
        self._publish_status("active", self._quality_note())

    def set_visible(self, visible):
        if self._closed or visible == self._wanted:
            return
        self._wanted = visible
        if visible:
            self._pressure.setInterval(_ACTIVE_POLL_MS)
            self._pressure.start()
            self.refresh_pressure()
        else:
            self._pressure.stop()
            self._suspended = self._interrupted = False
            self._recovery_passes = 0
            self._release_view()
            self._release_portrait()
            self._publish_status("hidden")

    def _defer(self, reason, *, portrait=False):
        first_block = not self._suspended or self._status.portrait_visible
        self._interrupted = self._interrupted or self.view is not None
        if self.view is not None:
            self._release_view()
        self._suspended = True
        self._recovery_passes = 0
        self._pressure.setInterval(_RECOVERY_POLL_MS)
        if portrait and self._portrait_supported:
            self._show_portrait()
        else:
            self._release_portrait()
        phase = "suspended" if self._interrupted else "deferred"
        self._publish_status(phase, reason, retry=True)
        if first_block and not self.available:
            self._open_chat()

    def refresh_pressure(self):
        if not self._wanted:
            return
        try:
            self._sample = self._manager.sample()
        except Exception:
            self._sample = None
            self._defer("A current ResourceManager sample is unavailable.")
            return
        pressure = self._sample.pressure
        self._quality_pressure = pressure
        try:
            if self._compact_start:
                reason = self._manager.compact_avatar_block(self._sample, startup=self.view is None)
            elif pressure == MemoryPressure.CRITICAL or (pressure == MemoryPressure.HIGH and self._rig is None):
                reason = f"ResourceManager reports {pressure.value} memory pressure."
            else:
                reason = None
            if reason is None and self.view is None and getattr(self._manager, "wake_start_pending", False) is True:
                self._pressure.setInterval(_RECOVERY_POLL_MS)
                self._publish_status("deferred", "Waiting for wake-word initialization.", retry=True)
                if not self.available:
                    self._open_chat()
                return
            if reason:
                self._defer(reason, portrait=pressure != MemoryPressure.CRITICAL)
                return
            if self.view is None:
                if self._compact_start and pressure == MemoryPressure.HIGH:
                    self._suspended = True
                if self._suspended:
                    self._recovery_passes += 1
                    if self._recovery_passes < 2:
                        self._pressure.setInterval(_RECOVERY_POLL_MS)
                        if self._portrait_supported:
                            self._show_portrait()
                        self._publish_status("recovering", "Waiting for a second safe ResourceManager sample.", retry=True)
                        return
                if self._compact_start:
                    decision = self._manager.request_compact_avatar_start(uuid4().hex)
                    self._sample = decision.snapshot
                    self._quality_pressure = pressure = self._sample.pressure
                    if not decision.admitted:
                        self._defer(decision.reason, portrait=pressure != MemoryPressure.CRITICAL)
                        return
                    self._startup_lease = decision.lease
                self._load_attempts += 1
                self._publish_status("loading")
                self._show_view()
                self._pressure.setInterval(_ACTIVE_POLL_MS)
            self._apply_render_quality(self.view.rootObject())
            if self._rig is not None:
                self._publish_status("active", self._quality_note())
        except Exception as exc:
            self._fail(f"Companion unavailable. {exc}" if isinstance(exc, ValueError)
                       else f"Companion unavailable ({type(exc).__name__}).")

    def _apply_render_quality(self, root):
        pressure = self._quality_pressure
        interval, scale = _QUALITY[pressure]
        if self._live_pose and not self._static_pose and pressure == MemoryPressure.MODERATE:
            interval //= 2
        root.setProperty("renderScale", scale)
        root.setProperty("constrainPixels", pressure == MemoryPressure.HIGH)
        root.setProperty("multisample", pressure != MemoryPressure.HIGH)
        if (not self._static_pose or self._rig is None) and (
            self._frames.interval() != interval or not self._frames.isActive()
        ):
            self._frames.start(interval)

    def _fail(self, message):
        self._wanted = False
        self._pressure.stop()
        self._release_view()
        self._release_portrait()
        self._publish_status("unavailable", message)
        self._report(message)
        self._open_chat()

    def _quality_note(self):
        if self._static_pose:
            return ("It is the static preview."
                    if self._quality_pressure != MemoryPressure.HIGH else
                    "It is the static preview at reduced resolution.")
        if self._quality_pressure == MemoryPressure.HIGH:
            return "The live view is using low-power animation with hair physics paused."
        if self._quality_pressure == MemoryPressure.MODERATE:
            return "The live view retains native resolution and interpolates between motor updates."
        return ""

    def _show_portrait(self):
        if self._portrait is not None:
            return
        image = QPixmap(str(_PORTRAIT))
        if image.isNull():
            return
        self._portrait = AvatarPortrait(self, image)
        self._apply_window_flags()
        self._portrait.resize(*_SIZES[self._size])
        self._restore_position()
        self._portrait.show()

    def _release_portrait(self, *, final=False):
        portrait, self._portrait = self._portrait, None
        if portrait is not None:
            if self.view is None:
                self._preferences.setValue("position", portrait.position())
            portrait.close()
            portrait.deleteLater()
            if final:
                QCoreApplication.sendPostedEvents(portrait, QEvent.Type.DeferredDelete)

    def _show_view(self):
        # Qt's internal mesh URLs lose loaded buffers when the temp path contains a fragment.
        safe_directory = DEFAULT_AVATAR.parent if "#" in gettempdir() else None
        self._temporary = TemporaryDirectory(prefix="jarvis-avatar-", dir=safe_directory)
        local_glb = Path(self._temporary.name) / "avatar.glb"
        if self._asset_loader is load_desktop_avatar:
            self._asset = load_desktop_avatar(self._path, stage=local_glb)
        else:
            asset = self._asset_loader(self._path)
            local_glb.write_bytes(asset.payload)
            self._asset = replace(asset, payload=b"")
            del asset
        if self._asset.desktop_profile == "black-prince-live":
            self._live_pose = True
        if self._asset.desktop_profile == "black-prince-bind":
            self._static_pose = True
        view = self.view = AvatarWindow(self)
        self._apply_window_flags()
        view.resize(*_SIZES[self._size])
        self._restore_position()
        # Avoid creating full-resolution buffers (and MSAA) before reduced mode applies.
        view.setInitialProperties({"renderScale": _QUALITY[self._quality_pressure][1],
                                   "constrainPixels": self._quality_pressure == MemoryPressure.HIGH,
                                   "multisample": self._quality_pressure != MemoryPressure.HIGH,
                                   "cameraYaw": _ANGLES[self._camera_angle]})
        view.setSource(QUrl.fromLocalFile(str(_SCENE)))
        root = view.rootObject()
        if root is None:
            raise ValueError("The installed Qt Quick 3D scene could not be initialized.")
        root.setProperty("assetUrl", QUrl.fromLocalFile(str(local_glb)))
        if root.property("loadStatus") == 2:
            raise ValueError("Qt could not load the selected avatar geometry.")
        self._load_deadline = monotonic() + _ASSET_LOAD_TIMEOUT_S
        view.show()
        self._previous_frame = monotonic()

    def _restore_position(self):
        window = self.view or self._portrait
        screen = QGuiApplication.primaryScreen()
        saved = self._preferences.value("position", None)
        if isinstance(saved, QPoint):
            screen = QGuiApplication.screenAt(saved) or screen
        area = screen.availableGeometry()
        if not isinstance(saved, QPoint) or not area.contains(saved):
            saved = QPoint(area.right() - window.width() - 28, area.bottom() - window.height() - 38)
        window.setPosition(
            max(area.left(), min(saved.x(), area.right() - window.width())),
            max(area.top(), min(saved.y(), area.bottom() - window.height())),
        )

    def remember_position(self):
        window = self.view or self._portrait
        if window is not None:
            self._preferences.setValue("position", window.position())

    def _apply_window_flags(self):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus
        if self._always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self._click_through:
            flags |= Qt.WindowType.WindowTransparentForInput
        for window in (self.view, self._portrait):
            if window is not None:
                window.setFlags(flags)

    def set_window_preference(self, key, enabled):
        if key == "onTop":
            if self._always_on_top == enabled:
                return
            self._always_on_top = enabled
        else:
            if self._click_through == enabled:
                return
            self._click_through = enabled
            self.click_through_changed.emit(enabled)
            if enabled:
                self._report("Click-through enabled. Use the Island chat panel to turn it off.")
        self._preferences.setValue(key, enabled)
        if self.available:
            self._apply_window_flags()
            for window in (self.view, self._portrait):
                if window is not None:
                    window.show()

    @property
    def click_through(self):
        return self._click_through

    def set_size(self, size):
        self._size = size
        self._preferences.setValue("size", size)
        window = self.view or self._portrait
        if window is not None:
            self.remember_position()
            window.resize(*_SIZES[size])
            self._restore_position()

    def set_camera_angle(self, angle):
        self._camera_angle = angle
        if self.view is not None and self.view.rootObject() is not None:
            self.view.rootObject().setProperty("cameraYaw", _ANGLES[angle])
            self.view.requestUpdate()

    def show_menu(self, position):
        menu = self._menu = QMenu()
        menu.addAction("Conversation and microphone consent", self._open_chat)
        menu.addAction("Talk", self._talk)
        menu.addAction("Cancel turn", self._cancel)
        menu.addSeparator()
        sizes = menu.addMenu("Character size")
        for label in _SIZES:
            action = sizes.addAction(label)
            action.setCheckable(True)
            action.setChecked(label == self._size)
            action.triggered.connect(lambda _checked, size=label: self.set_size(size))
        if self.view is not None:
            angles = menu.addMenu("Viewing angle")
            for label in _ANGLES:
                action = angles.addAction(label)
                action.setCheckable(True)
                action.setChecked(label == self._camera_angle)
                action.triggered.connect(lambda _checked, angle=label: self.set_camera_angle(angle))
        for key, label, enabled in (
            ("onTop", "Always on top", self._always_on_top),
            ("clickThrough", "Click through", self._click_through),
        ):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(enabled)
            action.toggled.connect(lambda value, setting=key: self.set_window_preference(setting, value))
        menu.addAction("Hide companion", self.toggle)
        from core.assistant_identity import assistant_name
        menu.addAction(f"Exit {assistant_name()}", self.parent().destroy)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(position)

    def _bind_rig(self, root):
        loader = root.findChild(QObject, "avatarRigLoader")
        scene_nodes = [obj for obj in loader.findChildren(QObject) if obj.objectName().strip()]
        counts = Counter(obj.objectName() for obj in scene_nodes)
        named = {obj.objectName(): obj for obj in scene_nodes if counts[obj.objectName()] == 1}
        bones = {label: named[name] for label, name in self._asset.bones.items() if name in named}
        if not {"head", "hips"} <= bones.keys():
            raise ValueError("The avatar lacks uniquely named head and hip nodes.")
        bones.update({f"hair.{name}": named[name] for name, _, _ in self._asset.springs if name in named})
        self._rig = {key: (obj, obj.property("rotation")) for key, obj in bones.items()}
        self._hips = bones["hips"].property("position")
        grouped = {}
        for label, binds in self._asset.expressions.items():
            for name, index, weight in binds:
                grouped.setdefault((name, index), []).append((label, weight))
        morph_names = {name for name, _ in grouped}
        # Imported materials can share object names with the meshes they shade.
        morph_models = [obj for obj in scene_nodes if obj.objectName() in morph_names
                        and obj.metaObject().indexOfProperty("morphTargets") >= 0]
        model_counts = Counter(obj.objectName() for obj in morph_models)
        targets_by_name = {obj.objectName(): QQmlListReference(obj, "morphTargets") for obj in morph_models
                           if model_counts[obj.objectName()] == 1}
        for (name, index), group in grouped.items():
            targets = targets_by_name.get(name)
            if targets is not None and targets.isReadable() and 0 <= index < targets.count():
                morph = targets.at(index)
                if morph is not None:
                    self._morphs.append((morph, group))
        low, high = (QVector3D(*corner) for corner in self._asset.bounds)
        span = high.y() - low.y()
        scale = 177 / span
        midpoint = (low + high) / 2
        root.setProperty("actorScale", scale)
        root.setProperty("actorOffset", -midpoint * scale)
        if self._asset.desktop_lit_surfaces:
            self._light_imported_materials(root, scene_nodes)
        if self._live_pose and not self._static_pose:
            self._bind_presence(named)

    def _light_imported_materials(self, root, scene_nodes):
        engine = self.view.engine()
        scene = engine.newQObject(root)
        apply_light = scene.property("lightSurface")
        eligible = set(self._asset.desktop_lit_surfaces)
        lit = set()
        for node in scene_nodes:
            name = node.objectName()
            if name not in eligible or node.metaObject().className() != "QQuick3DPrincipledMaterial":
                continue
            if apply_light.callWithInstance(scene, [engine.newQObject(node)]).toBool():
                lit.add(name)
        root.setProperty("litMaterialCount", len(lit))
        if lit != eligible:
            log.warning("Desktop shading covered %d/%d opaque materials", len(lit), len(eligible))

    def _bind_presence(self, named):
        from BlackPrince.runtime.presence import BoneProjection, DesktopPresence

        presence = DesktopPresence()
        outputs = []
        for segment in (*presence.primary_segments, *presence.hair_segments):
            part = presence.anatomy.segments[segment]
            node = named.get(part.bone)
            parent = presence.anatomy.segments[part.parent].bone
            if node is None or self._asset.node_parents.get(part.bone) != parent:
                raise ValueError(f"Unexpected desktop skeletal binding for {part.bone}.")
            rotation = node.property("rotation")
            world = node.property("sceneRotation")
            if not isinstance(rotation, QQuaternion) or not isinstance(world, QQuaternion):
                raise ValueError(f"Missing rotation binding for {part.bone}.")
            world = world.normalized()
            projection = BoneProjection.from_binding(presence.anatomy, segment,
                                                    (world.x(), world.y(), world.z(), world.scalar()))
            outputs.append((node, rotation, projection))

        present = Counter(name for _, binds in self._morphs for name, _ in binds)
        if present[BREATH_EXPRESSION] != 2 or not all(present[name] for name in ("blink", "aa")):
            raise ValueError(f"Missing desktop morphs. Breath: {present[BREATH_EXPRESSION]}/2, "
                             f"blink: {present['blink']}, mouth: {present['aa']}.")
        presence.settle_initial_pose()
        hips = named[presence.anatomy.segments["joint.hips"].bone]
        parent = named[presence.anatomy.segments[presence.anatomy.segments["joint.hips"].parent].bone]
        scale = parent.property("sceneScale")
        if not isinstance(scale, QVector3D) or min(scale.x(), scale.y(), scale.z()) <= 0.:
            raise ValueError("Standing translation requires a positive exported parent scale.")
        self._hip_position = (hips, hips.property("position"), parent.property("sceneRotation").inverted(), scale)
        self._pose_bindings = tuple(outputs)
        self._presence = presence

    def _rotate(self, bone, pitch, yaw, roll):
        if bone in self._rig:
            target, rest = self._rig[bone]
            if isinstance(rest, QQuaternion):
                target.setProperty("rotation", rest * QQuaternion.fromEulerAngles(pitch, yaw, roll))

    def _animate(self):
        if self.view is None or not self.view.isVisible():
            return
        root = self.view.rootObject()
        try:
            bound = False
            if root is None:
                raise ValueError("The companion scene became unavailable.")
            if self._rig is None:
                status = root.property("loadStatus")
                if status == 2:
                    self._fail("Qt could not load the selected avatar geometry.")
                    return
                if status != 1:
                    if self._load_deadline is not None and monotonic() >= self._load_deadline:
                        self._fail("The companion took too long to load. You can retry from chat.")
                    return
                if self._startup_lease is not None:
                    self._sample = self._manager.sample()
                    reason = self._manager.compact_avatar_block(self._sample, startup=False)
                    if reason:
                        self._defer(reason, portrait=self._sample.pressure != MemoryPressure.CRITICAL)
                        return
                    self._quality_pressure = self._sample.pressure
                    self._apply_render_quality(root)
                self._bind_rig(root)
                if self._startup_lease is not None:
                    self._startup_lease.release()
                    self._startup_lease = None
                self._load_deadline = None
                self._release_portrait()
                self._suspended = self._interrupted = False
                self._recovery_passes = 0
                self._publish_status("active", self._quality_note())
                bound = True
            if self._static_pose:
                self._frames.stop()
                self.view.requestUpdate()
                return
            if self._presence is not None:
                changed = self._apply_ues_pose(root)
            else:
                self._apply_motion(root)
                changed = True
            if changed or bound:
                self.view.requestUpdate()
        except Exception as exc:
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            self._fail(f"Companion animation unavailable. {detail}")

    def _apply_motion(self, root):
        now = monotonic()
        t = now - self._started_at
        dt = min(.15, now - self._previous_frame)
        self._previous_frame = now
        state, detail = self._state
        pitch, yaw, roll, gesture = _POSE.get(state, _POSE["IDLE"])
        center = self.view.geometry().center()
        pointer = QCursor.pos() - center
        distance = sqrt(pointer.x() ** 2 + pointer.y() ** 2)
        sensitivity = max(0.0, 1 - distance / 520)
        gaze_x, gaze_y = pointer.x() * sensitivity / 22, pointer.y() * sensitivity / 27
        speech = self._level if state == "SPEAKING" else 0.0
        glide = min(1.0, dt * 8)
        self._mouth += (speech - self._mouth) * glide
        wanted = (pitch + .9 * sin(t * 1.3) + 2 * speech + gaze_y / 2,
                  yaw + 2 * sin(t * .59) + gaze_x / 2, roll + .8 * sin(t * 1.1))
        prior_yaw = self._head[1]
        self._head = [a + (b - a) * glide for a, b in zip(self._head, wanted)]
        self._rotate("head", *self._head)
        self._rotate("spine", sin(t * 1.75) * .65, sin(t * 1.05) * .32, 0)
        self._rig["hips"][0].setProperty("position", self._hips + QVector3D(0, .004 * sin(t * 1.75), 0))
        self._rotate("leftUpperArm", 0, -4, -66 + 2.0 * sin(t * 1.25) + gesture * (.6 + .4 * sin(t * 4)))
        self._rotate("rightUpperArm", 0, 4, 66 + 1.7 * sin(t * 1.18) - gesture * (.5 + .45 * sin(t * 3.4)))
        self._rotate("leftLowerArm", 0, 0, -5 - gesture / 2)
        self._rotate("rightLowerArm", 0, 0, 5 + gesture / 2)
        if self._asset.look_at == "bone":
            self._rotate("leftEye", gaze_y, gaze_x, 0)
            self._rotate("rightEye", gaze_y, gaze_x, 0)
        force = (prior_yaw - self._head[1]) * 6
        for name, stiffness, drag in self._asset.springs:
            angle, velocity = self._hair.get(name, (0.0, 0.0))
            damping = min(1.0, max(.1, drag))
            velocity += (force * 8 - angle * (14 + min(2, max(.1, stiffness)) * 8) - velocity * (3 + damping * 7)) * dt
            angle = max(-9, min(9, angle + velocity * dt))
            self._hair[name] = (angle, velocity)
            self._rotate(f"hair.{name}", 0, 0, angle + .4 * sin(t * 2.0))
        blink = max(0.0, 1 - abs(t % 4.65 - 4.40) / .14)
        expressions = {
            "aa": self._mouth, "blink": blink, "happy": .36 if state == "SPEAKING" else .09,
            "surprised": .18 if state == "OBSERVING" else 0,
            "relaxed": .3 if state == "IDLE" else 0,
            "lookRight": max(0, gaze_x / 10), "lookLeft": max(0, -gaze_x / 10),
            "lookUp": max(0, -gaze_y / 10), "lookDown": max(0, gaze_y / 10),
        }
        self._apply_expressions(expressions)
        self._update_badge(root)

    def _apply_ues_pose(self, root):
        now = monotonic()
        interpolate = self._quality_pressure == MemoryPressure.MODERATE
        if interpolate and self._render_between_samples and self._pose_to is not None:
            self._render_between_samples = False
        else:
            elapsed = now - self._previous_frame
            pose, expressions = self._presence.update(
                elapsed, self._state[0], self._pointer_attention(), self._level,
                hair_enabled=self._quality_pressure in (MemoryPressure.NORMAL, MemoryPressure.MODERATE),
            )
            rotations = []
            for _, rest, projection in self._pose_bindings:
                x, y, z, w = projection.delta(pose)
                rotations.append(rest * QQuaternion(w, x, y, z))
            self._pose_from = self._pose_to
            from BlackPrince.ues.anatomy import sub

            offset = (sub(pose["joint.hips"].position_m, self._presence.anatomy.bind["joint.hips"].position_m)
                      if self._hip_position is not None else (0., 0., 0.))
            self._pose_to = (rotations, expressions, offset)
            self._previous_frame = now
            self._render_between_samples = interpolate

        rotations, expressions, offset = self._pose_to
        if interpolate and self._pose_from is not None:
            previous_rotations, previous_expressions, previous_offset = self._pose_from
            period_ms = _QUALITY[MemoryPressure.MODERATE][0]
            fraction = min(1., (now - self._previous_frame) * 1000. / period_ms)
            rotations = [QQuaternion.slerp(before, after, fraction)
                         for before, after in zip(previous_rotations, rotations, strict=True)]
            expressions = {name: value if name == "aa" else
                           previous_expressions.get(name, 0.) * (1. - fraction) + value * fraction
                           for name, value in expressions.items()}
            offset = tuple(a + (b - a) * fraction for a, b in zip(previous_offset, offset, strict=True))
        changed = False
        if self._hip_position is not None:
            hips, rest, undo, scale = self._hip_position
            x, y, z = offset
            local = undo.rotatedVector(QVector3D(x, z, -y) * root.property("actorScale"))
            position = rest + QVector3D(local.x() / scale.x(), local.y() / scale.y(), local.z() / scale.z())
            if hips.property("position") != position:
                hips.setProperty("position", position)
                changed = True
        for (node, _, _), target in zip(self._pose_bindings, rotations, strict=True):
            previous = self._last_rotations.get(node)
            if previous is None or abs(QQuaternion.dotProduct(previous, target)) < 1. - 2.e-7:
                node.setProperty("rotation", target)
                self._last_rotations[node] = target
                changed = True
        morph_changed = self._apply_expressions(expressions)
        badge_changed = self._update_badge(root)
        if (self._presence.stance_status or self._movement_interrupted) != self._status.movement:
            self._publish_status("active", self._quality_note())
        return changed or morph_changed or badge_changed

    def _pointer_attention(self):
        pointer = QCursor.pos() - self.view.geometry().center()
        attention = max(0., 1. - sqrt(pointer.x() ** 2 + pointer.y() ** 2) / 550.)
        return pointer.x() * attention / 130., -pointer.y() * attention / 130.

    def _apply_expressions(self, expressions):
        changed = False
        for target, binds in self._morphs:
            weight = sum(expressions.get(name, 0) * factor for name, factor in binds)
            weight = min(1.0, max(0.0, weight))
            previous = self._last_weights.get(target)
            if previous is None or abs(previous - weight) >= .002 or (weight == 0. and previous != 0.):
                target.setProperty("weight", weight)
                self._last_weights[target] = weight
                changed = True
        return changed

    def _update_badge(self, root):
        state, detail = self._state
        badge = detail if state in {"LISTENING", "PROCESSING", "AWAITING_APPROVAL", "ERROR"} else ""
        if state in {"OBSERVING", "EXECUTING", "SPEAKING"}:
            badge = state.title()
        if self._last_badge == badge:
            return False
        root.setProperty("statusText", badge)
        self._last_badge = badge
        return True

    def _release_view(self, *, final=False):
        self._frames.stop()
        self._rig = None
        if self._presence is not None and self._presence.movement_pending:
            self._movement_interrupted = ("The movement ended when live 3D closed. "
                                          "A restored view starts in its resting stance.")
        self._presence = None
        self._pose_bindings = ()
        self._hip_position = None
        self._pose_from = self._pose_to = None
        self._render_between_samples = False
        self._load_deadline = None
        self._morphs.clear()
        self._last_rotations.clear()
        self._last_weights.clear()
        self._last_badge = None
        self._hair.clear()
        asset_files, self._temporary = self._temporary, None
        lease, self._startup_lease = self._startup_lease, None
        if self.view is not None:
            view, self.view = self.view, None
            self._preferences.setValue("position", view.position())
            if asset_files is not None:
                view.destroyed.connect(lambda: asset_files.cleanup())
            if lease is not None:
                view.destroyed.connect(lambda: lease.release())
            view.close()
            view.deleteLater()
            if final:
                QCoreApplication.sendPostedEvents(view, QEvent.Type.DeferredDelete)
        else:
            if asset_files is not None:
                asset_files.cleanup()
            if lease is not None:
                lease.release()
        self._asset = None

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._wanted = False
        try:
            self._pressure.stop()
            self._release_view(final=True)
            self._release_portrait(final=True)
            self._publish_status("hidden")
            for subscription in self._subscriptions:
                self._bus.off(subscription)
            self._preferences.sync()
        finally:
            self._app.setQuitOnLastWindowClosed(self._previous_quit_policy)
