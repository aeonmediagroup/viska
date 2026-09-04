[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Invoke-Checked {
    param([string]$FilePath, [string[]]$Arguments, [int]$TimeoutMilliseconds = 900000)
    $quoted = @($Arguments | ForEach-Object { '"' + ($_ -replace '"', '\\"') + '"' })
    $process = Start-Process -FilePath $FilePath -ArgumentList $quoted -PassThru
    if (-not $process.WaitForExit($TimeoutMilliseconds)) {
        $process.Kill()
        $process.WaitForExit()
        throw "Timed out after $TimeoutMilliseconds ms: $FilePath"
    }
    if ($process.ExitCode -ne 0) {
        throw "Command failed with exit code $($process.ExitCode): $FilePath"
    }
}

$version = (Select-String -Path "pyproject.toml" -Pattern '^version = "(.+)"$').Matches[0].Groups[1].Value
$iscc = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) {
    throw "Inno Setup 6 was not found at $iscc"
}
Invoke-Checked $iscc @("/DAppVersion=$version", "packaging/windows/viska.iss")
