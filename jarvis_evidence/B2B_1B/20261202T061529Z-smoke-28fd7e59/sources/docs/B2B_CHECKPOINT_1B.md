# MK37 B.2B Checkpoint 1B

This checkpoint supplies one standalone, provisional faster-whisper base CPU
INT8 smoke route. It creates no model profile or qualification record. The live
STT entry points, fallback routing, and dependencies are unchanged.

## Admission and shutdown

ResourceManager reserves its existing exclusive heavy-work slot for the
diagnostic run. The runner first holds the existing Jarvis single-instance
mutex by name. Keep Jarvis stopped for the whole run. The diagnostic declines
if it cannot acquire a new handle to that named object or the name is already
in use. The live app's legacy mutex check can fail open in some circumstances,
so the owner must also refrain from starting it while the run is in progress.

The safety sampler collects ten seconds at approximately 250 ms cadence.
Every sample must be fresh, valid and NORMAL. For each of available physical
RAM and Windows commit headroom the policy uses a 3 GiB reserve plus that
metric's observed baseline range. The cap is the page-rounded-down minimum of
the policy's **2,147,483,648 byte** experimental ceiling and the two minimum
headroom readings after subtracting their individual reserves and margins. A
nonpositive cap is BLOCKED_INSUFFICIENT_HEADROOM. It never automatically rises
after failure. The reserve and cap are safety controls, not measured model
requirements. Record Windows job commit separately from sampled working set.

The primary Job Object launch is suspended. The supervisor verifies exact job
membership, breakaway policy, non-inheritability and the job commit cap before
resume. It then verifies the actual interpreter identity. The lease binds the
worker instance, requested fingerprint, and verified cap before LOAD_MODEL.
The independent watchdog checks sample freshness and reserves on its own
clock, without making telemetry calls. It revokes if a sample is stale by one
second, pressure leaves NORMAL, a reserve is breached or the deadline elapses.
Observed allocation errors are separate from a confirmed quota refusal.

Startup has up to 15 s, load 120 s, and one decode 30 s. An absolute 180 s
lease lifetime takes precedence. No new work can run after second 172. A
graceful exit has up to 3 s and forced verification up to 5 s. Revocation
starts forced cleanup without awaiting an acknowledgement. The supervisor
terminates only its owned job, verifies the inventory empties and retained
process handles signal, closes the job, and joins the I/O lanes. Kill-on-close
is still active on owner death. Cleanup obligations continue beyond any
deadline that is missed. An unverified exit or cleanup retains the slot.

## Protocol and model identity

The default remains 1A protocol v1. An explicitly capped diagnostic uses v2,
the same bounded binary framing and instance/request correlation, and one
request at a time. Once HELLO/READY completes, LOAD_MODEL can load one local
snapshot. A successful load permits one TRANSCRIBE_FIXTURE for the pinned
fixture digest. SHUTDOWN/ACK is followed by verified process exit. Importing
the worker's stdlib-only helpers does not load a model.

The requested fingerprint hashes canonical JSON containing the cache
repository, revision, file digests and lengths, absent preprocessing config,
package versions, Python and architecture, constructor and decode settings,
and fixture format and digest. The observed fingerprint incorporates that
requested digest and the backend's runtime device, precision, worker count,
device index and effective sample rate. Non-INT8 execution fails. Asset
identities and SHA-256 are checked by the runner before and after the
experiment and by the worker around load and inference. These checks are
observations, not an atomic lock on the model directory. A concurrent writer
could briefly replace files between checks and restore them.

The complete pinned Systran cache snapshot is required, including the local
tokenizer. The worker sets Hugging Face offline, telemetry and token controls
before the relevant imports and passes an absolute directory with
`local_files_only=True`. No OS network isolation is claimed. The venv launcher
receives the same restricted standard handles as 1A. Qualification still
assumes coordinated inheritance in the owner process.

## Fixture

The owner approved Kokoro's Isabella candidate for temporary use as the STT
smoke fixture. The audition rendered the exact sentence "The blue lantern is on
the table." offline using Kokoro ONNX 0.6.1, voice `bf_isabella`, language en-gb and speed
1.0. ONNX Runtime 1.32.0 verified CPU execution. SciPy 1.18.1 resampled the
24 kHz output to 16 kHz with polyphase filtering. The approved bytes were
copied directly from the audition evidence.

The pinned file `fixture_pcm.b64` decodes to 66,220 bytes of mono 16 kHz
signed PCM16LE (33,110 samples, 2.069375 s). Its peak absolute sample is
25,038, with zero samples at either clipping limit. Its decoded PCM SHA-256 is
`e4a0211a22769bd06941dcc6c7196696acbddef549887dddbc04a6f2c903271f`.
The [audition evidence](../jarvis_evidence/B2B_1B/20261201T190416Z-kokoro-isabella-1a108895/results.json)
records the Kokoro asset hashes, package versions, execution settings and
cleanup separately from the faster-whisper smoke.

With the current cached faster-whisper assets and project venv, the pinned
fixture gives the requested STT fingerprint
`e2a27a542d7e36e0e5b99491e6125018875d7327a43e70fe30eadd9b2b468689`.
The smoke recomputes it from the actual request, verifies the worker's
observed fingerprint and compares the output to the same exact normalized
phrase `the blue lantern is on the table`.

The [135-wpm eSpeak fixture and exact pre-pin files](../jarvis_evidence/B2B_1B/20261202T054621Z-isabella-fixture-pin-58df6d4e/before/)
remain available with their hashes. That fixture had decoded PCM SHA-256
`d39501c962e33ad424857cefac8354577590d896babd0e02dbe8bfd1a04871df`.
The [original 170-wpm fixture and failed smoke](../jarvis_evidence/B2B_1B/20261201T175114Z-smoke-d89e977b/)
retain decoded PCM SHA-256 `b4af0220a249766db1d9efffc4d131e8738b826eee4fd839d6854f9c589d961d`, requested fingerprint
`d0ca8339767018ead20bb5798a6f43f0d59d0994204c05a23f20665dcc8711a1`,
and observed fingerprint
`07bcf63f51082acc3e8361cd438be7609ea60199373a93fc89d8c5ff29dccda6`.

Production TTS voice design is a separate decision. The long-term preference
is a soft, calm, gentle, relaxed and expressive voice inspired by Kaoruko
Waguri.

## Reproduction and evidence

From the repository root with the existing venv:

```powershell
$env:GIT_OPTIONAL_LOCKS = '0'
$runner = '.\benchmarks\stt_characterization\run_smoke.py'
& '.\.venv\Scripts\python.exe' -I -B $runner --mode focused
& '.\.venv\Scripts\python.exe' -I -B $runner --mode regression
# Close Jarvis via its own controls before invoking the specifically authorized smoke.
& '.\.venv\Scripts\python.exe' -I -B $runner --mode smoke --confirm-jarvis-stopped
```

Each run saves separate results and hashes in `jarvis_evidence/B2B_1B/`. The
regression runner invokes the unchanged 1A acceptance cases and writes into
the 1B evidence tree. The smoke records baseline, bootstrap, load, decode,
shutdown and post-exit observations where sampled. Time-series process
metrics apply to the visible worker tree. Exact initial job membership and
cleanup are established by native evidence. Short phases can fall between
samples. Samples do not establish a model peak distribution, WER, or a
production resource profile. Checkpoint 2 remains a separate undertaking.
