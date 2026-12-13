import json
import os
import subprocess
import sys
import unittest


class EngineImportLifecycleTests(unittest.TestCase):
    def test_control_plane_import_does_not_load_unused_audio_or_gui_automation(self):
        script = """
import json, sys
from types import SimpleNamespace
from core.engine import JarvisEngine
JarvisEngine(SimpleNamespace(set_state=lambda *_: None))
print(json.dumps({name: name in sys.modules for name in ('numpy', 'sounddevice', 'pyautogui')}))
"""
        env = dict(os.environ, OPENBLAS_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
        completed = subprocess.run([sys.executable, "-B", "-c", script], env=env, capture_output=True,
                                   text=True, check=True, timeout=15)
        self.assertEqual(json.loads(completed.stdout), {"numpy": False, "sounddevice": False, "pyautogui": False})

    def test_temporary_audio_module_is_not_retained_after_the_import_context(self):
        script = """
import sys, types
from unittest.mock import patch
import core.engine as engine
fake = types.ModuleType('sounddevice')
with patch.dict(sys.modules, {'sounddevice': fake}):
    assert engine.sd is fake
import sounddevice
assert engine.sd is sounddevice and engine.sd is not fake
"""
        env = dict(os.environ, OPENBLAS_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
        subprocess.run([sys.executable, "-B", "-c", script], env=env, capture_output=True,
                       text=True, check=True, timeout=15)
