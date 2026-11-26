"""Static guardrails for the local macOS development bundle."""

import hashlib
import tomllib
from pathlib import Path

MACOS = Path("packaging/macos")
PYPROJECT = Path("pyproject.toml")


def test_bundle_uses_cache_busted_vector_derived_icon() -> None:
    spec = (MACOS / "viska.spec").read_text(encoding="utf-8")
    readme = (MACOS / "README.md").read_text(encoding="utf-8")
    vector_icon = MACOS / "assets" / "viska-icon-final.svg"
    bundle_icon = MACOS / "assets" / "viska-mint-0548.icns"
    assert bundle_icon.is_file()
    assert '"viska-mint-0548.icns"' in spec
    assert "viska-icon-final.svg" in readme
    assert "Finder/Dock resource identity" in readme
    # Git for Windows may materialize text assets with CRLF. The SVG rendering
    # and source identity are unchanged, so hash its canonical LF form.
    canonical_svg = vector_icon.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(canonical_svg).hexdigest() == (
            "c0fa1037b4fa599cbc3a5e33992739674db42fe55fede67b15f8b72e411b350e"
    )
    runtime_icon = Path("src/viska/data/icons/viska.png")
    package_icon = Path("packaging/icons/se.idealvision.viska.png")
    fallback_icon = MACOS / "assets" / "viska-v-fallback.png"
    assert runtime_icon.read_bytes() == package_icon.read_bytes()
    assert runtime_icon.read_bytes() != fallback_icon.read_bytes()


def test_bundle_uses_product_name_and_identity() -> None:
    spec = (MACOS / "viska.spec").read_text(encoding="utf-8")
    build_script = (MACOS / "build_app.py").read_text(encoding="utf-8")
    assert 'name="Viska.app"' in spec
    assert 'name="Viska"' in spec
    assert 'bundle_identifier="se.idealvision.viska"' in spec
    assert '"CFBundleDisplayName": "Viska"' in spec
    assert 'DIST / "Viska.app"' in build_script
    assert "Viska Dev" not in spec
    assert '"QtWebEngine" not in entry[0]' in spec


def test_proofread_prompts_are_packaged_in_bundle_and_wheel() -> None:
    spec = (MACOS / "viska.spec").read_text(encoding="utf-8")
    pyproject = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))

    assert '"viska/core/proofread/prompts"' in spec
    assert '"proofread" / "prompts"' in spec
    assert pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == [
        "src/viska"
    ]
    assert Path("src/viska/core/proofread/prompts/en.json").is_file()
    assert Path("src/viska/core/proofread/prompts/sv.json").is_file()


def test_bundle_contains_neural_vad_and_pinned_model() -> None:
    spec = (MACOS / "viska.spec").read_text(encoding="utf-8")
    assert '"onnxruntime"' in spec.split("hidden_imports = [", 1)[1].split("]", 1)[0]
    excludes = spec.split("excludes=", 1)[1].split("]", 1)[0]
    assert "onnxruntime" not in excludes
    assert '(str(ROOT / "src" / "viska" / "data"), "viska/data")' in spec
    data = Path("src/viska/data")
    assert "MIT License" in (data / "SILERO_LICENSE.txt").read_text()
    assert hashlib.sha256((data / "silero_vad.onnx").read_bytes()).hexdigest() == (
        "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f"
    )


def test_bundle_explains_why_it_uses_the_local_network() -> None:
    spec = (MACOS / "viska.spec").read_text(encoding="utf-8")
    assert '"NSLocalNetworkUsageDescription"' in spec
    assert "Viska connects to your own Viska host on the local network." in spec


def test_host_extra_carries_cryptography_for_the_local_network_certificate() -> None:
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert any(name.startswith("cryptography") for name in project["optional-dependencies"]["host"])
    core = project["dependencies"]
    assert not any(name.startswith("cryptography") for name in core)  # the client never needs it
