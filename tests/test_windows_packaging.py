"""Static regression checks for the Windows installer and frozen smoke path."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


def test_windows_pyav_dll_directory_is_kept_for_ct2(monkeypatch, tmp_path: Path) -> None:
    from viska.core.engines import fasterwhisper

    (tmp_path / "av.libs").mkdir()
    calls: list[str] = []
    handle = object()
    monkeypatch.setattr(fasterwhisper, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        fasterwhisper,
        "importlib",
        SimpleNamespace(
            util=SimpleNamespace(
                find_spec=lambda _name: SimpleNamespace(origin=str(tmp_path / "av" / "__init__.py"))
            )
        ),
    )
    monkeypatch.setattr(
        fasterwhisper,
        "os",
        SimpleNamespace(add_dll_directory=lambda path: calls.append(path) or handle),
    )
    monkeypatch.setattr(fasterwhisper, "_av_dll_directory", None)

    fasterwhisper.prepare_windows_av_dlls()
    fasterwhisper.prepare_windows_av_dlls()

    assert calls == [str(tmp_path / "av.libs")]
    assert fasterwhisper._av_dll_directory is handle


def test_windows_build_pins_ffmpeg_and_refuses_incomplete_bundles() -> None:
    build = Path("packaging/windows/build_windows.py").read_text(encoding="utf-8")
    spec = Path("packaging/windows/viska.spec").read_text(encoding="utf-8")

    assert "autobuild-2026-08-28-17-08" in build
    assert "ffmpeg-N-126308-gd411d9e752-win64-lgpl.zip" in build
    assert "0824a9b3712543ec154a31cbf932719ad2d38475b2cadf09922dece3f2d98464" in build
    assert '"_internal" / "ffmpeg"' in build
    assert "FFMPEG-SOURCE-NOTICE.txt" in build
    assert "qwindows.dll" in build
    assert "qtquick*.dll" in build
    assert "onnxruntime*.dll" in build
    assert 'get_module_file_attribute("_pywhispercpp")' in spec
    assert '"_pywhispercpp"' in spec
    assert "pywhispercpp.examples" in spec
    assert "*WHISPER_BINARIES" in spec and "*WHISPER_DATA" in spec
    assert "*WHISPER_DELVEWHEEL_BINARIES" in spec
    assert 'collect_dynamic_libs("pywhispercpp")' in spec
    assert 'collect_dynamic_libs("ctranslate2")' in spec
    assert 'collect_submodules("faster_whisper")' in spec
    assert 'collect_dynamic_libs("av")' in spec
    assert "CI-only AVICAP32.dll" in build


def test_ci_avicap_stub_is_not_a_runtime_dependency() -> None:
    installer = Path("packaging/windows/install_ci_avicap_stub.py").read_text(encoding="utf-8")
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    engine = Path("src/viska/core/engines/fasterwhisper.py").read_text(encoding="utf-8")

    assert "CI_JOB_ID" in installer
    assert '"System32" / "AVICAP32.dll"' in installer
    assert "install_ci_avicap_stub.py" in ci
    assert "AVICAP32.dll" not in engine


def test_inno_installer_is_per_user_and_preserves_user_data() -> None:
    installer = Path("packaging/windows/viska.iss").read_text(encoding="utf-8")

    assert "PrivilegesRequired=lowest" in installer
    assert "PrivilegesRequiredOverridesAllowed" not in installer
    assert "DefaultDirName={localappdata}\\Programs\\Viska" in installer
    assert "{autoprograms}\\Viska" in installer
    assert 'Name: "desktopicon"' in installer and "Flags: unchecked" in installer
    assert 'Source: "..\\..\\dist\\windows\\Viska\\*"' in installer
    assert "{userappdata}" not in installer
    assert "{localappdata}\\Viska" not in installer


def test_ci_requires_real_installed_frozen_smoke_with_pinned_assets() -> None:
    ci = Path(".gitlab-ci.yml").read_text(encoding="utf-8")
    job = ci.split("windows-preview:", 1)[1]

    assert 'VISKA_WINDOWS_BUILD == "1"' in job
    assert "- when: manual" in job
    assert "pyinstaller==" not in job.lower()
    assert "requirements-build.txt" in job
    assert "innosetup --version=6.5.4" in job
    assert "packaging/windows/build_whisper_runtime.py" in job
    assert "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7" in job
    assert "59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e" in job
    assert "smoke_installer.ps1" in job
    assert "after_script:" in job
    assert "windows-smoke.log" in job
    assert "viska smoke report.log" in job
    assert "Viska CI å test" in job
    assert "Viska.exe --version" not in job


def test_powershell_checks_each_external_exit_code_and_exercises_upgrade_uninstall() -> None:
    build = Path("packaging/windows/build.ps1").read_text(encoding="utf-8")
    installer = Path("packaging/windows/build_installer.ps1").read_text(encoding="utf-8")
    smoke = Path("packaging/windows/smoke_installer.ps1").read_text(encoding="utf-8")
    helpers = Path("packaging/windows/process_helpers.ps1").read_text(encoding="utf-8")
    helper_test = Path("packaging/windows/test_process_helpers.ps1").read_text(encoding="utf-8")

    assert "function Resolve-BuildPython" in helpers
    assert "& $PythonLauncher -3.11 -c 'import sys; print(sys.executable)'" in helpers
    assert "print(sys.version_info.major, sys.version_info.minor, sep=chr(46))" in helpers
    assert "exit code ${exitCode}:" in helpers
    assert "function ConvertTo-WindowsCommandLineArgument" in helpers
    assert "$escaped = $Argument -replace '(\\\\*)\"', '$1$1\\\"'" in helpers
    assert "$escaped = $escaped -replace '(\\\\+)$', '$1$1'" in helpers
    assert "Start-Process -FilePath" in helpers
    assert "-WorkingDirectory $WorkingDirectory -NoNewWindow -PassThru" in helpers
    assert "$null = $process.Handle" in helpers
    assert "$exitCode = $process.ExitCode" in helpers
    assert "WaitForExit($TimeoutMilliseconds)" in helpers
    root_setup = '$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\\.."))'
    for script in (build, installer, smoke):
        assert root_setup in script
        assert ". $processHelpers" in script
    assert "(Get-Command py.exe -CommandType Application -ErrorAction Stop).Source" in build
    assert "(Get-Command powershell.exe -CommandType Application -ErrorAction Stop).Source" in build
    assert 'Join-Path $PSScriptRoot "build_windows.py"' in build
    assert 'Join-Path $PSScriptRoot "build_installer.ps1"' in build
    assert "Invoke-Checked -FilePath $python -Arguments @($buildWindowsScript)" in build
    assert "-3.11" not in build
    assert '$installerDefinition = Join-Path $PSScriptRoot "viska.iss"' in installer
    assert '$iscc = Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\\ISCC.exe"' in installer
    assert '$pyproject = Join-Path $projectRoot "pyproject.toml"' in installer
    assert "Select-String -Path $pyproject" in installer
    assert "Invoke-Checked -FilePath $iscc" in installer
    assert smoke.count("Invoke-Checked -FilePath $Installer") == 2
    assert smoke.count("-TimeoutMilliseconds 300000") == 5
    assert '"fasterwhisper"' in smoke
    assert "Invoke-Checked -FilePath $uninstaller" in smoke
    assert "Invoke-Checked -FilePath $app" in smoke
    assert '"--report", $report, "--smoke-language", "en")' in smoke
    assert "(Get-Command py.exe -CommandType Application -ErrorAction Stop).Source" in smoke
    assert '$userDataPathsScript = Join-Path $PSScriptRoot "user_data_paths.py"' in smoke
    assert '$pyproject = Join-Path $projectRoot "pyproject.toml"' in smoke
    assert "& $python $userDataPathsScript" in smoke
    assert "-3.11" not in smoke
    assert "Push-Location -LiteralPath $projectRoot" in smoke
    assert "Select-String -Path $pyproject" in smoke
    assert "$swedishSuffix = ([string][char]0x00E5) + ([char]0x00E4) + ([char]0x00F6)" in smoke
    assert '"Viska CI Unicode smoke " + $swedishSuffix' in smoke
    assert '"modell filer " + $swedishSuffix' in smoke
    assert '"ljud filer " + $swedishSuffix' in smoke
    assert '"liten modell " + $swedishSuffix + ".bin"' in smoke
    assert '"prov ljud " + $swedishSuffix + ".wav"' in smoke
    assert "New-Item -ItemType Directory -Path $fixtureRoot -ErrorAction Stop" in smoke
    assert "Copy-Item -LiteralPath $Model -Destination $fixtureModel" in smoke
    assert "Copy-Item -LiteralPath $Audio -Destination $fixtureAudio" in smoke
    assert "Get-FileHash -LiteralPath $Model -Algorithm SHA256" in smoke
    assert "Get-FileHash -LiteralPath $Audio -Algorithm SHA256" in smoke
    assert "Get-FileHash -LiteralPath $fixtureModel -Algorithm SHA256" in smoke
    assert "Get-FileHash -LiteralPath $fixtureAudio -Algorithm SHA256" in smoke
    assert (
        '"--smoke-test", "--model", $fixtureModel, "--audio", $fixtureAudio, "--report", $report'
        in smoke
    )
    assert "do not emulate a Windows user profile whose username contains Unicode" in smoke
    assert "$result.success" in smoke and "$result.qml_shell_loaded" in smoke
    assert "$result.results_nonempty.Count -ne 2" in smoke
    paths = Path("packaging/windows/user_data_paths.py").read_text()
    assert "default_config_path" in paths and "models_dir" in paths
    assert '$env:CI -ne "true"' in smoke
    assert "Refusing to replace existing Viska user data" in smoke
    assert "$env:LOCALAPPDATA =" not in smoke
    assert "Update changed the settings sentinel" in smoke
    assert "Uninstall removed user settings or models" in smoke
    assert "$createdFixtureRoot -and (Test-Path -LiteralPath $fixtureRoot)" in smoke
    assert "Resolve-BuildPython -PythonLauncher $pythonLauncher" in helper_test
    assert "exit script " in helper_test and "$swedishSuffix" in helper_test
    assert "$quotedArgument = 'literal \"quote\" and trailing slash\\'" in helper_test
    assert "assert sys.argv[1]" in helper_test
    assert "sys.exit(7)" in helper_test
    assert "exit code 7" in helper_test
