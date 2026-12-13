# MK37 B.2B Checkpoint 2

## Active fast-track workflow

The owner suspended the full 96-recording, 2,000-attempt plan. Its default
`full` profile, digest and prior evidence are retained for future qualification.
Use `--profile fast-track` for preliminary work. Fast-track v1 uses eight
development and 16 independent held-out recordings. It schedules 20 measured
attempts for each of the four existing conditions. The original WER and
latency targets provide references for the preliminary scorecard.

Use a separate private local directory. The first `record` command verifies
and copies the first five accepted WAVs byte for byte with their existing
annotations. It leaves the original draft and recordings in place. Repeat
the command to resume after interruption. The remaining three prompts use
technical vocabulary with realistic background noise. Keep the original
capture and confirm the proposed timestamps after playback. If detection
fails, use **R** to retake or **M** to enter valid timestamps. The hard limits
remain 10 s of speech and 12 s total.

```powershell
$python = '.\.venv\Scripts\python.exe'
$original = Join-Path $env:LOCALAPPDATA 'JarvisMK37\Checkpoint2Corpus'
$corpus = Join-Path $env:LOCALAPPDATA 'JarvisMK37\Checkpoint2FastTrack'
$contract = 'c2d7e2ba209f25f18f17f43a91eb1a1f04de65929dcfd6ab538fb9dd393933e1'
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus record --profile fast-track --root $corpus --reuse-development $original --split development --contract $contract --confirm-private-owner-session
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus seal --profile fast-track --root $corpus --split development --contract $contract --confirm-private-owner-session
```

After separate owner authorization, the `pilot` selector reads only the sealed
development split. It uses four jobs, six measured decodes, and two warm-ups.
For each noise condition the first clip serves as both the process-cold clip
and the later warm-up. Two other clips are measured in the warm job. The pilot
stops on a failure or when the lease cannot accommodate the remaining work.
It writes separate diagnostic observations. Set `$model` to the approved
`model-identity` fingerprint and `$pilotId` to the resulting run ID.

```powershell
$runner = '.\benchmarks\stt_characterization\run_checkpoint2.py'
& $python -I -B $runner pilot --profile fast-track --root $corpus --contract $contract --approved-model $model --confirm-private-local --authorize-pilot --confirm-jarvis-stopped
& $python -I -B $runner score --profile fast-track --root $corpus --contract $contract --run-id $pilotId --confirm-private-local
```

After reviewing the pilot, record and seal `heldout` with `--profile fast-track`
and `--confirm-pilot-reviewed`. Use the same root and digest and omit
`--reuse-development`. The benchmark `run` and `resume` commands use the same
profile, root and digest, `--confirm-pilot-reviewed`, and separate
`--authorize-live`. Use `--profile fast-track` for `validate`, `status`, and
`score` on these runs. The ResourceManager lease, watchdog, containment and
cleanup policy apply to both pilot and preliminary runs.

## Preserved full-qualification plan

Checkpoint 2 measures offline faster-whisper base CPU INT8 in a capped Windows
Job Object. Recording and model execution each require separate owner
authorization. The benchmark reports experimental observations and does not
register a production model or change Jarvis routing.

## Reviewed contract and execution rules

The locked requirements are 500 trials per condition, held-out normalized
micro-WER at most 8%, and strictly under 2.4 s worker P95 with at least 95% of
applicable attempts under that limit. Worker P50 at 900 ms is a soft target.
The limits are 10 s speech-active and 12 s total per clip. The locked confidence
methods are Wilson and cluster bootstrap. Overall outcomes are `TARGET_MET`,
`TARGET_NOT_MET`, and `INCONCLUSIVE`. A valid result below target is still
characterization evidence. End-to-end latency belongs to B.2C.

The statistical review accepted the numerical targets, counts, estimator and
seeds. `plan` prints the revised canonical contract and digest, including the
execution corrections below. Confirm the new digest before using the recording
commands. Recording, the development pilot and full live execution each
require their own owner authorization.

