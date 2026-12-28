"""Whatever layout a hospital uses, the same fields must give the same entries.

Real cms-hpt.txt files differ in line endings, blank lines, key spelling and whether
the fields share a line. These tests generate such layouts for random entries and
require the parser to return the original entries, and never to raise on any text.
"""

import string

from hypothesis import assume, given, settings, strategies as st

from hpthub import hpttxt

KEYS = ("location-name", "source-page-url", "mrf-url", "contact-name", "contact-email")
KEY_SPELLINGS = {
    "canonical": lambda k: k,
    "upper": lambda k: k.upper(),
    "underscore": lambda k: k.replace("-", "_"),
    "spaced": lambda k: k.replace("-", " "),
}

word = st.text(alphabet=string.ascii_letters + string.digits + " .,&'-", min_size=1, max_size=30).map(str.strip).filter(lambda v: v and not v.endswith((";", ",", "|")))
host = st.from_regex(r"[a-z]{2,10}\.(org|com|net)", fullmatch=True)
url = st.builds(lambda h, p: f"https://{h}/{p}", host, st.from_regex(r"[a-z0-9_.-]{1,20}", fullmatch=True))
email = st.builds(lambda u, h: f"{u}@{h}", st.from_regex(r"[a-z]{1,8}", fullmatch=True), host)
entry = st.fixed_dictionaries({
    "location-name": word, "source-page-url": url, "mrf-url": url, "contact-name": word, "contact-email": email,
})


def render(entries, spelling, sep, field_end, block_end, key_order):
    out = []
    for e in entries:
        keys = list(key_order) if key_order else list(KEYS)
        out.append("".join(f"{KEY_SPELLINGS[spelling](k)}{sep}{e[k]}{field_end}" for k in keys))
    return block_end.join(out)


def as_tuples(entries):
    return [(e["location-name"], e["source-page-url"], e["mrf-url"], e["contact-name"], e["contact-email"]) for e in entries]


def parsed(text):
    f = hpttxt.parse(text)
    return [(e.location_name, e.source_page_url, e.mrf_url, e.contact_name, e.contact_email) for e in f.entries], f


@settings(max_examples=300, deadline=None)
@given(
    entries=st.lists(entry, min_size=1, max_size=4),
    spelling=st.sampled_from(sorted(KEY_SPELLINGS)),
    sep=st.sampled_from([":", ": ", " : ", ":  ", "=", " = "]),
    field_end=st.sampled_from(["\n", "\r\n", "\n\n", "\r\r\n", "\r\n\r\n", "  \n"]),
    block_end=st.sampled_from(["", "\n", "\n\n", "\r\n\r\n", "# comment\n"]),
)
def test_any_line_layout_gives_the_same_entries(entries, spelling, sep, field_end, block_end):
    got, f = parsed(render(entries, spelling, sep, field_end, block_end, None))
    assert got == as_tuples(entries)
    assert not any(e.issues for e in f.entries)


@settings(max_examples=200, deadline=None)
@given(
    entries=st.lists(entry, min_size=1, max_size=4),
    field_end=st.sampled_from(["\n", "\r\n", "  \n"]),
    block_end=st.sampled_from(["", "\n", "\n\n", "\r\n\r\n"]),
    key_order=st.permutations(KEYS),
)
def test_any_key_order_works_in_a_normally_spaced_file(entries, field_end, block_end, key_order):
    got, _ = parsed(render(entries, "canonical", ": ", field_end, block_end, key_order))
    assert got == as_tuples(entries)


@settings(max_examples=200, deadline=None)
@given(
    entries=st.lists(entry, min_size=1, max_size=4),
    spelling=st.sampled_from(sorted(KEY_SPELLINGS)),
    joiner=st.sampled_from([" ", "  ", "\t"]),
    block_end=st.sampled_from(["\n", "\n\n", "\r\n"]),
)
def test_all_fields_on_one_line_give_the_same_entries(entries, spelling, joiner, block_end):
    lines = [joiner.join(f"{KEY_SPELLINGS[spelling](k)}: {e[k]}" for k in KEYS) for e in entries]
    got, _ = parsed(block_end.join(lines) + "\n")
    assert got == as_tuples(entries)


@settings(max_examples=500, deadline=None)
@given(st.text())
def test_parse_never_raises_on_any_text(text):
    f = hpttxt.parse(text)
    assert isinstance(f.entries, list)
    assert all(isinstance(e.mrf_url, str) for e in f.entries)


