from copy import deepcopy

import pandas as pd
import pytest

from checker import findings, labels, scorecard, spec_rules


@pytest.mark.parametrize(("field", "value", "flag"), [
    ("FLT_NUMBER", " ", "MISS_FLT_NUMBER"),
    ("FLT_DATE", "not-a-date", "MISS_FLT_DATE"),
    ("ORI", None, "MISS_ORI"),
    ("DEST", "", "MISS_DEST"),
    ("DISTANCE", None, "MISS_DIST"),
    ("PCF", " ", "MISS_PCF"),
    ("AIRCRAFT_HOUR", None, "MISS_HOUR"),
    ("PASSENGER_SEAT", "", "MISS_SEAT"),
    ("PASSENGER", None, "MISS_PAX"),
    ("PASSENGER_DETAIL", [], "MISS_DETAIL"),
    ("PASSENGER_DETAIL", None, "MISS_DETAIL"),
    ("PASSENGER_DETAIL", [{"NATIONALITY": "ID", "PAX_NATIONALITY": None}], "MISS_PAXNAT"),
])
def test_missing_required_inputs_are_never_valid(make_record, evaluate, field, value, flag):
    _, flags, _ = evaluate([make_record(**{field: value})])
    assert flags.at[0, flag]
    assert not flags.at[0, "LENGKAP"]
    assert flags.at[0, "ISI"] != "Valid"


@pytest.mark.parametrize(("field", "flag", "missing"), [
    ("DISTANCE", "FORMAT_NUM_DIST", "MISS_DIST"),
    ("PCF", "FORMAT_NUM_PCF", "MISS_PCF"),
    ("PASSENGER_SEAT", "FORMAT_NUM_SEAT", "MISS_SEAT"),
    ("PASSENGER", "FORMAT_NUM_PAX", "MISS_PAX"),
])
def test_filled_non_numeric_fields_are_present_but_nonconforming(
    make_record, evaluate, field, flag, missing
):
    _, flags, _ = evaluate([make_record(**{field: "not-a-number"})])
    assert flags.at[0, flag]
    assert not flags.at[0, missing]
    assert flags.at[0, "LENGKAP"]
    assert flags.at[0, "ISI"] == "Tidak Sesuai"


@pytest.mark.parametrize("duration", ["5:05", "1:0", "-21:25", "01:30:00", "oops"])
def test_duration_requires_two_digit_hour_and_minute(make_record, evaluate, duration):
    _, flags, _ = evaluate([make_record(AIRCRAFT_HOUR=duration)])
    assert flags.at[0, "FORMAT_HOUR"]
    assert flags.at[0, "ISI"] == "Tidak Sesuai"


@pytest.mark.parametrize("duration", ["00:00", "01:30", "23:59"])
def test_documented_duration_shape_passes(make_record, evaluate, duration):
    _, flags, _ = evaluate([make_record(AIRCRAFT_HOUR=duration)])
    assert not flags.at[0, "FORMAT_HOUR"]
    assert flags.at[0, "ISI"] == "Valid"


@pytest.mark.parametrize("nationality", ["IDN", "Indonesia", "ZZ", ""])
def test_nationality_requires_iso2_even_when_a_mapping_exists(
    make_record, evaluate, nationality
):
    detail = [{"NATIONALITY": nationality, "PAX_NATIONALITY": 100}]
    _, flags, _ = evaluate([make_record(PASSENGER_DETAIL=detail)])
    assert flags.at[0, "FORMAT_NAT"]
    assert flags.at[0, "ISI"] == "Tidak Sesuai"


def test_filled_non_numeric_nationality_count_is_not_missing(make_record, evaluate):
    detail = [{"NATIONALITY": "ID", "PAX_NATIONALITY": "many"}]
    _, flags, _ = evaluate([make_record(PASSENGER_DETAIL=detail)])
    assert flags.at[0, "FORMAT_NUM_PAXNAT"]
    assert not flags.at[0, "MISS_PAXNAT"]
    assert flags.at[0, "ISI"] == "Tidak Sesuai"