| Item | Proposed definition |
|---|---|
| Conditions | Quiet and realistic background noise, crossed with process-cold and warm. Each of the four cells has 500 measured attempts. |
| Unique recordings | 24 development and 72 held-out utterances. Three categories, two durations, two noise conditions, with two or six distinct takes per cell respectively. Use 36 held-out clips per noise condition across 500 repeated executions. |
| Reproducibility | Seed `371202`. Shuffle condition order and clip blocks within each condition. Freeze the complete schedule. The outcome ledger contains only attempted slots. Pending slots remain identifiable in the plan. |
| Process cold | New Job and model instance for every measured clip. Record launch-to-ready, worker load, parent load round trip and first decode. Preflight asset hashing can warm the filesystem cache. Mark it unverified. A verified filesystem-cache-cold cohort needs a separately approved procedure, including how integrity checks are sequenced. |
| Warm | At most 12 measured clips on one model instance after a logged development warm-up. Warm-ups stay outside the denominator. Verify at least 45 seconds of work budget before reading a clip and again before staging it, with the existing eight seconds for cleanup held separately. A verified rollover starts a new job, lease and warm-up for pending slots only. If a part makes no measured progress, pause before another admission. |
| Worker latency | From the final PCM length and digest check through conversion, fully consumed decoding, and the post-decode asset check, consistent with the accepted smoke worker operation. Time input validation, decode and integrity separately. Also record staging, request round trip and parent attempt elapsed. |
| Percentiles | Nearest rank `ceil(q × N)` over the applicable attempts. Record missing or non-completing attempts conservatively beyond finite completed times. Emit `null` for a rank that lands there. Keep slow completions, report maximum completed latency and counts. |
| Wilson | Two-sided 95% descriptive interval on the fraction of planned attempts known to meet the strict SLA. Correlated repeats do not have an exact independent-trial coverage guarantee. |
| Bootstrap | Two-sided percentile 95%, 2,000 resamples, seed `370202`. Process-cold latency resamples by clip. Warm latency independently resamples clips and actual physical sessions, weighting each observation by the product of its two resampled cluster counts. Suppress a warm interval if the cluster counts cannot support it or any draw has no observations. WER resamples clips within the corpus condition/category/duration strata and recomputes micro-WER. Intervals describe this personal corpus. |
| WER | Score the first **planned** warm occurrence of each held-out clip. No successful substitute for a failed primary. Apply Unicode casefold, split into ASCII `[a-z0-9]+` tokens, and count deterministic Levenshtein substitutions, deletions and insertions. Prefer diagonal, deletion then insertion on equal cost. Divide total errors by total reference words. No digit/synonym expansion. An empty successful hypothesis counts as deletions. |

A complete valid performance cohort has a terminal outcome for each of its
500 fixed measured slots and verified evidence for the work that took place.
Pending slots are absent from the outcome ledger. One failed admission or
startup is charged to the next measured slot, leaving later slots pending.
Denials and cancelled attempts have unknown decode latency and add no timely
success. Timeouts, execution failures and elapsed times at or above 2.4 s are
known non-successes. Parent elapsed is retained for issued attempts. A complete
valid cohort passes if at least 475 are known on time. If even counting all
unresolved outcomes as timely cannot reach 475, the hard target is proven
missed. Otherwise the cohort is inconclusive. Pending slots, unverified
boundary or configuration, and missing mandatory resource or cleanup evidence
are inconclusive. Missing or failed first-planned WER attempts remain missing
for accuracy. Score WER per noise condition, length and category alongside the
overall held-out score. Overall `TARGET_MET` requires all hard gates to pass.
With complete valid evidence a proven hard-target miss gives `TARGET_NOT_MET`.