def test_blank_line_after_every_field_is_one_entry():
    # seen in the wild: Grady Health System writes CR CR LF after every field
    text = ("location-name: Grady Health System\r\r\nsource-page-url: https://g.org/billing\r\r\n"
            "mrf-url: https://g.org/x_standardcharges.csv.zip\r\r\ncontact-name: D\r\r\ncontact-email: d@g.org\r\r\n")
    got, f = parsed(text)
    assert got == [("Grady Health System", "https://g.org/billing", "https://g.org/x_standardcharges.csv.zip", "D", "d@g.org")]
    assert not f.entries[0].issues


def test_every_field_on_one_line_is_one_entry():
    # seen in the wild: Yukon-Kuskokwim Health Corporation
    text = ("location-name: Yukon_kuskokwim Health Corporation source-page-url: https://www.ykhc.org "
            "mrf-url: https://apps.para-hcfs.com/PTT/FinalLinks/Yukon_V2.aspx contact-name: Lisa Wimmer "
            "contact-email: Lisa_Wimmer@ykhc.org")
    got, f = parsed(text)
    assert [g[0] for g in got] == ["Yukon_kuskokwim Health Corporation"]
    assert got[0][2] == "https://apps.para-hcfs.com/PTT/FinalLinks/Yukon_V2.aspx"
    assert not f.entries[0].issues


def test_a_url_with_key_like_text_is_not_split():
    text = "location-name: A\nmrf-url: https://a.org/f?location=1&mrf=2&contact-name=3\ncontact-name: B\n"
    got, _ = parsed(text)
    assert got[0][2] == "https://a.org/f?location=1&mrf=2&contact-name=3"


# --- an entry that lacks a field must never take its neighbour's data -------------------------------


def block(**fields):
    return "".join(f"{k.replace('_', '-')}: {v}\n" for k, v in fields.items())


def test_a_missing_field_does_not_move_to_the_next_entry():
    # the middle hospital has no location-name; the third hospital's name must stay with the third
    text = "\n".join([
        block(location_name="Hospital A", mrf_url="https://a.org/a.csv", contact_name="A", contact_email="a@a.org"),
        block(mrf_url="https://b.org/b.csv", contact_name="B", contact_email="b@b.org"),
        block(location_name="Hospital C", mrf_url="https://c.org/c.csv", contact_name="C", contact_email="c@c.org"),
    ])
    got, _ = parsed(text)
    assert [(g[0], g[2]) for g in got] == [
        ("Hospital A", "https://a.org/a.csv"), ("", "https://b.org/b.csv"), ("Hospital C", "https://c.org/c.csv")]


@settings(max_examples=300, deadline=None)
@given(
    entries=st.lists(
        # an entry names a hospital or a link; a block with only a contact is the contact of a neighbouring entry
        st.dictionaries(st.sampled_from(KEYS), word, min_size=2, max_size=5).filter(lambda e: set(e) - {"contact-name", "contact-email"}),
        min_size=1, max_size=4,
    ),
    block_end=st.sampled_from(["\n", "\n\n", "\r\n\r\n"]),
)
def test_entries_with_missing_fields_keep_their_own_data(entries, block_end):
    for e in entries:  # the link keys must hold links
        for k in ("source-page-url", "mrf-url"):
            if k in e:
                e[k] = "https://a.org/" + "".join(ch for ch in e[k] if ch.isalnum())
        if "contact-email" in e:
            e["contact-email"] = "x@a.org"
    text = block_end.join("".join(f"{k}: {v}\n" for k, v in e.items()) for e in entries)
    got, _ = parsed(text)
    assert got == [tuple(e.get(k, "") for k in KEYS) for e in entries]


def test_a_blank_line_ends_an_entry_in_a_normally_spaced_file():
    text = ("location-name: A\nmrf-url: https://a.org/a.csv\n\n"
            "location-name: C\nmrf-url: https://c.org/c.csv\n")
    got, _ = parsed(text)
    assert got == [("A", "", "https://a.org/a.csv", "", ""), ("C", "", "https://c.org/c.csv", "", "")]


def test_a_contact_after_a_blank_line_belongs_to_the_entry_before_it():
    text = ("location-name: A\nmrf-url: https://a.org/a.csv\n\n"
            "contact-name: B\ncontact-email: b@b.org\n")
    got, _ = parsed(text)
    assert got == [("A", "", "https://a.org/a.csv", "B", "b@b.org")]


# --- one-line files ---------------------------------------------------------------------------------


def test_a_line_with_only_two_keys_is_not_split():
    text = "contact-name: Billing Office, contact email: x@y.org\nmrf-url: https://a.org/a.csv\n"
    got, _ = parsed(text)
    assert got[0][3] == "Billing Office, contact email: x@y.org"


