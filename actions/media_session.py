"""Bounded, targeted Windows media control without global media keystrokes."""

import base64
import json
from pathlib import Path
import os
import subprocess


_MEDIA_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
try {
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $managerType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
    $null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSession,Windows.Media.Control,ContentType=WindowsRuntime]
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Length -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    function Await-Result($operation, $type) {
        $asTask.MakeGenericMethod($type).Invoke($null, @($operation)).GetAwaiter().GetResult()
    }
    $manager = Await-Result ($managerType::RequestAsync()) $managerType
    $sessions = @($manager.GetSessions() | Where-Object { $_ })
    if ($request.action -eq 'list') {
        $rows = @($sessions | Select-Object -First 32 | ForEach-Object {
            @{source=$_.SourceAppUserModelId; state=$_.GetPlaybackInfo().PlaybackStatus.ToString()}
        })
        @{status='ok'; sessions=$rows; truncated=($sessions.Count -gt 32)} | ConvertTo-Json -Compress -Depth 4
        exit 0
    }
    $matches = @($sessions | Where-Object { $_.SourceAppUserModelId -ceq $request.source })
    if ($matches.Count -ne 1) { '{"status":"target_changed"}'; exit 0 }
    $session = $matches[0]
    $state = $session.GetPlaybackInfo().PlaybackStatus.ToString()
    $wanted = if ($request.action -eq 'play') { 'Playing' } else { 'Paused' }
    if ($state -eq $wanted) { @{status='already'; state=$state} | ConvertTo-Json -Compress; exit 0 }
    if ($state -notin @('Playing','Paused','Stopped')) { '{"status":"state_unknown"}'; exit 0 }
    if ($request.action -eq 'play') { $accepted = Await-Result ($session.TryPlayAsync()) ([bool]) }
    else { $accepted = Await-Result ($session.TryPauseAsync()) ([bool]) }
    if (-not $accepted) { '{"status":"rejected"}'; exit 0 }
    for ($i = 0; $i -lt 15; $i++) {
        $state = $session.GetPlaybackInfo().PlaybackStatus.ToString()
        if ($state -eq $wanted) { @{status='confirmed'; state=$state} | ConvertTo-Json -Compress; exit 0 }
        Start-Sleep -Milliseconds 150
    }
    '{"status":"unconfirmed"}'
} catch {
    $cause = $_.Exception.GetBaseException()
    if ($cause -is [System.UnauthorizedAccessException]) { '{"status":"access_denied"}' }
    else { '{"status":"unavailable"}' }
    exit 1
}
"""


def media_request(action, source=""):
    if action not in ("list", "play", "pause") or len(source) > 512:
        raise ValueError("Invalid media operation")
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(_MEDIA_SCRIPT.encode("utf-16le")).decode("ascii")
    try:
        result = subprocess.run(
            [str(exe), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            input=json.dumps({"action": action, "source": source}).encode("ascii"),
            capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        response = json.loads(result.stdout)
        if isinstance(response, dict):
            return response
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except (OSError, ValueError):
        pass
    return {"status": "unavailable"}
