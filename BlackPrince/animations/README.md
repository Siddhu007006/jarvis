# Animation libraries

Only the two Blender files in the project root are active character assets. These libraries contain action datablocks with their original slot identifiers and curves. Use Blender's Append interface or a slot-aware loader.

| Library | Contents | Compatibility |
| --- | --- | --- |
| `authored_actions.blend` | `BP7 Upper Limb Motion`, `bodyAction`, `T-Pose` | Cumulative rig. Pair the BP7 Armature object slot with both `bodyAction` slots. The mesh-object slot contains four inherited, inert modifier channels. The shape-key slot contains the pose-dependent keys. T-Pose remains a setup/reference action. |
| `diagnostics/historical_actions.blend` | `ArmatureAction`, `BlackPrince_UL234_V2_DeformationAwareMotion`, the BP8 arm and corrective actions and its three fixture actions | Historical tests. BP8 arm and morph channels are paired and the fixture channels target their individual test objects. Older shoulder and lower-arm test recipes are retained without a current production-use verdict. |

The approved authored set retains its original 337 frames. Key beats are both arms overhead at 37, left-wave sequence at 73–109, right-wave sequence at 145–181, chest-level clap contacts at 229 and 253, prayer at 265, Absolute Cinema at 283–301, and neutral at 1 and 337. For playback as separate presets, select Alternating waves, Chest-level clap, Prayer or Absolute Cinema in the Lab. The Master timeline also retains all 23 authored markers.

The independent regression compared every evaluated character vertex and all bone transforms across 337 frames. The separate action libraries were reopened and their curve digests and slots matched all ten unique actions from the two hand-test files. The older original Master had no actions. BP8's 294 clips are indexed ranges of its diagnostic actions. Historical labels, results and evidence are archived under `verification/historical/BP8/`.
