# UES-1 visible playback investigation

## Reproduced discrepancy

The previous Lab updated the evaluated bones and meshes. The default front view compressed the movement because the selected targets were mostly along viewing depth. Most of the projected mesh displacement in the position cases was around one to two pixels. The controls case requested a stop early in the ease-in curve, when the wrist had moved very little. The reset case sent reset on the same Lab timer update that reported reaching its displaced pose. The renderer could only see nearly complete preceding poses before the reset.

The correction generates targets by evaluating the legal local-axis options and choosing a direction with clear displacement across the view. It uses a 5.5° diagnostic excursion, frames the relevant body area and uses the upper arm as the default for the local actuation, controls and reset tests. The owner may still select a supported joint explicitly in **Local joint** mode. The retarget case reverses direction during motion. The controls case reaches a visible portion of its path before braking. The reset case holds its displaced pose before restoring bind. The motor, character assets and the ±6° per-axis diagnostic limits are preserved.

## Evidence and measurement

- [Before capture](baseline_playback.json) records the prior published Lab in a visible front viewport with Slow demo enabled.
- [Corrected capture](corrected_playback.json) records the repositioned diagnostic views with the same slowdown. Starting, intermediate, peak and final armature-space matrices identify all 166 evaluated bones. Intermediate samples also record the actuated bone matrices and actual evaluated character mesh data.
- [All seven demos on video](UES-1-seven-demos.mp4) shows the actual Blender window. Frames were captured from live redraws and encoded at a standard video frame rate. The recording does not drive or replay the character.
- [Reset start](reset_first.png) · [Displaced pose](reset_peak.png) · [Bind final](reset_final.png).
- [Regression replay](blender_regression.json) · [Native interaction](native_lab.json) · [Integrity evidence](delivery.json).

For each sample, the harness reads the evaluated mesh coordinates from Blender's dependency graph. It compares same-index vertices in world space and projects both poses with the same current viewport matrix, excluding points behind the sidebar and outside the visible window. Projected displacement estimates what the camera can show. It includes projected vertices occluded by other surfaces. The actual viewport recording supplies the independent visual evidence. Before and after framing differs deliberately. The pixel comparison measures the whole review experience and does not isolate camera scale from target changes.

The harness records distinct pose revisions seen from Blender's viewport draw callback. It checks for intermediate geometry changes, outward travel in each case, and a timed displaced hold followed by geometric and bone agreement with bind. These are diagnostic visibility checks. They do not establish natural motion, mechanical joint limits or new anatomical qualification.

## Measured playback

| Demo | Video start | Prior peak projected P99 | Corrected peak projected P99 | Corrected max mesh travel | Drawn pose revisions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Single target | 0:00 | 1.43 px | 61.98 px | 59.3 mm | 62 |
| Simultaneous targets | 0:12 | 1.70 px | 28.13 px | 97.2 mm | 62 |
| Live retargeting | 0:22 | 1.59 px | 61.80 px | 59.3 mm | 137 |
| Local actuation | 0:49 | 3.72 px | 57.63 px | 59.3 mm | 62 |
| Pause, resume and cancel | 0:59 | 0.48 px | 40.19 px | 41.4 mm | 105 |
| Physical constraint | 1:23 | 1.44 px | 61.98 px | 59.3 mm | 70 |
| Reset | 1:41 | 3.72 px | 57.63 px | 59.3 mm | 63 |

The paired demo moved the evaluated left-hand and right-foot bone origins 43.6 mm and 87.3 mm. The controls demo held identical actuator matrices for 28 sampled redraws. The displaced reset pose remained on screen for 4.47 seconds in the recorded slow, instrumented run. Final bind matrices matched exactly and the sampled final mesh delta was 0 mm.

The two-minute recording decoded in full. I inspected start, peak and final frames from the encoded video for all seven cases. [Decoded video contact sheet](video_contact_sheet.jpg).

## Reproducing the corrected capture

Run from the repository root. Use existing Blender 5.3 and FFmpeg. Re-running updates capture filenames. Preserve the supplied evidence before rerunning.

```powershell
$blender = 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'
$python = 'C:/Program Files/Python312/python.exe'
$env:OPENBLAS_NUM_THREADS = '1'
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues1/tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s BlackPrince/ues/tests -v
& $blender -b --factory-startup --disable-autoexec --threads 4 --python-exit-code 12 --python BlackPrince/ues1/verify_blender.py
& $python -B -m BlackPrince.ues1.publication publish
& .\.venv\Scripts\python.exe -B BlackPrince/staging/UES-1/verification/visual-review/run_playback.py corrected
& $python -B -m BlackPrince.ues1.publication open --blender $blender --smoke
```

The prior interface and publication have exact copies in [the before-state](../../baseline/interface-v2/). The before capture used its then-current verified publication with `run_playback.py baseline`. The active Master and Lab require no restoration.