The 96 unique recordings provide within-stratum variety and disjoint topics
while keeping capture practical. The 2,000 executions characterize repeated
work on this workload, not 2,000 independent utterances. The cold conditions
alone spend at least 10,000 seconds in their 1,000 admission baselines, before
model loading, decoding and cleanup.

## Owner recording workflow

Keep Jarvis stopped. Choose an owner-controlled local directory outside the
repository, network shares and cloud-synced directories. Restrict its Windows
permissions to the owner. Keep a trusted local copy of approved seals. The
tool rejects common sync roots and redirected paths. The owner verifies the
chosen filesystem and access controls, including sync clients the tool cannot
detect. Never run the recording session in a shared or captured terminal.

```powershell
$python = '.\.venv\Scripts\python.exe'
$corpus = Join-Path $env:LOCALAPPDATA 'JarvisMK37\Checkpoint2Corpus'
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus plan
# After owner approval, set $contract to the approved plan SHA-256.
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus record --root $corpus --split development --contract $contract --confirm-private-owner-session
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus seal --root $corpus --split development --contract $contract --confirm-private-owner-session
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus record --root $corpus --split heldout --contract $contract --confirm-private-owner-session
& $python -B -m benchmarks.stt_characterization.checkpoint2_corpus seal --root $corpus --split heldout --contract $contract --confirm-private-owner-session
```

Select an enumerated input device. The tool checks raw mono 16 kHz PCM16,
using 1,024-frame blocks. Record the normal gain, distance and enhancements,
and a nonsensitive noise setup label. Follow quiet and noise labels in the
prompt. Use normal speech, with realistic background such as a fan or keyboard,
and keep other voices and personal content out of the clip. Speak the exact
displayed prompt. Enter starts and stops capture. Leave a brief lead-in and
tail of room sound when practical. The tool plays the take locally and shows
estimated first and last speech times. It looks for sustained energy above the
clip's noise floor. Listen and press **A** to confirm the take and timestamps,
**M** to edit them, **P** to replay, or **R** to retake. In the edit prompt, Enter
keeps a displayed value. If detection cannot suggest boundaries, enter both
times with **M**. Loud background events and other voices can affect estimates.
The recorder analyzes the captured PCM and saves the original samples, including
lead-in, pauses and tail. Short prompts target up to 3 s and long prompts target
6–10 s of speech. If a natural take misses its target, the recorder shows the
measured span and target before **A** confirms it. The hard limits are 10 s from
first to last speech and 12 s total audio. Capture underflow/overflow flags,
silent or clipped PCM, malformed WAVs, and any hard bounds or digest mismatch
require resolving the take before seal.

The prompt determines the stratum, and the manifest keeps the confirmed sample
offsets. Sealing reports observed medians by condition and category and warns
when short and long spans overlap. The benchmark can use the same manifest
and retains labels even where observed spans overlap. Keep the pinned prompts
for the current corpus. A future corpus can use a longer reference where a
prompt falls consistently short, for example “Show me the calendar and leave
it open. Then list the meetings that changed since yesterday and tell me which
ones still need a reply.” Record at your natural pace.

Accepted takes have opaque IDs and durable draft entries. Re-run `record`
with the same directory and contract digest to resume. The target advisories
use the existing manifest fields and do not require a digest or draft
migration. A crash between WAV and draft publication can leave an unreferenced
file in the private folder. Such a file is never included in the sealed corpus
and can be reviewed by the owner. `seal` verifies every WAV and PCM digest and
the exact prompt, publishes the manifest digest, and prevents editing that
split through the recorder. Split storage is separate and cross-split IDs and
PCM are checked for leakage. Freeze the model configuration before held-out
decoding. Handle any later configuration revision with a fresh held-out set
and a separately reviewed plan.

## Standalone benchmark workflow

Run from the actual Windows project venv. The `model-identity` command only
hashes the installed local bundle and reports its configuration fingerprint.
`validate` verifies the sealed private corpus offline. Both are separate from
the live authorization. Set `$runId` from the completed run's evidence folder.

