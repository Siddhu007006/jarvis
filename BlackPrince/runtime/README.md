# JARVIS integration boundary

The authoritative geometry, rig and controls live in the Blender Master. Jarvis integration is not changed by this consolidation. Dynamic motor activation requires the corresponding registered movement or controller to have both automated and owner PASS for a stated rig version/hash. Historical animation playback, approximated tests and region inspection are available for review. They do not enable autonomous locomotion, grasp planning, physics or other motor behavior.

A future runtime adapter should consume typed movement identifiers, region/sides, bounded joint targets and explicit outcomes tied to the baseline version. It should use verified animation fallbacks for unsupported movements where available. Character editing, owner result recording and approval stay outside runtime execution.
