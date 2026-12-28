import csv
from unittest.mock import Mock

from scripts import owners


def test_only_corroborated_suffixes_join_both_outputs(tmp_path, monkeypatch, capsys):
    registry = tmp_path / "data" / "registry"
    registry.mkdir(parents=True)
    (registry / "hospitals.csv").write_text(
        "ccn,name,pos_name\n"
        "070010,Bridgeport Hospital,\n"
        "200039,Maine General Medical Center,Mainegeneral Medical Center\n"
        "194087,Freedom Behavioral Hospital Of Monroe,\n"
        "70111A,Federal Hospital,\n"
        "070111,Other Hospital,\n"
        "22S083,Needham Unit,\n"
    )
    cases = [
        ("07001001", "BRIDGEPORT HOSPITAL INC", "070010"),
        ("200039A", "MAINEGENERAL MEDICAL CENTER", "200039"),
        ("070010001", "Bridgeport Hospital", "070010"),
        ("070010", "Bridgeport Hospital", "070010"),
        ("194087A", "Allegiance Health Center Of Ruston", None),
        ("99999901", "Bridgeport Hospital", None),
        ("22S083A", "Needham Unit", None),
        ("070010A", "", None),
        ("0700101", "Bridgeport Hospital", None),
        ("0700100001", "Bridgeport Hospital", None),
        ("070010AB", "Bridgeport Hospital", None),
        ("070010a", "Bridgeport Hospital", None),
        ("070010??", "Bridgeport Hospital", None),
        ("7001001", "Bridgeport Hospital", "070010"),
        ("70010001", "Bridgeport Hospital", "070010"),
        ("70010A", "Bridgeport Hospital", "070010"),
        ("70010B", "Other Hospital", None),
        ("700101", "Existing Enrollment", "700101"),
        ("70111A", "Other Hospital", "70111A"),
        ("01014f", "Federal Hospital", "01014F"),
        ("ABCDEF", "Malformed", None),
        ("01 014", "Malformed", None),
        ("N/A", "Malformed", None),
        ("70010", "Existing Enrollment", "070010"),
        ("22S083", "Needham Unit", "22S083"),
        ("", "Missing CCN", None),
    ]
    enrollments = [{"CCN": c, "NPI": str(1000000000 + i), "ORGANIZATION NAME": name,
                    "ENROLLMENT ID": str(i)} for i, (c, name, _) in enumerate(cases)]
    owner_rows = [{"TYPE - OWNER": "O", "ENROLLMENT ID": str(i), "ORGANIZATION NAME - OWNER": str(i)}
                  for i in range(len(cases))]
    for enrollment, role in [("070010", "Parent"), ("07001001", "Parent"), ("07001001", "Manager")]:
        eid = next(r["ENROLLMENT ID"] for r in enrollments if r["CCN"] == enrollment)
        owner_rows.append({"TYPE - OWNER": "O", "ENROLLMENT ID": eid,
                           "ORGANIZATION NAME - OWNER": "Shared owner", "ROLE TEXT - OWNER": role})
    monkeypatch.setattr(owners, "ROOT", tmp_path)
    monkeypatch.setattr(owners, "OUT", registry / "hospital_owners.csv")
    monkeypatch.setattr(owners, "NPI_OUT", registry / "ccn_npi.csv")
    monkeypatch.setattr(owners.requests, "Session", Mock())
    monkeypatch.setattr(owners, "latest_csv", lambda s, cat, title: title)
    monkeypatch.setattr(owners, "rows", lambda s, title: enrollments if title == "Hospital Enrollments" else owner_rows)

    owners.main()

    with owners.NPI_OUT.open() as f:
        assert sorted((r["ccn"], r["npi"]) for r in csv.DictReader(f)) == sorted(
            (expected, enrollments[i]["NPI"]) for i, (_, _, expected) in enumerate(cases) if expected)
    with owners.OUT.open() as f:
        expected_owners = [(expected, str(i), "") for i, (_, _, expected) in enumerate(cases) if expected]
        expected_owners.extend(("070010", "Shared owner", role) for role in ("Manager", "Parent"))
        assert sorted((r["ccn"], r["owner"], r["role"]) for r in csv.DictReader(f)) == sorted(expected_owners)
    log = capsys.readouterr().out
    for ccn, _, expected in cases:
        if ccn and expected is None:
            assert ccn in log
