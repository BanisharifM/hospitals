import pytest

from hpthub.registry import load_system_rules


@pytest.fixture(scope="module")
def assigned_system():
    rules = load_system_rules()

    def lookup(name, state):
        key = f"{name} {state}"
        return next((system for pattern, _, system in rules if pattern.search(key)), "")

    return lookup


def test_jackson_hospital(assigned_system):
    assert assigned_system("Jackson Hospital", "AL") == "Jackson Hospital"
    assert assigned_system("Jackson Hospital", "FL") != "Jackson Hospital"


def test_highland_hospital(assigned_system):
    assert assigned_system("Highland Hospital", "CA") == "Alameda Health System"
    assert assigned_system("Highland Hospital", "NY") != "Alameda Health System"
    assert assigned_system("Highland Hospital", "WV") != "Alameda Health System"


def test_marion_general(assigned_system):
    assert assigned_system("Marion General Hospital", "OH") == "OhioHealth"
    assert assigned_system("Marion General Hospital", "IN") != "OhioHealth"
    assert assigned_system("Marion General Hospital", "MS") != "OhioHealth"


def test_wilson_medical(assigned_system):
    assert assigned_system("Wilson Medical Center", "NC") == "Wilson Medical"
    assert assigned_system("Wilson Medical Center", "KS") != "Wilson Medical"


def test_jefferson_state_code_is_case_sensitive(assigned_system):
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


def test_jefferson_rule_is_scoped_to_pa_and_nj(assigned_system):
    # The bare \bjefferson\b catch-all used to label any hospital with
    # "jefferson" in its name as Jefferson Health, regardless of state.
    # Jefferson Health only operates in PA and NJ (#52).
    assert assigned_system("Jefferson County Hospital", "OK") != "Jefferson Health"
    assert assigned_system("Jefferson Stratford Hospital", "NJ") == "Jefferson Health"


def test_state_code_right_after_a_word_boundary_escape(assigned_system):
    # Most rules write the state code straight after \b, e.g. \bIN\b, not
    # inside a group like \b(LA|AR)\b. The literal "b" of that \b is itself
    # a letter, so this form needs its own check: a lowercase "in" sitting in
    # the hospital name must not be read as the Indiana state code.
    assert assigned_system("Community Hospital in Anderson", "OH") != "Community Health Network"
    assert assigned_system("Community Hospital", "IN") == "Community Health Network"
