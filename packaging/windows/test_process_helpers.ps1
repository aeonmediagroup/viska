[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$processHelpers = Join-Path $PSScriptRoot "process_helpers.ps1"
. $processHelpers

$pythonLauncher = (Get-Command py.exe -CommandType Application -ErrorAction Stop).Source
$python = Resolve-BuildPython -PythonLauncher $pythonLauncher
$swedishSuffix = ([string][char]0x00E5) + ([char]0x00E4) + ([char]0x00F6)
$fixtureRoot = Join-Path $env:TEMP ("Viska process helper " + $swedishSuffix + " " + [guid]::NewGuid().ToString("N"))
$fixtureScript = Join-Path $fixtureRoot ("exit script " + $swedishSuffix + ".py")
$quotedArgument = 'literal "quote" and trailing slash\'
$createdFixtureRoot = $false

try {
    New-Item -ItemType Directory -Path $fixtureRoot -ErrorAction Stop | Out-Null
    $createdFixtureRoot = $true
    [System.IO.File]::WriteAllText($fixtureScript, "import sys`nassert sys.argv[1] == 'literal `"quote`" and trailing slash\\'`n")
    Invoke-Checked -FilePath $python -Arguments @($fixtureScript, $quotedArgument) -WorkingDirectory $fixtureRoot -TimeoutMilliseconds 30000

    [System.IO.File]::WriteAllText($fixtureScript, "import sys`nsys.exit(7)`n")
    $caughtExpectedFailure = $false
    try {
        Invoke-Checked -FilePath $python -Arguments @($fixtureScript, $quotedArgument) -WorkingDirectory $fixtureRoot -TimeoutMilliseconds 30000
    }
    catch {
        if ($_.Exception.Message -notmatch "exit code 7") { throw }
        $caughtExpectedFailure = $true
    }
    if (-not $caughtExpectedFailure) {
        throw "Invoke-Checked did not reject a nonzero child exit code"
    }
    Write-Output "Windows process helper self-test passed: $python"
}
finally {
    if ($createdFixtureRoot -and (Test-Path -LiteralPath $fixtureRoot)) {
        Remove-Item -LiteralPath $fixtureRoot -Recurse -Force
    }
}
