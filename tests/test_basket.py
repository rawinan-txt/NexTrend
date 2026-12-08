"""Keyword basket collector: config loading, batching, anchor scaling, resume, failures (offline)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

from nextrend.collectors import basket as bk

BASKET_TOML = """
[meta]
anchor = "A"
batch_size = 2

[categories]
products = "สินค้า"
travel = "ท่องเที่ยว"

[[group]]
id = "g1"
category = "products"
name = "Group 1"
gender = "female"
ages = ["18-24"]
keywords = ["A", "k1", "k2"]

[[group]]
id = "g2"
category = "travel"
name = "Group 2"
keywords = ["k3"]
"""


@pytest.fixture
def basket(tmp_path: Path) -> bk.Basket:
    p = tmp_path / "basket.toml"
    p.write_text(BASKET_TOML, encoding="utf-8")
    return bk.load_basket(p)


class FakeFetcher:
    """Returns 10 weeks; the anchor is 50 every week, other terms 25 (one partial last week)."""

    def __init__(self, fail_on: set[str] | None = None, rate_limit_on: set[str] | None = None):
        self.calls: list[list[str]] = []
        self.fail_on = fail_on or set()
        self.rate_limit_on = rate_limit_on or set()

    def fetch(self, terms, *, geo, timeframe, gprop):
        self.calls.append(list(terms))
        if self.rate_limit_on & set(terms):
            raise bk.RateLimited("429 Too Many Requests")
        if self.fail_on & set(terms):
            raise ConnectionError("boom")
        start = date(2026, 1, 4)
        pts = []
        for i in range(10):
            for t in terms:
                pts.append(bk.Point(t, start + timedelta(weeks=i), 50 if t == "A" else 25, i == 9))
        return pts


def _factory(path: Path):
    return lambda: duckdb.connect(str(path))


def test_shipped_basket_is_valid():
    b = bk.load_basket()
    assert b.anchor in b.by_text()
    assert len(b.keywords) >= 150
    assert set(k.category for k in b.keywords) == set(b.categories)


def test_load_basket_reads_groups_and_audience(basket):
    assert basket.anchor == "A"
    k1 = basket.by_text()["k1"]
    assert (k1.category_name, k1.gender, k1.ages) == ("สินค้า", "female", ("18-24",))
    assert basket.by_text()["k3"].gender == "all"


def test_duplicate_keyword_is_refused(tmp_path):
    p = tmp_path / "b.toml"
    p.write_text(BASKET_TOML.replace('keywords = ["k3"]', 'keywords = ["k1"]'), encoding="utf-8")
    with pytest.raises(bk.BasketError, match="k1"):
        bk.load_basket(p)


def test_unknown_age_band_is_refused(tmp_path):
    p = tmp_path / "b.toml"
    p.write_text(BASKET_TOML.replace('"18-24"', '"teens"'), encoding="utf-8")
    with pytest.raises(bk.BasketError, match="age"):
        bk.load_basket(p)


def test_plan_batches_excludes_anchor_and_duplicates():
    assert bk.plan_batches(["A", "x", "y", "x", "z"], "A", 2) == [["x", "y"], ["z"]]


def test_run_fetch_scales_against_anchor(tmp_path, basket):
    db = tmp_path / "t.duckdb"
    f = FakeFetcher()
    res = bk.run_fetch(_factory(db), basket, f, sleep=lambda s: None, log=lambda m: None)
    assert res.stored == 2 and res.failed == 0
    assert all(call[0] == "A" for call in f.calls)  # anchor first in every batch
    with duckdb.connect(str(db)) as conn:
        series = bk.latest_series(conn)
    assert set(series) == {"A", "k1", "k2", "k3"}
    # 25 / mean(anchor 50 over complete weeks) * 100 = 50
    assert series["k1"][0][1] == pytest.approx(50.0)
    assert series["A"][0][1] == pytest.approx(100.0)
    assert series["k1"][-1][2] is True  # partial week is kept but flagged


def test_run_fetch_resumes_and_skips_recent(tmp_path, basket):
    db = tmp_path / "t.duckdb"
    bk.run_fetch(_factory(db), basket, FakeFetcher(), sleep=lambda s: None, log=lambda m: None)
    f2 = FakeFetcher()
    res = bk.run_fetch(_factory(db), basket, f2, sleep=lambda s: None, log=lambda m: None)
    assert f2.calls == [] and res.planned == 0


def test_rate_limit_stops_the_run(tmp_path, basket):
    db = tmp_path / "t.duckdb"
    f = FakeFetcher(rate_limit_on={"k1"})
    res = bk.run_fetch(_factory(db), basket, f, sleep=lambda s: None, log=lambda m: None)
    assert res.rate_limited and res.stored == 0 and len(f.calls) == 2  # one cooldown retry
    with duckdb.connect(str(db)) as conn:
        assert conn.execute("SELECT status FROM basket_batch").fetchall() == [("rate_limited",)]
        assert bk.latest_series(conn) == {}


def test_other_failures_continue(tmp_path, basket):
    db = tmp_path / "t.duckdb"
    f = FakeFetcher(fail_on={"k1"})
    res = bk.run_fetch(_factory(db), basket, f, sleep=lambda s: None, log=lambda m: None)
    assert res.failed == 1 and res.stored == 1
    with duckdb.connect(str(db)) as conn:
        assert set(bk.latest_series(conn)) == {"A", "k3"}


def test_limit_and_raw_payload(tmp_path, basket):
    db = tmp_path / "t.duckdb"
    res = bk.run_fetch(
        _factory(db), basket, FakeFetcher(), limit=1, raw_dir=tmp_path / "raw",
        sleep=lambda s: None, log=lambda m: None,
    )  # fmt: skip
    assert res.planned == 1
    assert len(list((tmp_path / "raw").rglob("*.json"))) == 1


def test_latest_series_on_empty_read_only_db(tmp_path):
    db = tmp_path / "empty.duckdb"
    duckdb.connect(str(db)).close()
    with duckdb.connect(str(db), read_only=True) as conn:
        assert bk.latest_series(conn) == {}
        assert bk.last_fetched_at(conn) is None


def test_tiny_anchor_is_flagged_rough(tmp_path, basket):
    class Huge(FakeFetcher):
        def fetch(self, terms, *, geo, timeframe, gprop):
            pts = super().fetch(terms, geo=geo, timeframe=timeframe, gprop=gprop)
            return [bk.Point(p.keyword, p.week, 1 if p.keyword == "A" else 100, p.is_partial)
                    for p in pts]  # fmt: skip

    db = tmp_path / "t.duckdb"
    bk.run_fetch(_factory(db), basket, Huge(), limit=1, sleep=lambda s: None, log=lambda m: None)
    with duckdb.connect(str(db)) as conn:
        assert bk.rough_scale_keywords(conn) == {"A", "k1", "k2"}
        assert bk.latest_series(conn)["k1"][0][1] == pytest.approx(10000.0)


def test_publish_and_load_round_trip(tmp_path, basket):
    db = tmp_path / "t.duckdb"
    bk.run_fetch(_factory(db), basket, FakeFetcher(), sleep=lambda s: None, log=lambda m: None)
    out = tmp_path / "published"
    with duckdb.connect(str(db)) as conn:
        n_batches, n_rows = bk.publish(conn, out)
        original = bk.latest_series(conn)
    assert n_batches == 2 and n_rows == 4 * 10
    assert bk.has_published(out)

    mem = bk.published_connection(out)
    assert bk.latest_series(mem) == original
    assert bk.last_fetched_at(mem) is not None

    # a fresh database (as on GitHub Actions) resumes: nothing left to fetch
    db2 = tmp_path / "ci.duckdb"
    with duckdb.connect(str(db2)) as conn:
        assert bk.load_published(conn, out) == 2
        assert bk.load_published(conn, out) == 0  # loading twice adds nothing
    f = FakeFetcher()
    res = bk.run_fetch(_factory(db2), basket, f, sleep=lambda s: None, log=lambda m: None)
    assert f.calls == [] and res.planned == 0


def test_published_connection_without_files(tmp_path):
    assert bk.published_connection(tmp_path / "nothing") is None


def test_rate_limit_retry_succeeds_after_cooldown(tmp_path, basket):
    class OnceLimited(FakeFetcher):
        def fetch(self, terms, *, geo, timeframe, gprop):
            if not self.calls:
                self.calls.append(list(terms))
                raise bk.RateLimited("429")
            return super().fetch(terms, geo=geo, timeframe=timeframe, gprop=gprop)

    slept: list[float] = []
    db = tmp_path / "t.duckdb"
    res = bk.run_fetch(_factory(db), basket, OnceLimited(), sleep=slept.append, log=lambda m: None)
    assert not res.rate_limited and res.stored == 2
    assert 90.0 in slept
