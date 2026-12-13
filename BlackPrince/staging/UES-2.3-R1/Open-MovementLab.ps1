param(
    [string]$Blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe',
    [string]$Python = 'C:\Program Files\Python312\python.exe'
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..\..')).Path
Push-Location -LiteralPath $repo
try {
    & $Python -B -m BlackPrince.hand23r1.publication open --blender $Blender
    if ($LASTEXITCODE -ne 0) { throw "UES-2.3-R1 Movement Lab failed with code $LASTEXITCODE." }
}
finally { Pop-Location }
