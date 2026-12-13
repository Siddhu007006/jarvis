# UES-2.8 owner review

Run this from the Jarvis root in PowerShell.

```powershell
& "C:\Program Files\Python312\python.exe" -B -m BlackPrince.hair28.publication open
```

In Blender, open **Black Prince → UES-2.8 Hair and Scalp Dynamics Lab → Open Hair Dynamics Lab**. Choose a guide and click **Run Guide**. Use the four inspection angles or **Hair close-up**. **Compare rigid hair** holds the current body pose and switches off secondary deformation. **Show proxies** draws the capsule guides in blue and the sampled hair levers in orange. The blue geometry displays nominal collider sizes. Each endpoint’s actual clearance allowance accounts for its bind spacing.

| Guide | Inspect |
| --- | --- |
| Slow head turn | Compare how bangs, side locks and the rear section respond. Check that the hair cap stays seated. |
| Quick turn and stop | Watch for visible lag and a smooth settling response after the head stops. |
| Head tilt and return | Compare both side locks and look for face or ear clipping. |
| Repeated direction changes | Look for abrupt jumps, excessive elasticity or strand crossing. |
| Head and upper body together | Inspect the side and rear around the shoulders, upper chest and collar. Check that facial movement remains responsive. |
| Airflow and external force | Watch the two airflow directions. Inspect both moving ribbon ears and their shared attachment. |
| Hair near the face and shoulder | Use the proxy overlay and compare the same body pose with physics disabled. Note any contact defects you can actually see. |
| Settling and neutral restoration | Watch the forces stop and the original silhouette return. **Reset** restores the pinned neutral geometry. |

Under the guides you can select one hair section and adjust gravity, stiffness, elasticity, damping or force. **Preview Current Forces** applies the selected controls continuously. The three head-angle sliders and **Move Head to Target** generate a live UES movement. **Pause** freezes the current frame. **Cancel** requests a bounded motor stop. Once it stops, **Reset** restores the neutral rig and clears forces.

Scroll down within the sidebar to the verdict section. Choose **PASS**, **FAIL** or **NOT TESTED**, optionally describe what you saw, and click **Save Owner Verdict**. The panel confirms the save and associates it with the completed guide and publication hash. Results go to this stage’s `owner` directory immediately. Close the disposable Blender session without saving its .blend. All UES-2.8 owner verdicts are pending.
