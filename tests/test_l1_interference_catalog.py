from app.analysis import l1_interference_catalog as catalog


def test_all_supported_profiles_and_localized_aliases_are_available():
    assert set(catalog.PROFILES) == {"ko", "es", "zh", "ar", "hi", "pt", "tl", "ja", "id", "vi"}
    assert catalog.normalize_language_code("pt-BR") == "pt"
    assert catalog.normalize_language_code("zh_CN") == "zh"
    assert catalog.normalize_language_code("日本語") == "ja"
    assert catalog.normalize_language_code("tiếng việt") == "vi"


def test_prompt_note_is_evidence_guarded_for_each_supported_l1():
    note = catalog.prompt_note("Spanish")
    assert "SPANISH L1 INTERFERENCE WATCHLIST" in note
    assert "not evidence by itself" in note
    assert "l1_hypothesis=null" in note
    assert catalog.prompt_note("unsupported") == ""


def test_conservative_classifier_handles_both_edit_directions_and_scoped_loanwords():
    assert catalog.classify("es", "the diabetes", "diabetes", "", "other") == "articles"
    assert catalog.classify("zh", "three symptom", "three symptoms", "", "other") == "plurals"
    assert catalog.classify("es", "some advices", "some advice", "", "other") == "plurals"
    assert catalog.classify("ko", "remove the gips", "remove the cast", "", "other") == "konglish"
    assert catalog.classify("es", "remove the gips", "remove the cast", "", "other") is None
    assert catalog.classify("unsupported", "I have headache", "I have a headache", "", "other") is None


def test_refinement_returns_copies_for_dashboard_export_and_srs_consumers():
    original = [{"original": "The diabetes", "corrected": "Diabetes", "category": "other"}]
    refined = catalog.refine_corrections(original, "es")
    assert refined[0]["category"] == "articles"
    assert original[0]["category"] == "other"

