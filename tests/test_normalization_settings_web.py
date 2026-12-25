"""Settings form, live preview and new-job speech must use the same rules."""

import base64
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from bs4 import BeautifulSoup
from werkzeug.datastructures import MultiDict

from abogen.application.conversion_planner import _build_segments
from abogen.chunking import chunk_text
from abogen.domain.normalization import TTSContext
from abogen.domain.settings_core import _NORMALIZATION_BOOLEAN_KEYS, load_settings
from abogen.normalization_settings import clear_cached_settings, get_runtime_settings
from abogen.text_extractor import ExtractionResult, ExtractedChapter
from abogen.utils import load_config, save_config
from abogen.webui.app import create_app
from abogen.webui.routes.utils import synthesize
from abogen.webui.routes.utils.form import build_pending_job_from_extraction


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("abogen.utils.get_user_config_path", lambda: str(tmp_path / "config.json"))
    monkeypatch.setattr("abogen.webui.app.build_service", Mock())
    clear_cached_settings()
    app = create_app({"TESTING": True, "SECRET_KEY": "test"})
    with app.test_client() as c:
        yield c
    clear_cached_settings()


def test_render_save_reload_and_new_job(client, tmp_path):
    save_config({"normalization_numbers": True})
    assert get_runtime_settings()["normalization_numbers"]
    page = BeautifulSoup(client.get("/settings/").data, "html.parser")
    assert page.select_one('[name="normalization_present"]')
    assert len(page.select('[name="normalization_apostrophe_mode"]')) == 3
    for key in _NORMALIZATION_BOOLEAN_KEYS:
        assert len(page.select(f'input[type="checkbox"][name="{key}"]')) == 1

    # Real browsers omit unchecked fields, including every box in a fully
    # disabled panel. Previously they silently reverted to the prior values.
    form = {"normalization_present": "1", "normalization_apostrophe_mode": "off"}
    for enabled in (set(), _NORMALIZATION_BOOLEAN_KEYS, {"normalization_currency"}):
        data = {**form, **dict.fromkeys(enabled, "true")}
        response = client.post("/settings/update", data=data, follow_redirects=True)
        page = BeautifulSoup(response.data, "html.parser")
        assert "Settings updated successfully." in page.get_text()
        assert page.select_one('[name="normalization_apostrophe_mode"][checked]')["value"] == "off"
        for key in _NORMALIZATION_BOOLEAN_KEYS:
            assert page.select_one(f'input[type="checkbox"][name="{key}"]').has_attr("checked") == (key in enabled)
            assert load_config()[key] is (key in enabled)
            assert get_runtime_settings()[key] is (key in enabled)

    text = "123 for $5.25"
    job = build_pending_job_from_extraction(
        stored_path=tmp_path / "sample.txt", original_name="sample.txt",
        extraction=ExtractionResult([ExtractedChapter("Test", text)]),
        form=MultiDict(), settings=load_settings(), profiles={},
    ).pending
    assert TTSContext(normalization_overrides=job.normalization_overrides).normalize(text) == (
        "123 for five dollars and twenty-five cents"
    )


def test_preview_unsaved_options_and_audio_are_identical(client, monkeypatch):
    save_config({"normalization_numbers": True, "normalization_internet_slang": False})
    saved = load_config()
    defaults = get_runtime_settings()
    pipeline = Mock(return_value=[SimpleNamespace(graphemes="test", audio=np.ones(2400, dtype="float32"))])
    monkeypatch.setattr(synthesize, "_resolve_pipeline", lambda *args: (pipeline, False))
    result = client.post("/api/normalization/preview", json={
        "text": "pls don't pay $5.25 for 123 items", "voice": "af_heart",
        "normalization": {
            "normalization_numbers": False, "normalization_terminal": False,
            "normalization_internet_slang": True, "normalization_contraction_negation_not": False,
        },
    }).get_json()
    assert result["normalized_text"] == "please don't pay five dollars and twenty-five cents for 123 items"
    assert base64.b64decode(result["audio_base64"]).startswith(b"RIFF")
    assert pipeline.call_args.args[0] == result["normalized_text"]
    assert load_config() == saved and get_runtime_settings() == defaults


