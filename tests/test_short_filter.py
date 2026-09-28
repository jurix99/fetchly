"""The "exclude shorts" subscription filter.

Shorts can run up to 3 minutes, and a watch job downloads them through a plain
/watch?v= URL, so neither the old "≤ 60 s" rule nor the "/shorts/" URL check
caught the longer ones: they were downloaded despite the filter. Past 60 s a
short is recognised by its portrait frame.
"""

from __future__ import annotations

import pytest

pytest.importorskip("yt_dlp")  # installed in the image, not in requirements.txt

from app.plugins.builtin import ytdlp_source as src

NO_SHORTS = {**src._DEFAULT_FILTERS, "exclude_shorts": True}
WATCH = "https://www.youtube.com/watch?v=abc123"


def _info(duration, width=None, height=None, formats=None):
    d = {"id": "abc123", "title": "t", "original_url": WATCH, "duration": duration}
    if width:
        d["width"], d["height"] = width, height
    if formats is not None:
        d["formats"] = formats
    return d


def test_long_vertical_short_is_rejected():
    """The regression: a 2-min short fetched through its /watch?v= URL."""
    assert src.passes_filters(_info(120, 1080, 1920), NO_SHORTS) == (False, "short")


def test_portrait_read_from_formats_when_top_level_missing():
    # At match_filter time yt-dlp has not picked a format yet: only `formats`.
    fmts = [
        {"format_id": "140", "acodec": "mp4a"},  # audio, no dimensions
        {"format_id": "134", "width": 360, "height": 640},
        {"format_id": "137", "width": 1080, "height": 1920},
    ]
    assert src.passes_filters(_info(150, formats=fmts), NO_SHORTS)[0] is False


def test_landscape_video_of_same_length_is_kept():
    assert src.passes_filters(_info(150, 1920, 1080), NO_SHORTS) == (True, "")


def test_vertical_video_longer_than_3_min_is_kept():
    assert src.passes_filters(_info(600, 1080, 1920), NO_SHORTS)[0] is True


def test_legacy_rules_still_apply():
    assert src.passes_filters(_info(45), NO_SHORTS) == (False, "short")
    short_url = {"id": "x", "title": "t", "url": "https://www.youtube.com/shorts/x"}
    assert src.passes_filters(short_url, NO_SHORTS) == (False, "short")


def test_flat_entry_without_dimensions_is_not_guessed():
    # Flat listings carry no frame size: leave it to the download-time check.
    assert src.passes_filters(_info(120), NO_SHORTS)[0] is True


def test_filter_off_keeps_shorts():
    assert src.passes_filters(_info(120, 1080, 1920), src._DEFAULT_FILTERS)[0] is True
