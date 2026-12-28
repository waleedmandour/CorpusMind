"""Corpus metadata schema, validation, normalization and coverage (v2.0.13-rc1).

Workstream A of the metadata release. This module is the ONE implementation
shared by the text side (``Document.meta``), the image side (``Image.meta``
"user" block), the import/export layer and the AI assistant — so a value that
passes here behaves identically everywhere.

Design contracts this module implements (see the v2.0.13-rc1 build prompt):

* **D1/D3** — metadata stays in JSON columns; legacy dicts validate and render
  unchanged. Validation failures for keys OUTSIDE the schema ("custom fields")
  never reject; only type violations INSIDE schema-defined keys are hard
  errors, and only on write/import paths (``strict=True``).
* **D2** — the project's ``metadata_schema`` JSON column is the profile:
  typed fields + controlled vocabularies. The default profile below is seeded
  for new projects and lazily for legacy projects whose schema is empty —
  without clobbering anything (keys already present in ``Document.meta`` that
  are not schema fields surface as custom fields, never as errors).
* **D5** — normalization: trim + collapse spaces; enums match
  case-insensitively and store the schema's canonical casing; dates are ISO
  8601 (YYYY-MM-DD / YYYY-MM / YYYY); languages are ISO 639-1/-3 via babel;
  years are bounded integers. Unknown enum values are REPORTED, never coerced.
* **S6/S7** — keys are lower-snake-case (Sketch-Engine-style case discipline);
  ``personal_data: true`` fields are excluded from exports and AI output.

Never raises on bad metadata at the value level: value problems come back as
error strings in the ``(normalized, errors)`` tuples. Only a structurally
broken SCHEMA raises (``ValueError`` from ``normalize_project_schema``).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date as _date
from typing import Any

# --------------------------------------------------------------------------- #
# The default project schema (D2)
# --------------------------------------------------------------------------- #

DEFAULT_SCHEMA_VERSION = 1

# The reserved field keys every default profile defines. Learner-corpus core
# metadata follows LC-meta (Paquot & Frey): l1/proficiency/task_type/task_prompt
# are first-class, alongside the corpus-design fields the UI already wrote.
_DEFAULT_FIELDS: list[dict[str, Any]] = [
    {
        "key": "genre",
        "label_en": "Genre",
        "label_ar": "النوع",
        "type": "enum",
        "values": ["academic", "news", "spoken", "fiction", "blog", "legal", "medical", "mixed", "other"],
        "required": False,
    },
    {
        "key": "register",
        "label_en": "Register",
        "label_ar": "السجل",
        "type": "enum",
        "values": ["academic", "news", "spoken", "fiction", "blog", "legal", "medical", "informal", "other"],
        "required": False,
    },
    {"key": "year", "label_en": "Year", "label_ar": "السنة", "type": "integer", "min": 1400, "max": 2100, "required": False},
    {"key": "date", "label_en": "Date", "label_ar": "التاريخ", "type": "date", "required": False},
    {"key": "author", "label_en": "Author", "label_ar": "المؤلف", "type": "string", "max_length": 200, "required": False},
    {"key": "source", "label_en": "Source", "label_ar": "المصدر", "type": "string", "max_length": 300, "required": False},
    {"key": "language", "label_en": "Language", "label_ar": "اللغة", "type": "language", "required": False},
    {"key": "license", "label_en": "License", "label_ar": "الترخيص", "type": "string", "max_length": 120, "required": False},
    {"key": "discipline", "label_en": "Discipline", "label_ar": "التخصص", "type": "string", "max_length": 120, "required": False},
    {"key": "l1", "label_en": "L1", "label_ar": "اللغة الأم", "type": "language", "required": False},
    {
        "key": "proficiency",
        "label_en": "Proficiency (CEFR)",
        "label_ar": "المستوى (سياف)",
        "type": "enum",
        "values": ["A1", "A2", "B1", "B2", "C1", "C2"],
        "required": False,
    },
    {"key": "task_type", "label_en": "Task type", "label_ar": "نوع المهمة", "type": "string", "max_length": 120, "required": False},
    {"key": "task_prompt", "label_en": "Task prompt", "label_ar": "نص المهمة", "type": "text", "max_length": 2000, "required": False},
    {"key": "notes", "label_en": "Notes", "label_ar": "ملاحظات", "type": "text", "max_length": 2000, "required": False, "personal_data": False},
]

ALLOWED_FIELD_TYPES = ("string", "text", "integer", "date", "language", "enum")

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")

# Missing-value sentinel kept EXACTLY as the existing analysis convention
# (stats.compute_group_frequency) — never change the spelling.
UNCATEGORISED = "(uncategorised)"


class SchemaError(ValueError):
    """A structurally invalid project schema (raises — the schema, not the
    metadata, is wrong)."""


class MetadataValueError(ValueError):
    """One value violates its schema field's type/range/vocabulary."""


