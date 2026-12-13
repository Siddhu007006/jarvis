"""Independently replay R6 and BP8 without writing their accepted reports."""
from pathlib import Path
import runpy
import sys

sys.dont_write_bytecode=True
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root.parent))
main=runpy.run_path(str(root/"ues1/verify_blender.py"),run_name="ues23r1_replay")["main"]
main.__globals__["EVIDENCE"]=root/"staging/UES-2.3-R1/verification"
main()
