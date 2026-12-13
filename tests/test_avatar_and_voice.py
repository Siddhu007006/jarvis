from pathlib import Path
import json
import os
import struct
import tempfile
from types import SimpleNamespace
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from core.avatar_asset import (BREATH_EXPRESSION, DEFAULT_AVATAR, LIVE_AVATAR, _rest_bounds,
                               load_avatar_asset, load_desktop_avatar)
from core.conversation_ports import _speech_level
from core.speech_input import command_speech_bounds


ASSET = Path(__file__).with_name("fixtures") / "development.vrm"


class AvatarAssetTests(unittest.TestCase):
    def test_bounds_compose_column_major_parent_with_child_rotation_and_scale(self):
        document = {
            "scenes": [{"nodes": [0]}],
            "nodes": [
                {"matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, -2, 3, 1], "children": [1]},
                {"rotation": [0, 0, 2**-.5, 2**-.5], "scale": [2, 3, 4], "mesh": 0},
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "accessors": [{"min": [0, 0, 0], "max": [1, 2, 3]}],
        }
        for result, expected in zip(_rest_bounds(document), ((4, -2, 3), (10, 0, 15))):
            np.testing.assert_allclose(result, expected, rtol=0, atol=1e-12)
        document["accessors"][0]["max"][2] = float("nan")
        with self.assertRaisesRegex(ValueError, "invalid rest-pose dimensions"):
            _rest_bounds(document)

    def test_staging_preserves_verified_bytes_and_the_same_rig_metadata(self):
        baseline = load_desktop_avatar(LIVE_AVATAR)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "avatar.glb"
            staged = load_desktop_avatar(LIVE_AVATAR, stage=target)
            self.assertEqual(staged, replace(baseline, payload=b""))
            self.assertEqual(target.read_bytes(), baseline.payload)
            with self.assertRaises(FileExistsError):
                load_desktop_avatar(LIVE_AVATAR, stage=target)
            with patch("core.avatar_asset.BLACK_PRINCE_LIVE_SHA256", "0" * 64), \
                 self.assertRaisesRegex(ValueError, "failed its integrity check"):
                load_desktop_avatar(LIVE_AVATAR, stage=Path(directory) / "wrong.glb")

    def test_live_asset_has_both_exported_breath_targets(self):
        asset = load_desktop_avatar(LIVE_AVATAR)
        self.assertEqual(asset.desktop_variant, "compact")
        self.assertEqual(set(asset.desktop_lit_surfaces), {"skin", "cloth1", "hair"})
        self.assertEqual({node for node, _, _ in asset.expressions[BREATH_EXPRESSION]}, {"body", "cloth1"})
        self.assertEqual(asset.node_parents[asset.bones["head"]], asset.bones["neck"])

    def test_desktop_validates_pinned_black_prince_and_rejects_renamed_placeholder(self):
        prince = load_desktop_avatar(DEFAULT_AVATAR)
        self.assertEqual(len(prince.bones), 53)
        self.assertTrue(prince.expressions["aa"])
        with tempfile.TemporaryDirectory() as directory:
            renamed = Path(directory) / "different-name.vrm"
            renamed.write_bytes(ASSET.read_bytes())
            with self.assertRaisesRegex(ValueError, "reserved for internal regression tests"):
                load_desktop_avatar(renamed)
            with patch("core.avatar_asset.BLACK_PRINCE_V1_SHA256", "0" * 64), \
                 self.assertRaisesRegex(ValueError, "failed its integrity check"):
                load_desktop_avatar(DEFAULT_AVATAR)

    def test_original_asset_exposes_runtime_rig_and_bounds(self):
        asset = load_avatar_asset(ASSET)
        self.assertIn("head", asset.bones)
        self.assertIn("leftEye", asset.bones)
        self.assertTrue(asset.expressions["blink"])
        self.assertTrue(asset.expressions["aa"])
        self.assertEqual(len(asset.springs), 2)
        self.assertGreater(asset.bounds[1][1] - asset.bounds[0][1], 1.0)

    def test_remote_image_uri_is_rejected_before_rendering(self):
        data = ASSET.read_bytes()
        size = struct.unpack_from("<I", data, 12)[0]
        document = json.loads(data[20:20 + size])
        document["images"] = [{"uri": "https://example.invalid/texture.png"}]
        reencoded = json.dumps(document).encode("utf-8")
        reencoded += b" " * (-len(reencoded) % 4)
        binary = data[20 + size:]
        with tempfile.TemporaryDirectory() as directory:
            asset = Path(directory) / "invalid.vrm"
            asset.write_bytes(
                struct.pack("<4sII", b"glTF", 2, 20 + len(reencoded) + len(binary))
                + struct.pack("<I4s", len(reencoded), b"JSON") + reencoded + binary
            )
            with self.assertRaisesRegex(ValueError, "embed"):
                load_avatar_asset(asset)
            with self.assertRaisesRegex(ValueError, "embed"):
                load_desktop_avatar(asset, stage=Path(directory) / "invalid.glb")

    def test_playback_envelope_only_responds_to_output_samples(self):
        frames = np.concatenate([np.zeros(800, dtype="<i2"), np.full(800, 5000, dtype="<i2")]).tobytes()
        self.assertEqual(_speech_level(frames, -1, 16000, 2), 0)
        self.assertEqual(_speech_level(frames, 0, 16000, 2), 0)
        self.assertGreater(_speech_level(frames, 800, 16000, 2), .5)
        self.assertEqual(_speech_level(frames, 1600, 16000, 2), 0)

    def test_playback_envelope_preserves_reference_levels_for_pcm(self):
        rng = np.random.default_rng(37)
        samples = rng.integers(-4000, 4000, 3200, dtype=np.int16)
        pcm = samples.astype("<i2").tobytes()
        for channels in (1, 2):
            for frame in (0, 1, 220, 1000):
                start = frame * channels
                source = samples[start:start + (16000 // 40) * channels].astype(np.float32)
                rms = float(np.sqrt(np.mean(source * source))) / 32768
                expected = min(1.0, max(0.0, (rms - .008) * 7))
                self.assertAlmostEqual(_speech_level(pcm, frame, 16000, channels * 2), expected, places=6)

    def test_moderate_frames_interpolate_without_another_ues_tick(self):
        from PyQt6.QtGui import QQuaternion
        from core.resource_manager import MemoryPressure
        from ui.avatar import AvatarController

        node = Mock()
        projection = Mock()
        projection.delta.side_effect = [(0., 0., 0., 1.), (0., 0., 2**-.5, 2**-.5)]
        apply = Mock(return_value=False)
        controller = SimpleNamespace(
            _quality_pressure=MemoryPressure.MODERATE, _previous_frame=0., _render_between_samples=False,
            _pose_to=None, _pose_from=None, _presence=Mock(), _pointer_attention=lambda: (0., 0.),
            _state=("SPEAKING", ""), _level=.5, _pose_bindings=[(node, QQuaternion(), projection)],
            _last_rotations={}, _apply_expressions=apply, _update_badge=lambda root: False,
            _hip_position=None, _status=SimpleNamespace(movement=""), _movement_interrupted="",
        )
        controller._presence.stance_status = ""
        controller._presence.update.side_effect = [({}, {"blink": 0., "aa": .1}), ({}, {"blink": 1., "aa": .5})]
        with patch("ui.avatar.monotonic", side_effect=[1., 1.033, 1.066, 1.099]):
            for _ in range(4):
                AvatarController._apply_ues_pose(controller, None)

        self.assertEqual(controller._presence.update.call_count, 2)
        halfway = node.setProperty.call_args.args[1]
        self.assertAlmostEqual(halfway.toEulerAngles().z(), 45., places=3)
        self.assertAlmostEqual(apply.call_args.args[0]["blink"], .5)
        self.assertEqual(apply.call_args.args[0]["aa"], .5)

    def test_teardown_reports_an_interrupted_movement_after_recovery(self):
        from PyQt6.QtCore import QObject
        from PyQt6.QtWidgets import QApplication
        from core.events import EventBus
        from ui.avatar import AvatarController

        type(self)._qt_app = QApplication.instance() or QApplication(["avatar-test"])
        with tempfile.TemporaryDirectory() as directory:
            parent = QObject()
            controller = AvatarController(parent, EventBus(), Path(directory) / "avatar.ini",
                                          report=Mock(), open_chat=Mock(), talk=Mock(), cancel=Mock())
            try:
                controller._presence = SimpleNamespace(movement_pending=True)
                controller._release_view()
                controller._publish_status("suspended", "Resource pressure.")
                self.assertIn("movement ended", controller.status().describe())
                controller._presence = SimpleNamespace(stance_status="", movement_pending=False)
                controller._publish_status("active")
                self.assertIn("resting stance", controller.status().describe())
            finally:
                controller.close()

    def test_compact_high_start_rechecks_and_holds_the_lease_until_binding(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QObject
        from PyQt6.QtWidgets import QApplication
        from core.events import EventBus
        from core.resource_manager import MemoryPressure, ResourceManager, ResourceSnapshot
        from ui.avatar import AvatarController

        type(self)._qt_app = QApplication.instance() or QApplication(["avatar-test"])
        manager = ResourceManager()
        high = ResourceSnapshot(1510., .09, 30., MemoryPressure.HIGH, commit_headroom_bytes=1800 * 2**20)
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {"OPENBLAS_NUM_THREADS": "1", "QSG_RHI_BACKEND": "d3d11", "QSG_RENDER_LOOP": "basic"}),
            patch.object(manager, "sample", return_value=high),
        ):
            parent = QObject()
            controller = AvatarController(
                parent, EventBus(), Path(directory) / "avatar.ini", LIVE_AVATAR,
                report=Mock(), open_chat=Mock(), talk=Mock(), cancel=Mock(), manager=manager,
                live_pose=True, compact_start=True,
            )
            view = Mock()
            view.rootObject.return_value.property.return_value = 1
            try:
                with (
                    patch.object(controller, "_show_view", side_effect=lambda: setattr(controller, "view", view)) as show,
                    patch.object(controller, "_bind_rig", side_effect=lambda _root: setattr(controller, "_rig", {})),
                    patch.object(controller, "_apply_motion"),
                ):
                    controller.set_visible(True)
                    self.assertEqual(controller.status().phase, "recovering")
                    show.assert_not_called()
                    controller.refresh_pressure()
                    show.assert_called_once_with()
                    self.assertEqual(manager.active_lease_count, 1)
                    self.assertEqual(controller._frames.interval(), 125)
                    controller._animate()
                    self.assertTrue(controller.status().renderer_active)
                    self.assertEqual(manager.active_lease_count, 0)
            finally:
                controller.view = None
                controller.close()

    def test_pressure_degrades_active_renderer_and_defers_a_cold_start(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QObject
        from PyQt6.QtWidgets import QApplication
        from core.events import EventBus
        from core.resource_manager import MemoryPressure, ResourceSnapshot
        from ui.avatar import AvatarController

        type(self)._qt_app = QApplication.instance() or QApplication(["avatar-test"])
        with tempfile.TemporaryDirectory() as directory:
            parent = QObject()
            sampler = Mock()
            sampler.sample.return_value = ResourceSnapshot(1120, .07, 0, MemoryPressure.HIGH)
            controller = AvatarController(
                parent, EventBus(), Path(directory) / "avatar.ini", manager=sampler,
                report=Mock(), open_chat=Mock(), talk=Mock(), cancel=Mock(),
            )
            view = Mock()

            def show():
                controller.view = view
                controller._rig = {}

            def release(*, final=False):
                controller._frames.stop()
                controller.view = None
                controller._rig = None

            with patch.object(controller, "_show_view", side_effect=show) as show_view, \
                 patch.object(controller, "_release_view", side_effect=release):
                controller.set_visible(True)
                show_view.assert_not_called()
                self.assertEqual(controller.status().phase, "deferred")
                self.assertEqual(controller.status().available_mib, 1120)
                self.assertTrue(controller.status().portrait_visible)
                self.assertFalse(controller._frames.isActive())
                self.assertEqual(controller._pressure.interval(), 5000)
                controller._open_chat.assert_not_called()
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.MODERATE)
                controller.refresh_pressure()
                self.assertEqual(controller.status().phase, "recovering")
                show_view.assert_not_called()
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.HIGH)
                controller.refresh_pressure()
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.MODERATE)
                controller.refresh_pressure()
                show_view.assert_not_called()
                controller.refresh_pressure()
                self.assertEqual(controller._frames.interval(), 66)
                self.assertTrue(controller.status().loaded)
                self.assertEqual(controller.status().load_attempts, 1)
                show_view.assert_called_once()
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.NORMAL)
                controller.refresh_pressure()
                self.assertEqual(controller._frames.interval(), 33)
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.HIGH)
                controller.refresh_pressure()
                self.assertEqual(controller._frames.interval(), 125)
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.CRITICAL)
                controller.refresh_pressure()
                self.assertIsNone(controller.view)
                self.assertFalse(controller._frames.isActive())
                self.assertEqual(controller.status().phase, "suspended")
                self.assertFalse(controller.status().portrait_visible)
                controller._open_chat.assert_called_once()
                controller.refresh_pressure()
                controller._open_chat.assert_called_once()
                sampler.sample.return_value = SimpleNamespace(pressure=MemoryPressure.NORMAL)
                controller.refresh_pressure()
                controller.refresh_pressure()
                self.assertEqual(controller.status().load_attempts, 2)
                controller.close()
                self.assertFalse(controller._pressure.isActive())
                self.assertFalse(controller.available)

    def test_late_loader_error_and_timeout_release_the_view_and_open_chat(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QObject, QPoint
        from PyQt6.QtWidgets import QApplication
        from core.events import EventBus
        from ui.avatar import AvatarController

        type(self)._qt_app = QApplication.instance() or QApplication(["avatar-test"])
        with tempfile.TemporaryDirectory() as directory:
            for status, deadline, diagnostic in (
                (2, 30, "could not load"),
                (0, 10, "took too long"),
            ):
                with self.subTest(status=status):
                    report, open_chat = Mock(), Mock()
                    parent = QObject()
                    controller = AvatarController(
                        parent, EventBus(), Path(directory) / "avatar.ini", manager=Mock(),
                        report=report, open_chat=open_chat, talk=Mock(), cancel=Mock(),
                    )
                    try:
                        view = controller.view = Mock()
                        view.position.return_value = QPoint(0, 0)
                        view.rootObject.return_value.property.return_value = status
                        controller._load_deadline = deadline
                        controller._wanted = True
                        controller._pressure.start()
                        controller._frames.start(33)
                        with patch("ui.avatar.monotonic", return_value=10):
                            controller._animate()
                            controller._animate()
                        self.assertIsNone(controller.view)
                        self.assertIsNone(controller._load_deadline)
                        self.assertFalse(controller._frames.isActive())
                        self.assertFalse(controller._pressure.isActive())
                        view.close.assert_called_once()
                        self.assertIn(diagnostic, report.call_args.args[0])
                        report.assert_called_once()
                        open_chat.assert_called_once()
                    finally:
                        controller.close()


class CommandSpeechTests(unittest.TestCase):
    def test_quiet_command_starting_before_visual_cue_is_detected(self):
        rng = np.random.default_rng(90)
        pcm = rng.normal(0, 11, 32000).astype("<i2")
        pcm[17000:19400] += (np.sin(np.arange(2400) * .18) * 80).astype("<i2")
        start, end = command_speech_bounds(pcm.tobytes(), 20000)
        self.assertLess(start, 20000)
        self.assertLess(end, 20000)
        self.assertGreater(end - start, 1600)

    def test_room_noise_without_speech_is_not_a_cloud_candidate(self):
        rng = np.random.default_rng(12)
        pcm = rng.normal(0, 170, 64000).astype("<i2")
        self.assertIsNone(command_speech_bounds(pcm.tobytes(), 20000))
        pcm[21000:28000] += rng.normal(0, 250, 7000).astype("<i2")
        start, end = command_speech_bounds(pcm.tobytes(), 20000)
        self.assertGreater(start, 20000)
        self.assertGreater(end, 27000)
