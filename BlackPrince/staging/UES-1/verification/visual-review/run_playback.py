"""Capture visible Blender playback using the published disposable Movement Lab."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[4]))
from BlackPrince.ues import publication as foundation
from BlackPrince.ues1 import publication as ues


def encode(ffmpeg, stage, report):
    paths = report["frames"]
    assert len(paths)>14, "Insufficient viewport frames"
    lines = []
    for i,frame in enumerate(paths):
        duration = paths[i+1]["seconds"] - frame["seconds"] if i+1<len(paths) else .8
        lines.extend((f"file '{frame['file']}'", f"duration {max(.04,min(.65,duration)):.6f}"))
    lines.append(f"file '{paths[-1]['file']}'")
    manifest = stage/"frames.ffconcat"
    manifest.write_text("ffconcat version 1.0\n"+"\n".join(lines)+"\n",encoding="ascii")
    output = HERE/"UES-1-seven-demos.mp4"
    result = subprocess.run([ffmpeg,"-hide_banner","-loglevel","error","-y","-f","concat","-safe","1",
                             "-i",manifest.name,"-vf","scale=1600:-2,fps=24",
                             "-threads","3","-c:v","libx264","-preset","fast","-crf","21",
                             "-pix_fmt","yuv420p","-movflags","+faststart",str(output)],
                            cwd=stage,timeout=95,check=True)
    assert result.returncode==0 and output.stat().st_size>100_000
    return output


def verify_visibility(report):
    for name,row in report["cases"].items():
        assert row["middle_matrices_armature_space"] and row["drawn_pose_revisions"]>=10,name
        assert row["max_world_mm"]>=10. and row["max_p99_projected_px"]>=8.,(name,row["max_p99_projected_px"])
        assert row["different_mesh_samples"]>=5,name
    reset = report["cases"]["reset"]
    hold = [row["seconds"] for row in reset["samples"] if row["guide_phase"]=="reset_hold"]
    assert len(hold)>4 and hold[-1]-hold[0]>=1.15,hold
    assert reset["end_world_mm"]<.01, reset["end_world_mm"]
    assert reset["start_matrices_armature_space"]==reset["final_matrices_armature_space"]
    for name,row in report["cases"].items():
        if name!="reset":
            assert row["end_projected_px"]>=8.,name


def run(blender, kind):
    expected = foundation.read(ues.PUBLISHED)
    if expected!=ues.recipe():
        raise ValueError("Published Lab inputs changed")
    ffmpeg = shutil.which("ffmpeg") if kind=="corrected" else None
    if kind=="corrected" and not ffmpeg:
        raise FileNotFoundError("ffmpeg is required to produce the video")
    with TemporaryDirectory(prefix="blackprince-ues1-visual-") as scratch_name:
        scratch = Path(scratch_name)
        asset = foundation.prepare(scratch,expected["foundation"])
        prefs = scratch/"prefs"
        prefs.mkdir()
        captures = scratch/"captures"
        captures.mkdir()
        owner = scratch/"diagnostic_observations"
        owner.mkdir()
        env = dict(os.environ,BLENDER_USER_CONFIG=str(prefs),BLACKPRINCE_UES0_OWNER=str(owner),
                   TEMP=scratch_name,TMP=scratch_name,TMPDIR=scratch_name,
                   OPENBLAS_NUM_THREADS="1",OMP_NUM_THREADS="1",MKL_NUM_THREADS="1",
                   BLACKPRINCE_VISUAL_CAPTURE=str(captures),BLACKPRINCE_VISUAL_KIND=kind)
        proc = subprocess.run([str(blender),"--enable-event-simulate","--factory-startup","--disable-autoexec",
                               "--threads","4",str(asset),"--python-exit-code","19",
                               "--python",str(foundation.ROOT/"ues1/lab.py"),
                               "--python",str(HERE/"visual_capture.py")],
                              env=env,text=True,capture_output=True,timeout=165)
        (HERE/f"{kind}_console.txt").write_text(proc.stdout+proc.stderr,encoding="utf-8")
        proc.check_returncode()
        report = foundation.read(captures/"capture.json")
        assert report["native"] and Path(report["scratch"]).samefile(scratch)
        assert len(report["cases"])==7 and report["error"] is None,report.get("error")
        report["source_publication_sha256"] = foundation.sha(ues.PUBLISHED)
        if ffmpeg:
            foundation.atomic_json(HERE/"corrected_raw_capture.json",report)
            verify_visibility(report)
            video = encode(ffmpeg,captures,report)
            report["video"] = {"file":video.name,"sha256":foundation.sha(video),"size_bytes":video.stat().st_size}
            for stem in ("first","peak","final"):
                shutil.copyfile(captures/report["stills"][stem],HERE/f"reset_{stem}.png")
        foundation.atomic_json(HERE/f"{kind}_playback.json",report)
        print(kind, {key: {"max_mm":row["max_world_mm"],"projected_px":row["max_p99_projected_px"],
                           "drawn_revisions":row["drawn_pose_revisions"]} for key,row in report["cases"].items()},
              flush=True)
    if scratch.exists():
        raise RuntimeError("Disposable Blender capture did not clean up")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind",choices=("baseline","corrected"))
    parser.add_argument("--blender",type=Path,default=Path("C:/Program Files/Blender Foundation/Blender 5.3/blender.exe"))
    args = parser.parse_args()
    run(args.blender,args.kind)


if __name__=="__main__":
    main()
