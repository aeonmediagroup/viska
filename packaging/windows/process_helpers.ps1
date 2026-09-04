function Resolve-BuildPython {
    param([Parameter(Mandatory = $true)][string]$PythonLauncher)

    $pythonOutput = @(& $PythonLauncher -3.11 -c 'import sys; print(sys.executable)')
    $launcherExitCode = $LASTEXITCODE
    if ($launcherExitCode -ne 0) {
        throw "Python launcher failed to resolve Python 3.11 (exit code $launcherExitCode)"
    }
    if ($pythonOutput.Count -ne 1) {
        throw "Python launcher did not return exactly one Python executable path"
    }
    $python = ([string]$pythonOutput[0]).Trim()
    if ([string]::IsNullOrWhiteSpace($python) -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw "Python launcher returned an invalid Python executable path"
    }

    $versionOutput = @(& $python -c 'import sys; print(sys.version_info.major, sys.version_info.minor, sep=chr(46))')
    $versionExitCode = $LASTEXITCODE
    if ($versionExitCode -ne 0) {
        throw "Resolved Python failed its version check (exit code $versionExitCode)"
    }
    if ($versionOutput.Count -ne 1 -or ([string]$versionOutput[0]).Trim() -ne "3.11") {
        throw "Resolved Python is not Python 3.11"
    }
    return $python
}


function ConvertTo-WindowsCommandLineArgument {
    param([AllowEmptyString()][string]$Argument)

    # Escape quote-adjacent and trailing backslash runs for a quoted Windows argv item.
    $escaped = $Argument -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}


function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [int]$TimeoutMilliseconds = 900000
    )
    $quoted = @($Arguments | ForEach-Object { ConvertTo-WindowsCommandLineArgument $_ })
    $process = Start-Process -FilePath $FilePath -ArgumentList $quoted -WorkingDirectory $WorkingDirectory -NoNewWindow -PassThru
    # Accessing Handle before waiting keeps ExitCode populated with -NoNewWindow.
    $null = $process.Handle
    if (-not $process.WaitForExit($TimeoutMilliseconds)) {
        $process.Kill()
        $process.WaitForExit()
        throw "Timed out after $TimeoutMilliseconds ms: $FilePath"
    }
    $exitCode = $process.ExitCode
    if ($exitCode -ne 0) {
        throw "Command failed with exit code ${exitCode}: $FilePath"
    }
}
