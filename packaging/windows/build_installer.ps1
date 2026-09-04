[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$processHelpers = Join-Path $PSScriptRoot "process_helpers.ps1"
$pyproject = Join-Path $projectRoot "pyproject.toml"
$installerDefinition = Join-Path $PSScriptRoot "viska.iss"
. $processHelpers

$version = (Select-String -Path $pyproject -Pattern '^version = "(.+)"$').Matches[0].Groups[1].Value
$iscc = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) {
    throw "Inno Setup 6 was not found at $iscc"
}
Invoke-Checked -FilePath $iscc -Arguments @("/DAppVersion=$version", $installerDefinition) -WorkingDirectory $projectRoot
