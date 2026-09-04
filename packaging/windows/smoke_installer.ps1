[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Installer,
    [Parameter(Mandatory = $true)][string]$Model,
    [Parameter(Mandatory = $true)][string]$Audio,
    [Parameter(Mandatory = $true)][string]$InstallDir
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$python = (Get-Command py.exe -CommandType Application -ErrorAction Stop).Source
$pyproject = Join-Path $projectRoot "pyproject.toml"
$userDataPathsScript = Join-Path $PSScriptRoot "user_data_paths.py"

function Invoke-Checked {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDirectory,
        [int]$TimeoutMilliseconds = 300000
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

if ($env:CI -ne "true") {
    throw "Installer lifecycle tests require a disposable CI user profile"
}
$report = Join-Path $env:TEMP "viska smoke report.json"
Remove-Item -Force -ErrorAction SilentlyContinue $report
$createdConfig = $false
$createdModel = $false
$createdFixtureRoot = $false
$settingsHash = ""
$modelHash = ""
$fixtureRoot = ""
$fixtureModel = ""
$fixtureAudio = ""
try {
    # These disposable CI fixtures exercise Unicode-and-space asset arguments.
    # They do not emulate a Windows user profile whose username contains Unicode.
    $swedishSuffix = ([string][char]0x00E5) + ([char]0x00E4) + ([char]0x00F6)
    $fixtureRoot = Join-Path $env:TEMP ("Viska CI Unicode smoke " + $swedishSuffix + " " + [guid]::NewGuid().ToString("N"))
    $fixtureModelDir = Join-Path $fixtureRoot ("modell filer " + $swedishSuffix)
    $fixtureAudioDir = Join-Path $fixtureRoot ("ljud filer " + $swedishSuffix)
    $fixtureModel = Join-Path $fixtureModelDir ("liten modell " + $swedishSuffix + ".bin")
    $fixtureAudio = Join-Path $fixtureAudioDir ("prov ljud " + $swedishSuffix + ".wav")
    New-Item -ItemType Directory -Path $fixtureRoot -ErrorAction Stop | Out-Null
    $createdFixtureRoot = $true
    New-Item -ItemType Directory -Path $fixtureModelDir -ErrorAction Stop | Out-Null
    New-Item -ItemType Directory -Path $fixtureAudioDir -ErrorAction Stop | Out-Null
    Copy-Item -LiteralPath $Model -Destination $fixtureModel -ErrorAction Stop
    Copy-Item -LiteralPath $Audio -Destination $fixtureAudio -ErrorAction Stop
    if ((Get-FileHash -LiteralPath $Model -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $fixtureModel -Algorithm SHA256).Hash -or
        (Get-FileHash -LiteralPath $Audio -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $fixtureAudio -Algorithm SHA256).Hash) {
        throw "Unicode smoke fixture copy changed the model or audio bytes"
    }

    # platformdirs uses Windows Known Folders, not necessarily LOCALAPPDATA.
    # Query the real application paths in this disposable CI user's profile.
    Push-Location -LiteralPath $projectRoot
    try {
        $pathJson = & $python -3.11 $userDataPathsScript
    }
    finally {
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0) { throw "Could not resolve Viska's Windows user-data paths" }
    $userPaths = $pathJson | ConvertFrom-Json
    $settingsSentinel = [string]$userPaths.config
    $modelSentinel = Join-Path ([string]$userPaths.models) "viska-installer-sentinel.bin"
    if ((Test-Path -LiteralPath $settingsSentinel) -or (Test-Path -LiteralPath $modelSentinel)) {
        throw "Refusing to replace existing Viska user data"
    }
    $expectedVersion = (Select-String -Path $pyproject -Pattern '^version = "(.+)"$').Matches[0].Groups[1].Value
    New-Item -ItemType Directory -Force (Split-Path $settingsSentinel) | Out-Null
    New-Item -ItemType Directory -Force (Split-Path $modelSentinel) | Out-Null
    [System.IO.File]::WriteAllText($settingsSentinel, '{"language":"sv","onboarding_done":true}')
    $createdConfig = $true
    [System.IO.File]::WriteAllBytes($modelSentinel, [byte[]](1, 2, 3, 4))
    $createdModel = $true
    $settingsHash = (Get-FileHash $settingsSentinel -Algorithm SHA256).Hash
    $modelHash = (Get-FileHash $modelSentinel -Algorithm SHA256).Hash
    Invoke-Checked -FilePath $Installer -Arguments @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir") -WorkingDirectory $projectRoot
    $app = Join-Path $InstallDir "Viska.exe"
    if (-not (Test-Path $app)) { throw "Installer did not create $app" }
    Invoke-Checked -FilePath $app -Arguments @("--smoke-test", "--model", $fixtureModel, "--audio", $fixtureAudio, "--report", $report) -WorkingDirectory $InstallDir
    if (-not (Test-Path $report)) { throw "Frozen smoke test did not write its report" }
    $result = Get-Content -Raw $report | ConvertFrom-Json
    if (-not $result.success -or $result.version -ne $expectedVersion -or -not $result.qml_shell_loaded -or $result.results_nonempty.Count -ne 2 -or -not $result.results_nonempty[0] -or -not $result.results_nonempty[1]) {
        throw "Frozen smoke report does not confirm a successful versioned transcription"
    }

    # Reinstalling over the same explicit Unicode-and-space install path proves update behavior.
    Invoke-Checked -FilePath $Installer -Arguments @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir") -WorkingDirectory $projectRoot
    if ((Get-FileHash $settingsSentinel -Algorithm SHA256).Hash -ne $settingsHash) {
        throw "Update changed the settings sentinel"
    }
    if ((Get-FileHash $modelSentinel -Algorithm SHA256).Hash -ne $modelHash) {
        throw "Update changed the model sentinel"
    }
    $uninstaller = Join-Path $InstallDir "unins000.exe"
    Invoke-Checked -FilePath $uninstaller -Arguments @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") -WorkingDirectory $projectRoot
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
    if ($createdFixtureRoot -and (Test-Path -LiteralPath $fixtureRoot)) { Remove-Item -LiteralPath $fixtureRoot -Recurse -Force }
}
