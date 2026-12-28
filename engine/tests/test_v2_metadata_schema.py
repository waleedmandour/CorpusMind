"""v2.0.13-rc1 — metadata core unit tests (Workstream A).

Pins the storage.metadata contract:
  * schema normalization (unknown types rejected, enum discipline, sorting);
  * D3 legacy compatibility (pre-rc1 dicts validate and render unchanged);
  * D5 normalization table (trim/collapse, enum canonical casing, ISO 8601
    dates, ISO 639-1/-3 via babel incl. ar/ara, year bounds);
  * controlled-vocabulary misses WARN, never reject (legacy genre="cats");
  * personal-data fields hide their value distribution (S7).
"""
from __future__ import annotations

from typing import ClassVar

import pytest

from storage.metadata import (
    UNCATEGORISED,
    SchemaError,
    default_project_schema,
    describe_coverage,
    ensure_default_schema,
    merge_meta,
    normalize_project_schema,
    schema_value_warnings,
    validate_meta,
)

# --------------------------------------------------------------------------- #
# Schema normalization
# --------------------------------------------------------------------------- #


def test_default_schema_shape() -> None:
    schema = default_project_schema()
    assert schema["version"] == 1
    keys = [f["key"] for f in schema["fields"]]
    # The LC-meta/D2 core: learner fields are first-class.
    for required_key in ("genre", "register", "year", "date", "author", "source",
                         "language", "license", "l1", "proficiency", "task_type"):
        assert required_key in keys
    # Bilingual labels on every field (rule 9).
    genre = next(f for f in schema["fields"] if f["key"] == "genre")
    assert genre["label_en"] == "Genre"
    assert genre["label_ar"] == "النوع"


def test_normalize_sorts_fields_and_rejects_unknown_type() -> None:
    with pytest.raises(SchemaError):
        normalize_project_schema({"fields": [{"key": "x", "type": "float64"}]})
    with pytest.raises(SchemaError):
        normalize_project_schema({"fields": [{"key": "x", "type": "enum"}]})  # no values
    with pytest.raises(SchemaError):
        normalize_project_schema({"fields": [{"key": "Bad Key", "type": "string"}]})
    with pytest.raises(SchemaError):
        normalize_project_schema({"fields": [{"key": "a", "type": "string"},
                                             {"key": "a", "type": "date"}]})
    out = normalize_project_schema({"fields": [
        {"key": "z_field", "type": "string"},
        {"key": "a_field", "type": "string"},
    ]})
    assert [f["key"] for f in out["fields"]] == ["a_field", "z_field"]


def test_normalize_repairs_missing_labels_and_version() -> None:
    out = normalize_project_schema({"fields": [{"key": "topic", "type": "string"}]})
    assert out["version"] == 1
    field = out["fields"][0]
    assert field["label_en"] == "Topic"  # derived from the key
    assert field["label_ar"] == ""
    assert field["required"] is False


# --------------------------------------------------------------------------- #
# D5 normalization table
# --------------------------------------------------------------------------- #


def test_trim_and_collapse_whitespace() -> None:
    schema = default_project_schema()
    out, errors = validate_meta(schema, {"author": "  Waleed   Mandour  "}, strict=True)
    assert errors == []
    assert out["author"] == "Waleed Mandour"


def test_enum_matches_case_insensitively_and_stores_canonical() -> None:
    schema = default_project_schema()
    out, errors = validate_meta(schema, {"genre": "  NEWS "}, strict=True)
    assert errors == []
    assert out["genre"] == "news"  # canonical casing from the schema


def test_enum_mismatch_warns_never_rejects() -> None:
    """Legacy corpora tag genre='cats'-style free values: reported, not coerced,
    and never a hard error (D3 + the existing linguistics-QA suite)."""
    schema = default_project_schema()
    out, errors = validate_meta(schema, {"genre": "cats"}, strict=True)
    assert errors == []  # write path ACCEPTS
    assert out["genre"] == "cats"  # stored as given (trimmed)
    warnings = schema_value_warnings(schema, {"genre": "cats"})
    assert any("cats" in w for w in warnings)
    # Display path surfaces it among the soft warnings.
    _, display = validate_meta(schema, {"genre": "cats"}, strict=False)
    assert any("cats" in w for w in display)


def test_date_iso_forms_and_rejections() -> None:
    schema = default_project_schema()
    out, errors = validate_meta(
        schema, {"date": "2021-05-03", "date_created": "2019-01"}, strict=True
    )
    assert errors == []
    assert out["date"] == "2021-05-03"
    # YYYY is not a default field — check the same validator on a custom date field.
    schema2 = normalize_project_schema({"fields": [{"key": "when", "type": "date"}]})
    out2, errors2 = validate_meta(schema2, {"when": "2019"}, strict=True)
    assert errors2 == [] and out2["when"] == "2019"
    _, bad = validate_meta(schema, {"date": "May 2021"}, strict=True)
    assert len(bad) == 1 and "ISO 8601" in bad[0]
    _, bad_day = validate_meta(schema, {"date": "2021-13-01"}, strict=True)
    assert len(bad_day) == 1  # month out of range


def test_language_codes_via_babel_ar_and_ara() -> None:
    schema = default_project_schema()
    out, errors = validate_meta(schema, {"language": "ara", "l1": "ar"}, strict=True)
    assert errors == []
    assert out["language"] == "ara"  # stored AS GIVEN
    assert out["l1"] == "ar"


