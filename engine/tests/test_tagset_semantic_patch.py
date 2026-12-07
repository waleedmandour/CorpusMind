"""post-2.0.4: PATCH /corpora/{cid}/tagset must accept the USAS tagset.

The UI's tagset selector (AnalysisView POSPanel, TagsetSelector) offers USAS
for en/ar corpora, but the endpoint validated every choice with
kind="grammatical" — so selecting USAS always failed with HTTP 422 and the
choice could never be persisted.
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.asyncio


async def _make_corpus(ac: AsyncClient) -> str:
    r = await ac.post("/api/v1/projects", json={"name": "TS", "language": "en"})
    pid = r.json()["id"]
    r = await ac.post(f"/api/v1/projects/{pid}/corpora", json={"name": "C", "language": "en"})
    return r.json()["id"]


async def test_tagset_usas_is_persistable(tmp_path, monkeypatch):
    """Selecting USAS in the UI must persist (200), and an invalid
    grammatical tagset for the language must still 422."""
    import os

    os.environ["CORPUSMIND_DB_URL"] = "sqlite+aiosqlite:///:memory:"
    os.environ["CORPUSMIND_DATA_DIR"] = str(tmp_path / "data")
    monkeypatch.setenv("CORPUSMIND_DB_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("CORPUSMIND_DATA_DIR", str(tmp_path / "data"))
    from app.settings import get_settings

    get_settings.cache_clear()
    from storage.session import _engine, dispose_db

    if hasattr(_engine, "clear"):
        _engine.clear()
    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", timeout=60,
    ) as ac:
        async with app.router.lifespan_context(app):
            cid = await _make_corpus(ac)
            r = await ac.patch(f"/api/v1/corpora/{cid}/tagset", json={"tagset": "usas"})
            assert r.status_code == 200, r.text
            assert r.json()["tagset"] == "usas"

            # An invalid grammatical tagset for the language must still 422.
            r = await ac.patch(f"/api/v1/corpora/{cid}/tagset", json={"tagset": "calima"})
            assert r.status_code == 422
    await dispose_db()