@pytest.mark.parametrize(("changes", "flag"), [
    ({"PCF": 0}, "WARN_PCF_ZERO"),
    ({"PCF": -1}, "WARN_PCF_ZERO"),
    ({"DISTANCE": 0}, "WARN_DIST_ZERO"),
    ({"PASSENGER_SEAT": 99}, "WARN_PAX_OVER_SEAT"),
    ({"PASSENGER_DETAIL": [{"NATIONALITY": "ID", "PAX_NATIONALITY": 99}]}, "WARN_SUM_MISMATCH"),
    ({"PASSENGER_DETAIL": [
        {"NATIONALITY": "ID", "PAX_NATIONALITY": -1},
        {"NATIONALITY": "SG", "PAX_NATIONALITY": 101},
    ]}, "WARN_PAXNAT_NEG"),
])
def test_agreed_reasonableness_cases_are_warning(make_record, evaluate, changes, flag):
    _, flags, _ = evaluate([make_record(**changes)])
    assert flags.at[0, flag]
    assert flags.at[0, "LENGKAP"]
    assert flags.at[0, "ISI"] == "Warning"


@pytest.mark.parametrize(("missing", "format_bad", "warning", "expected"), [
    (False, False, False, "Valid"),
    (True, False, False, "Tidak Dinilai"),
    (False, True, False, "Tidak Sesuai"),
    (False, False, True, "Warning"),
    (True, True, False, "Tidak Sesuai"),
    (True, False, True, "Warning"),
    (False, True, True, "Tidak Sesuai"),
    (True, True, True, "Tidak Sesuai"),
])
def test_two_marker_truth_table(missing, format_bad, warning, expected):
    columns = spec_rules.MISS_FLAGS + spec_rules.FORMAT_FLAGS + spec_rules.WARN_FLAGS
    flags = pd.DataFrame(False, index=[0], columns=columns)
    flags.loc[0, ["MISS_DIST", "FORMAT_HOUR", "WARN_PCF_ZERO"]] = [
        missing, format_bad, warning,
    ]
    result = labels.classify(flags)
    assert bool(result.at[0, "LENGKAP"]) is not missing
    assert result.at[0, "ISI"] == expected


def test_duplicate_counter_marks_every_member_without_relabelling(make_record, evaluate):
    first = make_record()
    second = deepcopy(first)
    second["id"] = "synthetic-other-submission"
    _, flags, _ = evaluate([first, second])
    assert flags["DUP"].tolist() == [True, True]
    assert flags["ISI"].tolist() == ["Valid", "Valid"]


@pytest.mark.parametrize("different_field", ["FLT_NUMBER", "FLT_DATE", "ORI", "DEST"])
def test_distinct_flight_keys_are_not_duplicates(make_record, evaluate, different_field):
    first = make_record()
    second = deepcopy(first)
    second["id"] = "synthetic-distinct"
    second[different_field] = "2026-08-02" if different_field == "FLT_DATE" else "OTHER"
    _, flags, _ = evaluate([first, second])
    assert flags["DUP"].tolist() == [False, False]


def test_retired_flag_families_are_not_reintroduced(make_record, evaluate):
    _, flags, _ = evaluate([make_record()])
    assert not any(c.startswith("INV_") or c == "HOUR_NEGATIVE" for c in flags)


@pytest.mark.regression
def test_nationality_checks_preserve_row_identity_after_filtering(make_record, make_frame):
    records = [make_record(), make_record(PASSENGER_DETAIL=[
        {"NATIONALITY": "IDN", "PAX_NATIONALITY": 100},
    ])]
    contiguous = make_frame(records)
    filtered = contiguous.copy()
    filtered.index = [10, 20]
    expected, _ = spec_rules.evaluate(contiguous)
    actual, nat = spec_rules.evaluate(filtered)
    pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected)

    actual = labels.classify(actual)
    expected = labels.classify(expected)
    actual["DUP"] = labels.duplicate_mask(filtered)
    expected["DUP"] = labels.duplicate_mask(contiguous)
    assert findings.build(filtered, actual, nat)[0] == findings.build(
        contiguous, expected, spec_rules.evaluate(contiguous)[1]
    )[0]
    assert scorecard.build(filtered, actual, nat).to_dict("records") == scorecard.build(
        contiguous, expected, spec_rules.evaluate(contiguous)[1]
    ).to_dict("records")
