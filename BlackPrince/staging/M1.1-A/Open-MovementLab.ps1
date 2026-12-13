param([string]$Blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe')
$ErrorActionPreference = 'Stop'
$asset = Join-Path $PSScriptRoot 'BlackPrince_MovementLab.blend'
$binding = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'movement_lab\binding.json') | ConvertFrom-Json
$master = Join-Path $PSScriptRoot 'BlackPrince_Master.blend'
if (!(Test-Path -LiteralPath $Blender -PathType Leaf)) { throw 'Set -Blender to your Blender 5.3 executable.' }
if ((Get-FileHash -LiteralPath $master).Hash -ne $binding.master -or (Get-FileHash -LiteralPath $asset).Hash -ne $binding.lab) {
    throw 'Master or Movement Lab changed since verification. Run the documented staged Lab update before opening this pair.'
}
& $Blender --disable-autoexec $asset --python-exit-code 8 --python (Join-Path $PSScriptRoot 'movement_lab\open_lab.py')
if ($LASTEXITCODE -ne 0) { throw "Blender exited with code $LASTEXITCODE." }
