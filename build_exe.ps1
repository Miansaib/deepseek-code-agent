# Build dist\DeepSeekCodeAgent.exe (one file, no console window, no Python needed to run it).
# Run from the project folder with the virtual environment active:
#     .venv\Scripts\activate
#     powershell -ExecutionPolicy Bypass -File build_exe.ps1

$ErrorActionPreference = "Stop"
python -m pip install --quiet "pyinstaller>=6.10"

# pytest is collected in full because the .exe runs the generated project's tests itself
# ("DeepSeekCodeAgent.exe --python -m pytest"), and pytest loads parts of itself dynamically.
python -m PyInstaller `
    --noconfirm --clean --onefile --windowed `
    --name DeepSeekCodeAgent `
    --add-data "inputs;inputs" `
    --collect-submodules pytest `
    --collect-submodules _pytest `
    --collect-submodules pluggy `
    --collect-submodules iniconfig `
    --collect-submodules packaging `
    --collect-submodules openai `
    --hidden-import sqlite3 `
    --exclude-module pkg_resources `
    --exclude-module setuptools `
    app.py

if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Write-Host ""
Write-Host "Built: dist\DeepSeekCodeAgent.exe" -ForegroundColor Green
Write-Host "Self-test: the .exe should print its Python version:"
# One argument string: Start-Process would otherwise split the -c code at its spaces.
$p = Start-Process -FilePath "dist\DeepSeekCodeAgent.exe" `
     -ArgumentList '--python -c "import sys; print(sys.version)"' `
     -NoNewWindow -Wait -PassThru -RedirectStandardOutput "dist\selftest.txt"
Get-Content "dist\selftest.txt"
