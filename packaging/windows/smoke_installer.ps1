[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Installer,
    [Parameter(Mandatory = $true)][string]$Model,
    [Parameter(Mandatory = $true)][string]$Audio,
    [Parameter(Mandatory = $true)][string]$InstallDir
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Invoke-Checked {
    param([string]$FilePath, [string[]]$Arguments, [int]$TimeoutMilliseconds = 300000)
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

if ($env:CI -ne "true") {
    throw "Installer lifecycle tests require a disposable CI user profile"
}
$report = Join-Path $env:TEMP "viska smoke report.json"
Remove-Item -Force -ErrorAction SilentlyContinue $report
$createdConfig = $false
$createdModel = $false
$settingsHash = ""
$modelHash = ""
try {
    # platformdirs uses Windows Known Folders, not necessarily LOCALAPPDATA.
    # Query the real application paths in this disposable CI user's profile.
    $pathJson = & py.exe -3.11 packaging/windows/user_data_paths.py
    if ($LASTEXITCODE -ne 0) { throw "Could not resolve Viska's Windows user-data paths" }
    $userPaths = $pathJson | ConvertFrom-Json
    $settingsSentinel = [string]$userPaths.config
    $modelSentinel = Join-Path ([string]$userPaths.models) "viska-installer-sentinel.bin"
    if ((Test-Path -LiteralPath $settingsSentinel) -or (Test-Path -LiteralPath $modelSentinel)) {
        throw "Refusing to replace existing Viska user data"
    }
    $expectedVersion = (Select-String -Path "pyproject.toml" -Pattern '^version = "(.+)"$').Matches[0].Groups[1].Value
    New-Item -ItemType Directory -Force (Split-Path $settingsSentinel) | Out-Null
    New-Item -ItemType Directory -Force (Split-Path $modelSentinel) | Out-Null
    [System.IO.File]::WriteAllText($settingsSentinel, '{"language":"sv","onboarding_done":true}')
    $createdConfig = $true
    [System.IO.File]::WriteAllBytes($modelSentinel, [byte[]](1, 2, 3, 4))
    $createdModel = $true
    $settingsHash = (Get-FileHash $settingsSentinel -Algorithm SHA256).Hash
    $modelHash = (Get-FileHash $modelSentinel -Algorithm SHA256).Hash
    Invoke-Checked $Installer @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir")
    $app = Join-Path $InstallDir "Viska.exe"
    if (-not (Test-Path $app)) { throw "Installer did not create $app" }
    Invoke-Checked $app @("--smoke-test", "--model", $Model, "--audio", $Audio, "--report", $report)
    if (-not (Test-Path $report)) { throw "Frozen smoke test did not write its report" }
    $result = Get-Content -Raw $report | ConvertFrom-Json
    if (-not $result.success -or $result.version -ne $expectedVersion -or -not $result.qml_shell_loaded -or $result.results_nonempty.Count -ne 2 -or -not $result.results_nonempty[0] -or -not $result.results_nonempty[1]) {
        throw "Frozen smoke report does not confirm a successful versioned transcription"
    }

    # Reinstalling over the same explicit Unicode-and-space install path proves update behavior.
    Invoke-Checked $Installer @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir")
    if ((Get-FileHash $settingsSentinel -Algorithm SHA256).Hash -ne $settingsHash) {
        throw "Update changed the settings sentinel"
    }
    if ((Get-FileHash $modelSentinel -Algorithm SHA256).Hash -ne $modelHash) {
        throw "Update changed the model sentinel"
    }
    $uninstaller = Join-Path $InstallDir "unins000.exe"
    Invoke-Checked $uninstaller @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
    if (Test-Path $app) { throw "Uninstall left the application executable behind" }
    if (-not (Test-Path $settingsSentinel) -or -not (Test-Path $modelSentinel)) {
        throw "Uninstall removed user settings or models"
    }
    if ((Get-FileHash $settingsSentinel -Algorithm SHA256).Hash -ne $settingsHash -or
        (Get-FileHash $modelSentinel -Algorithm SHA256).Hash -ne $modelHash) {
        throw "Uninstall modified user settings or models"
    }
}
finally {
    if ($createdConfig -and (Test-Path -LiteralPath $settingsSentinel)) { Remove-Item -LiteralPath $settingsSentinel -Force }
    if ($createdModel -and (Test-Path -LiteralPath $modelSentinel)) { Remove-Item -LiteralPath $modelSentinel -Force }
}
