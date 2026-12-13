param(
    [string]$Blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe',
    [string]$Python = 'C:\Program Files\Python312\python.exe'
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..\..')).Path
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Set -Python to the installed Python 3.12 executable.'
}
Push-Location -LiteralPath $repo
try {
    & $Python -B -m BlackPrince.ues.publication open --blender $Blender
    if ($LASTEXITCODE -ne 0) { throw "UES-0 Movement Lab failed with code $LASTEXITCODE." }
}
finally {
    Pop-Location
}

