"""A source that can't be read must say so.

yt-dlp runs with ``ignoreerrors``: when YouTube is unreachable a listing comes
back empty instead of raising. That empty list used to be read as "nothing new",
so a dead source looked freshly synced — and a brand-new "future videos only"
subscription was marked as seeded with nothing in the archive, which made the
next check download the whole channel.
"""

from __future__ import annotations

import pytest

pytest.importorskip("yt_dlp")  # installed in the image, not in requirements.txt

from app import jobs as jobs_mod
from app import store, watches
from app.plugins.builtin import ytdlp_source as src

CHANNEL = "https://www.youtube.com/@demo"
OFFLINE = (
    "ERROR: [youtube:tab] @demo/videos: Unable to download API page: "
    "<urlopen error [Errno -3] Temporary failure in name resolution>; please report "
    "this issue on  https://github.com/yt-dlp/yt-dlp/issues?q= , filling out …"
)
NO_SHORTS_TAB = "ERROR: [youtube:tab] @demo: This channel does not have a shorts tab"


@pytest.fixture
def youtube(monkeypatch, tmp_path):
    """A fake yt-dlp: set `pages[tab]` to a list of video ids, or to an error."""
    pages: dict[str, list[str] | str] = {"videos": [], "shorts": []}

    class FakeYDL:
        def __init__(self, opts):
            self.logger = opts.get("logger")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=False):
            page = pages.get(url.rsplit("/", 1)[-1], [])
            if isinstance(page, str):  # what ignoreerrors does: report, return None
                self.logger.error(page)
                return None
            return {"entries": [{"id": v, "title": v, "url": f"https://youtu.be/{v}"} for v in page]}

    monkeypatch.setattr(src, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(src, "_fetch_channel_avatar", lambda url, log: "")
    monkeypatch.setattr(store, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(store, "ARCHIVE_FILE", tmp_path / "archive.txt")
    monkeypatch.setattr(store, "WATCH_VIDEOS_DIR", tmp_path / "watch-videos")
    return pages


@pytest.fixture
def downloads(monkeypatch):
    """Record watch jobs instead of running them; `outcome` decides how they end."""
    started: list[jobs_mod.Job] = []

    class Done:
        def result(self):
            return None

    def submit(job):
        started.append(job)
        submit.outcome(job)
        return Done()

    def ok(job):
        job.status, job.downloaded = "done", 1

    submit.outcome = ok
    monkeypatch.setattr(jobs_mod, "submit_watch_job", submit)
    started_and_submit = type("D", (), {"started": started, "submit": submit})
    return started_and_submit


def _check(**kw):
    watch = store.add_watch(CHANNEL, title="Demo", **kw)
    return watch["id"], lambda: (watches.run_check(store.get_watch(watch["id"])),
                                 store.get_watch(watch["id"]))[1]


# --- the source is down ----------------------------------------------------
def test_unreachable_source_is_reported_not_up_to_date(youtube, downloads):
    youtube["videos"] = youtube["shorts"] = OFFLINE
    _, check = _check()
    w = check()
    assert w["last_error"].startswith("Connexion impossible")
    assert "name resolution" in w["last_error_detail"]
    assert "please report" not in w["last_error_detail"]
    assert w["last_result"] != "up to date"
    assert w["last_success"] is None


def test_recovery_clears_the_error_and_keeps_the_date(youtube, downloads):
    _, check = _check()
    healthy = check()
    assert healthy["last_error"] == "" and healthy["last_success"]

    youtube["videos"] = youtube["shorts"] = OFFLINE
    down = check()
    assert down["last_error"]
    assert down["last_success"] == healthy["last_success"]  # "since when"

    youtube["videos"] = youtube["shorts"] = []
    assert check()["last_error"] == ""


def test_channel_without_shorts_is_healthy(youtube, downloads):
    youtube["videos"], youtube["shorts"] = ["a"], NO_SHORTS_TAB
    _, check = _check()
    w = check()
    assert w["last_error"] == ""
    assert w["last_check"]["downloaded"] == 1


def test_one_broken_tab_still_downloads_the_other(youtube, downloads):
    youtube["videos"], youtube["shorts"] = ["a"], OFFLINE
    _, check = _check()
    w = check()
    assert [j.current_title for j in downloads.started] == ["a"]
    assert w["last_check"]["downloaded"] == 1
    assert w["last_error"]


# --- "future videos only" --------------------------------------------------
@pytest.mark.parametrize("broken_tab", ["videos", "shorts"])
def test_failed_seed_never_downloads_the_back_catalogue(youtube, downloads, broken_tab):
    """The regression: YouTube hiccups while the channel is being added."""
    youtube["videos"], youtube["shorts"] = ["old1", "old2"], ["old3"]
    healthy = youtube[broken_tab]
    youtube[broken_tab] = OFFLINE
    _, check = _check(backfill=False)
    w = check()
    assert w["seeded"] is False and w["last_error"]

    youtube[broken_tab] = healthy
    w = check()  # seeds for real this time
    assert w["seeded"] is True and w["last_error"] == ""
    youtube["videos"] = ["new", "old1", "old2"]
    check()
    assert [j.current_title for j in downloads.started] == ["new"]


# --- downloads that fail ---------------------------------------------------
def test_failed_downloads_are_not_counted_as_filtered(youtube, downloads):
    youtube["videos"] = ["a", "b"]

    def fail(job):
        if job.current_title == "a":  # yt-dlp swallowed it, per-video reason logged
            job.status, job.failed = "error", 1
            job.log.append("Failed: a (HTTP Error 403: Forbidden)")
        else:  # raised before anything was attempted
            job.status, job.error = "error", "Espace disque insuffisant"

    downloads.submit.outcome = fail
    _, check = _check()
    w = check()
    assert w["last_check"]["failed"] == 2
    assert w["last_check"]["rejected_by_filters"] == 0
    assert "403" in w["last_check"]["failure"]
    assert w["last_result"] == "2 failed"
    assert w["last_error"] == ""  # the source itself could be read


# --- what the user reads ---------------------------------------------------
@pytest.mark.parametrize("reason, expected", [
    ("[youtube] x: Sign in to confirm you’re not a bot. Use --cookies-from-browser", "cookies"),
    ("Unable to download API page: HTTP Error 429: Too Many Requests", "limite temporairement"),
    ("Unable to download webpage: HTTP Error 403: Forbidden", "refusé"),
    ("HTTP Error 503: Service Unavailable", "passager"),
    ("The playlist does not exist.", "introuvable"),
    ("HTTPSConnection: Read timed out.", "Connexion impossible"),
    ("something nobody has seen before", "n'a pas pu être lue"),
])
def test_errors_are_explained(reason, expected):
    assert expected in src.explain_listing_error(reason)