def test_key_like_text_inside_a_value_does_not_split_the_line():
    got, _ = parsed("location-name: A (see mrf-url: below)\nmrf-url: https://a.org/a.csv\n")
    assert got == [("A (see mrf-url: below)", "", "https://a.org/a.csv", "", "")]


def test_separators_between_one_line_fields_are_not_part_of_the_values():
    text = ("location-name: A; source-page-url: https://a.org/p; mrf-url: https://a.org/x.csv; "
            "contact-name: B | contact-email: b@a.org")
    got, _ = parsed(text)
    assert got == [("A", "https://a.org/p", "https://a.org/x.csv", "B", "b@a.org")]


def test_a_key_must_follow_whitespace_to_split_a_line():
    got, _ = parsed("location-name: A xmrf-url: https://a.org/x contact-name: B contact-email: b@a.org\n")
    assert got[0][0] == "A xmrf-url: https://a.org/x" and got[0][2] == ""


def test_comment_lines_are_ignored():
    got, _ = parsed("# location-name: Nobody mrf-url: https://evil.org contact-name: X contact-email: x@y.org\n"
                    "location-name: A\nmrf-url: https://a.org/a.csv\n")
    assert got == [("A", "", "https://a.org/a.csv", "", "")]


def test_a_line_that_does_not_start_with_a_key_is_not_split():
    text = "see location-name: A mrf-url: https://a.org/x contact-name: B contact-email: b@a.org\n"
    assert hpttxt.parse(text).entries == []


# --- double-spaced files: field order decides where an entry ends --------------------------------------


def spaced(*blocks):
    return "\n".join("\n".join(line + "\n" for line in b.strip().split("\n")) for b in blocks)


def test_a_missing_field_does_not_move_in_a_double_spaced_file():
    text = spaced(
        "location-name: Hospital A\nmrf-url: https://a.org/a.csv\ncontact-name: A\ncontact-email: a@a.org",
        "mrf-url: https://b.org/b.csv\ncontact-name: B\ncontact-email: b@b.org",
        "location-name: Hospital C\nmrf-url: https://c.org/c.csv\ncontact-name: C\ncontact-email: c@c.org",
    )
    got, _ = parsed(text)
    assert [(g[0], g[2]) for g in got] == [
        ("Hospital A", "https://a.org/a.csv"), ("", "https://b.org/b.csv"), ("Hospital C", "https://c.org/c.csv")]


def test_a_file_with_blank_lines_after_only_some_fields_is_one_entry():
    # seen in the wild: Ed Fraser Memorial Hospital has a blank line after the first three fields only
    text = ("location-name: Ed Fraser Memorial Hospital\n\nsource-page-url: https://e.org/p\n\n"
            "mrf-url:https://files.org/x.csv\n\ncontact-name: Dana\ncontact-email: d@e.org\n")
    got, f = parsed(text)
    assert got == [("Ed Fraser Memorial Hospital", "https://e.org/p", "https://files.org/x.csv", "Dana", "d@e.org")]
    assert not f.entries[0].issues


@settings(max_examples=300, deadline=None)
@given(
    entries=st.lists(
        # a block with only a contact is the contact of the entry before it, not an entry of its own
        st.lists(st.sampled_from(KEYS), min_size=2, max_size=5, unique=True).map(lambda ks: sorted(ks, key=KEYS.index))
        .filter(lambda ks: set(ks) - {"contact-name", "contact-email"}),
        min_size=1, max_size=4,
    ),
    values=st.data(),
)
def test_missing_fields_do_not_shift_in_a_double_spaced_file(entries, values):
    # neighbours must be distinguishable: the next entry starts at or before where the last one stopped
    for a, b in zip(entries, entries[1:]):
        assume(KEYS.index(b[0]) <= KEYS.index(a[-1]))
    built = []
    for ks in entries:
        built.append({k: ("https://a.org/" + values.draw(st.from_regex(r"[a-z]{1,8}", fullmatch=True)) if k.endswith("url")
                          else "x@a.org" if k.endswith("email") else values.draw(word)) for k in ks})
    text = "".join(f"{k}: {v}\n\n" for e in built for k, v in e.items())
    got, _ = parsed(text)
    assert got == [tuple(e.get(k, "") for k in KEYS) for e in built]


def test_the_last_value_on_a_one_line_entry_is_left_as_written():
    text = ("location-name: A; source-page-url: https://a.org/p; mrf-url: https://a.org/x.csv; "
            "contact-name: B; contact-email: b@a.org,")
    got, _ = parsed(text)
    assert got[0][3] == "B" and got[0][4] == "b@a.org,"


