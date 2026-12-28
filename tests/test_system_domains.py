from hpthub.registry import load_system_rules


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


def test_name_tokens_and_regex_escapes_remain_case_insensitive(tmp_path, monkeypatch):
    from hpthub import registry
    monkeypatch.setattr(registry, "REG_DIR", tmp_path)
    (tmp_path / "system_domains.csv").write_text(
        "pattern,domains,system\n" + r"\bST\.? JOSEPH\sUC\b,unit.org,Unit" + "\n")
    assert assigned_system("St. Joseph Uc", "OH") == "Unit"


def test_uncertain_country_suffix_never_adds_a_parent_namespace():
    from hpthub.registry import candidate_hosts
    hosts = candidate_hosts("foo.k12.ca.us")
    assert hosts == ["foo.k12.ca.us"]


def test_state_like_name_word_is_not_a_trailing_state_check(tmp_path, monkeypatch):
    from hpthub import registry
    monkeypatch.setattr(registry, "REG_DIR", tmp_path)
    (tmp_path / "system_domains.csv").write_text(
        "pattern,domains,system\n" + r"walk.*\bIN\b clinic.*\bOH$|annex.*\bST\b,example.org,Walk" + "\n")
    assert assigned_system("Walk In Clinic", "OH") == "Walk"
    assert not assigned_system("Walk In Clinic OH", "IN")
    assert not assigned_system("Walk In Clinic", "oh")
    assert assigned_system("Annex St", "OH") == "Walk"


def test_domain_leads_and_discovery_keep_alternate_hosts():
    from hpthub.registry import base_domain, candidate_hosts
    for suffix in ("health", "info", "care", "io", "hospital"):
        domain = f"clinic.{suffix}"
        assert base_domain("mrf." + domain) == domain
        assert base_domain("patient.cms." + domain) == domain
        assert candidate_hosts("www." + domain) == ["www." + domain, domain]
        assert candidate_hosts(domain) == [domain, "www." + domain]
    assert candidate_hosts("clinic.us") == ["clinic.us", "www.clinic.us"]


def test_state_check_after_a_space(tmp_path, monkeypatch):
    from hpthub import registry
    monkeypatch.setattr(registry, "REG_DIR", tmp_path)
    (tmp_path / "system_domains.csv").write_text(
        "pattern,domains,system\n" + r"^jefferson\b.* \b(PA|NJ)\b,unit.org,Unit" + "\n"
        + r"jackson hospital \bAL\b,jackson.org,Jackson" + "\n")
    assert not assigned_system("Jefferson pa Clinic", "OK")
    assert not assigned_system("Jackson Hospital al", "OK")
    assert assigned_system("Jefferson Clinic", "NJ") == "Unit"
    assert assigned_system("Jackson Hospital", "AL") == "Jackson"
