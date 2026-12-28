import csv
from collections import defaultdict

import pytest

from hpthub.registry import REG_DIR, load_overrides, load_system_rules


def assigned_system(name, state):
    key = f"{name} {state}"

    for pattern, domains, system in load_system_rules():
        if pattern.search(key):
            return system

    return ""


def test_jackson_hospital():
    assert assigned_system("Jackson Hospital", "AL") == "Jackson Hospital"
    assert assigned_system("Jackson Hospital", "FL") != "Jackson Hospital"


def test_highland_hospital():
    assert assigned_system("Highland Hospital", "CA") == "Alameda Health System"
    assert assigned_system("Highland Hospital", "NY") != "Alameda Health System"
    assert assigned_system("Highland Hospital", "WV") != "Alameda Health System"


def test_marion_general():
    assert assigned_system("Marion General Hospital", "OH") == "OhioHealth"
    assert assigned_system("Marion General Hospital", "IN") != "OhioHealth"
    assert assigned_system("Marion General Hospital", "MS") != "OhioHealth"


def test_wilson_medical():
    assert assigned_system("Wilson Medical Center", "NC") == "Wilson Medical"
    assert assigned_system("Wilson Medical Center", "KS") != "Wilson Medical"


def test_jefferson_state_code_is_case_sensitive():
    # LA/AR carve out two regional "Jefferson" hospitals that are not part
    # of Jefferson Health. The state we pass in is always upper case (it
    # comes straight from CMS), so the real risk isn't a lowercase state
    # code, it's a stray lowercase word inside the hospital name that
    # happens to spell one out, like "la" in "La Grange". NJ is used here
    # instead of GA: Jefferson Hospital in Louisville, GA is one of the
    # wrong matches tracked by #9, not a real Jefferson Health site, so it
    # should not be asserted as correct. Jefferson Health is in PA and NJ.
    assert assigned_system("Jefferson Hospital", "LA") != "Jefferson Health"
    assert assigned_system("Jefferson la Grange Hospital", "NJ") == "Jefferson Health"
    assert assigned_system("Jefferson Hospital", "NJ") == "Jefferson Health"


def test_jefferson_rule_is_scoped_to_pa_and_nj():
    # The bare \bjefferson\b catch-all used to label any hospital with
    # "jefferson" in its name as Jefferson Health, regardless of state.
    # Jefferson Health only operates in PA and NJ (#52).
    assert assigned_system("Jefferson County Hospital", "OK") != "Jefferson Health"
    assert assigned_system("Jefferson Stratford Hospital", "NJ") == "Jefferson Health"


def test_state_code_right_after_a_word_boundary_escape():
    # Most rules write the state code straight after \b, e.g. \bIN\b, not
    # inside a group like \b(LA|AR)\b. The literal "b" of that \b is itself
    # a letter, so this form needs its own check: a lowercase "in" sitting in
    # the hospital name must not be read as the Indiana state code.
    assert assigned_system("Community Hospital in Anderson", "OH") != "Community Health Network"
    assert assigned_system("Community Hospital", "IN") == "Community Health Network"