def test_key_like_words_in_a_value_do_not_split_the_line_even_with_three_keys():
    text = ("location-name: Alpha Hospital\n"
            "source-page-url: https://alpha.example/pt note location-name: not-a-key mrf-url: not-a-real-url\n"
            "mrf-url: https://alpha.example/mrf.csv\ncontact-name: Alice\ncontact-email: alice@alpha.example\n")
    got, _ = parsed(text)
    assert [(g[0], g[2], g[3]) for g in got] == [("Alpha Hospital", "https://alpha.example/mrf.csv", "Alice")]


def test_one_line_keys_out_of_the_cms_order_are_not_split():
    text = "mrf-url: https://a.org/x.csv location-name: A contact-name: B contact-email: b@a.org\n"
    got, _ = parsed(text)
    assert got == [("", "", "https://a.org/x.csv location-name: A contact-name: B contact-email: b@a.org", "", "")]


def test_a_key_spelling_the_parser_does_not_know_is_reported_not_raised():
    # "source pageurl" looks like a key but is not a spelling the parser resolves
    for odd in ("source pageurl", "Source-PageURL", "sourcepage url"):
        text = f"location-name: A Hospital\n{odd}: https://a.org/p\nmrf-url: https://a.org/a.csv\n"
        f = hpttxt.parse(text)
        assert [(e.location_name, e.source_page_url, e.mrf_url) for e in f.entries] == [("A Hospital", "", "https://a.org/a.csv")]
        assert f.issues == [f"unknown keys: {odd.lower()}"]


def test_an_unknown_key_spelling_inside_a_value_stays_in_the_value():
    text = "location-name: A Hospital (see sourcepage url: below)\nmrf-url: https://a.org/a.csv\n"
    f = hpttxt.parse(text)
    assert [(e.location_name, e.mrf_url) for e in f.entries] == [("A Hospital (see sourcepage url: below)", "https://a.org/a.csv")]


def test_a_one_line_entry_with_an_unknown_key_spelling_does_not_raise():
    text = "location-name: A; source pageurl: https://a.org/p; mrf-url: https://a.org/x.csv; contact-name: B; contact-email: b@a.org\n"
    f = hpttxt.parse(text)
    assert [(e.location_name, e.mrf_url, e.contact_name, e.contact_email) for e in f.entries] == [
        ("A; source pageurl: https://a.org/p", "https://a.org/x.csv", "B", "b@a.org")]


def test_hospital_location_name_is_read_as_the_location_name():
    # one live file writes the first key this way; its location name used to come out blank
    text = ("hospital-location-name: A Hospital\nsource-page-url: https://a.org/p\nmrf-url: https://a.org/a.csv\n"
            "contact-name: B\ncontact-email: b@a.org\n")
    got, f = parsed(text)
    assert got == [("A Hospital", "https://a.org/p", "https://a.org/a.csv", "B", "b@a.org")]
    assert f.issues == [] and f.entries[0].issues == []


def test_a_key_with_a_space_before_its_hyphen_is_still_that_key():
    # one live file writes "contact -name"; its contact name used to be dropped
    for key in ("contact -name", "contact - name", "Contact_-Name", "contact  name", "contact\tname", "contact\u2003name"):
        text = (f"location-name: A Hospital\nsource-page-url: https://a.org/p\nmrf-url: https://a.org/a.csv\n"
                f"{key}: B\ncontact-email: b@a.org\n")
        got, f = parsed(text)
        assert got == [("A Hospital", "https://a.org/p", "https://a.org/a.csv", "B", "b@a.org")], key
        assert f.issues == [], key


def test_spellings_that_were_already_read_still_are():
    for key, field in (("location_name", 0), ("Location Name", 0), ("locationname", 0), ("location", 0),
                       ("source_page_url", 1), ("source-page", 1), ("sourcepageurl", 1),
                       ("MRF_URL", 2), ("mrf", 2), ("mrfurl", 2),
                       ("contact name", 3), ("contactname", 3), ("contact_email", 4), ("contactemail", 4)):
        value = "https://a.org/x" if field in (1, 2) else "value"
        got, f = parsed(f"{key}: {value}\n")
        assert got[0][field] == value and f.issues == [], key


def test_unicode_key_dashes_do_not_change_url_values():
    for sep in ("\n", " "):
        source, price = "https://a.org/?q=a\u2013b", "https://a.org/fees\u20132026.csv"
        fields = ["location-name: A", f"source\u2013page-url: {source}", f"mrf\u2013url: {price}"]
        e, = hpttxt.parse(sep.join(fields)).entries
        assert (e.source_page_url, e.mrf_url) == (source, price)
