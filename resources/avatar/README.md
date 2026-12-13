# Black Prince desktop assets

`black-prince-live-v2.vrm` is the pinned interactive export of the protected Black Prince Master. The explicitly avatar-enabled development app selects it by default. `--avatar-static` selects the original bind-pose preview. If the asset is unavailable or ResourceManager defers rendering, the existing chat surfaces remain available.

```powershell
& .\.venv\Scripts\python.exe -B .\main.py --desktop-mvp --avatar
```

Rebuild to an unused destination with Blender 5.3.0 and the installed VRM add-on 4.10.5. The builder checks the Master before and after export, packs and verifies the declared buffer views, and requires the result to match the pinned runtime hash.

```powershell
& .\.venv\Scripts\python.exe -B -m tools.build_black_prince_avatar --live --output .\resources\avatar\black-prince-live-v2-rebuilt.vrm
```

[Live preview, measured scope and owner checks](../../BlackPrince/runtime/LIVE_PREVIEW.md)

When a cold 3D load is deferred at HIGH pressure, the desktop uses `black-prince-portrait.png`, a native capture of the same Black Prince resting pose. It restores 3D automatically when admitted. [Startup recovery and status](../../BlackPrince/runtime/STARTUP_RECOVERY.md)
