"""Wikidata website leads are matched within the hospital's own state (#57)."""

import pandas as pd

from hpthub.discover import name_score
from scripts.import_domain_leads import match_wikidata

CMS = pd.DataFrame([
    # ccn, name, city, state, zip
    ("380051", "Salem Hospital", "Salem", "OR", "97301"),
    ("150011", "Marion General Hospital", "Marion", "IN", "46952"),
    ("360011", "Marion General Hospital", "Marion", "OH", "43302"),
    ("100001", "Lakeview Regional Hospital", "Lakeview", "FL", "32901"),
    ("170001", "Plainview Memorial Hospital", "Plainview", "KS", "67001"),
], columns=["ccn", "name", "city", "state", "zip"])


def item(qid, label, city="", state="", zip_=""):
    return {"qid": qid, "label": label, "sites": [f"https://{qid.lower()}.org"],
            "cities": {city.lower()} if city else set(), "zips": {zip_} if zip_ else set(),
            "states": {state} if state else set()}


def matched(*items):
    return {ccn: it["qid"] for ccn, (_, it, _) in match_wikidata(items, CMS, name_score).items()}


def test_a_same_named_city_in_another_state_is_not_a_match():
    # Salem Hospital in Salem, MA must not be matched to Salem Hospital in Salem, OR
    assert matched(item("Q1", "Salem Hospital", "Salem", "MA")) == {}


def test_the_state_picks_the_right_hospital_among_same_named_ones():
    # without the state, the IN and OH hospitals tie and neither was matched
    assert matched(item("Q2", "Marion General Hospital", "Marion", "IN")) == {"150011": "Q2"}


def test_without_a_state_an_ambiguous_city_name_is_not_used():
    assert matched(item("Q3", "Marion General Hospital", "Marion")) == {}


def test_without_a_state_a_city_name_used_in_one_state_still_matches():
    assert matched(item("Q4", "Plainview Memorial Hospital", "Plainview")) == {"170001": "Q4"}


def test_a_zip_still_matches_without_city_or_state():
    assert matched(item("Q5", "Lakeview Regional Hospital", zip_="32901")) == {"100001": "Q5"}


def test_equally_credible_wikidata_domains_conflict():
    a, b = [item(qid, 'Salem Hospital', 'Salem', 'OR') for qid in ('Q1', 'Q2')]
    assert matched(a, b) == matched(b, a) == {}
    b['sites'] = a['sites']
    assert set(matched(a, b)) == {'380051'}
