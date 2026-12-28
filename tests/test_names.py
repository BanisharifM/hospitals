import re

from hypothesis import given, settings, strategies as st

from hpthub.registry import title_case


def test_possessives_keep_a_lower_case_s():
    # str.title() treats an apostrophe as a word break: "CHILDREN'S" becomes "Children'S"
    assert title_case("BEACON CHILDREN'S HOSPITAL") == "Beacon Children's Hospital"
    assert title_case("ST VINCENT'S EAST") == "St Vincent's East"
    assert title_case("USA HEALTH CHILDREN'S & WOMEN'S HOSPITAL") == "Usa Health Children's & Women's Hospital"


def test_a_name_that_starts_with_mc_capitalizes_the_next_letter():
    assert title_case("MCMILLAN MEMORIAL HOSPITAL") == "McMillan Memorial Hospital"
    assert title_case("D W MCMILLAN MEMORIAL HOSPITAL") == "D W McMillan Memorial Hospital"
    assert title_case("ST LUKE'S MCCALL") == "St Luke's McCall"


def test_a_prefix_before_an_apostrophe_keeps_its_capital():
    assert title_case("O'BRIEN COMMUNITY HOSPITAL") == "O'Brien Community Hospital"


def test_other_words_are_unchanged_from_str_title():
    assert title_case("  ELIZA COFFEE MEMORIAL HOSPITAL ") == "Eliza Coffee Memorial Hospital"
    assert title_case("") == ""


@settings(max_examples=500, deadline=None)
@given(st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'\u2019 &.-", max_size=40))
def test_title_case_never_leaves_a_capital_s_after_an_apostrophe_and_is_stable(text):
    out = title_case(text)
    assert not re.search(r"[A-Za-z]['\u2019]S\b", out)
    assert title_case(out) == out


def test_an_acronym_that_starts_with_mc_is_not_split():
    assert title_case("WELLSTAR MCG HEALTH") == "Wellstar Mcg Health"
    assert title_case("MCH HOSPITAL") == "Mch Hospital"


def test_a_single_capital_before_the_apostrophe_is_handled():
    assert title_case("J'S CLINIC") == "J's Clinic"


def test_load_cms_uses_title_case_for_names_from_both_sources(tmp_path):
    from hpthub.registry import load_cms
    (tmp_path / "hospital_general_information.csv").write_text(
        "Facility ID,Facility Name,Address,City/Town,State,ZIP Code,Hospital Type,Hospital Ownership\n"
        "014015,BEACON CHILDREN'S HOSPITAL,1 MAIN ST,LUVERNE,AL,36049,Childrens,Proprietary\n")
    (tmp_path / "pos_hospitals.csv").write_text(
        "PRVDR_NUM,FAC_NAME,ST_ADR,CITY_NAME,STATE_CD,ZIP_CD,PRVDR_CTGRY_SBTYP_CD,BED_CNT,GNRL_CNTL_TYPE_CD,PGM_TRMNTN_CD\n"
        "014015,BEACON CHILDREN'S HOSPITAL,1 MAIN ST,LUVERNE,AL,36049,06,28,04,00\n"
        "340999,MCMILLAN MEMORIAL HOSPITAL,2 OAK RD,CLINTON,NC,28328,01,40,02,00\n")
    df = load_cms(tmp_path).set_index("ccn")
    assert df.loc["014015", "name"] == "Beacon Children's Hospital"
    assert df.loc["340999", "name"] == "McMillan Memorial Hospital"
    assert df.loc["340999", "pos_name"] == "McMillan Memorial Hospital"


def test_a_curly_apostrophe_is_handled_like_a_straight_one():
    assert title_case("CHILDREN’S HOSPITAL") == "Children’s Hospital"


def test_corporate_suffix_must_be_a_whole_token():
    from hpthub.discover import _norm_name, name_score
    assert _norm_name("Hospital of Blythe") == "hospital of blythe"
    assert name_score("Hospital of Blythe", "Hospital of Bly") < 1
    for suffix in (",The", " Inc.", ", LLC."):
        assert _norm_name("Pine Hospital" + suffix) == "pine hospital"
