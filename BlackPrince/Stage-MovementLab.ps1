param(
    [Parameter(Mandatory=$true)][string]$MasterCandidate,
    [Parameter(Mandatory=$true)][string]$Destination,
    [string]$Blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
)
$ErrorActionPreference = 'Stop'
$master = (Resolve-Path -LiteralPath $MasterCandidate).Path
$output = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $output) { throw 'Choose a new destination directory.' }
if (!(Test-Path -LiteralPath $Blender -PathType Leaf)) { throw 'Set -Blender to your Blender 5.3 executable.' }
& $Blender --background --disable-autoexec $master --python-exit-code 17 --python (Join-Path $PSScriptRoot 'movement_lab\stage_update.py') -- $output
if ($LASTEXITCODE -ne 0) { throw "Staging failed with code $LASTEXITCODE. The active pair was not changed." }
