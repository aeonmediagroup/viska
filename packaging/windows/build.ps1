$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$python = (Get-Command py.exe -CommandType Application -ErrorAction Stop).Source
$powershell = (Get-Command powershell.exe -CommandType Application -ErrorAction Stop).Source
$buildWindowsScript = Join-Path $PSScriptRoot "build_windows.py"
$buildInstallerScript = Join-Path $PSScriptRoot "build_installer.ps1"

function Invoke-Checked {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [int]$TimeoutMilliseconds = 900000
    )
    $quoted = @($Arguments | ForEach-Object { '"' + ($_ -replace '"', '\\"') + '"' })
    $process = Start-Process -FilePath $FilePath -ArgumentList $quoted -WorkingDirectory $WorkingDirectory -NoNewWindow -PassThru
    if (-not $process.WaitForExit($TimeoutMilliseconds)) {
        $process.Kill()
        $process.WaitForExit()
        throw "Timed out after $TimeoutMilliseconds ms: $FilePath"
    }
    if ($process.ExitCode -ne 0) {
        throw "Command failed with exit code $($process.ExitCode): $FilePath"
    }
}

Invoke-Checked -FilePath $python -Arguments @("-3.11", $buildWindowsScript) -WorkingDirectory $projectRoot
Invoke-Checked -FilePath $powershell -Arguments @(
    "-ExecutionPolicy", "Bypass", "-File", $buildInstallerScript
) -WorkingDirectory $projectRoot
