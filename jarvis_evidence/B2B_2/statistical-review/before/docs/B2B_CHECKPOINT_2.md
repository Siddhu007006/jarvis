# MK37 B.2B Checkpoint 2

Checkpoint 2 measures offline faster-whisper base CPU INT8 in a capped Windows
Job Object. Recording and model execution each require separate owner
authorization. The benchmark reports experimental observations and does not
register a production model or change Jarvis routing.

## Locked requirements and prospective decisions

The locked requirements are 500 trials per condition, held-out normalized
micro-WER at most 8%, and strictly under 2.4 s worker P95 with at least 95% of
applicable attempts under that limit. Worker P50 at 900 ms is a soft target.
The limits are 10 s speech-active and 12 s total per clip. The locked confidence
methods are Wilson and cluster bootstrap. Overall outcomes are `TARGET_MET`,
`TARGET_NOT_MET`, and `INCONCLUSIVE`. A valid result below target is still
characterization evidence. End-to-end latency belongs to B.2C.

The following definitions are prospective. The owner must approve them before
corpus recording, sealing or live execution. `plan` prints the canonical
contract and the digest used to bind later invocations.

| Item | Proposed definition |
|---|---|
| Conditions | Quiet and realistic background noise, crossed with process-cold and warm. Each of the four cells has 500 measured attempts. |
| Unique recordings | 24 development and 72 held-out utterances. Three categories, two durations, two noise conditions, with two or six distinct takes per cell respectively. Use 36 held-out clips per noise condition across 500 repeated executions. |
| Reproducibility | Seed `371202`. Shuffle condition order and then clip blocks within each condition. Use deterministic full blocks with a partial final block. Every planned slot receives a ledger row. |
| Process cold | New Job and model instance for every measured clip. Record launch-to-ready, worker load, parent load round trip and first decode. Preflight asset hashing can warm the filesystem cache. Mark it unverified. A verified filesystem-cache-cold cohort needs a separately approved procedure, including how integrity checks are sequenced. |
| Warm | At most 12 measured clips on one model instance after one logged development warm-up. The warm-up is outside the 500 denominator, and a failed warm-up stops that session. Every session has its own admission and verified cleanup. Start a clip only when the lease has at least 45 seconds of work budget left for staging and decode. Mark any remainder explicitly. |
| Worker latency | From the final PCM length and digest check through conversion, fully consumed decoding, and the post-decode asset check, consistent with the accepted smoke worker operation. Time input validation, decode and integrity separately. Also record staging, request round trip and parent attempt elapsed. |
| Percentiles | Nearest rank `ceil(q × N)` over the applicable attempts. Record missing or non-completing attempts conservatively beyond finite completed times. Emit `null` for a rank that lands there. Keep slow completions, report maximum completed latency and counts. |
| Wilson | Two-sided 95% interval on the fraction of planned attempts known to meet the strict SLA. It is descriptive given repeated clips. |
| Bootstrap | Two-sided percentile 95%, 2,000 resamples, seed `370202`. Resample clips within latency conditions and retain all repeats of each drawn clip. For WER resample clips within the corpus condition/category/duration strata and recompute micro-WER. Confidence intervals describe this personal corpus. |
| WER | Score the first **planned** warm occurrence of each held-out clip. No successful substitute for a failed primary. Apply Unicode casefold, split into ASCII `[a-z0-9]+` tokens, and count deterministic Levenshtein substitutions, deletions and insertions. Prefer diagonal, deletion then insertion on equal cost. Divide total errors by total reference words. No digit/synonym expansion. An empty successful hypothesis counts as deletions. |

Admission denials, cancellation, absent slots and unavailable telemetry have
unknown decode latency. They stay in the ledger and never become timely
successes. Timeouts, worker failures and elapsed times at or above 2.4 s are
known non-successes for the strict gate. Worker timeouts do not invent a
completed latency. Parent elapsed is available for an issued attempt. For
500 slots the lower-bound timely count must reach 475. If the ledger is
complete and even adding all unresolved attempts cannot reach 475, report
`TARGET_NOT_MET`. Other unresolved cases are `INCONCLUSIVE`. A missing WER
primary makes the WER verdict inconclusive. Report WER per noise condition,
length and category alongside the overall held-out score. A halt, modified
source, missing integrity or cleanup evidence, or an incomplete gate makes
the overall verdict inconclusive. With valid evidence, a missed hard gate
gives `TARGET_NOT_MET`, and all hard gates passing gives `TARGET_MET`.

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
$corpus = 'C:\path\to\private-checkpoint2'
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
displayed prompt. Enter starts and stops capture. The tool plays it locally
and prompts for accept or retake. On acceptance, supply first and last speech
positions in seconds after listening. The elapsed first-to-last span includes
pauses, is at most 10 s, and must fit the short (up to 3 s) or long (6–10 s)
stratum. Capture underflow/overflow flags, silent or clipped PCM, malformed
WAVs, and any bounds or digest mismatch require resolving the take before seal.

Accepted takes have opaque IDs and durable draft entries. Re-run `record`
to resume. A crash between WAV and draft publication can leave an unreferenced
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
& $python -I -B $runner score --root $corpus --contract $contract --run-id $runId --confirm-private-local
```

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
