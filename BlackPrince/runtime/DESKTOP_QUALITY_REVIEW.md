# Black Prince desktop quality review

The owner rejected the previous desktop appearance and motion. The original launch was unavailable for inspection, so its exact mode remains unknown. The saved HIGH-pressure fallback and the old live compact frame are nearly indistinguishable in a still. The old live renderer used imported unlit materials, disabled antialiasing outside NORMAL and reduced linear render resolution to 75% at MODERATE and 55% at HIGH. The new window visibly labels the portrait **Live 3D paused**. The local status answer identifies live 3D, static 3D or portrait and names the compact or full asset for a known live build. [Previously captured fallback](verification/startup-recovery-v1/high-portrait.png) · [Previous live frame](verification/compact-admission-v2-rtx/rest.png) · [Protected Blender Master reference](../staging/UES-Core/verification/neutral_blender.png)

## Rendering and motion changes

- NORMAL and MODERATE now draw at native display resolution with 2× MSAA. HIGH uses 88% of the physical dimensions with MSAA disabled and a slower update rate. Pressure recovery restores the higher-quality settings. Neither the global ResourceManager thresholds nor the compact startup admission budget was lowered. [Qt scene antialiasing](https://doc.qt.io/qt-6/qml-qtquick3d-sceneenvironment.html#antialiasingQuality-prop)
- The pinned live export reuses its original skin, cloth and hair textures with Qt fragment lighting and trilinear texture filtering. Alpha-masked eye and other detail surfaces retain their original material. The first custom shader experiment was rejected after actual screenshots showed a mostly transparent character. The current path uses Qt's stock materials. The Blender reference uses a different preview lighting and the sign-off for desktop material parity remains open. [Rejected shader evidence](verification/embodiment-shade-v1/runtime.json) · [Texture filtering behavior](https://doc.qt.io/qt-6/qml-qtquick3d-texture.html#mipFilter-prop)
- UES establishes the standing pose through its existing joint limits before publishing it to the renderer. It coordinates the pelvis, hips, spine, chest, neck, shoulders, elbows, wrists and eyes through its existing pose authority. It produces steady breathing, a small postural sway and a torso turn in response to gaze or conversation state. MODERATE presents an interpolated frame between motor samples. Mouth aperture still follows the speech level. The view menu adds front and three-quarter inspection angles. The native evidence includes fixed-camera posture reaction frames and separate inspection angles.
- The inherited UES publisher limits the number of active joint coordinates. A trial adding bilateral finger curl exceeded that limit when combined with the existing face and torso goals. Those finger targets were removed from the desktop slice. Loaded foot contact, stepping, sitting, balance, reaching and combined finger motion still need coordinated planning and anatomical verification. The prior Master and Movement Labs remain the qualification sources.

## Integrated evidence

The Windows Qt benchmark runs the real opt-in Jarvis application. It supplies local gaze, conversation-state and speech-envelope cues, then sends an actual local battery request through Jarvis. It captures the companion window and never captures the surrounding desktop. The speech frames demonstrate state and mouth movement. Voice articulation and actual conversational audio are separate acceptance work.

| Comparison | Evidence |
| --- | --- |
| Original Blender neutral, different camera and lighting | [Master reference](../staging/UES-Core/verification/neutral_blender.png) |
| Current live posture and expression | [First standing frame](verification/embodiment-correction-v6/review-01-settling.png) · [Rest](verification/embodiment-correction-v6/review-02-rest.png) · [Listening](verification/embodiment-correction-v6/review-03-listening.png) · [Thinking](verification/embodiment-correction-v6/review-04-thinking.png) · [Speaking](verification/embodiment-correction-v6/review-05-speaking.png) |
| Three-dimensional inspection views | [Left view](verification/embodiment-correction-v6/review-06-left-view.png) · [Right view](verification/embodiment-correction-v6/review-07-right-view.png) |
| Natural MODERATE → HIGH transition | [Live quality and resource trace](verification/embodiment-correction-v3/runtime.json) |
| Native Qt recovery with injected pressure tiers | [Labeled portrait](verification/embodiment-quality-recovery-v1/high-portrait.png) · [Recovery trace](verification/embodiment-quality-recovery-v1/runtime.json) |

The final RTX run verified compact live 3D, an actual battery reply, all seven frames, and lease release. At MODERATE it recorded a 51.92 ms median swap interval and 67.98 ms P95. The previous matched RTX scene without interpolation recorded 78.27 ms median. The final process sample measured 281.2 MiB working set, 377.1 MiB private bytes and 92.9 MiB RTX local graphics usage. The earlier RTX run measured 269.0 MiB working set, 361.1 MiB private bytes and 73.0 MiB RTX local graphics usage. These runs had different desktop load and do not isolate the resource cost of each visual change. The native recovery run passed 11 checks using injected pressure requests subject to actual headroom. Actual HIGH cold startup remains unverified. [Final trace](verification/embodiment-correction-v6/runtime.json) · [Earlier RTX trace](verification/dxgi-lightweight-v2-rtx/runtime.json)

## Owner review

Run from the Jarvis repository.

```powershell
& .\.venv\Scripts\python.exe -B .\main.py --desktop-mvp --avatar --avatar-lightweight
```

Ask **Where is Black Prince?** in Jarvis to check the active mode. In live 3D, move the pointer near either side, wait for the pose to settle and use **Viewing angle** in the avatar's right-click menu. Compare the silhouette and eyes across angles. The UES-2.12 Movement Lab remains available separately through `& .\.venv\Scripts\python.exe -B -m BlackPrince.lower_leg.publication open`.
