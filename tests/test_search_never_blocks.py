"""Search must answer at once, whatever the embedding model is doing.

The model used to be loaded inside the search request, itself an ``async def``:
when it could not be downloaded, every search retried for ~40 s and froze the
whole app meanwhile, down to the video being played.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from app import db as db_mod
from app import indexer


@pytest.fixture
def library(monkeypatch):
    """One transcribed content, and a fresh model-loading state."""
    db_mod.init()
    if not db_mod.VEC_OK:
        pytest.skip("sqlite-vec unavailable")
    with db_mod._LOCK:
        for table in ("contents", "transcript_segments", "transcript_chunks", "vec_chunks"):
            db_mod._conn.execute(f"DELETE FROM {table}")
        db_mod._conn.commit()
    db_mod.content_upsert({
        "id": "c1", "source": "yt", "source_id": "c1", "url": "", "title": "NAS",
        "description": "", "channel": "Ch", "channel_url": "", "duration_seconds": 60,
        "uploaded_at": "", "downloaded_at": 1.0, "filepath": "/tmp/c1.mp4", "filesize": 1,
        "thumbnail_path": "", "watch_id": None, "kind": "video", "transcript_status": "done",
        "index_status": "done", "language": "fr", "lifecycle": "ready",
    })
    db_mod.segments_replace("c1", [(0, 9000, "une sauvegarde testée")])
    chunk, = db_mod.chunks_insert("c1", [(0, 9000, "une sauvegarde testée")])
    db_mod.vec_insert([(chunk, indexer._serialize([1.0] + [0.0] * (db_mod.EMBED_DIM - 1)))])

    for name, value in {"_model": None, "_loader": None, "_load_failed_at": None}.items():
        monkeypatch.setattr(indexer, name, value)
    monkeypatch.setattr(indexer, "_LOAD_GRACE_S", 0.05)


class _Model:
    def embed(self, texts, batch_size=32):
        return [[1.0] + [0.0] * (db_mod.EMBED_DIM - 1) for _ in texts]


def _search(q="sauvegarde"):
    t0 = time.monotonic()
    r = indexer.search(q)
    return r, time.monotonic() - t0


def test_answers_from_words_while_the_model_loads(library, monkeypatch):
    release = threading.Event()
    loads = []

    def slow_load():
        if indexer._model is None:
            loads.append(1)
            release.wait(10)
            indexer._model = _Model()
        return indexer._model

    monkeypatch.setattr(indexer, "_get_model", slow_load)
    r, took = _search()
    assert took < 1
    assert r["semantic_state"] == "loading" and r["semantic"] is False
    assert [x["id"] for x in r["results"]] == ["c1"]

    # Later searches don't wait again, and don't start a second download.
    monkeypatch.setattr(indexer, "_LOAD_GRACE_S", 0.0)
    for _ in range(5):
        assert _search()[0]["semantic_state"] == "loading"
    assert len(loads) == 1

    release.set()
    indexer._loader.join(5)
    r, _ = _search("backup")  # no such word in the transcript: found by meaning
    assert r["semantic"] is True and [x["id"] for x in r["results"]] == ["c1"]


def test_model_already_on_disk_makes_the_first_search_complete(library, monkeypatch):
    monkeypatch.setattr(indexer, "_LOAD_GRACE_S", 5.0)

    def quick_load():
        if indexer._model is None:
            time.sleep(0.05)
            indexer._model = _Model()
        return indexer._model

    monkeypatch.setattr(indexer, "_get_model", quick_load)
    r, _ = _search("backup")
    assert r["semantic_state"] == "ready" and r["count"] == 1


def test_failed_load_is_not_retried_on_every_search(library, monkeypatch):
    attempts = []

    def broken():
        attempts.append(1)
        raise RuntimeError("no network")

    monkeypatch.setattr(indexer, "_get_model", broken)
    monkeypatch.setattr(indexer, "_LOAD_GRACE_S", 5.0)
    for _ in range(4):
        r, took = _search()
        assert took < 1 and r["semantic_state"] == "unavailable" and r["count"] == 1
    assert len(attempts) == 1

    # …but it does get another chance later.
    monkeypatch.setattr(indexer, "_LOAD_RETRY_S", 0.0)
    _search()
    assert len(attempts) == 2


# --- the event loop --------------------------------------------------------
async def _request(app, method, path, body=b""):
    """The smallest possible ASGI client (no httpx in the dev requirements)."""
    path, _, query = path.partition("?")
    status = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])

    await app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "path": path, "raw_path": path.encode(), "query_string": query.encode(), "scheme": "http",
        "headers": [(b"content-type", b"application/json")], "client": ("t", 1), "server": ("t", 80),
        "root_path": "",
    }, receive, send)
    return status[0]


@pytest.mark.parametrize("target, attr, method, path, body", [
    ("app.indexer", "search", "GET", "/api/search?q=nas", b""),
    ("app.indexer", "related", "GET", "/api/library/c1/related", b""),
    ("app.plugins.builtin.ytdlp_source", "extract_url", "POST", "/api/extract", b'{"url":"https://x.invalid"}'),
    ("app.digest", "build", "GET", "/api/digest", b""),
    ("app.llm", "test_connection", "POST", "/api/intelligence/test", b""),
    ("app.notify", "send_test", "POST", "/api/notifications/test", b'{"urls":["json://x.invalid"]}'),
])
def test_a_slow_request_does_not_freeze_the_others(library, monkeypatch, target, attr, method, path, body):
    pytest.importorskip("yt_dlp")  # installed in the image, not in requirements.txt
    from app.main import app

    def slow(*args, **kwargs):
        time.sleep(0.6)
        return (True, "ok") if attr in ("test_connection", "send_test") else {}

    monkeypatch.setattr(f"{target}.{attr}", slow)

    async def scenario():
        # Timed from before the slow request starts: a blocked loop stalls the
        # sleep below, so a clock started after it would see nothing.
        t0 = time.monotonic()
        pending = asyncio.create_task(_request(app, method, path, body))
        await asyncio.sleep(0.05)
        assert await _request(app, "GET", "/api/disk") == 200
        waited = time.monotonic() - t0
        assert await pending == 200
        return waited

    assert asyncio.run(scenario()) < 0.4
