import pytest

from checker import reports, rules


def test_synthetic_fixture_global_metrics(classified_flights):
    df, flags, _ = classified_flights
    assert reports.global_metrics(df, flags) == {
        "kelengkapan": 75.0, "kesesuaian": 75.0, "kewajaran": 75.0,
        "keunikan": 66.7, "skor": 72.9,
        "metric_counts": {
            "kelengkapan": {"passed": 3, "eligible": 4},
            "kesesuaian": {"passed": 3, "eligible": 4},
            "kewajaran": {"passed": 3, "eligible": 4},
            "keunikan": {"passed": 4, "eligible": 6},
        },
    }


def test_synthetic_airline_counts_exclude_duplicate_submissions(classified_flights):
    df, flags, nat = classified_flights
    rows = {r["airline"]: r for r in reports.build_scorecard(df, flags, nat)}
    assert rows["ZX"]["flights"] == 4
    assert rows["ZX"]["dup_rows"] == 2
    assert rows["ZX"]["valid"] == 1
    assert rows["ZX"]["tidak_lengkap"] == 1
    assert rows["ZY"]["tidak_sesuai"] == 1
    assert rows["ZY"]["warning"] == 1
    assert rows["ZX"]["metric_counts"] == {
        "kelengkapan": {"passed": 1, "eligible": 2},
        "kesesuaian": {"passed": 2, "eligible": 2},
        "kewajaran": {"passed": 2, "eligible": 2},
        "keunikan": {"passed": 2, "eligible": 4},
    }
    assert rows["ZY"]["metric_counts"] == {
        "kelengkapan": {"passed": 2, "eligible": 2},
        "kesesuaian": {"passed": 1, "eligible": 2},
        "kewajaran": {"passed": 1, "eligible": 2},
        "keunikan": {"passed": 2, "eligible": 2},
    }


def test_halfway_score_rounding_agrees_between_global_and_airline(make_record, evaluate):
    records = [make_record(PCF=0 if i < 2 else 100) for i in range(9)]
    df, flags, nat = evaluate(records)
    overall = reports.global_metrics(df, flags)
    airline = reports.build_scorecard(df, flags, nat)[0]
    assert overall["kewajaran"] == 77.8
    assert overall["skor"] == airline["skor"] == 94.4
    assert reports.metric_percentage({"passed": 1, "eligible": 16}) == 6.2
    assert reports.metric_percentage({"passed": 3, "eligible": 16}) == 18.8


def test_daily_counts_reconcile_to_airline_and_global_counts(classified_flights):
    df, flags, nat = classified_flights
    daily = reports.daily(df, flags)
    grid = reports.daily_by_airline(df, flags)
    sc = reports.build_scorecard(df, flags, nat)
    for count in ("total", "pax", "lengkap", "tidak_lengkap", "valid",
                  "tidak_sesuai", "warning", "duplikat"):
        assert sum(r[count] for r in grid) == sum(r[count] for r in daily)
    assert sum(r["valid"] for r in grid) == sum(r["valid"] for r in sc)
    assert sum(r["duplikat"] for r in grid) == sum(r["dup_rows"] for r in sc)
    overall = reports.global_metrics(df, flags)["metric_counts"]
    for metric in reports.METRICS:
        for field in ("passed", "eligible"):
            assert sum(r["metric_counts"][metric][field] for r in daily) == overall[metric][field]
            assert sum(r["metric_counts"][metric][field] for r in grid) == overall[metric][field]


def test_no_flight_day_has_zero_counts_and_unavailable_metrics(classified_flights):
    df, flags, _ = classified_flights
    row = next(r for r in reports.daily_by_airline(df, flags)
               if r["airline"] == "ZY" and r["tanggal"] == "2026-08-01")
    assert row["total"] == 0
    assert all(row[key] is None for key in reports.METRICS)


def test_missing_inputs_do_not_pass_content_checks_by_default(make_record, evaluate):
    row = make_record(DISTANCE=None, PCF=None, AIRCRAFT_HOUR=None,
                      PASSENGER_SEAT=None, PASSENGER=None, PASSENGER_DETAIL=None)
    df, flags, _ = evaluate([row])
    metrics = reports.global_metrics(df, flags)
    assert flags.at[0, "ISI"] == "Tidak Dinilai"
    assert metrics["kelengkapan"] == 0
    assert metrics["kesesuaian"] is None
    assert metrics["kewajaran"] is None
    assert metrics["metric_counts"]["kesesuaian"] == {"passed": 0, "eligible": 0}
    assert metrics["metric_counts"]["kewajaran"] == {"passed": 0, "eligible": 0}


@pytest.mark.regression
@pytest.mark.parametrize("scope", ["global", "airline", "daily", "daily_by_airline"])
def test_format_priority_does_not_hide_reasonableness_failure(make_record, evaluate, scope):
    df, flags, nat = evaluate([make_record(PCF=0, AIRCRAFT_HOUR="1:0")])
    assert flags.at[0, "ISI"] == "Tidak Sesuai"
    assert flags.at[0, "WARN_PCF_ZERO"]
    if scope == "global":
        metrics = reports.global_metrics(df, flags)
        result = reports.build(rules.build(df))
        assert result["kpis"]["tidak_sesuai"] == 1
        assert result["kpis"]["warning"] == 0
        assert result["scorecard"][0]["warning"] == 0
        assert result["metrics"]["kewajaran"] == 0
    elif scope == "airline":
        metrics = reports.build_scorecard(df, flags, nat)[0]
    else:
        metrics = getattr(reports, scope)(df, flags)[0]
    assert metrics["kesesuaian"] == 0
    assert metrics["kewajaran"] == 0, (
        "Kewajaran must reflect the warning flag even when the display label is Tidak Sesuai"
    )


