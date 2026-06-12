"""S1-3: STT engines — text cleaning, lifecycle, whisper.cpp integration."""

from pathlib import Path

import platformdirs
import pytest

from viska.core.engines.base import (
    EngineNotLoaded,
    EngineUnavailable,
    Segment,
    TranscribeResult,
    strip_non_speech,
)

TINY_MODEL = (
    Path(platformdirs.user_data_dir("viska")) / "models" / "kb-whisper-tiny-ggml-q5.bin"
)


class TestStripNonSpeech:
    def test_brackets_and_parens(self) -> None:
        assert strip_non_speech("[MUSIC] Hej (applåder) världen") == "Hej världen"

    def test_whisper_control_tokens(self) -> None:
        assert strip_non_speech("<|sv|><|nospeech|> Hej [_BEG_]") == "Hej"

    def test_music_notes(self) -> None:
        assert strip_non_speech("♪♪ text ♫") == "text"

    def test_plain_text_untouched(self) -> None:
        assert strip_non_speech("Åsa äter en räksmörgås.") == "Åsa äter en räksmörgås."

    def test_whitespace_collapsed(self) -> None:
        assert strip_non_speech("  hej   du  ") == "hej du"


class TestTranscribeResult:
    def test_text_joins_and_cleans(self) -> None:
        result = TranscribeResult(
            segments=[
                Segment("[BLANK_AUDIO] Hej", 0, 500),
                Segment("världen (skratt)", 500, 900),
            ]
        )
        assert result.text == "Hej världen"

    def test_empty(self) -> None:
        assert TranscribeResult().text == ""


class TestWhisperCppLifecycle:
    def test_missing_model_file_raises_with_hint(self, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.whispercpp import WhisperCppEngine

        engine = WhisperCppEngine(tmp_path / "nope.bin")
        with pytest.raises(EngineUnavailable) as excinfo:
            engine.load()
        assert excinfo.value.hint

    def test_transcribe_before_load_raises(self, tmp_path) -> None:
        np = pytest.importorskip("numpy")
        from viska.core.engines.whispercpp import WhisperCppEngine

        engine = WhisperCppEngine(tmp_path / "nope.bin")
        with pytest.raises(EngineNotLoaded):
            engine.transcribe(np.zeros(16000, dtype=np.float32))

    def test_unload_when_not_loaded_is_safe(self, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.whispercpp import WhisperCppEngine

        WhisperCppEngine(tmp_path / "nope.bin").unload()


@pytest.mark.skipif(not TINY_MODEL.exists(), reason="kb-whisper-tiny not downloaded")
class TestWhisperCppIntegration:
    def test_load_transcribe_silence_unload(self) -> None:
        np = pytest.importorskip("numpy")
        pytest.importorskip("pywhispercpp")
        from viska.core.engines.whispercpp import WhisperCppEngine

        engine = WhisperCppEngine(TINY_MODEL)
        engine.load()
        assert engine.is_loaded
        result = engine.transcribe(np.zeros(16000, dtype=np.float32), language="sv")
        assert isinstance(result, TranscribeResult)  # silence → usually no segments
        engine.unload()
        assert not engine.is_loaded
