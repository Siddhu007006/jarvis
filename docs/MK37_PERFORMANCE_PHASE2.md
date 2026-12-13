# MK37 wake detection and speech routing

**Partial.** Existing Vosk remains the desktop default. PocketSphinx is the strongest memory candidate in this trial. Its false activations and the limited cohort leave production replacement unqualified.

## Matched Windows comparison

The same 34 hash-verified synthetic clips used the installed Windows female voice, 16 kHz mono PCM, 100 ms streaming blocks and a deterministic noise variant. The tests included all three current wake phrases, near words, conversations and silence. Times are measured from the start of the padded clip. Each input ends at its first trigger, as the desktop hands the microphone over on activation. Negative clips totaled 101.8 seconds. These clip-level results do not estimate false wakes per hour in a home or office.

| Engine | Detected | False activations | Median detection | Cohort CPU | Peak working set / private commit |
| --- | ---: | ---: | ---: | ---: | ---: |
| Existing Vosk, in process | 6/6 | 19/28 | 1.20 s | 1.75 s | 153 / 535 MiB |
| Same Vosk in a Windows Job Object | 6/6 | 19/28 | 1.20 s | 1.61 s | 153 / 535 MiB |
| PocketSphinx 5.0.4, contained | 6/6 | 10/28 | 1.55 s | 2.19 s | 54 / 40 MiB |
| PocketSphinx repeat | 6/6 | 10/28 | 1.55 s | 2.06 s | 54 / 40 MiB |
| Reuse Vosk recognizer with Reset between clips | 5/6 | 13/28 | 0.90 s on detections | 1.98 s | 157 / 539 MiB |

The two baseline Vosk paths produced identical per-clip flags and activation offsets. The earlier in-process trial had a 1,177 MiB private peak and about 153 MiB working set. This variation remains unexplained. Both matched Vosk runs retained about 413 MiB private commit after dropping the model and before process exit. Contained execution verified the interpreter, exact job membership and all owned process exits. Isolation provides a reliable reclamation boundary. It did not reduce active memory in the matched run. Replay did not measure continuous microphone IPC. The reused recognizer missed a wake and was rejected. [Direct Vosk](../benchmarks/results/performance-phase2-wake-v2/vosk.json) · [Contained Vosk](../benchmarks/results/performance-phase2-wake-v2/isolated-vosk-final.json) · [Repeated PocketSphinx](../benchmarks/results/performance-phase2-wake-v2/pocketsphinx-repeat.json)

- PocketSphinx's bare “Jarvis” search detected the prefixed examples in this cohort. False activations still require a stricter phrase-boundary policy and a held-out natural-speaker test. The measured version used a hash-verified, 29,061,044-byte Windows wheel in a disposable directory. The wheel and packages were removed after testing. [PocketSphinx source](https://github.com/cmusphinx/pocketsphinx) · [Keyword configuration](https://pocketsphinx.readthedocs.io/en/latest/config_params.html)
- sherpa-onnx Zipformer KWS supports customized English phrases and is the next dedicated-engine comparison. Pin and review the model asset terms independently of the runtime license. This candidate was researched and was not executed. [Sherpa KWS models](https://k2-fsa.github.io/sherpa/onnx/kws/index.html)
- The bundled openWakeWord “Hey Jarvis” model uses non-commercial terms and targets the prefixed phrase. Full replacement would require equivalent phrase coverage and suitable asset licensing. This candidate was researched and was not executed. [openWakeWord phrase coverage and licensing](https://github.com/dscripka/openWakeWord)

The [synthetic PCM archive](../benchmarks/results/performance-phase2-wake-v2/synthetic-cohort.zip) contains the preserved prompts and manifest. The benchmark's temporary package and corpus directories were removed. [Asset provenance](../benchmarks/results/performance-phase2-wake-v2/model-provenance.json)

## Native microphone and desktop evidence

The real default Windows MME input closed and reopened for three sequential wake-to-command handoffs under one lock. The next valid PCM block arrived after 896–938 ms, median 917 ms. No audio was retained. This hardware cost is separate from detection latency and precedes the command recorder's existing pre-speech interval. [Handoff trace](../benchmarks/results/performance-phase2-wake-v2/handoff.json)

The actual desktop cold-started live 3D at 1,811 MiB RAM and 5,291 MiB commit headroom. It rendered through HIGH pressure, enabled the real wake microphone, processed a synthetic local command, verified the battery reply, completed Windows playback and reached the foot-placement target. The sampled minimum during live operation was 1,340 MiB physical RAM. The voice/motion interval had a 125.55 ms median frame interval and 139.36 ms P95. Peak sampled process tree memory was 516 MiB working set and 883 MiB private commit. Shutdown completed through RuntimeManager. Physical owner speech, audible confirmation, sub-1,536 MiB cold startup, GPU utilization and sustained soak remain open. [Native desktop record](../BlackPrince/runtime/verification/performance-phase2-desktop-v1/runtime.json)

## General speech recognition

PCM-to-Vosk fallback now keeps the WAV data in memory. Previously the route wrote a temporary file before checking Vosk admission, including denied turns. The format, admission, cancellation, general STT status and explicit cloud consent are preserved. The in-memory route omits transcript content from its engine logs.

Both general local routes returned uncharacterized denials in the native mixed run. The pinned faster-whisper test configuration and the production loader's device-selection and decoding path are different. The prior small-model attempts were blocked. Current available RAM was below the existing 3 GiB characterization reserve, so no further model was loaded and no production profile was registered. Existing mocked Groq tests verify authorization behavior. No audio was uploaded and live general transcription remains unverified.

Prioritize a dedicated-engine comparison on held-out natural speech and background media, alongside a data-minimizing contained wake implementation for controlled evaluation. Preserve explicit consent for live general transcription and continue the existing characterization route when resources permit. [Open Phase 1 evidence](MK37_PERFORMANCE_PHASE1.md)