def test_every_problem_is_kept_on_an_incomplete_record(make_record, evaluate):
    df, flags, nat = evaluate([make_record(DISTANCE=None, PCF=0, AIRCRAFT_HOUR="1:0")])
    rows, totals = reports.build_findings(df, flags, nat)
    row = rows[0]
    assert set(row["flags"]) == {"MISS_DIST", "FORMAT_HOUR", "WARN_PCF_ZERO"}
    assert len(row["problems"]) == 3
    assert all(problem in row["detail"] for problem in row["problems"])
    assert row["lengkap"] is False
    assert row["isi"] == "Tidak Sesuai"
    assert totals == {"ZX": 1}


def test_valid_and_findings_form_a_complete_disjoint_partition(classified_flights):
    df, flags, nat = classified_flights
    rows, totals = reports.build_findings(df, flags, nat)
    problems = [r for r, flagged in zip(rows, flags["IS_FINDING"]) if flagged]
    valid = [r for r, flagged in zip(rows, flags["IS_FINDING"]) if not flagged]
    assert len(rows) == len(df)
    assert len(problems) == 5
    assert len(valid) == 1
    assert sum(totals.values()) == len(problems)
    assert not {r["title"] for r in problems}.intersection(r["title"] for r in valid)
    assert all(r["lengkap"] and r["isi"] == "Valid" for r in valid)
    assert all("teknis" not in r and "dup" not in r for r in valid)
    assert all("teknis" in r for r in problems)


def test_duplicate_details_keep_both_submission_ids(classified_flights):
    df, flags, nat = classified_flights
    rows, _ = reports.build_findings(df, flags, nat)
    duplicates = [r for r in rows if "dup" in r]
    assert len(duplicates) == 2
    for row in duplicates:
        assert row["dup"]["jumlah"] == 2
        assert [m["id"] for m in row["dup"]["anggota"]] == [
            "synthetic-duplicate-a", "synthetic-duplicate-b",
        ]


def test_findings_keep_original_nationality_and_numeric_values(classified_flights):
    df, flags, nat = classified_flights
    rows, _ = reports.build_findings(df, flags, nat)
    row = next(r for r in rows if r.get("teknis", {}).get("id") == "synthetic-format")
    assert row["teknis"]["nat"] == [["IDN", "40"]]
    assert row["teknis"]["nat_bad"] == ["IDN"]
    assert row["teknis"]["nilai"]["PASSENGER"] == "40"


def test_findings_are_deterministic_when_source_order_changes(flight_records, evaluate):
    results = []
    for records in (flight_records, list(reversed(flight_records))):
        df, flags, nat = evaluate(records)
        results.append(reports.build_findings(df, flags, nat))
    assert results[0][0] == list(reversed(results[1][0]))
    assert results[0][1] == results[1][1]


def test_nationality_top_counts_bad_entries_and_keeps_stable_ties(make_record, evaluate):
    records = [make_record(PASSENGER_DETAIL=[{"NATIONALITY": code, "PAX_NATIONALITY": 100}])
               for code in ("ZZ", "IDN", "ZZ", "IDN")]
    df, flags, nat = evaluate(records)
    row = reports.build_scorecard(df, flags, nat)[0]
    assert row["nationality_bad_total"] == 4
    assert row["nationality_top"] == [{"code": "IDN", "entries": 2},
                                      {"code": "ZZ", "entries": 2}]


def test_airline_sort_uses_code_as_secondary_key(make_record, evaluate):
    df, flags, nat = evaluate([make_record(airlines_id="ZY"), make_record(airlines_id="ZX")])
    assert [r["airline"] for r in reports.build_scorecard(df, flags, nat)] == ["ZX", "ZY"]


@pytest.mark.regression
def test_daily_metrics_preserve_unavailable_values_as_json_null(make_record, evaluate):
    df, flags, _ = evaluate([make_record(DISTANCE=None, PCF=None, AIRCRAFT_HOUR=None,
                                       PASSENGER_SEAT=None, PASSENGER=None, PASSENGER_DETAIL=None)])
    row = reports.daily(df, flags)[0]
    assert row["kesesuaian"] is None
    assert row["kewajaran"] is None


def test_flag_counts_cover_each_rule_without_replacing_labels(classified_flights):
    df, flags, nat = classified_flights
    row = next(r for r in reports.build_scorecard(df, flags, nat) if r["airline"] == "ZY")
    assert row["flag_counts"]["FORMAT_NAT"] == 1
    assert row["flag_counts"]["WARN_PCF_ZERO"] == 1
    assert set(row["flag_counts"]) == set(spec for spec, _ in reports.PRIORITY)
