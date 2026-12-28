"""match() scores every (hospital, entry) pair once, however many rivals ask about it (it used to rescore the same
pair once per rival hospital on the domain, about H squared times E calls for a system with H hospitals and E entries)."""

import pandas as pd

from hpthub import discover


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
    reg.loc[2, "name"] = "St. Mary's Hosp (North)"
    ent.loc[2, "location_name"] = "Saint Marys Hospital, a facility of Brand"
    with_cache = discover.match(reg, dom, ent, universe=reg)
    monkeypatch.setattr(discover, "cache", lambda fn: fn)
    plain = discover.match(reg, dom, ent, universe=reg)
    pd.testing.assert_frame_equal(with_cache, plain)


def test_entries_are_not_converted_to_series_per_hospital(monkeypatch):
    reg, dom, ent = system(3)
    iterrows = pd.DataFrame.iterrows

    def registry_rows(frame):
        assert "mrf_url" not in frame
        return iterrows(frame)

    monkeypatch.setattr(pd.DataFrame, "iterrows", registry_rows)
    assert len(discover.match(reg, dom, ent)) == len(reg)


def test_matches_do_not_share_score_results(monkeypatch):
    calls = []
    score = discover.name_score
    monkeypatch.setattr(discover, "name_score", lambda a, b: calls.append((a, b)) or score(a, b))
    reg, dom, ent = system(3)
    covers = []
    cover = discover.loc_cover
    monkeypatch.setattr(discover, "loc_cover", lambda *args: covers.append(args) or cover(*args))
    discover.match(reg, dom, ent)
    first_covers = covers.copy()
    covers.clear()
    first = calls.copy()
    calls.clear()
    discover.match(reg, dom, ent)
    assert calls == first and first
    assert covers == first_covers and len(set(covers)) == len(covers) > 0


def test_manual_and_city_matches_keep_order_for_a_shared_url(monkeypatch):
    reg, dom, ent = system(2)
    names = ["West Town1", "East Town1"]
    ent["location_name"] = names
    ent["mrf_url"] = "https://brand.org/shared.csv"
    monkeypatch.setattr(discover, "load_location_overrides", lambda: {"000000": names})
    rows = discover.match(reg, dom, ent, threshold=1.1)
    assert list(rows["match_status"]) == ["matched-manual", "matched-city"]
    assert list(rows["location_name"]) == ["; ".join(names)] * 2
