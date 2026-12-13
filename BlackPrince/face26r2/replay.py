"""Independently replay the protected historical asset sources."""
from pathlib import Path
import runpy
import sys

sys.dont_write_bytecode=True
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root.parent))
main=runpy.run_path(str(root/"ues1/verify_blender.py"),run_name="ues26r2_replay")["main"]
main.__globals__["EVIDENCE"]=root/"staging/UES-2.6-R2/verification"
main()
