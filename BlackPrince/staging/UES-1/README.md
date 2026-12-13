# UES-1 Movement Lab

The seven corrected guided cases have owner PASS verdicts. The owner approved formal closure of this diagnostic scope. Actual mouse dragging and other unobserved controls remain unverified by the owner. [Scoped closure record](UES-1-closure.md)

From PowerShell:

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\UES-1\Open-MovementLab.ps1'
```

If Blender displays Quick Setup, choose **Continue** and dismiss the splash. Open **Black Prince → UES-1 Physical Control** in the viewport sidebar and click **Enable UES-1**. If UES-0 preview is active, exit it first.

## Run the guided review

1. Leave **Guided review** enabled. Optionally turn on **Slow demo** for one-third-speed playback.
2. Click **Run This Demo**. Each test frames the relevant body area, generates objectives through the same motor engine, and starts from bind. If a previous movement is still active, it brakes first.
3. Observe the result, add a note if needed, and click **PASS** or **FAIL**. The Lab saves that verdict for the current test and selects the next step. Use **Previous** and **Next** to skip or repeat a step. Turn off **Guided review** to choose demos independently.

| Step | What to observe |
| --- | --- |
| Single target | The selected probe moves to its generated target. |
| Simultaneous targets | The left hand and right foot reach both targets in one command. |
| Live retargeting | The target changes while movement is still in progress. |
| Local joint actuation | The selected supported joint moves within the existing diagnostic envelope. |
| Pause, resume and cancel | The pose brakes and holds, then resumes and brakes to a stop. |
| Physical constraint | A crossing is rejected. The probe then moves to a reachable diagnostic plane. |
| Reset to bind | The movement visibly leaves bind and then resets. |

## Try your own targets

- Select any of the **14 supported actuators**. For a pair, enable **Target B** and select a different segment. **Use Verified Target** finds and submits a checked request for the current selection. Accepted targets can be completed without typing XYZ coordinates. Use **Frame Targets** to bring both targets into view.
- Drag the colored target rings in the viewport. The panel shows **Reachable** or **Rejected** and gives a recovery hint. After **Move / Update** or **Use Verified Target**, the character follows reachable edits. A rejected edit leaves the current accepted movement in place. After pause or cancellation, press **Move / Update** to re-enable following.
- The wire rings mark conservative **outer bounds** for the participating diagnostic chains. Points inside them can still be unreachable. The green outline marks the diagnostic plane when one is active. The position controls remain available for precise numerical inspection.
- For **Local joint** mode, choose the joint and axis and click **Use Verified Target** to run a checked rotation. Inspection-only entries remain visible without gaining actuators.

Owner observations remain separate under `owner/`. The guided report links each verdict to the Master hash, test ID, and execution evidence. Blending of the character mesh, anatomical limits and qualification are unchanged. Existing shoulder, elbow and garment limitations still apply. The separately staged UES-2.0 framework has its own owner gate.

[Prior owner observations](verification/interface-v2/prior-owner-evidence.md) · [Visible-playback verification](verification/visual-review/README.md) · [Seven-demo video](verification/visual-review/UES-1-seven-demos.mp4) · [Original UES-1 checks](verification/README.md)
