# UES-0 verification record

The automated results verify the staged foundation. Owner manual review remains **NOT TESTED**. No pose or anatomy qualification was granted.

| Check | Result | Evidence |
| --- | --- | --- |
| Portable motor and publication tests | PASS, 20 tests | [unit output](unit_tests.txt) |
| Existing avatar and audio checks | PASS, 6 tests. Includes a mocked avatar-pressure check | [test output](avatar_tests.txt) |
| Generated manifest reproduction | PASS, byte-identical regeneration from pinned inputs | [delivery record](delivery.json) |
| Native Blender evaluation | PASS, 337 R6 frames in each of two independently reopened copies, 294 BP8 clips with 11,593 frames, 40 generated FK commands | [Blender report](blender_verification.json) |
| Real Blender Movement Lab | PASS, 18 automated checks including actual Save, isolated Blender recovery, legacy return and external notes | [native report](native_ues0.json) |
| Source preservation | PASS, before and after SHA-256 | [baseline hashes](protected-before.json) · [delivery record](delivery.json) |
| Headless engine inputs and dependency checks | PASS for the measured kinematic scope | [technology evaluation](technology.md) |
| Qt developmental asset transport | Native rendering observed, shutdown timed out in the existing avatar controller | [render checkpoint](qt_transport.json) · [timeout trace](qt_transport_console.txt) |
| Physical and anatomical qualification | Deferred. Historical BP8 failures still apply to their tested cases. | [historical results](../../../verification/historical/BP8/) |
| Owner verification | NOT TESTED | [checklist](owner_checklist.md) · [blank report](owner_review_template.json) |

## Commands

From the Jarvis repository root. The no-write anatomy comparison in this run supplied a separate temporary output path to the generator and compared its SHA-256 with the staged canonical manifest. The draft publication is regenerated only after the replay passes. Commands that exercise Blender use the independently installed Blender executable.

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues/tests -p 'test_*.py' -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_avatar_and_voice.py' -v
& .\.venv\Scripts\python.exe -B -m pip check
$blender = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$python = 'C:/Program Files/Python312/python.exe'
$inventoryCopy = [System.IO.Path]::GetTempFileName()
try {
    & $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues/build_anatomy.py -- $inventoryCopy
    if ($LASTEXITCODE -ne 0) { throw 'Anatomy generation failed' }
    if ((Get-FileHash $inventoryCopy).Hash -ne (Get-FileHash BlackPrince/capabilities/ues_body_v1.json).Hash) {
        throw 'Anatomy regeneration differs'
    }
} finally {
    Remove-Item -LiteralPath $inventoryCopy
}
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues/verify_blender.py
& $python -B -m BlackPrince.ues.publication publish
& $python -B -m BlackPrince.ues.publication open --blender $blender --smoke 'BlackPrince/ues/native_smoke.py'
git --no-optional-locks -c core.safecrlf=false diff --check
```

The native operator report is an automated demonstration. Files under `native_owner/` are machine-written smoke annotations and have no approval weight. The screenshot captures the disposable session and Blender's first-run Quick Setup overlay. The owner instructions describe dismissing it.

## Rollback boundary

The authoritative sources require no rollback. To revert the UES-0 repository additions after reviewing current modifications, use the listed UES-0 scope and the three exact governance before-copies in [baseline](../baseline/). Retain recorded owner annotations and evidence separately. The existing active-pair launcher remains available. Do not restore tracked Jarvis files or overwrite the existing user-saved Lab.

