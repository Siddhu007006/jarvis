# Optional speech-boundary library

`speech_vad.dll` implements the existing command-audio speech-boundary
algorithm for Windows x64. It does not capture, upload, log or retain audio.
If the DLL cannot be loaded or rejects an input, the previous NumPy algorithm
remains the fallback. It is not a speech recognizer or a wake-word detector.

To rebuild using the installed VS 2026 Build Tools, from the repository root:

```powershell
New-Item -ItemType Directory -Force core/native/build | Out-Null
Push-Location core/native/build
try {
  cmd /d /c 'call "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 >nul && cl /nologo /EHsc /O2 /fp:precise /LD ..\speech_vad.cpp /Fe:..\speech_vad.dll'
  if ($LASTEXITCODE -ne 0) { throw 'Native build failed' }
} finally { Pop-Location }
.\.venv\Scripts\python.exe -B -m unittest tests.test_native_speech_vad
```

Native/NumPy parity is tested with generated signals, including silence,
noise, offsets, short blocks and decision thresholds. This does not replace
live microphone or speech-recognition qualification.