@pytest.mark.parametrize("system,home,away", [
    ("Aurora", ("Aurora Baycare Medical Ctr", "WI"), ("The Medical Center Of Aurora & South Hospital", "CO")),
    ("Auxilio Mutuo", ("Auxilio Mutuo Hospital", "PR"), ("Community Hospital Of Staunton", "IL")),
    ("Valley Health", ("Valley Health War Memorial Hospital", "WV"), ("Salinas Valley Health Medical Center", "CA")),
    ("Beacon Health", ("Beacon Allegan", "MI"), ("Beacon Surgery Center", "MO")),
    ("Rush", ("Rush Oak Park Hospital", "IL"), ("Rush County Memorial Hospital", "KS")),
    ("Grady", ("Grady Memorial Hospital", "GA"), ("Grady Memorial Hospital", "OH")),
    ("Methodist Healthcare San Antonio", ("Methodist Hospital", "TX"), ("Methodist Hospital Union County", "KY")),
    ("Norton Healthcare", ("Norton Clark Hospital", "IN"), ("Norton County Hospital", "KS")),
    ("BJC", ("Barnes Jewish Hospital", "MO"), ("Barnes-Kasson County Hospital", "PA")),
    ("BJC", ("St Lukes Hospital", "MO"), ("St Lukes Hospital", "IL")),
    ("Johns Hopkins", ("Sibley Memorial Hospital", "DC"), ("Ridgeview Sibley Medical Center", "MN")),
    ("King's Daughters", ("Kings Daughters Medical Center Ohio", "OH"), ("King's Daughters Medical Center-Brookhaven", "MS")),
    ("CHS", ("Grandview Medical Center", "AL"), ("Shore Medical Center", "NJ")),
    ("CHS", ("Merit Health Central", "MS"), ("North Shore Medical Center -", "MA")),
    ("Rush", ("Rush University Medical Center", "IL"), ("Rush IL Medical Center", "KS")),
])
def test_regional_rule_scope(system, home, away):
    assert assigned_system(*home) == system
    assert assigned_system(*away) != system


def test_chs_does_not_claim_miami_when_an_earlier_rule_changes():
    for pattern, _, system in load_system_rules():
        if system == "CHS":
            assert not pattern.search("North Shore Medical Center FL")


def test_regional_scope_survives_a_system_rename(tmp_path, monkeypatch):
    with (REG_DIR / "system_domains.csv").open(newline="") as f:
        row = next(r for r in csv.DictReader(f) if r["system"] == "BJC")
    row["system"] = "BJC HealthCare"
    with (tmp_path / "system_domains.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        writer.writeheader()
        writer.writerow(row)
    monkeypatch.setattr("hpthub.registry.REG_DIR", tmp_path)
    assert assigned_system("Barnes Jewish Hospital", "MO") == "BJC HealthCare"
    assert not assigned_system("Barnes Kasson County Hospital", "PA")


def test_unscoped_rules_with_broad_first_matches():
    multistate = {
        "AdventHealth", "Adventist Health", "Ascension", "Aspirus", "Atrium Health", "Avera",
        "Banner Health", "Baptist Memorial", "Bon Secours", "CHRISTUS Health",
        "HCA Healthcare", "Intermountain Health", "Kaiser Permanente", "Mayo Clinic",
        "Ochsner", "PeaceHealth", "SSM Health", "Sanford",
    }
    # Bound existing regional and mixed rules without treating their current
    # matches as verified affiliations or exempting them nationwide.
    observed_states = {
        "Ascension Illinois": {"IL", "MA", "WI"},
        "Bon Secours Mercy Health": {"KY", "ND", "OH", "WI"},
        "CHS": {"AL", "AR", "IN", "MS", "TX"},
        "CommonSpirit": {"AR", "AZ", "CA", "IA", "ND", "NE", "NV", "TX"},
        "Johns Hopkins": {"DC", "FL", "MD"},
        "Mercy": {"AR", "MO", "OK"},
        "Parkview": {"CA", "IN", "TX"},
        "Providence": {"AK", "CA", "MT", "NE", "OR", "WA"},
        "Tenet": {"AZ", "CA", "IL", "TX"},
        "Trinity Health": {"CT", "DE", "IN", "MA", "MI"},
        "UnityPoint": {"IA", "IL", "ND", "WI"},
    }
    states = defaultdict(set)
    rules = load_system_rules()
    overrides = load_overrides()
    with (REG_DIR / "hospitals.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            if row["ccn"] in overrides:
                continue
            key = f"{row['name']} {row['state']}"
            for pattern, _, system in rules:
                if pattern.search(key):
                    if system not in multistate:
                        states[system, pattern.pattern].add(row["state"])
                    break
    for (system, pattern), matched in states.items():
        if system in observed_states:
            assert matched <= observed_states[system], (system, pattern, matched - observed_states[system])
        else:
            assert len(matched) <= 2, (system, pattern, sorted(matched))