def default_project_schema() -> dict:
    """A fresh copy of the D2 default profile (never a shared mutable dict)."""
    import copy

    return {"version": DEFAULT_SCHEMA_VERSION, "fields": copy.deepcopy(_DEFAULT_FIELDS)}


# --------------------------------------------------------------------------- #
# Schema normalization (D2 / A3)
# --------------------------------------------------------------------------- #


def normalize_project_schema(raw: dict) -> dict:
    """Validate/repair a project schema; fields are sorted stable by key.

    Raises ``SchemaError`` (a ``ValueError``) for: unknown field types, enum
    fields without a non-empty values list, malformed keys (must be
    lower-snake-case — Sketch Engine's case-sensitivity warning, S6),
    duplicate keys, non-dict field entries, or an unparseable top level.

    Repairs (additive-only, per D2): missing labels fall back to the key,
    missing booleans to False, version to DEFAULT_SCHEMA_VERSION. Unknown
    top-level keys are preserved (forward compatibility).
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise SchemaError("metadata schema must be a JSON object")
    fields_raw = raw.get("fields", [])
    if not isinstance(fields_raw, list):
        raise SchemaError("schema 'fields' must be a list")
    if not fields_raw:
        raise SchemaError("schema 'fields' must not be empty")

    seen: set[str] = set()
    out_fields: list[dict[str, Any]] = []
    for f in fields_raw:
        if not isinstance(f, dict):
            raise SchemaError(f"schema field entry is not an object: {f!r}")
        key = str(f.get("key", "")).strip()
        if not key or not _KEY_RE.match(key):
            raise SchemaError(
                f"schema key {key!r} is invalid — keys must be lower-snake-case "
                f"(letters/digits/underscore, starting with a letter)"
            )
        if key in seen:
            raise SchemaError(f"duplicate schema key: {key!r}")
        seen.add(key)
        ftype = str(f.get("type", "")).strip()
        if ftype not in ALLOWED_FIELD_TYPES:
            raise SchemaError(
                f"field {key!r}: unknown type {ftype!r} — allowed types: "
                + ", ".join(ALLOWED_FIELD_TYPES)
            )
        field_out: dict[str, Any] = {"key": key, "type": ftype}
        field_out["label_en"] = str(f.get("label_en") or _title_from_key(key))
        field_out["label_ar"] = str(f.get("label_ar") or "")
        field_out["required"] = bool(f.get("required", False))
        field_out["personal_data"] = bool(f.get("personal_data", False))
        if ftype == "enum":
            values = f.get("values")
            if not isinstance(values, list) or not values:
                raise SchemaError(f"enum field {key!r} needs a non-empty 'values' list")
            canon: list[str] = []
            seen_vals: set[str] = set()
            for v in values:
                sv = str(v).strip()
                if not sv:
                    raise SchemaError(f"enum field {key!r} has an empty value")
                if sv.lower() in seen_vals:
                    raise SchemaError(f"enum field {key!r} has a duplicate value (case-insensitive): {sv!r}")
                seen_vals.add(sv.lower())
                canon.append(sv)
            field_out["values"] = canon
        if ftype in ("string", "text"):
            ml = f.get("max_length")
            if ml is not None:
                try:
                    field_out["max_length"] = max(1, int(ml))
                except (TypeError, ValueError) as e:
                    raise SchemaError(f"field {key!r}: invalid max_length {ml!r}") from e
        if ftype == "integer":
            for bound in ("min", "max"):
                if f.get(bound) is not None:
                    try:
                        field_out[bound] = int(f[bound])
                    except (TypeError, ValueError) as e:
                        raise SchemaError(f"field {key!r}: invalid {bound} {f.get(bound)!r}") from e
            if "min" in field_out and "max" in field_out and field_out["min"] > field_out["max"]:
                raise SchemaError(f"field {key!r}: min > max")
        out_fields.append(field_out)

    out_fields.sort(key=lambda f: f["key"])  # stable: keys are unique
    out = {"version": int(raw.get("version") or DEFAULT_SCHEMA_VERSION), "fields": out_fields}
    for k, v in raw.items():
        if k not in ("version", "fields"):
            out[k] = v
    return out


def _title_from_key(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


def ensure_default_schema(project) -> dict:
    """Seed the D2 default profile without clobbering (D2/A1).

    Called from project-create and lazily on first schema read. A project
    whose ``metadata_schema`` already carries a fields list is normalized and
    returned AS IS (plus repairs); an empty/absent schema gets the default.
    The JSON column is REASSIGNED (never mutated in place) so SQLAlchemy
    change detection fires.
    """
    raw = getattr(project, "metadata_schema", None)
    if isinstance(raw, dict) and isinstance(raw.get("fields"), list) and raw["fields"]:
        schema = normalize_project_schema(raw)
        project.metadata_schema = schema  # reassign — repair results persist
        return schema
    schema = default_project_schema()
    if isinstance(raw, dict):
        preserved = {k: v for k, v in raw.items() if k not in ("fields", "version")}
        schema = {**preserved, **schema}
    project.metadata_schema = schema  # reassign — the seed must persist
    return schema


# --------------------------------------------------------------------------- #
# Value normalization + validation (D5)
# --------------------------------------------------------------------------- #

_DATE_RE = re.compile(r"^\d{4}(-\d{2})?(-\d{2})?$")


def _clean_str(value: Any) -> str:
    """Trim + collapse internal runs of whitespace (D5), unicode-safe."""
    s = str(value)
    return re.sub(r"\s+", " ", s).strip()


def _norm_enum(field: dict, value: Any) -> str:
    s = _clean_str(value)
    for v in field.get("values", []):
        if s.casefold() == str(v).casefold():
            return str(v)  # canonical casing from the schema
    # Unknown enum value: REPORTED, never coerced (D5) — and never rejected:
    # D3 makes only type violations hard errors, and legacy corpora tag
    # genre="cats"-style free values every day. EnumMismatchError propagates so
    # callers can surface a soft warning; the trimmed value is stored.
    raise EnumMismatchError(
        f"unknown value {s!r} — allowed values: {', '.join(str(v) for v in field.get('values', []))}"
    )


class EnumMismatchError(ValueError):
    """An enum value outside the controlled vocabulary — soft, never hard."""


def _norm_date(field: dict, value: Any) -> str:
    s = _clean_str(value)
    if not _DATE_RE.match(s):
        raise MetadataValueError(
            f"{s!r} is not an ISO 8601 date — use YYYY-MM-DD, YYYY-MM or YYYY"
        )
    parts = s.split("-")
    try:
        year = int(parts[0])
        month = int(parts[1]) if len(parts) > 1 else None
        day = int(parts[2]) if len(parts) > 2 else None
    except ValueError as e:
        raise MetadataValueError(f"{s!r} is not an ISO 8601 date") from e
    if not 1 <= year <= 9999:
        raise MetadataValueError(f"{s!r}: year out of range")
    if month is not None and not 1 <= month <= 12:
        raise MetadataValueError(f"{s!r}: month out of range")
    if day is not None:
        try:
            _date(year, month or 1, day)
        except ValueError as e:
            raise MetadataValueError(f"{s!r}: invalid calendar date") from e
    return s


def _language_reverse_names() -> dict[str, str]:
    """English language names → ISO 639-1/3 codes, from babel's own data
    (no new dependency). Built lazily and cached — 'Arabic' → 'ar',
    'English' → 'en', 'German' → 'de', … so existing free-text L1 values
    such as "Arabic" (the engine's own v1.2.0 docstring example) resolve
    instead of being rejected."""
    global _LANGUAGE_NAME_LOOKUP
    if _LANGUAGE_NAME_LOOKUP is None:
        lookup: dict[str, str] = {}
        try:
            from babel import Locale

            en = Locale("en")
            for code, display in (en.languages or {}).items():
                name = str(display).strip().lower()
                if name and name not in lookup:
                    lookup[name] = str(code).lower()
        except Exception:
            lookup = {}
        _LANGUAGE_NAME_LOOKUP = lookup
    return _LANGUAGE_NAME_LOOKUP


_LANGUAGE_NAME_LOOKUP: dict[str, str] | None = None


def _norm_language(field: dict, value: Any) -> str:
    """Language fields ACCEPT generously and never reject (v2.0.13-rc1):

    * ISO 639-1/-3 codes parse through babel ('ar', 'ara', 'ar_EG');
    * English language names resolve through babel's own display-name data
      ('Arabic' → 'ar', the resolved CODE is stored — machine-usable);
    * anything else ('Arabic (MSA)', 'Egyptian colloquial') is stored AS
      GIVEN with a soft warning — legacy free-text values must keep working.
    Raises only for genuinely empty input.
    """
    s = _clean_str(value)
    if not s:
        raise MetadataValueError("empty language value")
    # 1. Codes parse directly through babel.
    try:
        from babel import Locale

        Locale.parse(s)
        return s
    except Exception:
        pass
    # 2. English names resolve through babel's display data; store the CODE.
    resolved = _language_reverse_names().get(s.lower())
    if resolved:
        return resolved
    # 3. Unresolvable: keep as given (soft — callers surface the warning).
    raise EnumMismatchError(
        f"{s!r} is not an ISO 639 code or a known language name — stored as "
        "given (free-text language value)"
    )


def _closest_languages(bad: str) -> list[str]:
    cand = bad.lower().strip()
    known = ("ar", "ara", "en", "eng", "fr", "fra", "de", "deu", "es", "spa",
             "hi", "hin", "ur", "urd", "fa", "fas", "tr", "tur", "zh", "zho",
             "ja", "jpn", "ko", "kor", "ru", "rus", "pt", "por", "it", "ita")
    return [k for k in known if k.startswith(cand[:2]) and cand][:3]


_LANGUAGE_HINTS = _closest_languages


def _norm_integer(field: dict, value: Any) -> int:
    if isinstance(value, bool):
        raise MetadataValueError("expected an integer, got a boolean")
    if isinstance(value, int):
        n = value
    else:
        s = _clean_str(value)
        try:
            n = int(s)
        except ValueError as e:
            raise MetadataValueError(f"{value!r} is not an integer") from e
    lo = field.get("min")
    hi = field.get("max")
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        raise MetadataValueError(
            f"{n} out of range — must be between {lo if lo is not None else 'any'} "
            f"and {hi if hi is not None else 'any'}"
        )
    return n


def _norm_string(field: dict, value: Any) -> str:
    s = _clean_str(value)
    ml = field.get("max_length")
    if ml is not None and len(s) > ml:
        raise MetadataValueError(f"exceeds max_length {ml} ({len(s)} characters)")
    return s


def _normalize_value(field: dict, value: Any) -> Any:
    ftype = field["type"]
    if ftype == "enum":
        return _norm_enum(field, value)
    if ftype == "date":
        return _norm_date(field, value)
    if ftype == "language":
        return _norm_language(field, value)
    if ftype == "integer":
        return _norm_integer(field, value)
    if ftype in ("string", "text"):
        return _norm_string(field, value)
    raise MetadataValueError(f"unsupported field type {ftype!r}")


def validate_meta(schema: dict, meta: dict, *, strict: bool) -> tuple[dict, list[str]]:
    """Validate/normalize a metadata dict against the project schema.

    Returns ``(normalized_copy, errors)``.

    * ``strict=True`` (write/import paths): ``errors`` carries HARD errors
      only — type violations INSIDE schema-defined keys (D3). Keys outside
      the schema are custom fields: they pass through untouched and never
      reject. The caller turns a non-empty list into a 422 and writes
      nothing.
    * ``strict=False`` (display paths): the same checks run but every
      finding is a soft warning; the ORIGINAL value is kept in the copy so
      legacy data renders unchanged (D3).
    """
    fields = {f["key"]: f for f in (schema or {}).get("fields", [])}
    out: dict[str, Any] = {}
    errors: list[str] = []
    for key, value in (meta or {}).items():
        if value is None:
            continue  # cleared values never render
        field = fields.get(key)
        if field is None:
            out[key] = value  # custom field — pass through untouched
            continue
        if not isinstance(value, (str, int, float, bool)):
            msg = f"{key}: expected a scalar value for a '{field['type']}' field"
            if strict:
                errors.append(msg)
            out[key] = value
            continue
        try:
            out[key] = _normalize_value(field, value)
        except EnumMismatchError as e:
            # Controlled-vocabulary miss (enum) OR an unresolvable free-text
            # language value: a WARNING, not a rejection (D3/D5 + the v2.0.13-rc1
            # fix — legacy L1 values like "Arabic" must keep working). Stored
            # as given. On display paths the same finding is listed among the
            # soft warnings so the UI can flag it.
            if not strict:
                errors.append(f"{key}: {e}")
            out[key] = _clean_str(value)
        except MetadataValueError as e:
            msg = f"{key}: {e}"
            if strict:
                errors.append(msg)
            else:
                errors.append(msg)  # soft warning on display paths
            out[key] = value  # keep original — never corrupt stored data
    return out, errors


def schema_value_warnings(schema: dict, meta: dict) -> list[str]:
    """Soft findings for a metadata dict (S6/S8 consistency reporting):
    enum values outside the controlled vocabulary, and language values that
    resolve to neither an ISO 639 code nor a known language name (they are
    stored as given — never rejected). Custom keys are reported by the import
    layer separately (they are legal legacy data)."""
    warnings: list[str] = []
    fields = {f["key"]: f for f in (schema or {}).get("fields", [])}
    for key, value in (meta or {}).items():
        field = fields.get(key)
        if field is None or value in (None, ""):
            continue
        if field.get("type") == "enum":
            try:
                _norm_enum(field, value)
            except EnumMismatchError as e:
                warnings.append(f"{key}: {e}")
        elif field.get("type") == "language":
            try:
                _norm_language(field, value)
            except EnumMismatchError as e:
                warnings.append(f"{key}: {e}")
            except MetadataValueError:
                pass
    return warnings


def merge_meta(old: dict, patch: dict, schema: dict) -> tuple[dict, list[str]]:
    """Non-destructive merge with per-key normalization (the existing PATCH
    semantics, now validated).

    ``patch`` values win over ``old``; a patch key explicitly set to ``None``
    CLEARS that key. Returns the merged dict + hard-error strings (see
    ``validate_meta``) — the caller rejects the write when the list is
    non-empty.
    """
    merged: dict[str, Any] = dict(old or {})
    cleared: list[str] = []
    for key, value in (patch or {}).items():
        if value is None:
            merged.pop(key, None)  # explicit null CLEARS the field
            cleared.append(key)
    patch_clean = {k: v for k, v in (patch or {}).items() if k not in cleared}
    norm, errors = validate_meta(schema, patch_clean, strict=True)
    merged.update(norm)
    return merged, errors


def schema_field(schema: dict, key: str) -> dict | None:
    for f in (schema or {}).get("fields", []):
        if f.get("key") == key:
            return f
    return None


def personal_data_keys(schema: dict) -> set[str]:
    """Keys the researcher flagged ``personal_data: true`` — excluded from
    every export and every AI-tool output unless explicitly opted in (D5/S7)."""
    return {
        f["key"]
        for f in (schema or {}).get("fields", [])
        if isinstance(f, dict) and f.get("personal_data")
    }


# --------------------------------------------------------------------------- #
# Coverage (S1 — representativeness reporting; D-UI4; AI snapshot E4)
# --------------------------------------------------------------------------- #


def describe_coverage(docs_meta: list[dict], schema: dict) -> dict:
    """Per-field completeness for a corpus's documents.

    ``{total_documents, fields: {key: {filled, missing, total, pct,
    value_counts_top}}, custom_fields: [{key, documents}]}``.

    Missing = key absent or empty; every missing value counts under the
    existing "(uncategorised)" convention at analysis time — never silently
    dropped (S8). ``personal_data`` fields report the coverage PERCENTAGE but
    hide their value distribution (privacy, S7).
    """
    fields = {f["key"]: f for f in (schema or {}).get("fields", [])}
    total = len(docs_meta or [])
    out_fields: dict[str, dict] = {}
    for key, field in fields.items():
        filled = 0
        counts: Counter = Counter()
        for meta in docs_meta or []:
            value = (meta or {}).get(key)
            if value in (None, ""):
                continue
            filled += 1
            counts[str(value)] += 1
        entry: dict[str, Any] = {
            "filled": filled,
            "missing": total - filled,
            "total": total,
            "pct": round(filled / total * 100, 1) if total else 0.0,
            "label_en": field.get("label_en", key),
            "label_ar": field.get("label_ar", ""),
            "type": field.get("type"),
        }
        if field.get("personal_data"):
            entry["value_counts_top"] = []
            entry["values_hidden"] = True  # privacy: never expose the values
        else:
            entry["value_counts_top"] = [
                {"value": v, "count": n} for v, n in counts.most_common(10)
            ]
        out_fields[key] = entry

    custom: Counter = Counter()
    for meta in docs_meta or []:
        for key in (meta or {}).keys():
            if key not in fields and (meta or {}).get(key) is not None:
                custom[key] += 1
    return {
        "total_documents": total,
        "fields": out_fields,
        "custom_fields": [
            {"key": k, "documents": n} for k, n in custom.most_common()
        ],
    }
