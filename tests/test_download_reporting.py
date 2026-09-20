"""A download only counts when a file actually lands on disk.

Every yt-dlp call runs with ``ignoreerrors``, so a broken download does not
raise: yt-dlp swallows the error and still returns a healthy-looking info dict.
Trusting that dict is what let failures be recorded as finished downloads —
jobs marked "done", a filename in the UI, an NFO written and a "downloaded"
notification sent, for a file that was never written.
"""

from __future__ import annotations

import pytest

pytest.importorskip("yt_dlp")  # installed in the image, not in requirements.txt

from app import jobs as jobs_mod
from app.plugins.builtin import ytdlp_source as src


class _StubYDL:
    """Only the one method _downloaded_path uses."""

    def __init__(self, name: str) -> None:
        self._name = name

    def prepare_filename(self, result):  # noqa: ANN001
        return self._name


# --- _downloaded_path ------------------------------------------------------
def test_missing_file_is_not_a_download(tmp_path):
    """The regression: a plausible info dict but nothing on disk."""
    guess = str(tmp_path / "Une vidéo [abc123].mp4")
    result = {"id": "abc123", "title": "Une vidéo"}
    assert src._downloaded_path(_StubYDL(guess), result, "MP4") is None


def test_file_on_disk_is_reported(tmp_path):
    f = tmp_path / "Une vidéo [abc123].mp4"
    f.write_bytes(b"data")
    result = {"id": "abc123"}
    assert src._downloaded_path(_StubYDL(str(f)), result, "MP4") == str(f)


def test_postprocessed_path_wins_over_the_guess(tmp_path):
    """Merging can fall back to mkv, and audio extraction rewrites the
    extension, so the path yt-dlp recorded beats the one we would guess."""
    real = tmp_path / "Une vidéo [abc123].mkv"
    real.write_bytes(b"data")
    guess = str(tmp_path / "Une vidéo [abc123].webm")  # never written
    result = {"id": "abc123", "requested_downloads": [{"filepath": str(real)}]}
    assert src._downloaded_path(_StubYDL(guess), result, "MP4") == str(real)


def test_stale_recorded_path_still_needs_the_file(tmp_path):
    result = {"requested_downloads": [{"filepath": str(tmp_path / "gone.mp4")}]}
    assert src._downloaded_path(_StubYDL(""), result, "MP4") is None


# --- _ErrorCapture ---------------------------------------------------------
def test_capture_keeps_errors_and_dedupes():
    cap = src._ErrorCapture()
    cap.info("ignored")
    cap.warning("ignored")
    cap.error("ERROR: Requested format is not available")
    cap.error("ERROR: Requested format is not available")
    cap.error("ERROR: fragment 3 not found")
    assert len(cap.messages) == 3
    summary = cap.summary()
    assert summary.count("Requested format") == 1
    assert "fragment 3" in summary


def test_capture_strips_colour_without_eating_the_message():
    cap = src._ErrorCapture()
    cap.error("[0;31mERROR:[0m [youtube] abc123: Requested format is not available")
    assert cap.messages == ["[youtube] abc123: Requested format is not available"]
    assert "" not in cap.summary()


def test_deprecation_notices_are_not_failures():
    """yt-dlp sends its deprecation notices down the error channel; treating
    those as failures would turn an ordinary skip into a reported breakage."""
    cap = src._ErrorCapture()
    cap.error("[0;31mDeprecated Feature:[0m Support for Python 3.10 has been deprecated")
    cap.error("Deprecation warning: --foo is gone")
    assert cap.messages == []


def test_capture_summary_is_bounded_and_resettable():
    cap = src._ErrorCapture()
    cap.error("x" * 900)
    assert len(cap.summary()) <= 300
    cap.reset()
    assert cap.messages == []
    assert "sans message" in cap.summary()


# --- job outcome -----------------------------------------------------------
def _job(**kw) -> jobs_mod.Job:
    return jobs_mod.Job(id="j1", url="https://example.invalid/v", quality="1080", **kw)


def test_run_where_everything_failed_is_an_error(monkeypatch):
    monkeypatch.setattr(jobs_mod, "_persist", lambda job: None)
    job = _job(total=1, downloaded=0, failed=1)
    jobs_mod._finalize_run(job)
    assert job.status == "error"
    assert job.error and "aucun fichier" in job.error


def test_partial_success_still_completes(monkeypatch):
    monkeypatch.setattr(jobs_mod, "_persist", lambda job: None)
    job = _job(total=1, downloaded=2, failed=1)
    jobs_mod._finalize_run(job)
    assert job.status == "done"


def test_nothing_matched_is_not_an_error(monkeypatch):
    """A playlist where every entry was filtered out downloaded nothing, but
    nothing broke either."""
    monkeypatch.setattr(jobs_mod, "_persist", lambda job: None)
    job = _job(total=1, downloaded=0, failed=0)
    jobs_mod._finalize_run(job)
    assert job.status == "done"
