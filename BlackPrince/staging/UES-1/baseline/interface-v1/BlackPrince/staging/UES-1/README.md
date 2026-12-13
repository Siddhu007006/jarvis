# UES-1 Movement Lab

From PowerShell:

```powershell
& 'C:\Users\Siddharth Reddy\projects\jarvis\BlackPrince\staging\UES-1\Open-MovementLab.ps1'
```

If Blender displays Quick Setup, choose **Continue** and dismiss the splash. Open **Black Prince → UES-1 Physical Control** in the viewport sidebar and click **Enable UES-1**. If UES-0 preview is active, exit it first.

## Guided review

| Test | Action | What to look for |
| --- | --- | --- |
| Generated motion | Click **Auto demo**. | An arm and opposite leg move together at two speeds, then return to bind. The demonstration uses generated objectives. |
| Live update | Use **Position targets**. Choose a hand or foot. Turn on **Enable target B** for a different body region. Click **Move / Update**, then drag the colored rings in the viewport or edit an offset by a few millimetres. | The character moves toward the new targets and the error updates. A rejection explains when the current or new endpoint cannot be certified. |
| Joint and speed | Choose **Local joint**, a supported segment, an axis and a small angle. Click **Move / Update**. Try another speed and angle. | The movement starts and stops smoothly. The local angle envelope is ±6° per rotation-vector component. |
| Pause and recovery | Pause during a movement, wait for **Paused**, resume, then cancel. After braking, use **Reset at rest**. | The paused pose holds, then resumes. Bind reset is repeatable. If an earlier safe stop cannot be certified, the current bounded path brakes at its planned endpoint. |
| Diagnostic contact | Use one hand as target A. Choose **Contact** in **A plane** and click **Move / Update**. Then select **Clearance** and try sending A below the plane. | Contact settles near the diagnostic plane or reports a refusal. The clearance constraint rejects a crossing. This is a probe against a mathematical plane. |
| Isolation and legacy | Record an observation, exit UES-1 and open a legacy R6 or BP8 control. Close and relaunch the Lab. | Existing controls return after exit. Notes survive a fresh launch. Scratch poses and Blender recovery saves are disposable. |

For each tested row choose **PASS**, **FAIL** or **NOT TESTED**, enter the test and any defect in the observation field, and click **Save observation**. Owner results are written to `owner/` with the Master hash and execution feedback. The automated demonstration uses a separate directory and carries no owner verdict.

The plan operates within conservative diagnostic limits on the inherited 14 actuators. Other segments remain available for inspection. A target outside the local solver or clearance envelope may be rejected. Use the existing Blender view controls to orbit around the affected region.

Owner verification **NOT TESTED**. Visible shoulder, elbow and garment limitations retain their previous status. Results cannot establish natural movement, balance, garment collision avoidance or production Jarvis integration.

[UES-0 closure](UES-0-closure.md) · [Architecture and runtime decision](../../UNIVERSAL_EMBODIMENT_SYSTEM.md) · [Verification](verification/README.md) · [Blank owner record](verification/owner_review_template.json)
