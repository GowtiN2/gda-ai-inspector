$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$entryPoint = Join-Path $projectRoot "Element Inspector\element_inspector.py"

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Create the project environment first: py -m venv .venv"
}

if (-not (Test-Path -LiteralPath $entryPoint -PathType Leaf)) {
    throw "Inspector entry point not found: $entryPoint"
}

Push-Location $projectRoot
try {
    & $python -m pip install -r "requirements-build.txt"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not install executable build requirements."
    }

    & $python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name "GDA AI Inspector" `
        --specpath "build" `
        --workpath "build\work" `
        --distpath "dist" `
        --collect-all pywinauto `
        --collect-all comtypes `
        --hidden-import pythoncom `
        --hidden-import pywintypes `
        --hidden-import win32timezone `
        $entryPoint

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed to build GDA AI Inspector."
    }
}
finally {
    Pop-Location
}

Write-Output "Executable created: $(Join-Path $projectRoot 'dist\GDA AI Inspector.exe')"
