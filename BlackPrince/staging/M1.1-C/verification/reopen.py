"""Reopen and replay the staged pair against canonical and previously verified data."""
import json
import sys
from pathlib import Path

import bpy

STAGE = Path(__file__).resolve().parents[1]
PROJECT = STAGE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(PROJECT / "verification"))
import verify_foundation as verify

old = verify.load(PROJECT / "staging/M1.1-B/verification/regression.json")
saved = verify.load(STAGE / "movement_lab/binding.json")
assert verify.sha(STAGE / "BlackPrince_Master.blend") == old["master_sha256"] == saved["master"]
assert verify.sha(STAGE / "BlackPrince_MovementLab.blend") == old["lab_sha256"] == saved["lab"]
verify.open_blend(PROJECT / "BlackPrince_Master.blend")
verify.approved_binding()
r6 = verify.evaluated_hashes()
verify.open_blend(STAGE / "BlackPrince_Master.blend")
verify.approved_binding()
assert len(r6) == 337 and verify.evaluated_hashes() == r6
verify.open_blend(STAGE / "BlackPrince_MovementLab.blend")
bp8 = verify.verify_bp8()
verify.approved_binding()
assert verify.evaluated_hashes() == r6
result = {"status": "PASS", "R6_exact_on_both": len(r6), "BP8": bp8, "binding": saved,
          "blender": bpy.app.version_string}
verify.store(STAGE / "verification/reopen.json", result)
print(json.dumps(result), flush=True)

