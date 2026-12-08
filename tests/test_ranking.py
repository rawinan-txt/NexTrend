"""Leaderboard ranking (D49): competition ranks on Google bucket floors; peaks never summed."""

from datetime import timedelta

from nextrend.analytics.ranking import competition_rank


def test_competition_rank_ties_share_a_rank_and_skip():
    items = [("b", 500), ("a", 2000), ("c", 500), ("d", None), ("e", 100)]
    ranked, unranked = competition_rank(items, lambda i: i[1], lambda i: i[0])
    assert [(r.rank, r.item[0], r.tied) for r in ranked] == [
        (1, "a", False),
        (2, "b", True),  # tie broken by name only for display order
        (2, "c", True),
        (4, "e", False),  # 1, 2, 2, 4: competition ranking
    ]
    assert unranked == [("d", None)]  # no bucket, never ranked


def test_competition_rank_empty():
    assert competition_rank([], lambda i: i, str) == ([], [])


def test_peaks_take_the_maximum_and_never_sum(tmp_path):
    from nextrend.analytics.text import normalize_query
    from nextrend.collectors import trending_rss as tr
    from nextrend.dashboard import data
    from nextrend.storage.db import Database, utcnow
    from tests.test_trending_rss import feed

    start = utcnow() - timedelta(hours=2)
    with Database(tmp_path / "t.duckdb") as db:
        db.init_schema()
        for i, items in enumerate(
            [
                [("ราคาทอง วันนี้", "200+"), ("โรงแรม เชียงใหม่", "1000+")],
                [("ราคาทอง วันนี้", "5,000+"), ("โรงแรม เชียงใหม่", "1000+")],
                [("ราคาทอง วันนี้", "500+")],
            ]
        ):
            payload = feed(*items)
            tr.fetch_trending(
                db,
                get=lambda u, p=payload: (200, p),
                now=lambda i=i: start + timedelta(minutes=15 * i),
            )
        gold_key, hotel_key = normalize_query("ราคาทอง วันนี้"), normalize_query("โรงแรม เชียงใหม่")
        latest = data.trending_peaks(db)
        assert set(latest) == {gold_key}  # newest snapshot only
        assert latest[gold_key].peak_floor == 500
        week = data.trending_peaks(db, utcnow() - timedelta(days=7))
        gold = week[gold_key]
        assert (gold.peak_floor, gold.peak_traffic, gold.n_in_window) == (5000, "5,000+", 3)
        assert gold.peak_at == start + timedelta(minutes=15)  # when the peak was reported
        hotel = week[hotel_key]
        assert (hotel.peak_floor, hotel.n_in_window) == (1000, 2)  # 1000, not 2000
        assert hotel.peak_at == start  # first snapshot reporting the peak
