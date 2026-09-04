$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$processHelpers = Join-Path $PSScriptRoot "process_helpers.ps1"
$pythonLauncher = (Get-Command py.exe -CommandType Application -ErrorAction Stop).Source
$powershell = (Get-Command powershell.exe -CommandType Application -ErrorAction Stop).Source
$buildWindowsScript = Join-Path $PSScriptRoot "build_windows.py"
$buildInstallerScript = Join-Path $PSScriptRoot "build_installer.ps1"
. $processHelpers
$python = Resolve-BuildPython -PythonLauncher $pythonLauncher

Invoke-Checked -FilePath $python -Arguments @($buildWindowsScript) -WorkingDirectory $projectRoot
Invoke-Checked -FilePath $powershell -Arguments @(
    "-ExecutionPolicy", "Bypass", "-File", $buildInstallerScript
) -WorkingDirectory $projectRoot
