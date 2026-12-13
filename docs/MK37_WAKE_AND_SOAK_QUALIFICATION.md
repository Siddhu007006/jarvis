# MK37 wake qualification continuation

Phase 1 and Phase 2 remain partial. The default wake engine, model admission, rendering quality and protected character assets remain in service.

## Decoder and corpus evidence

- PocketSphinx 5.0.4 kept all six wake examples on the existing synthetic development set at thresholds of 1e-25 and 1e-20. Each fired on 9 of 28 negative clips versus 10 at its prior default and 19 for Vosk. At 1e-25, median detection was 1.55 seconds from padded clip start and sampled peak private commit was about 40 MiB. The comparison reserves 1e-25 for held-out testing, the less aggressive of the two tied settings. These are development results. [Tuned PocketSphinx](../benchmarks/results/performance-phase2-wake-v3/pocketsphinx-25-development.json)
- Sherpa's English GigaSpeech Zipformer INT8 path is implemented in the same isolated benchmark. The staged model card declares Apache 2.0. The first native worker exited because the upstream Python helper required the SentencePiece dependency. The corrected code uses SentencePiece directly and verified the BPE mapping for all three phrases. Inference attempts after that fix were blocked by headroom. No Sherpa accuracy, latency or memory result is available. [Sherpa model instructions](https://k2-fsa.github.io/sherpa/onnx/kws/index.html) · [Blocked trial](../benchmarks/results/performance-phase2-wake-v3/sherpa-holdout.json)
- Voicute ONNX Wake Word is another offline candidate. Its runtime is MIT licensed and its packaged model advertises Jarvis aliases. The particular model's licensing, external preprocessing and reliability remain to be verified. No Voicute model was executed. [Upstream runtime and models](https://github.com/voicute/onnx-wakeword)

The new replay counts repeated triggers across complete negative streams with a common two-second rearm interval. Each negative source reports event count and audio exposure before conversion to a rate. The earlier first-trigger-per-clip results are separate. None establishes real-world false activations per hour.

The sealed negative set contains **561.6 seconds**. The public inputs were decoded locally through FFmpeg 8.1.1 into mono PCM16 at 16 kHz. GameBGM contributes the first 180 seconds. Jarvis self-speech consists of eight newly synthesized Windows female-voice responses and one second of silence after each, including references to her name. The public speech labels come from source descriptions. The audio never went to a cloud inference provider.

| Category | Exposure | Source |
| --- | ---: | --- |
| Indian English public address | 148.3 s | [Manmohan Singh voice, US public domain](https://commons.wikimedia.org/wiki/File:Manmohan_Singh_voice.ogg) |
| Natural conversation | 89.1 s | [Singaporean Indian speech, IMDA, Singapore Open Data Licence](https://commons.wikimedia.org/wiki/File:Singaporean_Indian_speech.wav) |
| Gameplay | 99.0 s | [OpenArena gameplay, Drummyfish and OpenArena developers, GPLv3](https://commons.wikimedia.org/wiki/File:OpenArena_0.8.8_gameplay.webm) |
| Music playback | 180.0 s | [GameBGM by Yuyuyunoyuusuke1, CC0](https://commons.wikimedia.org/wiki/File:GameBGM.ogg) |
| Jarvis speech | 45.2 s | Current Windows female synthesis adapter |

Held-out replay was blocked for Vosk, tuned PocketSphinx and Sherpa. Recorded launch samples fell below the existing diagnostic reserves. Natural positive wakes, Indian English recall, realistic microphone capture with speaker playback, a longer negative exposure and end-to-end handoff reliability remain open. Observed clip rates will carry substantial uncertainty even after this short set runs. The generic Indian English sources tried first had unavailable or authorization-gated dataset endpoints. No access controls were bypassed. [Source file hashes](../benchmarks/results/performance-phase2-wake-v3/asset-hashes.json) · [PCM manifest](../benchmarks/results/performance-phase2-wake-v3/negative-manifest.json)

## Integrated runtime

- A wake input discontinuity now discards stale queued PCM after resetting the recognizer. Normal decoding and the wake phrases are unchanged. A focused test reproduces queue saturation and confirms that only fresh audio reaches the decoder after recovery.
- The existing desktop benchmark now supports a bounded post-turn soak. It reports whether live 3D stayed active throughout the sampled interval and whether wake listening returned to ready. New soak runs check available headroom before enabling Vosk. This check applies to the diagnostic. It does not change production admission or the renderer's quality policy.
- The requested 120-second soak stopped before Qt initialization at **602 MiB available RAM** and **1,528 MiB commit headroom**. No mixed-load duration or verification pass can be attributed to this run. [Native preflight output](../BlackPrince/runtime/verification/performance-phase2-soak-v1/runtime.json)
- The opt-in NVML sampler separates NVIDIA adapter activity from records attributed to Jarvis's root PID. It keeps unknown values as null and omits other process identities. The standalone Windows witness returned two idle 0% adapter readings, then NVIDIA status 999. No process-attributed activity was available in that idle probe. CIM access was denied. Attributed GPU measurements during Jarvis motion and renderer soak remain open. [NVML reference](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) · [Idle witness](../benchmarks/results/performance-phase2-wake-v3/nvml-idle.json)
- General STT still requires the accepted model-specific qualification or separate consent for Groq. The sampled physical and commit levels did not support a new local characterization attempt. No production profile, provider change, renderer optimization, visual quality reduction or altered memory reserve was introduced.

Run the native soak with a fresh output destination when the existing gates admit it.

```powershell
& .\.venv\Scripts\python.exe -B -m benchmarks.desktop_voice_runtime BlackPrince/runtime/verification/performance-phase2-soak-review --avatar --soak-seconds 120 --sample-nvidia
```

The disposable benchmark folder `mk37-phase2-next-5bf1124b9c854ab7b21920329c300f11` contains the SHA-verified packages and prepared cohort for the admitted follow-up. To replay, pass its `negative-holdout` directory to `benchmarks.wake_word_compare`, and its `packages` directory via `--packages` for Sherpa and PocketSphinx. Each run requires a fresh output filename. Git dependencies and the project virtual environment stayed unchanged. Background desktop applications were left intact.
