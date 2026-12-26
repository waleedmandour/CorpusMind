"""v2.0.12 — the frozen-bundle model loader must actually load, not degrade.

Field report (v2.0.11 installers): POS shows 'X' for every token in every
corpus, English or Arabic. English root cause, reproduced on the shipped
AppImage's engine sidecar (34/34 tokens stored pos='X', pos_fine=''):

  1. ``spacy.load(name)`` → E050 in a PyInstaller-frozen app:
     ``spacy.util.is_package()`` requires the model wheel's pip metadata
     (``importlib.metadata.distribution``) and PyInstaller does not collect
     ``.dist-info`` for hidden-imported model packages.
  2. ``spacy.load(<package dir>)`` (the old strategies 2 and 3) → E053
     "Could not read config file": config.cfg lives in the versioned
     subdir (``en_core_web_sm/en_core_web_sm-3.8.0/``), not at the package
     root — only the model package's own ``__init__.py`` knows how to
     descend into it.

Both fallbacks then fell through to ``spacy.blank()`` and every token
stored pos='X'. The loader now (a) calls the model package's own ``load()``
— metadata-free, and exactly what ``spacy.util.load_model_from_package``
does in a normal environment — and (b) on the filesystem path, loads the
resolved versioned data dir instead of the package root.

These tests pin the load contract with the REAL ``en_core_web_sm`` (CI
installs it in the engine job and the release build jobs); they skip
cleanly when the model is not installed. The Arabic side of the same
report is a missing data pack, not a loader bug — the in-app installer
covers it (verified end-to-end on the v2.0.11 engine) and the honest
degraded recording is pinned by test_degraded_tagging.py.
"""
from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("spacy")
pytest.importorskip("en_core_web_sm")

from nlp.general.pipeline import SpaCyPipeline, _versioned_model_dir

SMOKE = "The quick brown fox jumps over the lazy dog."


def _upos(nlp: Any) -> set[str]:
    return {t.pos_ for t in nlp(SMOKE) if t.pos_}


class TestFrozenModelLoad:
    def test_package_root_path_is_not_directly_loadable(self) -> None:
        """Pins the E053 shape: spacy.load() on a model PACKAGE ROOT fails.

        The pre-2.0.12 strategies 2/3 did exactly this. If spaCy ever
        changes its package layout this test goes red and the fallback
        logic must follow."""
        import en_core_web_sm
        import spacy

        root = Path(next(iter(en_core_web_sm.__path__)))
        assert (root / "config.cfg").exists() is False
        with pytest.raises(Exception, match="E053"):
            spacy.load(str(root))

    def test_versioned_model_dir_resolves_to_config(self) -> None:
        import en_core_web_sm

        root = Path(next(iter(en_core_web_sm.__path__)))
        versioned = _versioned_model_dir(root, "en_core_web_sm")
        assert versioned is not None
        assert versioned != root
        assert (versioned / "config.cfg").exists()

    def test_versioned_model_dir_accepts_bare_data_dir(self, tmp_path: Path) -> None:
        """A dir with config.cfg at the root loads as-is (downloaded model
        folders, manual installs) — the resolver must return it unchanged."""
        import shutil

        import en_core_web_sm

        src = Path(next(iter(en_core_web_sm.__path__)))
        versioned_src = _versioned_model_dir(src, "en_core_web_sm")
        assert versioned_src is not None
        bare = tmp_path / "some_model"
        shutil.copytree(versioned_src, bare)
        assert _versioned_model_dir(bare, "some_model") == bare
        assert _versioned_model_dir(tmp_path / "nope", "some_model") is None

    def test_module_loader_tags_real_pos(self) -> None:
        """Strategy 2 path: the package's own load() yields a full pipeline."""
        mod = importlib.import_module("en_core_web_sm")
        nlp = mod.load()
        upos = _upos(nlp)
        assert {"NOUN", "VERB", "DET"} <= upos

    def test_pipeline_survives_load_by_name_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Simulate the frozen app: spacy.load(name) raises E050 (no pip
        metadata for the model wheel). The pipeline must still load the
        real model via the package's own loader: degraded=False, real UPOS."""
        import spacy

        real_load = spacy.load

        def frozen_load(name: object, *a: object, **k: object) -> object:
            if isinstance(name, str):
                raise OSError(f"[E050] Can't find model '{name}' (simulated frozen env)")
            return real_load(name, *a, **k)  # type: ignore[arg-type]

        monkeypatch.setattr(spacy, "load", frozen_load)
        p = SpaCyPipeline("en_core_web_sm", "en")
        p._load()
        assert p.info() is not None and p.info().degraded is False
        assert "NOUN" in _upos(p._nlp)

    def test_pipeline_survives_all_spacy_load_failures(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Harsher freeze simulation: spacy.load() raises for EVERY argument
        form (name and path). Strategy 2 must win without touching it —
        the package's own load() reaches spacy.util.load_model_from_path
        directly, so a broken spacy.load() cannot starve it."""
        import spacy

        def frozen_load(name: object, *a: object, **k: object) -> object:
            raise OSError("[E050]/[E053] simulated frozen env")

        monkeypatch.setattr(spacy, "load", frozen_load)
        p = SpaCyPipeline("en_core_web_sm", "en")
        p._load()
        assert p.info() is not None and p.info().degraded is False
        assert "NOUN" in _upos(p._nlp)