def test_language_names_resolve_and_free_text_never_rejects() -> None:
    """v2.0.13-rc1: 'Arabic' (the engine's own v1.2.0 docstring example) resolves
    through babel's display data to the code; unresolvable free text is
    stored AS GIVEN with a soft warning — language fields never reject."""
    schema = default_project_schema()
    out, errors = validate_meta(schema, {"l1": "Arabic", "language": "German"}, strict=True)
    assert errors == []
    assert out["l1"] == "ar"       # resolved code stored
    assert out["language"] == "de"
    out2, errors2 = validate_meta(schema, {"l1": "Egyptian colloquial Arabic"}, strict=True)
    assert errors2 == []           # NEVER rejects
    assert out2["l1"] == "Egyptian colloquial Arabic"
    warnings = schema_value_warnings(schema, {"l1": "Egyptian colloquial Arabic"})
    assert warnings


def test_year_bounds_are_hard_errors() -> None:
    schema = default_project_schema()
    _, errors = validate_meta(schema, {"year": 99999}, strict=True)
    assert errors and "out of range" in errors[0]
    _, errors2 = validate_meta(schema, {"year": "2020"}, strict=True)
    assert errors2 == []  # numeric strings coerce
    out3, _ = validate_meta(schema, {"year": "2020"}, strict=True)
    assert out3["year"] == 2020  # and normalize to int


def test_max_length_enforced() -> None:
    schema = default_project_schema()
    _, errors = validate_meta(schema, {"author": "x" * 201}, strict=True)
    assert errors and "max_length" in errors[0]


def test_custom_keys_pass_through_untouched() -> None:
    schema = default_project_schema()
    legacy = {"genre": "news", "custom_score": {"a": 1}, "old_tag": "keep me"}
    out, errors = validate_meta(schema, legacy, strict=True)
    assert errors == []
    assert out["custom_score"] == {"a": 1}
    assert out["old_tag"] == "keep me"


# --------------------------------------------------------------------------- #
# D3 legacy compatibility
# --------------------------------------------------------------------------- #


def test_legacy_dict_renders_unchanged_on_display() -> None:
    """A pre-rc1 dict must validate with soft warnings at most and keep its
    original values in the display copy — except enum case-variants, which
    normalize to the schema's canonical casing on BOTH paths (D5)."""
    schema = default_project_schema()
    legacy = {"genre": "News", "year": 9999, "date": "not-a-date"}
    out, _warnings = validate_meta(schema, legacy, strict=False)
    assert out["year"] == 9999  # original kept
    assert out["date"] == "not-a-date"
    assert out["genre"] == "news"  # canonical casing (case-insensitive match)
    # A NON-schema legacy value is untouched on display.
    out2, _ = validate_meta(schema, {"custom_tag": "Keep Me "}, strict=False)
    assert out2["custom_tag"] == "Keep Me "


def test_merge_meta_semantics() -> None:
    schema = default_project_schema()
    merged, errors = merge_meta(
        {"genre": "news", "old_custom": "x"},
        {"genre": "ACADEMIC", "new_custom": "y", "old_custom": None},
        schema,
    )
    assert errors == []
    assert merged["genre"] == "academic"  # canonical casing
    assert merged["new_custom"] == "y"
    assert "old_custom" not in merged  # explicit null clears


def test_merge_meta_rejects_type_violation() -> None:
    schema = default_project_schema()
    _, errors = merge_meta({}, {"year": "not-a-year"}, schema)
    assert errors


def test_ensure_default_schema_seeds_and_preserves() -> None:
    class FakeProject:
        metadata_schema: ClassVar[dict] = {}

    p = FakeProject()
    schema = ensure_default_schema(p)
    assert schema["fields"]
    assert p.metadata_schema is schema  # reassigned, persisted
    # A project that already carries a fields list is normalized, not clobbered.
    p2 = FakeProject()
    p2.metadata_schema = {"version": 1, "fields": [{"key": "topic", "type": "string"}]}
    schema2 = ensure_default_schema(p2)
    assert [f["key"] for f in schema2["fields"]] == ["topic"]


# --------------------------------------------------------------------------- #
# Coverage + privacy (S1/S7)
# --------------------------------------------------------------------------- #


def test_describe_coverage_counts_and_custom_fields() -> None:
    schema = default_project_schema()
    docs = [
        {"genre": "news"},
        {"genre": "news", "year": 2020},
        {},
        {"custom_key": "x"},
    ]
    cov = describe_coverage(docs, schema)
    assert cov["total_documents"] == 4
    genre = cov["fields"]["genre"]
    assert genre["filled"] == 2 and genre["missing"] == 2
    assert genre["pct"] == 50.0
    assert genre["value_counts_top"][0] == {"value": "news", "count": 2}
    assert cov["custom_fields"] == [{"key": "custom_key", "documents": 1}]


def test_personal_data_fields_hide_values() -> None:
    schema = normalize_project_schema({"fields": [
        {"key": "email", "type": "string", "personal_data": True},
        {"key": "genre", "type": "enum", "values": ["news"]},
    ]})
    docs = [{"email": "a@b.c"}, {"email": "d@e.f"}, {"genre": "news"}]
    cov = describe_coverage(docs, schema)
    assert cov["fields"]["email"]["values_hidden"] is True
    assert cov["fields"]["email"]["value_counts_top"] == []
    assert cov["fields"]["email"]["pct"] == 66.7  # coverage itself is visible
    assert not cov["fields"]["genre"].get("values_hidden")  # privacy flag off


def test_uncategorised_spelling_is_frozen() -> None:
    """The analysis convention — never change the spelling (rule 8/economy)."""
    assert UNCATEGORISED == "(uncategorised)"
