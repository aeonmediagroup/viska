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

$report = Join-Path $env:TEMP "viska smoke report.json"
Remove-Item -Force -ErrorAction SilentlyContinue $report
$profileRoot = Join-Path $env:TEMP "Viska CI profile å"
New-Item -ItemType Directory -Force $profileRoot | Out-Null
$env:LOCALAPPDATA = $profileRoot
$userData = Join-Path $profileRoot "viska"
$settingsSentinel = Join-Path $userData "config.json"
$modelSentinel = Join-Path $userData "models\installer-sentinel.bin"
New-Item -ItemType Directory -Force (Split-Path $modelSentinel) | Out-Null
[System.IO.File]::WriteAllText($settingsSentinel, '{"language":"sv","onboarding_done":true}')
[System.IO.File]::WriteAllBytes($modelSentinel, [byte[]](1, 2, 3, 4))
$expectedModelHash = (Get-FileHash $modelSentinel -Algorithm SHA256).Hash
$expectedVersion = (Select-String -Path "pyproject.toml" -Pattern '^version = "(.+)"$').Matches[0].Groups[1].Value
Invoke-Checked $Installer @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir")
$app = Join-Path $InstallDir "Viska.exe"
if (-not (Test-Path $app)) { throw "Installer did not create $app" }
Invoke-Checked $app @("--smoke-test", "--model", $Model, "--audio", $Audio, "--report", $report)
if (-not (Test-Path $report)) { throw "Frozen smoke test did not write its report" }
$result = Get-Content -Raw $report | ConvertFrom-Json
if (-not $result.success -or $result.version -ne $expectedVersion -or -not $result.qml_shell_loaded -or $result.results_nonempty.Count -ne 2 -or -not $result.results_nonempty[0] -or -not $result.results_nonempty[1]) {
    throw "Frozen smoke report does not confirm a successful versioned transcription"
}

# Reinstalling over the same per-user directory proves the update path. The
# installer intentionally never owns LocalAppData settings/models, so uninstall
# must leave those user files alone too.
Invoke-Checked $Installer @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir")
if ((Get-Content -Raw $settingsSentinel) -ne '{"language":"sv","onboarding_done":true}') {
    throw "Update changed the settings sentinel"
}
if ((Get-FileHash $modelSentinel -Algorithm SHA256).Hash -ne $expectedModelHash) {
    throw "Update changed the model sentinel"
}
$uninstaller = Join-Path $InstallDir "unins000.exe"
Invoke-Checked $uninstaller @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
if (Test-Path $app) { throw "Uninstall left the application executable behind" }
if (-not (Test-Path $settingsSentinel) -or -not (Test-Path $modelSentinel)) {
    throw "Uninstall removed user settings or models"
}
