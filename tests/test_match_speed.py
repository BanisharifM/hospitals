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


def test_manual_override_accepts_original_location_punctuation(monkeypatch):
    reg, dom, ent = system(1)
    ent["location_name"] = "Saint Thomas \u2013 Rutherford"
    monkeypatch.setattr(discover, "load_location_overrides", lambda: {"000000": ["Saint Thomas - Rutherford"]})
    row = discover.match(reg, dom, ent, universe=reg).iloc[0]
    assert (row.match_status, row.location_name) == ("matched-manual", ent.location_name[0])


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


def test_any_higher_score_with_enough_coverage_beats_the_candidate(monkeypatch):
    reg, dom, ent = system(3)
    scores = dict(zip(reg.name, (.9, .8, .7)))
    covers = dict(zip(reg.name, (1, 2, 2)))
    monkeypatch.setattr(discover, "hospital_score", lambda n, ci, loc: scores[n])
    monkeypatch.setattr(discover, "loc_cover", lambda n, ci, loc, common: covers[n])
    reg["city"] = ""
    result = discover.match(reg, dom, ent.head(1))
    assert list(result.match_status) == ["matched", "matched", "low-confidence"]


def test_ownership_does_not_scan_all_rivals_for_each_candidate(monkeypatch):
    reg, dom, ent = system(20)
    calls = 0

    def score(name, city, loc):
        nonlocal calls
        calls += 1
        return .8

    monkeypatch.setattr(discover, "hospital_score", score)
    discover.match(reg, dom, ent)
    assert calls <= 4 * len(reg) * len(ent)


def test_tie_requires_one_rival_with_both_raw_score_and_coverage(monkeypatch):
    reg, dom, ent = system(3)
    covers = dict(zip(reg.name, (1, 2, 2)))
    raw = dict(zip(reg.name, (.9, .7, .8)))
    monkeypatch.setattr(discover, "hospital_score", lambda n, ci, loc: 1.0)
    monkeypatch.setattr(discover, "loc_cover", lambda n, ci, loc, common: covers[n])
    monkeypatch.setattr(discover, "name_score", lambda n, loc: raw[n])
    reg["city"] = ""
    result = discover.match(reg, dom, ent.head(1))
    assert list(result.match_status) == ["matched", "low-confidence", "matched"]


def test_custom_registry_candidates_still_compete_with_the_full_registry():
    universe, dom, ent = system(2)
    candidate = universe.iloc[[0]].assign(ccn="custom", city="", name="Brand Rehabilitation Hospital")
    result = discover.match(candidate, dom, ent.head(1), universe=universe)
    assert list(result.match_status) == ["low-confidence"]
