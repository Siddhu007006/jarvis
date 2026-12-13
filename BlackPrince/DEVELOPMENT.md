# Cumulative Black Prince development and acceptance

Read this document and `capabilities/phases.json` before starting character work. Black Prince is one complete character. Each phase has a defined anatomical region or movement system. The owner authorizes continuous development across the UES roadmap. Work groups follow actual dependencies. Visual acceptance and Master promotion remain separate from routine progression.

## Phase lifecycle

1. Inventory the current baseline, discover controls, define credible anatomical limits and write observable acceptance criteria.
2. Verify and back up the current source hash. Identify affected geometry, skinning, morphs, skeleton, animation bindings and prior tests.
3. Implement and correct the scoped movements on a full-character candidate. Preserve unrelated regions and previously approved capabilities.
4. Run the complete new-region automated tests, verify relevant neutral and combined poses, and rerun prior accepted motion and integrity checks. Reopen saved outputs independently. Record failures and limitations.
5. Update the same Movement Lab. Add constrained joint and morph controls, left/right/bilateral operation where applicable, combined controls, selectable clips, play/pause/restart/loop/speed, neutral reset, standard views and region close-up views. Connect live correctives and verify them in interactive poses.
6. Deliver the independently verified Lab with one launcher, a control description, a full per-movement checklist, automated results, known limitations and a separate owner report. Continue independent work while owner visual review is pending.
7. Record the exact movement, joint, frame/configuration and visible defect for any failed review. Diagnose it, narrowly correct it, rerun automated and prior-phase regression tests, then return it for owner retesting.
8. Require explicit owner approval before promoting the cumulative candidate to Master. Reopen and verify the promoted Master and Lab as a pair, archive the previous baseline and reports, and update the registry with hashes and scope.

## Outcome rules

| Automated result | Owner visual result | Disposition |
| --- | --- | --- |
| PASS | PASS | Qualified for the tested scope |
| PASS | FAIL | Correction required |
| FAIL | PASS | Technical investigation required |
| FAIL | FAIL | Correction required |
| Any | NOT TESTED | Qualification pending |
| APPROXIMATED or UNSUPPORTED | Any | Document the limitation and obtain an explicit owner decision |

A visible defect overrides numerical success. Investigate visible success with a numerical failure for criterion validity, supporting-joint effects and real regressions. Keep both verdicts and disclose any approved changes to acceptance criteria before rerunning. Each phase requires owner visual review.

## Active files and ownership

- `BlackPrince_Master.blend` owns the cumulative rig, geometry, constraints, shape keys and approved controls.
- `BlackPrince_MovementLab.blend` is the synchronized test copy. Move the character through the Lab and write owner results as JSON in `verification/owner/`. Do not save exploratory poses over either active model.
- `animations/` stores action-only libraries and clip metadata. The legacy diagnostic library has no production qualification.
- `controllers/` records controller contracts, limits and dependencies. `movement_lab/` contains the UI, current motion adapter and catalogs. `runtime/` records what Jarvis can consume and how qualification applies.
- `backups/` stores recoverable source copies and hashes. Do not permanently delete originals or unique animation data without verified migration and owner approval. Temporary candidates belong in explicit staging destinations.

## Verified Lab updates

`Open-MovementLab.ps1` verifies the Master and Lab hashes against `movement_lab/binding.json`. A stale pair fails closed.

Use `Stage-MovementLab.ps1 -MasterCandidate <candidate.blend> -Destination <new-folder>` for a compatible Master candidate. It leaves the active pair intact. The staged file gets the candidate's full character and the verified BP8 diagnostic actions, fixtures and cameras. The script independently reopens the result and checks the rig fingerprint, BP8 frame-channel replay and exact R6 playback against the candidate. Changes affecting those bindings or supported ranges may require updating the adapter and regression checks. Stage results start as NOT TESTED. Run the actual affected anatomical tests and owner review before promoting. Review the phase-specific checks, archive the old pair, promote the two files and binding together, and reopen them through the launcher. Preserve the previous verification records so their hashes still identify the tested files.

## Universal Embodiment System development phases

Follow the [UES architecture](UNIVERSAL_EMBODIMENT_SYSTEM.md). Define the canonical anatomical IDs, source bindings, objective contract and permitted authority before implementing a new control. Record measured axes, limits and parameter provenance. Keep bind, retarget calibration, runtime idle and authored playback as independently identified pose states.

Require a single committed pose owner. Authoring, simulation and rendering adapters consume its state through explicit mappings. Use independently chosen human motion references and deterministic or held-out targets for scoped verification. Historical actions remain regression inputs and optional references. Preserve automated failures and owner observations under their original source hashes.

Review early systems through a hash-pinned, independently reopened stage. Keep temporary poses, shape values, helper transforms, test objects and owner observations separate from authoritative data. Verify replay, cancellation, reset, safe fallback and restoration of legacy controls where relevant.

UES-0 is closed at foundation scope. UES-1 is closed at diagnostic scope. UES-2.0 is [closed at framework scope](staging/UES-2.1/UES-2.0-CLOSURE.md). UES-2.1 is [provisionally closed for functional shoulder articulation](staging/UES-2.2/UES-2.1-CLOSURE.md). UES-2.2 is [provisionally closed for functional arm articulation](staging/UES-2.3/UES-2.2-CLOSURE.md). Prior anatomical, deformation and collision issues remain open. [UES-2.3 and UES-2.3-R1 are provisionally closed for functional articulation](staging/UES-2.4/UES-2.3-CLOSURE.md). Keep the owner-reported palm and grasp acceptance, the preserved earlier owner verdicts and all twelve unqualified automated grasp cases separately attributable. [UES-2.4 is provisionally closed for functional articulation](staging/UES-2.5/UES-2.4-CLOSURE.md) with seven distinct saved owner PASS cases. [UES-2.5 is provisionally closed for functional articulation](staging/UES-2.6/UES-2.5-CLOSURE.md). Three distinct saved owner cases and the general owner acceptance remain separately recorded. The owner reported functional movement but insufficient range in UES-2.6. The owner rejected UES-2.6-R1 for visible articulation and orbital deformation. The owner accepted R2 for functional progression. [UES-2.6 and both revisions are provisionally closed for functional articulation](staging/UES-2.7/UES-2.6-CLOSURE.md). Preserve the inherited orbital fold and schedule facial reconstruction after the remaining facial anatomy and before integrated facial qualification. [UES-2.7 is provisionally closed for functional oral articulation](staging/UES-2.8/UES-2.7-CLOSURE.md). Preserve the owner-reported approval separately from automated traces and leave oral contact and deformation issues open. [UES-2.8 is provisionally closed for functional dynamics](staging/UES-Core/UES-2.8-CLOSURE.md). The owner reported functional acceptance without saved individual verdicts. Continuous UES development now proceeds with the core body. Master promotion remains subject to explicit approval. The M1.1-C-R2 anatomical pose work and other gesture-specific corrections are paused. The owner previously confirmed M1.1-C collision avoidance and rejected its poses. The owner rejected M1.1 and M1.1-A. The M1.1-B review authorized progression while deferring six deep-elbow cases. Existing R6 approval and the original BP8 failure record remain scoped to their tested assets.
