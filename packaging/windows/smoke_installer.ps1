[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Installer,
    [Parameter(Mandatory = $true)][string]$Model,
    [Parameter(Mandatory = $true)][string]$Audio,
    [Parameter(Mandatory = $true)][string]$CT2Model,
    [Parameter(Mandatory = $true)][string]$InstallDir
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$processHelpers = Join-Path $PSScriptRoot "process_helpers.ps1"
$pythonLauncher = (Get-Command py.exe -CommandType Application -ErrorAction Stop).Source
$pyproject = Join-Path $projectRoot "pyproject.toml"
$userDataPathsScript = Join-Path $PSScriptRoot "user_data_paths.py"
. $processHelpers
$python = Resolve-BuildPython -PythonLauncher $pythonLauncher

if ($env:CI -ne "true") {
    throw "Installer lifecycle tests require a disposable CI user profile"
}
$report = Join-Path $env:TEMP "viska smoke report.json"
$ct2Report = Join-Path $env:TEMP "viska ct2 smoke report.json"
Remove-Item -Force -ErrorAction SilentlyContinue $report
Remove-Item -Force -ErrorAction SilentlyContinue $ct2Report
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
    $fixtureCT2 = Join-Path $fixtureModelDir ("ct2 modell " + $swedishSuffix)
    New-Item -ItemType Directory -Path $fixtureRoot -ErrorAction Stop | Out-Null
    $createdFixtureRoot = $true
    New-Item -ItemType Directory -Path $fixtureModelDir -ErrorAction Stop | Out-Null
    New-Item -ItemType Directory -Path $fixtureAudioDir -ErrorAction Stop | Out-Null
    Copy-Item -LiteralPath $Model -Destination $fixtureModel -ErrorAction Stop
    Copy-Item -LiteralPath $Audio -Destination $fixtureAudio -ErrorAction Stop
    Copy-Item -LiteralPath $CT2Model -Destination $fixtureCT2 -Recurse -ErrorAction Stop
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
        $pathJson = & $python $userDataPathsScript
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
    Invoke-Checked -FilePath $Installer -Arguments @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir") -WorkingDirectory $projectRoot -TimeoutMilliseconds 300000
    $app = Join-Path $InstallDir "Viska.exe"
    if (-not (Test-Path $app)) { throw "Installer did not create $app" }
    Invoke-Checked -FilePath $app -Arguments @("--smoke-test", "--model", $fixtureModel, "--audio", $fixtureAudio, "--report", $report, "--smoke-language", "en") -WorkingDirectory $InstallDir -TimeoutMilliseconds 300000
    if (-not (Test-Path $report)) { throw "Frozen smoke test did not write its report" }
    $result = Get-Content -Raw $report | ConvertFrom-Json
    if (-not $result.success -or $result.version -ne $expectedVersion -or -not $result.qml_shell_loaded -or $result.results_nonempty.Count -ne 2 -or -not $result.results_nonempty[0] -or -not $result.results_nonempty[1]) {
        throw "Frozen smoke report does not confirm a successful versioned transcription"
    }
    Invoke-Checked -FilePath $app -Arguments @("--smoke-test", "--model", $fixtureCT2, "--audio", $fixtureAudio, "--report", $ct2Report, "--smoke-language", "sv") -WorkingDirectory $InstallDir -TimeoutMilliseconds 300000
    if (-not (Test-Path $ct2Report)) { throw "Frozen CT2 smoke test did not write its report" }
    $ct2Result = Get-Content -Raw $ct2Report | ConvertFrom-Json
    if (-not $ct2Result.success -or $ct2Result.version -ne $expectedVersion -or -not $ct2Result.qml_shell_loaded -or $ct2Result.engine -ne "fasterwhisper" -or $ct2Result.results_nonempty.Count -ne 2 -or -not $ct2Result.results_nonempty[0] -or -not $ct2Result.results_nonempty[1]) {
        throw "Frozen CT2 smoke report does not confirm two CPU transcriptions"
    }

    # Reinstalling over the same explicit Unicode-and-space install path proves update behavior.
    Invoke-Checked -FilePath $Installer -Arguments @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=$InstallDir") -WorkingDirectory $projectRoot -TimeoutMilliseconds 300000
    if ((Get-FileHash $settingsSentinel -Algorithm SHA256).Hash -ne $settingsHash) {
        throw "Update changed the settings sentinel"
    }
    if ((Get-FileHash $modelSentinel -Algorithm SHA256).Hash -ne $modelHash) {
        throw "Update changed the model sentinel"
    }
    $uninstaller = Join-Path $InstallDir "unins000.exe"
    Invoke-Checked -FilePath $uninstaller -Arguments @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") -WorkingDirectory $projectRoot -TimeoutMilliseconds 300000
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