```powershell
$runner = '.\benchmarks\stt_characterization\run_checkpoint2.py'
& $python -I -B $runner plan
& $python -I -B $runner model-identity
& $python -I -B $runner validate --root $corpus --contract $contract --confirm-private-local
# After separate live authorization, set $model to the approved model SHA-256.
& $python -I -B $runner run --root $corpus --contract $contract --approved-model $model --confirm-private-local --authorize-live --confirm-jarvis-stopped
& $python -I -B $runner status --root $corpus --contract $contract --run-id $runId --confirm-private-local
& $python -I -B $runner resume --root $corpus --contract $contract --approved-model $model --run-id $runId --confirm-private-local --authorize-live --confirm-jarvis-stopped
& $python -I -B $runner score --root $corpus --contract $contract --run-id $runId --confirm-private-local
```

Use `--max-sessions N` with `run` or `resume` for an intentional pause after
verified physical sessions. A cooperative interruption during an issued clip
records its outcome and attempts cleanup. Resume uses the original run ID and
verifies the frozen schedule, source and corpus identity, and each chained
part's public and private hashes. A crash before the session commit leaves
an ambiguous boundary. The runner preserves the partial evidence and blocks
resume there. It never reissues a recorded measured slot. Scoring requires
the final seal and verifies that all measured slots have terminal records.

Use the existing Jarvis mutex and keep other model diagnostics stopped. Each
session acquires the existing ResourceManager lease. The provisional ceiling
is 2 GiB with dynamic headroom, 3 GiB physical and commit reserves plus observed
fluctuation margins, and a 180 s lifetime including 8 s reserved for cleanup.
The watchdog is independent of telemetry. Record revocation, Job Object memory
cap read-back, native peak job commit, post-exit observations and lease
release. Unverified cleanup retains the lease and halts execution. Keep normal
desktop applications running. A refusal is an outcome rather than permission
to change reserves or automatically retry.

The v3 channel carries one complete, digest-bound clip at a time in up to six
chunks of at most 64 KiB decoded PCM. It uses the existing capped launch and
correlated I/O. The worker receives no references or corpus paths. The fixed
decode uses English, beam one, temperature zero, VAD off, previous-text
conditioning off, and the existing loading and preprocessing settings.
Before/after assets and model fingerprints are compared. File hashing is an
observation around execution and does not lock the cache against concurrent
writers. The worker uses local-files-only and the established offline controls.

Resource evidence streams at a one-second cadence and includes available RAM,
Windows commit and headroom, CPU, worker-tree private bytes and working set,
and thread and process counts. Report unavailable values as null. Persist
native peak job commit separately from sampled values. A sampled worker peak
can miss a transient spike, and system metrics describe the workstation.

Evidence under `jarvis_evidence/B2B_2/` contains model and source hashes,
corpus seal hashes, opaque IDs, attempts, timings, summaries and resource data.
The exact WAVs, references, and raw primary hypotheses stay in the private
corpus root. Scoring verifies the sealed attempt ledger before reading private
references and creates only numeric score evidence. A missing seal, timing
gap, rejected admission, or cleanup failure remains visible to the owner.

## Proposed development pilot

After development sealing and separate pilot authorization, use a dedicated
development-only selector that opens no held-out files. Run four admitted jobs:
one fresh-process quiet clip, one fresh-process noisy clip, one warm quiet job,
and one warm noisy job. Each warm job stages one development warm-up and two
distinct measured development clips. This is six measured decodes plus two
warm-ups. Capture ingest/decode times, native and sampled memory, development
WER counts, and verified cleanup. Pause on the first unsafe or denied part.
Save pilot evidence separately from the frozen 2,000-slot schedule. The
development-only selector is available through the active fast-track profile.
Review any configuration changes
before freezing or accessing held-out evaluation. A pilot result is a workflow
check, with no characterization pass claim.
