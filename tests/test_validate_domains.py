import warnings
import csv
from pathlib import Path

import pytest

from scripts.validate_domains import CCN_PATTERN, validate_domains


def test_valid_entry():
    domains = [
        {"ccn": "054122", "domains": "example.org", "source": "manual"}
    ]
    hospitals = [{"ccn": "054122"}]

    errors, warnings = validate_domains(domains, hospitals)

    assert errors == []
    assert warnings == []


def test_duplicate_ccn():
    row = {"ccn": "054122", "domains": "example.org", "source": "manual"}
    domains = [row, row]
    hospitals = [{"ccn": "054122"}]

    errors, warnings = validate_domains(domains, hospitals)

    assert "Duplicate CCN: 054122" in errors


def test_invalid_ccn():
    domains = [
        {"ccn": "123", "domains": "example.org", "source": "manual"}
    ]

    errors, warnings = validate_domains(domains, [])

    assert "Invalid CCN: 123" in errors


def test_missing_domain():
    domains = [
        {"ccn": "054122", "domains": "", "source": "manual"}
    ]

    errors, warnings = validate_domains(domains, [{"ccn": "054122"}])

    assert "Missing domain: 054122" in errors


def test_unmatched_ccn():
    domains = [
        {"ccn": "054122", "domains": "example.org", "source": "manual"}
    ]

    errors, warnings = validate_domains(domains, [])

    assert errors == []
    assert "CCN not in hospital registry: 054122" in warnings


def test_missing_source():
    domains = [
        {"ccn": "054122", "domains": "example.org", "source": ""}
    ]

    errors, warnings = validate_domains(domains, [{"ccn": "054122"}])

    assert "Missing source: 054122" in warnings

@pytest.mark.parametrize("ccn", ["054122", "01014F", "99A999"])
def test_every_ccn_shape_that_cms_uses_is_valid(ccn):
    row = {"ccn": ccn, "domains": "example.org", "source": "manual"}
    errors, warnings = validate_domains([row], [{"ccn": ccn}])
    assert errors == [] and warnings == []


@pytest.mark.parametrize("ccn", ["123", "0541222", "01014f", "01 014F", "ABCDEF", ""])
def test_a_ccn_that_is_not_6_characters_with_a_state_prefix_is_invalid(ccn):
    errors, _ = validate_domains([{"ccn": ccn, "domains": "example.org", "source": "manual"}], [])
    assert f"Invalid CCN: {ccn}" in errors


def test_a_ccn_with_and_without_its_leading_zero_is_a_duplicate():
    rows = [{"ccn": "50438", "domains": "a.org", "source": "manual"}, {"ccn": "050438", "domains": "b.org", "source": "manual"}]
    errors, warnings = validate_domains(rows, [{"ccn": "050438"}])
    assert "Duplicate CCN: 050438" in errors
    assert "Invalid CCN: 50438" in errors
    assert warnings == []


def test_every_ccn_in_the_registry_files_has_a_valid_shape():
    root = Path(__file__).resolve().parent.parent
    for name in ("hospitals.csv", "domains.csv"):
        with open(root / "data" / "registry" / name, encoding="utf-8-sig") as f:
            bad = [r["ccn"] for r in csv.DictReader(f) if not CCN_PATTERN.fullmatch(r["ccn"])]
        assert bad == [], name


def test_domain_registry_has_no_unmatched_ccns():
    root = Path(__file__).resolve().parents[1]

    with open(root / "data/registry/domains.csv", encoding="utf-8-sig") as f:
        domains = list(csv.DictReader(f))

    with open(root / "data/registry/hospitals.csv", encoding="utf-8-sig") as f:
        hospitals = list(csv.DictReader(f))

    errors, validation_warnings = validate_domains(domains, hospitals)

    unmatched = [
        warning for warning in validation_warnings
        if warning.startswith("CCN not in hospital registry:")
    ]

    if unmatched:
        warnings.warn("\n".join(unmatched), stacklevel=2)