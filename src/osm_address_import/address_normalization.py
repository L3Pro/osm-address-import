"""Public address comparison policy with explicit uncertainty.

The legacy PR #25 key is retained for its historical dry-run decisions. New
eligibility findings use conservative comparisons and never infer an import
approval from spelling similarity.
"""

from __future__ import annotations

import re

ASCII_UPPER = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
NORMALIZATION_VERSION = "public-address-v1"
DIRECTIONS = {
    "NORTH": "N",
    "SOUTH": "S",
    "EAST": "E",
    "WEST": "W",
    "NORTHEAST": "NE",
    "NORTHWEST": "NW",
    "SOUTHEAST": "SE",
    "SOUTHWEST": "SW",
}
SUFFIXES = {
    "STREET": "ST",
    "ROAD": "RD",
    "AVENUE": "AVE",
    "BOULEVARD": "BLVD",
    "DRIVE": "DR",
    "LANE": "LN",
    "COURT": "CT",
    "PLACE": "PL",
    "TERRACE": "TER",
    "CIRCLE": "CIR",
    "PARKWAY": "PKWY",
    "HIGHWAY": "HWY",
}
UNIT_TYPES = {"APARTMENT": "APT", "SUITE": "STE", "UNIT": "UNIT"}

# These legacy mappings and functions are intentionally byte-equivalent to
# PR #25. Its historical classifications are tested before any policy change.
LEGACY_STREET_TYPES = {
    "ST": "STREET",
    "RD": "ROAD",
    "DR": "DRIVE",
    "AVE": "AVENUE",
    "BLVD": "BOULEVARD",
    "PL": "PLACE",
    "CT": "COURT",
    "LN": "LANE",
    "CIR": "CIRCLE",
    "PKWY": "PARKWAY",
    "TRL": "TRAIL",
}
LEGACY_DIRECTIONS = {
    "N": "NORTH",
    "S": "SOUTH",
    "E": "EAST",
    "W": "WEST",
    "NE": "NORTHEAST",
    "NW": "NORTHWEST",
    "SE": "SOUTHEAST",
    "SW": "SOUTHWEST",
}


def compact(value: str) -> str:
    """Fold ASCII case and whitespace only; retain punctuation and zeroes."""
    return " ".join(value.split()).translate(ASCII_UPPER)


def package_key(tags: dict[str, str]) -> tuple[str, str, str] | None:
    """Preserve the merged v1 validator's exact package duplicate key."""
    house, street = tags.get("addr:housenumber"), tags.get("addr:street")
    if (
        not isinstance(house, str)
        or not isinstance(street, str)
        or not house.strip()
        or not street.strip()
    ):
        return None
    unit = tags.get("addr:unit", "")
    if not isinstance(unit, str):
        return None
    return tuple(" ".join(value.split()).casefold() for value in (house, street, unit))


def structured_key(fields: dict[str, str]) -> tuple[str, ...]:
    """Use PR #17's documented equivalence only in separate source fields."""
    return (
        compact(fields.get("house_number", "")),
        DIRECTIONS.get(
            compact(fields.get("pre_directional", "")),
            compact(fields.get("pre_directional", "")),
        ),
        compact(fields.get("street_name", "")),
        SUFFIXES.get(
            compact(fields.get("street_suffix", "")),
            compact(fields.get("street_suffix", "")),
        ),
        DIRECTIONS.get(
            compact(fields.get("post_directional", "")),
            compact(fields.get("post_directional", "")),
        ),
        UNIT_TYPES.get(
            compact(fields.get("unit_type", "")), compact(fields.get("unit_type", ""))
        ),
        compact(fields.get("unit_id", "")),
    )


def legacy_normalized_street(value):
    words = re.findall(r"[A-Z0-9]+", (value or "").upper())
    return " ".join(
        LEGACY_STREET_TYPES.get(
            LEGACY_DIRECTIONS.get(w, w), LEGACY_DIRECTIONS.get(w, w)
        )
        for w in words
    )


def legacy_normalized_number(value):
    return re.sub(r"\s+", "", str(value or "").upper()).replace("-", "-")


def legacy_address_key(number, street, unit=None):
    return (
        legacy_normalized_number(number),
        legacy_normalized_street(street),
        re.sub(r"[^A-Z0-9]", "", str(unit or "").upper()),
    )


def compare_tags(left: dict[str, str], right: dict[str, str]) -> dict:
    """Compare OSM-style tags without promoting guessed equivalence."""
    a, b = package_key(left), package_key(right)
    if a is None or b is None:
        return {
            "relationship": "UNCERTAIN",
            "reason_codes": ["ADDRESS_FIELDS_INCOMPLETE"],
            "left_key": a,
            "right_key": b,
        }
    if a == b:
        for field in ("addr:housenumber", "addr:street", "addr:unit"):
            if compact(left.get(field, "")) != compact(right.get(field, "")):
                return {
                    "relationship": "UNCERTAIN",
                    "reason_codes": ["UNICODE_CASE_EQUIVALENCE_UNVERIFIED"],
                    "left_key": a,
                    "right_key": b,
                }
        return {
            "relationship": "EXACT",
            "reason_codes": ["EXACT_NORMALIZED_ADDRESS"],
            "left_key": a,
            "right_key": b,
        }
    if a[2] != b[2]:
        relationship, reason = "DIFFERENT", "UNIT_DIFFERS"
    elif a[0] != b[0]:
        relationship, reason = (
            ("UNCERTAIN", "HOUSE_NUMBER_FORMAT_UNCERTAIN")
            if (legacy_normalized_number(a[0]) == legacy_normalized_number(b[0]))
            else ("DIFFERENT", "HOUSE_NUMBER_DIFFERS")
        )
    elif legacy_normalized_street(a[1]) == legacy_normalized_street(b[1]):
        relationship, reason = "UNCERTAIN", "STREET_EQUIVALENCE_UNVERIFIED"
    else:
        relationship, reason = "DIFFERENT", "STREET_DIFFERS"
    return {
        "relationship": relationship,
        "reason_codes": [reason],
        "left_key": a,
        "right_key": b,
    }


def compare_structured(left: dict[str, str], right: dict[str, str]) -> dict:
    """Recognize abbreviations only in explicitly parsed components."""
    a, b = structured_key(left), structured_key(right)
    if a == b:
        exact = all(
            compact(left.get(k, "")) == compact(right.get(k, ""))
            for k in (
                "house_number",
                "pre_directional",
                "street_name",
                "street_suffix",
                "post_directional",
                "unit_type",
                "unit_id",
            )
        )
        return {
            "relationship": "EXACT" if exact else "DOCUMENTED_EQUIVALENT",
            "reason_codes": [
                "EXACT_NORMALIZED_ADDRESS" if exact else "PARSED_COMPONENT_EQUIVALENCE"
            ],
            "left_key": a,
            "right_key": b,
        }
    if a[0] != b[0]:
        reason = "HOUSE_NUMBER_DIFFERS"
    elif a[-1] != b[-1]:
        reason = "UNIT_DIFFERS"
    else:
        reason = "STRUCTURED_STREET_DIFFERS"
    return {
        "relationship": "DIFFERENT",
        "reason_codes": [reason],
        "left_key": a,
        "right_key": b,
    }
