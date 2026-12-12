[CmdletBinding()]
param(
    [ValidateSet('Build', 'Relink', 'Test', 'Serve')]
    [string]$Action = 'Build',
    [string]$GameRoot = 'D:\SteamLibrary\steamapps\common\GoatSimulator',
    [ValidateRange(1, 65535)]
    [int]$Port = 8080,
    [switch]$WasmNames
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$source = Join-Path $PSScriptRoot 'UEWASM'
$cli = Join-Path $source 'uewasm.py'
$build = Join-Path $PSScriptRoot 'build-ue3'
$web = Join-Path $build 'web'
$env:PYTHONUNBUFFERED = '1'

if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create the project Python environment using the commands in README.md.'
}

$hooks = Join-Path $PSScriptRoot 'package-poll.py'
if ($Action -in @('Build', 'Relink')) {
    $binaries = Join-Path $GameRoot 'Binaries\Win32'
    $exe = Join-Path $binaries 'GoatGame-Win32-Shipping.exe'
    & $python $hooks --check-exe $exe
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

switch ($Action) {
    'Build' {
        $entry, $fixup = & $python (Join-Path $PSScriptRoot 'native-entry.py') $exe
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        $arguments = @('recomp', $exe, '-o', $build, '--yes', '--progress', '--lifter', 'rust', '--mem-mb', '2048', '--opt=-Os', '--entry-rva', $entry, '--entry-fixup', $fixup)
        foreach ($dll in @('PhysXLoader.dll', 'PhysXCore.dll', 'PhysXCooking.dll', 'PhysXDevice.dll', 'NxCharacter.dll',
                'APEX_DestructibleCHECKED_x86.dll', 'APEX_ClothingCHECKED_x86.dll', 'APEX_Framework_LegacyCHECKED_x86.dll',
                'APEX_Common_LegacyCHECKED_x86.dll', 'APEX_Clothing_LegacyCHECKED_x86.dll', 'APEX_Destructible_LegacyCHECKED_x86.dll')) {
            $arguments += @('--extra-dll', (Join-Path $binaries $dll))
        }
        $previousSpillUnits = $env:UEW_TRIM_SPILLS
        try {
            $env:UEW_TRIM_SPILLS = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'register-spill-units.txt')) -join ','
            & $python $cli @arguments --native-only
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally {
            $env:UEW_TRIM_SPILLS = $previousSpillUnits
        }
        & $PSCommandPath -Action Relink -GameRoot $GameRoot -WasmNames:$WasmNames
    }
    'Relink' {
        if (!(Test-Path -LiteralPath (Join-Path $build 'gen\meta.c') -PathType Leaf)) {
            throw 'Run Build first to generate the translated C code.'
        }
        & $python $hooks $build
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Push-Location -LiteralPath $source
        try {
            $relink = @'
import sys
from pathlib import Path
from uewasm.recomp.build import build_wasm

build, root = map(Path, sys.argv[1:3])
build_wasm(build, opt="-Os", runtime_opt="-O3", mem_mb=2048, game_root=root, title="Goat Simulator", wasm_part_mb=0,
           exe_rel="Binaries/Win32/GoatGame-Win32-Shipping.exe", names=sys.argv[3] == "True")
'@
            & $python -c $relink $build $GameRoot $WasmNames.IsPresent.ToString()
        } finally {
            Pop-Location
        }
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $python (Join-Path $PSScriptRoot 'performance-graphics.py') $web
    }
    'Test' {
        if (!(Test-Path -LiteralPath (Join-Path $web 'index.html') -PathType Leaf)) {
            throw 'A completed web build is required before running the browser test.'
        }
        & $python $cli test $web --seconds 120 --report (Join-Path $build 'browser-test')
    }
    'Serve' {
        if (!(Test-Path -LiteralPath (Join-Path $web 'index.html') -PathType Leaf)) {
            throw 'A completed web build is required before serving it.'
        }
        & $python $cli serve $web --port $Port
    }
}
exit $LASTEXITCODE
