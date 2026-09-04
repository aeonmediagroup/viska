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

Invoke-Checked "py.exe" @("-3.11", "packaging/windows/build_windows.py")
Invoke-Checked "powershell.exe" @(
    "-ExecutionPolicy", "Bypass", "-File", "packaging/windows/build_installer.ps1"
)
