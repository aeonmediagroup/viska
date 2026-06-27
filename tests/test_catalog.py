"""S1-4: model catalog — bundled integrity, user merge, registry checks."""

import hashlib
import json
from pathlib import Path

from viska.core.models.catalog import (
    CatalogModel,
    ModelLicense,
    _parse_model,
    load_catalog,
)
from viska.core.models.registry import (
    installed_models,
    is_installed,
    model_path,
    models_dir,
    select_model,
    verify_checksum,
)


def small_model(tmp_path: Path, content: bytes = b"weights") -> CatalogModel:
    return CatalogModel(
        id="test-model",
        name="Test",
        engine="whispercpp",
        format="ggml",
        languages=("sv",),
        tier="tiny",
        recommended=False,
        url="https://example.org/test.bin",
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        license=ModelLicense("MIT", ""),
    )


class TestBundledCatalog:
    def test_loads_without_problems(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        assert not catalog.problems
        assert len(catalog.models) >= 11

    def test_every_entry_is_fully_pinned(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        ids = [m.id for m in catalog.models]
        assert len(ids) == len(set(ids))

        def assert_pinned(url: str, sha256: str) -> None:
            assert url.startswith("https://huggingface.co/")
            assert "/resolve/" in url  # commit-pinned, not a branch ref
            assert "main" not in url.split("/resolve/")[1].split("/")[0]
            assert len(sha256) == 64

        def assert_pinned_unpack(url: str, sha256: str) -> None:
            # GitHub release artifacts (tar.bz2 model packages) are pinned by sha256.
            assert url.startswith("https://github.com/")
            assert "/releases/download/" in url
            assert len(sha256) == 64

        for m in catalog.models:
            assert m.size_bytes > 1_000_000
            assert m.license.id in ("Apache-2.0", "MIT", "openmdw-1.1", "CC-BY-4.0")
            if not m.downloadable:
                assert m.url.startswith("https://huggingface.co/")
                assert m.runtime
                assert m.model_ref.startswith("nvidia/")
                continue
            if m.files:
                for f in m.files:
                    assert_pinned(f.url, f.sha256)
            elif m.unpack:
                assert_pinned_unpack(m.url, m.sha256)
            else:
                assert_pinned(m.url, m.sha256)

    def test_recommended_models_are_curated_per_language(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        recommended = [m for m in catalog.models if m.recommended]
        assert [m.id for m in recommended] == [
            "kb-whisper-small-ggml-q5",
            "whisper-small-en-ggml-q5",
        ]
        assert recommended[0].supports_language("sv")
        assert recommended[1].supports_language("en")

    def test_language_filter(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        sv = catalog.for_language("sv")
        assert all(m.supports_language("sv") for m in sv)
        assert any("kb-whisper" in m.id for m in sv)
        assert any(m.languages == ("multi",) for m in sv)  # multilingual counts


class TestUserMerge:
    def test_user_entry_overrides_and_adds(self, tmp_path) -> None:
        user = tmp_path / "models.user.json"
        user.write_text(json.dumps({
            "version": 1,
            "models": [
                {
                    "id": "kb-whisper-small-ggml-q5",
                    "name": "My patched small",
                    "languages": ["sv"],
                    "url": "https://example.org/own.bin",
                    "sha256": "0" * 64,
                    "size_bytes": 5,
                    "license": {"id": "MIT"},
                },
                {
                    "id": "my-own-model",
                    "languages": ["sv"],
                    "url": "https://example.org/mine.bin",
                    "sha256": "1" * 64,
                    "size_bytes": 5,
                    "license": {"id": "MIT"},
                },
            ],
        }))
        catalog = load_catalog(user_path=user)
        patched = catalog.by_id("kb-whisper-small-ggml-q5")
        assert patched is not None and patched.name == "My patched small"
        assert catalog.by_id("my-own-model") is not None

    def test_invalid_user_entries_reported_not_fatal(self, tmp_path) -> None:
        user = tmp_path / "models.user.json"
        user.write_text(json.dumps({"models": [
            {"id": "bad", "url": "http://insecure", "sha256": "xyz",
             "size_bytes": -1, "languages": ["sv"], "license": {"id": "MIT"}},
        ]}))
        catalog = load_catalog(user_path=user)
        assert catalog.by_id("bad") is None
        assert catalog.problems

    def test_corrupt_user_file_reported(self, tmp_path) -> None:
        user = tmp_path / "models.user.json"
        user.write_text("{nope")
        catalog = load_catalog(user_path=user)
        assert catalog.models  # bundled still there
        assert any("unreadable" in p for p in catalog.problems)

    def test_external_entry_can_skip_sha_pin(self) -> None:
        result = _parse_model({
            "id": "external",
            "name": "External",
            "engine": "parakeet",
            "languages": ["multi"],
            "downloadable": False,
            "runtime": "parakeet",
            "model_ref": "nvidia/parakeet-tdt-0.6b-v3",
            "url": "https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3",
            "size_bytes": 1200000000,
            "license": {"id": "CC-BY-4.0"},
        })
        assert isinstance(result, CatalogModel)
        assert result.downloadable is False
        assert result.runtime == "parakeet"


class TestParseValidation:
    def test_missing_field(self) -> None:
        assert isinstance(_parse_model({"id": "x", "languages": ["sv"]}), str)

    def test_bad_sha(self) -> None:
        result = _parse_model({
            "id": "x", "url": "https://a/b", "sha256": "short",
            "size_bytes": 1, "languages": ["sv"], "license": {"id": "MIT"},
        })
        assert isinstance(result, str) and "sha256" in result


class TestRegistry:
    def test_models_dir_override(self, tmp_path) -> None:
        assert models_dir(str(tmp_path)) == tmp_path
        assert models_dir().name == "models"

    def test_install_check_by_size(self, tmp_path) -> None:
        model = small_model(tmp_path)
        assert not is_installed(model, tmp_path)
        model_path(model, tmp_path).write_bytes(b"weights")
        assert is_installed(model, tmp_path)
        model_path(model, tmp_path).write_bytes(b"wrong size!")
        assert not is_installed(model, tmp_path)

    def test_checksum_verify(self, tmp_path) -> None:
        model = small_model(tmp_path)
        model_path(model, tmp_path).write_bytes(b"weights")
        assert verify_checksum(model, tmp_path)
        model_path(model, tmp_path).write_bytes(b"tampere")
        assert not verify_checksum(model, tmp_path)

    def test_installed_models_listing(self, tmp_path, monkeypatch) -> None:
        import viska.core.models.registry as registry_mod

        monkeypatch.setattr(registry_mod, "experimental_dir", lambda: tmp_path / "experimental")
        catalog = load_catalog(user_path=tmp_path / "none.json")
        assert installed_models(catalog, tmp_path) == ()

    def test_language_hint_beats_legacy_preferred_model(self, tmp_path) -> None:
        sv = CatalogModel(
            id="sv-model",
            name="SV",
            engine="whispercpp",
            format="ggml",
            languages=("sv",),
            tier="tiny",
            recommended=True,
            url="https://example.org/sv.bin",
            sha256="0" * 64,
            size_bytes=1,
            license=ModelLicense("MIT", ""),
        )
        en = CatalogModel(
            id="en-model",
            name="EN",
            engine="whispercpp",
            format="ggml",
            languages=("en",),
            tier="tiny",
            recommended=True,
            url="https://example.org/en.bin",
            sha256="0" * 64,
            size_bytes=1,
            license=ModelLicense("MIT", ""),
        )

        class CatalogStub:
            models = (sv, en)

            def by_id(self, model_id):
                return {"sv-model": sv, "en-model": en}.get(model_id)

        model_path(sv, tmp_path).write_bytes(b"x")
        model_path(en, tmp_path).write_bytes(b"x")

        assert select_model(
            CatalogStub(), tmp_path, preferred_id="en-model", language_hint="sv"
        ) == sv
        assert select_model(CatalogStub(), tmp_path, language_hint="en") == en

    def test_external_runtime_install_check(self, tmp_path, monkeypatch) -> None:
        import viska.core.models.registry as registry_mod

        model = CatalogModel(
            id="nvidia-test",
            name="NVIDIA Test",
            engine="parakeet",
            format="external-transformers",
            languages=("multi",),
            tier="medium",
            recommended=False,
            url="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3",
            sha256="",
            size_bytes=1200000000,
            license=ModelLicense("CC-BY-4.0", ""),
            downloadable=False,
            runtime="parakeet",
            model_ref="nvidia/parakeet-tdt-0.6b-v3",
        )
        monkeypatch.setattr(registry_mod, "experimental_dir", lambda: tmp_path)
        assert not is_installed(model, tmp_path)
        py = registry_mod.external_runtime_python(model)
        py.parent.mkdir(parents=True)
        py.write_text("#!/bin/sh\n")
        assert is_installed(model, tmp_path)


class TestMultiFileModels:
    def test_bundled_ct2_entries_valid(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        assert not catalog.problems
        ct2 = catalog.by_id("kb-whisper-tiny-ct2")
        assert ct2 is not None
        assert ct2.engine == "fasterwhisper"
        assert len(ct2.files) == 5
        assert ct2.size_bytes == sum(f.size_bytes for f in ct2.files)
        names = {f.name for f in ct2.files}
        assert {"model.bin", "config.json", "tokenizer.json"} <= names

    def test_multifile_model_path_is_directory(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        ct2 = catalog.by_id("kb-whisper-tiny-ct2")
        assert model_path(ct2, tmp_path) == tmp_path / "kb-whisper-tiny-ct2"

    def test_multifile_install_check(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        ct2 = catalog.by_id("kb-whisper-tiny-ct2")
        assert not is_installed(ct2, tmp_path)
        target = model_path(ct2, tmp_path)
        target.mkdir()
        for f in ct2.files:
            (target / f.name).write_bytes(b"x" * f.size_bytes if f.size_bytes < 10000 else b"")
        # big files written empty → size mismatch → not installed
        assert not is_installed(ct2, tmp_path)

    def test_invalid_file_entry_rejected(self) -> None:
        result = _parse_model({
            "id": "x", "languages": ["sv"], "license": {"id": "MIT"},
            "files": [{"name": "a/b.bin", "url": "https://x/a", "sha256": "0" * 64,
                       "size_bytes": 1}],
        })
        assert isinstance(result, str) and "plain filename" in result
