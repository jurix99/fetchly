"""Settings the UI offers must be saved, and must change what happens.

The default format was forgotten on reload, a subscription's format was ignored
(always MP4), and "check every N hours" on one subscription silently rewrote the
global interval for all of them.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

pytest.importorskip("yt_dlp")  # installed in the image, not in requirements.txt

from app import jobs, store, watches
from app.plugins.builtin import ytdlp_source as src
from app.routes import downloads as downloads_routes
from app.routes import settings as settings_routes
from app.routes import watches as watches_routes
from app.schemas import DownloadRequest, SettingsRequest, WatchRequest, WatchUpdate


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(store, "WATCH_VIDEOS_DIR", tmp_path / "watch-videos")
    monkeypatch.setattr(watches, "run_check", lambda watch: None)  # no thread, no network


def call(handler, *args):
    """Run a route handler and return its JSON body."""
    result = handler(*args)
    if asyncio.iscoroutine(result):
        result = asyncio.run(result)
    return json.loads(result.body)


def patch(watch_id, **fields):
    return call(watches_routes.update_watch, watch_id, WatchUpdate(**fields))


# --- global ----------------------------------------------------------------
def test_default_format_survives_a_reload():
    assert call(settings_routes.get_settings)["default_format"] == "MP4"
    call(settings_routes.set_settings, SettingsRequest(default_format="MKV"))
    assert call(settings_routes.get_settings)["default_format"] == "MKV"


def test_download_without_a_format_uses_the_default(monkeypatch):
    used = []
    monkeypatch.setattr(jobs, "create_download", lambda url, quality, fmt, *a, **k: used.append(fmt) or "j")
    monkeypatch.setattr(downloads_routes, "_disk_too_full", lambda: False)
    store.update_settings(default_format="M4A")
    call(downloads_routes.start_download, DownloadRequest(url="https://x.invalid"))
    call(downloads_routes.start_download, DownloadRequest(url="https://x.invalid", format="MKV"))
    assert used == ["M4A", "MKV"]


@pytest.mark.parametrize("model", [SettingsRequest, WatchUpdate])
def test_unknown_format_is_rejected(model):
    with pytest.raises(ValidationError):
        model(**{"default_format" if model is SettingsRequest else "format": "AVI"})


def test_interval_below_a_minute_is_rejected():
    with pytest.raises(ValidationError):
        WatchUpdate(check_interval_minutes=0)


# --- per subscription ------------------------------------------------------
def _downloaded_format(monkeypatch, watch_id):
    started = []

    class Done:
        def result(self):
            return None

    monkeypatch.setattr(src, "collect_new", lambda *a: (
        [{"id": "v", "title": "v", "url": "https://x.invalid"}],
        {"listed": 1, "rejected": 0, "errors": []},
    ))
    monkeypatch.setattr(src, "fetch_channel_avatar", lambda url, log: "")
    monkeypatch.setattr(jobs, "submit_watch_job", lambda job: started.append(job) or Done())
    watches._do_check(store.get_watch(watch_id))
    return started[0].fmt


def test_subscription_downloads_in_its_own_format(monkeypatch):
    """The regression: picking MP3 when subscribing still downloaded MP4 videos."""
    w = call(watches_routes.add_watch, WatchRequest(url="https://x.invalid/@music", format="MP3"))
    assert _downloaded_format(monkeypatch, w["id"]) == "MP3"


def test_subscription_without_a_format_follows_the_default(monkeypatch):
    w = store.add_watch("https://x.invalid/@a")
    store.update_settings(default_format="MKV")
    assert _downloaded_format(monkeypatch, w["id"]) == "MKV"


def test_one_subscription_interval_leaves_the_others_alone():
    a, b = store.add_watch("https://x.invalid/@a"), store.add_watch("https://x.invalid/@b")
    patch(a["id"], check_interval_minutes=720)
    assert store.get_settings()["watch_interval_minutes"] == 30
    assert store.get_watch(b["id"])["check_interval_minutes"] is None

    checked = (datetime.now(timezone.utc) - timedelta(minutes=45)).isoformat()
    a, b = ({**store.get_watch(w["id"]), "last_checked": checked} for w in (a, b))
    assert not watches._is_due(a, 30)  # its own 12 h
    assert watches._is_due(b, 30)  # the global 30 min


def test_null_goes_back_to_the_global_setting_and_omitted_is_untouched():
    w = store.add_watch("https://x.invalid/@a", fmt="MP3", check_interval_minutes=60)
    w = patch(w["id"], quality="720")
    assert (w["format"], w["check_interval_minutes"]) == ("MP3", 60)
    w = patch(w["id"], format=None, check_interval_minutes=None)
    assert (w["format"], w["check_interval_minutes"]) == (None, None)


def test_subscriptions_saved_by_an_older_version_still_run(monkeypatch):
    w = store.add_watch("https://x.invalid/@old")
    cfg = json.loads(store.CONFIG_FILE.read_text())
    for key in ("format", "check_interval_minutes"):
        del cfg["watches"][0][key]
    store.CONFIG_FILE.write_text(json.dumps(cfg))
    old = store.get_watch(w["id"])
    assert watches._is_due(old, 30) is True  # never checked
    assert _downloaded_format(monkeypatch, w["id"]) == "MP4"


@pytest.mark.parametrize("watch, due", [
    ({"enabled": False}, False),
    ({"last_checked": None}, True),
    ({"last_checked": "not a date"}, True),
])
def test_due_edge_cases(watch, due):
    assert watches._is_due(watch, 30) is due
