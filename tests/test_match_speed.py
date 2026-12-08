"""match() scores every (hospital, entry) pair once, however many rivals ask about it (it used to rescore the same
pair once per rival hospital on the domain, about H squared times E calls for a system with H hospitals and E entries)."""

import random

import pandas as pd
import pytest

from hpthub import discover


@pytest.fixture(autouse=True)
def fresh_caches():
    discover.hospital_score.cache_clear()
    discover.loc_cover.cache_clear()
    yield
    discover.hospital_score.cache_clear()
    discover.loc_cover.cache_clear()


def system(n):
    """One system website with n hospitals in n cities, each with its own cms-hpt.txt entry."""
    cities = [f"Town{i}" for i in range(n)]
    reg = pd.DataFrame([{"ccn": f"{i:06d}", "name": f"Brand Rehabilitation Hospital of {c}", "city": c, "state": "TX",
                         "domains": "brand.org"} for i, c in enumerate(cities)])
    ent = pd.DataFrame([{"domain": "brand.org", "location_name": f"Brand Rehabilitation Hospital of {c}",
                         "source_page_url": "https://brand.org/p", "mrf_url": f"https://brand.org/{i}.csv",
                         "contact_name": "", "contact_email": "", "issues": ""} for i, c in enumerate(cities)])
    dom = pd.DataFrame([{"domain": "brand.org", "found": True, "http_status": "200", "error": "", "access_issue": ""}])
    return reg, dom, ent


def test_each_pair_is_scored_once_not_once_per_rival(monkeypatch):
    calls = []
    real = discover.name_score
    monkeypatch.setattr(discover, "name_score", lambda a, b: calls.append((a, b)) or real(a, b))
    n = 25
    reg, dom, ent = system(n)
    discover.match(reg, dom, ent, universe=reg)
    assert len(calls) == len(set(calls))  # nothing was scored twice
    assert len(calls) <= n * n  # not n * n * n


def test_the_cached_scores_give_the_same_answer_as_the_plain_functions(monkeypatch):
    reg, dom, ent = system(12)
    with_cache = discover.match(reg, dom, ent, universe=reg)
    monkeypatch.setattr(discover, "hospital_score", discover.hospital_score.__wrapped__)
    monkeypatch.setattr(discover, "loc_cover", discover.loc_cover.__wrapped__)
    plain = discover.match(reg, dom, ent, universe=reg)
    pd.testing.assert_frame_equal(with_cache, plain)


def test_the_scorers_agree_with_their_plain_versions_on_odd_names():
    rng = random.Random(7)
    words = ["St.", "Saint", "Mary's", "Medical", "Center", "Univ", "Hospital", "of", "the", "NYC", "(North)", "a facility of X", ""]
    for _ in range(300):
        name, loc, city = (" ".join(rng.choices(words, k=rng.randint(0, 5))) for _ in range(3))
        assert discover.hospital_score(name, city, loc) == discover.hospital_score.__wrapped__(name, city, loc)
        common = frozenset(rng.sample(["brand", "health", "saint"], rng.randint(0, 2)))
        assert discover.loc_cover(name, city, loc, common) == discover.loc_cover.__wrapped__(name, city, loc, common)
