"""Tests for the Lokutor <-> Pipecat language mapping."""

from __future__ import annotations

from pipecat.transcriptions.language import Language

from pipecat_lokutor.tts import (
    LOKUTOR_LANGUAGES,
    LOKUTOR_SPANISH_REGIONS,
    language_to_lokutor_language,
    lokutor_language_to_language,
)


def test_lokutor_speaks_thirteen_languages():
    # GET https://api.lokutor.com/languages, base codes.
    assert LOKUTOR_LANGUAGES == {
        "en",
        "es",
        "ca",
        "gl",
        "eu",
        "pt",
        "fr",
        "it",
        "de",
        "nl",
        "pl",
        "ro",
        "ru",
    }


def test_base_languages_map_to_iso_codes():
    assert language_to_lokutor_language(Language.EN) == "en"
    assert language_to_lokutor_language(Language.DE) == "de"
    assert language_to_lokutor_language(Language.CA) == "ca"
    assert language_to_lokutor_language(Language.RU) == "ru"


def test_regional_variant_normalizes_to_base_code():
    assert language_to_lokutor_language(Language.EN_US) == "en"
    assert language_to_lokutor_language(Language.PT_BR) == "pt"
    assert language_to_lokutor_language(Language.FR_CA) == "fr"


def test_spanish_regions_keep_their_region():
    assert language_to_lokutor_language(Language.ES_MX) == "es-MX"
    assert language_to_lokutor_language(Language.ES_AR) == "es-AR"
    assert language_to_lokutor_language("es-419") == "es-419"
    # A Spanish region without its own speakers is sent as plain Spanish.
    assert language_to_lokutor_language(Language.ES_US) == "es"
    assert language_to_lokutor_language(Language.ES) == "es"
    assert all(region.startswith("es-") for region in LOKUTOR_SPANISH_REGIONS)


def test_unsupported_language_returns_none():
    assert language_to_lokutor_language(Language.JA) is None
    assert language_to_lokutor_language(Language.TH) is None


def test_none_language_returns_none():
    assert language_to_lokutor_language(None) is None


def test_reverse_mapping_roundtrips():
    assert lokutor_language_to_language("de") == Language.DE
    assert lokutor_language_to_language("en") == Language.EN
    assert lokutor_language_to_language("es-MX") == Language.ES_MX
    assert lokutor_language_to_language("zz") is None


def test_every_lokutor_code_has_a_pipecat_language():
    for code in LOKUTOR_LANGUAGES | LOKUTOR_SPANISH_REGIONS:
        assert lokutor_language_to_language(code) is not None, code
