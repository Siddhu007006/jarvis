param(
    [string]$Blender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe',
    [string]$Preview = 'BlackPrince_BP8_Master.blend'
)
$ErrorActionPreference = 'Stop'
$clip = Join-Path $PSScriptRoot $Preview
if (-not (Test-Path -LiteralPath $Blender -PathType Leaf)) { throw 'Set -Blender to your Blender 5.3 executable.' }
if (-not (Test-Path -LiteralPath $clip -PathType Leaf)) { throw 'The requested diagnostic blend is missing.' }
& $Blender --disable-autoexec $clip --python-exit-code 8 --python (Join-Path $PSScriptRoot 'open_lab.py')