def test_text_only_preview_and_unavailable_audio(client, monkeypatch):
    monkeypatch.setattr(synthesize, "_resolve_pipeline", Mock(side_effect=RuntimeError("offline")))
    data = {"text": "123 at $5.25 [2]", "normalization": {
        "normalization_currency": False, "normalization_footnotes": False,
        "normalization_apostrophe_mode": "off",
    }}
    result = client.post("/api/normalization/preview", json=data).get_json()
    assert result["normalized_text"] == "one hundred twenty-three at $5.25 [2]."
    assert "audio_error" not in result
    result2 = client.post("/api/normalization/preview", json={**data, "voice": "af_heart"}).get_json()
    assert result2 == {**result, "audio_error": "offline"}


@pytest.mark.parametrize("level", ["paragraph", "sentence"])
def test_job_can_disable_import_time_expansion(client, level):
    text = "Dr. Wells paid $5.25 for 123 apples."
    chunks = chunk_text(chapter_index=0, chapter_title="", text=text, level=level)
    assert "twenty-three" in chunks[-1]["normalized_text"]
    request = SimpleNamespace(chapter_chunk=SimpleNamespace(chunks=chunks, chunk_level=level, speakers={}))
    context = TTSContext(normalization_overrides={
        "normalization_numbers": False, "normalization_titles": False, "normalization_currency": False,
    })
    segments = _build_segments(text, "af_heart", request)
    assert " ".join(context.normalize(s.text) for s in segments) == text


@pytest.mark.parametrize(("family", "text"), [
    ("aux_be", "It's late."), ("aux_have", "I've finished."),
    ("modal_will", "I'll go."), ("modal_would", "I'd like to go."),
    ("negation_not", "Don't go."), ("let_us", "Let's go."),
])
def test_disabled_contraction_family_keeps_original(client, family, text):
    result = client.post("/api/normalization/preview", json={
        "text": text, "normalization": {"normalization_contraction_" + family: False},
    })
    assert result.get_json()["normalized_text"] == text


def test_preview_year_style_and_partial_save(client):
    save_config({"normalization_numbers": True, "normalization_terminal": False})
    client.post("/settings/update", data={"normalization_titles": "false"})
    assert get_runtime_settings()["normalization_numbers"] is True
    result = client.post("/api/normalization/preview", json={
        "text": "2023-01-01", "normalization": {"normalization_numbers_year_style": "off"},
    })
    assert result.get_json()["normalized_text"] == "January first, two thousand twenty-three"
    assert TTSContext().normalize("2023-01-01") == "January first, twenty twenty-three"


def test_failed_save_does_not_report_success(client, monkeypatch):
    monkeypatch.setattr("abogen.webui.routes.settings.save_settings", lambda settings: None)
    response = client.post("/settings/update", data={"normalization_present": "1"}, follow_redirects=True)
    assert b"Could not save Text Normalization" in response.data
    assert b"Settings updated successfully." not in response.data


def test_narration_language_and_entity_detection(client, tmp_path, monkeypatch):
    from abogen.webui.routes.utils import entity

    monkeypatch.setattr("abogen.domain.settings_core._user_locale", lambda: "en_GB")
    save_config({"language": "en", "enable_entity_recognition": True})
    assert load_settings()["language"] == "en-GB"
    page = BeautifulSoup(client.get("/settings/").data, "html.parser")
    assert page.select_one('#narration_language option[selected]')["value"] == "system"
    assert page.select_one('[name="entity_recognition_present"]')
    client.post("/settings/update", data={
        "entity_recognition_present": "1", "narration_language": "en-US",
    })
    client.post("/settings/update", data={"normalization_titles": "true"})
    assert load_settings()["enable_entity_recognition"] is False
    assert load_settings()["language"] == "en-US"

    detector = Mock()
    monkeypatch.setattr(entity, "extract_entities", detector)
    monkeypatch.setattr(entity, "extract_heteronym_overrides", Mock(return_value=[]))
    for form, expected in [({}, "en-US"), ({"language": "en-GB"}, "en-GB")]:
        job = build_pending_job_from_extraction(
            stored_path=tmp_path / "sample.epub", original_name="sample.epub",
            extraction=ExtractionResult([ExtractedChapter("Test", "John went home.")]),
            form=MultiDict(form), settings=load_settings(), profiles={},
        ).pending
        assert job.language.value == expected
        entity.refresh_entity_summary(job, job.chapters)
    detector.assert_not_called()
    assert load_settings()["language"] == "en-US"
    client.post("/settings/update", data={"enable_entity_recognition": "true"})
    assert load_settings()["enable_entity_recognition"] is True


def test_street_title_in_context(client):
    text = "Dr. Smith lives on Elm St. near the U.S. border."
    assert "Doctor Smith lives on Elm Street near" in TTSContext().normalize(text)
