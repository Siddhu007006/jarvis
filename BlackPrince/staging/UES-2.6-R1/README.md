# UES-2.6-R1 facial range calibration

**Staged for owner review.** The owner reported motion in all six prior guides and judged the movement insufficient. The original owner JSON has one saved `brow_raise` PASS with three distinct reached commands. It matches the UES-2.6 publication. The other five findings come from the owner's general report. The supplied description of 3.0 mm is separate from the trace's three recorded segment peaks of 2.84, 2.93 and 2.65 mm. [Owner and motor audit](verification/audit.json).

## Cause and correction

The saved owner requests of 95%, 95% and 86% were achieved within floating-point tolerance. In isolation, the earlier fields themselves topped out at 1.65–3.31 mm. The 3.5 mm shared cap, lid attenuation and antagonistic mixing could further reduce combined movement. Several guides stayed below full activation, and the cheek/orbit guide ended at neutral. The shared motor reached the requested chart coordinates.

R1 adapts the existing bilateral fields individually. Brow lift widens the usable travel within the source brow region. Cheek travel is directed further below the lower rim, orbital depth movement is reduced near the eye shell, brow draw eases at the midline, and the bridge field favors vertical displacement. Regional budgets and targeted lid attenuation replace the previous blanket limit while retaining the face-area guard and unchanged source eyelid support. The targets are engineering bounds for this stylized mesh. The facial action references support the movement directions. [Facial Action Coding System reference](https://pmc.ncbi.nlm.nih.gov/articles/PMC3008166/).

| Control | Previous maximum, mm | R1 measured maximum, mm |
| --- | ---: | ---: |
| Inner brow raise | 2.99 | 4.60 |
| Outer brow raise | 3.08 | 4.45 |
| Brow lower | 3.01 | 4.30 |
| Brow draw inward | 2.87 | 4.05 |
| Cheek lift | 3.31 | 4.25 |
| Periocular tightening | 1.65 | 2.55 |
| Cheek compression | 2.65 | 3.40 |
| Lateral cheek pull | 2.71 | 3.55 |
| Nasal bridge | 1.96 | 2.42 |

Both sides were evaluated independently at 30%, 62% and 100%. The neutral mesh reset was exact, the measured mouth patch stayed fixed during isolated and eye-plus-face motions, and isolated area-ratio P05 at maximum stayed at or above 0.887. The spatial guard scale was 1.0 at all isolated maxima. The mixed eye/lid/face witness produced 4.37 mm of face-only travel in the same-pose comparison. Some isolated eye-rim overlap candidate counts increased by up to four. The mixed pose measured 163 versus 166 with the same eye and lid pose and neutral face. These triangle candidates and area-ratio samples leave collision clearance, visual fidelity and anatomical qualification open. The cheek and nasal ranges remain approximations. [Per-side measurements](verification/range.json) · [Side-by-side facial comparison](verification/facial-comparison.png).

## Orange/peach surface diagnosis

The neck and lateral-chest markings reproduce on the authoritative Master at neutral, in the prior ocular and facial stages, and in R1. The object-ID render places the marks on the exposed `body` skin beside the garment. They are visible in skin-only renders and material renders. With flat lighting and shadows off, the local peach pattern remains with the packed `blackprince_skin.png` texture and disappears when the same mesh uses a uniform color. This isolates the source texture as the color origin. Lighting and adjacent clothing change its appearance. [Side-by-side texture comparison](verification/surface-comparison.png) · [Texture probe](verification/texture_probe.json).

The source garment already has nearby skin/cloth contacts. The measured collar and lateral triangle candidate counts stayed at 224, 8 and 5 through the source and prior face-only tests. In R1, all 6,194 skin, 13,631 clothing and 7,466 metal vertices sampled below Z=1.490 m were unchanged during the isolated face and eye-plus-face pose. Corrective on/off in UES-2.6 yielded the same lower-region coordinates. Original materials, weights, textures and garment geometry are preserved. [Source/viewport audit](verification/surface_study.json) · [Blender material settings](https://docs.blender.org/manual/en/5.3/render/eevee/material_settings.html).

## Shared motor and movement ranges

A read-only replay checked published head and shoulder controls. The carrier bound is 6° per normalized axis. It yielded physical head excursions of 21.16° pitch, 32.2° turn and 11.96° tilt on the guided endpoints, and 35° at the isolated chart yaw boundary. The neck guide request of (17°, 6°, −4°) resolved to roughly 15.61° neck excursion and 18.17° skull excursion after the model's coupling. The first girdle example reached (6°, 7°, 5°) and signed counterparts, moving the upper-arm pivots by 12.9 and 13.3 mm while keeping humerus elevation near 90°. The motion is intentionally region-specific. The 50 ms tick cap can affect playback time during stalls. There is no common endpoint amplitude loss in these reproductions. A future scoped audit should show requested and achieved physical range and hold end poses for each region before changing a regional limit. [Decoded range audit](verification/audit.json).

## Verification and rollback

The headless Blender run measured 54 isolated endpoints across 18 controls, five held-out facial combinations and two coordinated combinations, over 978 timed samples. The final run measured 16.7 ms median and 41.4 ms P95 for the tick, rig update, face composition and dependency-graph evaluation. Timing varied between runs. The disposable Blender GUI verified all six guides, actual held movement, the same-view neutral comparison and isolated verdict persistence. Historical replay matched 337 R6 frames and replayed 294 BP8 clips covering 11,593 frames. [Native proof](verification/native.json) · [Historical replay](verification/blender_regression.json) · [Commands and integrity](verification/delivery.json).

Stop at the [owner gate](OWNER_REVIEW.md). Exit the R1 mode to return to the inherited review tools. The previous launcher and exact baseline backups are available. The authoritative Master and the active owner Lab remain byte-for-byte preserved.
