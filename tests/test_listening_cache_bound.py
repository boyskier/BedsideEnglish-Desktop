"""INF-12 — the generated-narration cache stops growing.

LOG-29b judged Android's in-memory `ListeningAudioCache` N/A on the grounds
that the desktop's disk cache is a superset: it survives restarts, its key is
wider, and it never expires. Checking that claim showed the strength was also
the weakness — nothing expires it because nothing deletes it either.

The key is (id, transcript, accent, pace, voice, model), so a learner who tries
the same drill in two accents at two paces has four clips of it. At roughly
200 KB each that grows without limit, and `package_dist.py` only keeps it out
of the distribution — on the learner's own disk nobody was cleaning up.
"""
from __future__ import annotations

import os
import time

from app.analysis import listening_drill


def _clip(directory, name: str, size: int, age_seconds: float = 0.0) -> str:
    path = os.path.join(str(directory), name)
    with open(path, "wb") as handle:
        handle.write(b"\0" * size)
    if age_seconds:
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
    return path


def test_a_cache_under_the_cap_is_left_alone(tmp_path):
    paths = [_clip(tmp_path, f"{i}.wav", 1000) for i in range(5)]
    assert listening_drill.prune_listening_cache(str(tmp_path), max_bytes=10_000) == []
    assert all(os.path.exists(p) for p in paths)


def test_eviction_takes_the_least_recently_used_first(tmp_path):
    oldest = _clip(tmp_path, "oldest.wav", 1000, age_seconds=9_000)
    middle = _clip(tmp_path, "middle.wav", 1000, age_seconds=6_000)
    newest = _clip(tmp_path, "newest.wav", 1000, age_seconds=10)

    removed = listening_drill.prune_listening_cache(str(tmp_path), max_bytes=2_500)
    assert removed == [oldest]
    assert not os.path.exists(oldest)
    assert os.path.exists(middle) and os.path.exists(newest)


def test_a_replayed_clip_is_not_evicted_on_its_birthday(tmp_path):
    """`_touch` is why this is least-recently-USED and not oldest-written.

    A clip the learner replays every day would otherwise be deleted for being
    old, and the next replay would pay for the same audio again — the exact
    cost this cache exists to avoid.
    """
    old_but_loved = _clip(tmp_path, "loved.wav", 1000, age_seconds=9_000)
    never_replayed = _clip(tmp_path, "ignored.wav", 1000, age_seconds=6_000)
    _clip(tmp_path, "recent.wav", 1000, age_seconds=10)

    listening_drill._touch(old_but_loved)

    removed = listening_drill.prune_listening_cache(str(tmp_path), max_bytes=2_500)
    assert removed == [never_replayed]
    assert os.path.exists(old_but_loved)


def test_the_clip_just_written_is_never_the_one_evicted(tmp_path):
    """A cache that deletes the file it was asked for is worse than no cache."""
    fresh = _clip(tmp_path, "fresh.wav", 4_000, age_seconds=0)
    older = _clip(tmp_path, "older.wav", 1_000, age_seconds=9_000)

    removed = listening_drill.prune_listening_cache(
        str(tmp_path), keep=fresh, max_bytes=1_000)
    assert removed == [older]
    assert os.path.exists(fresh), "evicted the clip the caller is about to play"


def test_non_wav_files_are_not_touched(tmp_path):
    keeper = _clip(tmp_path, "notes.txt", 50_000, age_seconds=9_999)
    _clip(tmp_path, "a.wav", 1_000, age_seconds=9_000)
    listening_drill.prune_listening_cache(str(tmp_path), max_bytes=100)
    assert os.path.exists(keeper)


def test_a_missing_directory_is_not_an_error(tmp_path):
    assert listening_drill.prune_listening_cache(
        os.path.join(str(tmp_path), "nope")) == []


def test_the_cap_is_stated_in_bytes_and_is_sane():
    cap = listening_drill.LISTENING_CACHE_MAX_BYTES
    assert 16 * 1024 * 1024 <= cap <= 1024 * 1024 * 1024
