# Configurable assistant identity

`config/assistant_identity.json` is the persistent source of user-facing identity. The stable `assistant_id` is an application identity and must remain unchanged when the assistant is renamed. Conversation and task stores are not keyed by the display name, so changing it preserves their existing data, voice settings, character assets and capabilities.

Edit `display_name`, `name_aliases`, `wake_word` and `wake_aliases`, then restart Jarvis. The default remains **Jarvis** with the wake phrases `jarvis`, `hey jarvis` and `okay jarvis`. UI labels, local system prompts, wake grammar and name-addressed sleep/exit commands read this configuration. No source edit or rebuild is needed.

Wake model selection is explicit. The current runtime adapter is `vosk`; an unknown provider is rejected. Candidate replacement through `core.assistant_identity.replace_wake_model()` requires a local Vosk model directory, the complete supported layout and a SHA-256 manifest for every regular asset. The selected model is stored atomically with the previous descriptor. If model initialization fails, DesktopWake restores the previous descriptor and tries it once. A candidate that cannot be validated is never activated. Vosk is the only currently wired runtime; support for custom-trained model packages or alternate wake engines still requires an adapter implementation and reliability evaluation.

Example identity configuration:

```json
{
  "schema_version": 1,
  "assistant_id": "mk37-assistant",
  "display_name": "Jarvis",
  "name_aliases": [],
  "wake_word": "jarvis",
  "wake_aliases": ["hey jarvis", "okay jarvis"],
  "wake_model": {
    "provider": "vosk",
    "model_id": "vosk-small-en-us",
    "path": "",
    "manifest": {}
  },
  "previous_wake_model": null
}
```

The current wake phrases remain offline and use the existing microphone and ResourceManager path. Identity configuration does not grant cloud audio consent or alter speech recognition, TTS voice, personality history, or tool authorization.
