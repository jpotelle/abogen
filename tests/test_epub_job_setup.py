"""Regression coverage for the EPUB 3 Web UI and job defaults."""

import io
import subprocess
from unittest.mock import Mock

import numpy as np
import pytest

from abogen.application.conversion_executor import _duplicate_epub_heading
from abogen.application.conversion_models import ChapterPlan, SegmentPlan
from abogen.domain import audio_sink
from abogen.domain.audio_buffer import ffmpeg_time_stretch
from abogen.domain.enums import Language
from abogen.domain.settings_core import load_settings
from abogen.webui.routes.utils.form import apply_book_step_form
from abogen.webui.service import ConversionService, JobStatus
from abogen.webui.services.settings_service import apply_form_to_settings


@pytest.mark.parametrize(
    "opening,duplicate",
    [
        ("CHAPTER 1", True),
        (" Chapter\u00a01 ", True),
        ("I", True),
        ("I.", True),
        ("II", False),
        ("I went home.", False),
        ("Chapter 10", False),
        ("Chapter 1 was short.", False),
        ("Chapter 1: Arrival", False),
    ],
)
def test_only_complete_duplicate_headings_are_skipped(opening, duplicate):
    chapter = ChapterPlan(
        index=1,
        title="Chapter 1",
        original_title="Chapter 1",
        body_text=f"{opening}\n\nThe story begins.",
        segments=[SegmentPlan(text=opening, voice_spec="af_heart", chunk_id="c1", source="chunk")],
        voice_spec="af_heart",
    )
    chunk = {"id": "c1", "chapter_index": 0, "text": opening}
    assert _duplicate_epub_heading(chapter, chapter.title, [chunk]) is duplicate
    chunk["original_text"] = "A different opening"
    assert not _duplicate_epub_heading(chapter, chapter.title, [chunk])


def test_windows_ffmpeg_flag_for_encoding_and_time_stretch(tmp_path, monkeypatch):
    import static_ffmpeg

    monkeypatch.setattr(audio_sink, "_ensure_ffmpeg", lambda: None)
    monkeypatch.setattr(static_ffmpeg, "add_paths", lambda: None)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    popen = Mock()
    popen.return_value.stdin = io.BytesIO()
    popen.return_value.wait.return_value = 0
    popen.return_value.communicate.return_value = (b"", b"")
    monkeypatch.setattr(subprocess, "Popen", popen)
    samples = np.zeros(100, dtype="float32")
    with audio_sink.open_audio_sink(tmp_path / "book.opus", "opus") as sink:
        sink.write(samples)
    ffmpeg_time_stretch(samples, 1.25)
    assert popen.call_count == 2
    for call in popen.call_args_list:
        assert call.kwargs["creationflags"] == subprocess.CREATE_NO_WINDOW
        assert call.kwargs["stdin"] == subprocess.PIPE
        assert call.kwargs["stderr"] is not None


def test_opus_default_respects_explicit_choices(monkeypatch):
    monkeypatch.setattr("abogen.utils.load_config", lambda: {})
    settings = load_settings()
    assert settings["output_format"] == "opus"
    apply_form_to_settings(settings, {"output_format": "mp3"})
    apply_form_to_settings(settings, {})
    assert settings["output_format"] == "mp3"
    monkeypatch.setattr("abogen.utils.load_config", lambda: {"output_format": "flac"})
    assert load_settings()["output_format"] == "flac"


def test_reopen_as_independent_draft_and_override_codec(tmp_path, monkeypatch):
    monkeypatch.setenv("ABOGEN_QUEUE_STATE_PATH", str(tmp_path / "queue.json"))
    monkeypatch.setattr(ConversionService, "_ensure_worker", lambda self: None)
    service = ConversionService(output_root=tmp_path, runner=lambda job: None)
    source = tmp_path / "book.epub"
    from tools.ChapterReview import txt_book

    source.write_bytes(txt_book(b"Hello", "Recovered title", "lines"))
    job = service.enqueue(
        original_filename=source.name, stored_path=source, language=Language.EN_US,
        voice="af_heart", speed=1.0, use_gpu=False, subtitle_mode="Disabled",
        output_format="flac", save_mode="save_next_to_input", output_folder=None,
        replace_single_newlines=False, subtitle_format="srt", total_characters=5,
        generate_epub3=True, read_closing_outro=False, applied_speaker_config="Cast",
        speaker_voice_languages=["en-US"], chapters=[{"title": "One", "text": "Hello"}],
        speakers={"guest": {"voice": "am_liam"}},
    )
    assert service.copy_for_setup(job.id) is None
    job.status = JobStatus.COMPLETED
    service._queue.clear()
    service._persist_state()
    service.shutdown()

    restored = ConversionService(output_root=tmp_path, runner=lambda job: None)
    try:
        previous = restored.get_job(job.id)
        draft = restored.copy_for_setup(job.id)
        assert draft.id != job.id and draft.copied_from == job.id
        assert draft.metadata_tags["title"] == "Recovered title"
        assert "title" not in previous.metadata_tags
        assert draft.output_format == "flac" and draft.generate_epub3
        assert not draft.read_closing_outro
        assert draft.applied_speaker_config == "Cast"
        assert draft.speaker_voice_languages == ["en-US"]
        draft.chapters[0]["title"] = "Edited"
        draft.speakers["guest"]["voice"] = "af_bella"
        settings = {"output_format": "opus"}
        for fmt in ("mp3", "invalid"):
            apply_book_step_form(draft, {"output_format": fmt}, settings=settings, profiles={})
            assert draft.output_format == "mp3"
        assert settings["output_format"] == "opus"
        assert previous.output_format == "flac"
        assert previous.chapters[0]["title"] == "One"
        assert previous.speakers["guest"]["voice"] == "am_liam"
        assert restored.list_jobs() == [previous]
        source.unlink()
        assert restored.copy_for_setup(job.id) is None
    finally:
        restored.shutdown()
