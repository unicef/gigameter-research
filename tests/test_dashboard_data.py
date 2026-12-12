"""Dashboard data helpers: the country index from manifests, and ledger slices. Synthetic countries only."""

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from ledger_fixtures import fake_build

from src.utils.dashboard_data import (
    MISSING_VERSION,
    apply_slice,
    build_facets,
    country_label,
    format_data_as_of,
    index_frame,
    index_summary,
    scan_countries,
    selected_country,
    slice_key,
    slice_problem,
    slice_rows,
    sort_versions,
    warning_flags,
)
from src.utils.ledger_store import LedgerNotFoundError

BUILD = "20261210T171500Z-abc1234"
OTHER_BUILD = "20261201T090000Z-abc1234"


def _manifest(iso3: str, build_id: str = BUILD, **overrides) -> dict:
    manifest = {
        "build_id": build_id,
        "country_iso3": iso3,
        "data_as_of": "2026-12-10T17:15:00Z",
        "ledger": {"rows": 90},
        "pins": {"rows": 40, "warnings": {"out_of_range": 1, "zero_zero": 2}},
        "coverage_by_month": [
            {"month_utc": "2026-11", "rows_total": 100, "rows_with_coords": 60, "schools_any": 12, "schools_with_coords": 9},
            {"month_utc": "2026-10", "rows_total": 200, "rows_with_coords": 30, "schools_any": 20, "schools_with_coords": 5},
        ],
        "warnings": {
            "schools_without_pin": 3,
            "rows_without_pin": 7,
            "null_device_id_rows": 4,
            "zero_zero_rows": 1,
            "rows_vs_previous": None,
            "pins_moved": None,
            "pins_added": None,
            "pins_removed": None,
            "previous_build_id": None,
            "pins_version_unavailable": False,
        },
    }
    manifest.update(overrides)
    return manifest


def _country(root: Path, iso3: str, build_id: str = BUILD, *, latest: str | None = None, manifest=None) -> None:
    build_dir = fake_build(root, iso3, build_id)
    text = manifest if isinstance(manifest, str) else json.dumps(manifest or _manifest(iso3, build_id))
    (build_dir / "manifest.json").write_text(text)
    (root / iso3 / "LATEST").write_text((build_id if latest is None else latest) + "\n")


def _environ(root: Path) -> dict:
    return {"GIGAMETER_LEDGER_DIR": str(root)}


def _by_iso3(entries) -> dict:
    return {entry.iso3: entry for entry in entries}


# -------------------------------------------------------------------
# Country index
# -------------------------------------------------------------------
def test_a_valid_country_reads_its_figures_from_the_manifest_only(tmp_path):
    _country(tmp_path, "QQA")

    (entry,) = scan_countries(environ=_environ(tmp_path))

    assert entry.iso3 == "QQA"
    assert entry.problem is None
    assert entry.build.build_id == BUILD
    figures = entry.figures
    assert figures.rows_total == 300
    assert figures.rows_with_coords == 90
    assert figures.coverage_pct == pytest.approx(30.0)
    assert (figures.peak_schools_with_coords, figures.peak_schools_any) == (9, 20)
    assert (figures.latest_month, figures.latest_schools_with_coords, figures.latest_schools_any) == ("2026-11", 9, 12)
    assert (figures.first_month, figures.last_month) == ("2026-10", "2026-11")
    assert figures.pins == 40
    assert figures.pin_warnings == 3
    assert figures.data_as_of == "2026-12-10T17:15:00Z"


def test_coverage_is_none_when_no_row_was_counted(tmp_path):
    months = [{"month_utc": "2026-11", "rows_total": 0, "rows_with_coords": 0, "schools_any": 0, "schools_with_coords": 0}]
    _country(tmp_path, "QQA", manifest=_manifest("QQA", coverage_by_month=months))

    (entry,) = scan_countries(environ=_environ(tmp_path))

    assert entry.figures.coverage_pct is None


@pytest.mark.parametrize(
    "setup, expected",
    [
        (lambda root: fake_build(root, "QQB", BUILD), "LATEST"),
        (lambda root: _country(root, "QQB", latest=OTHER_BUILD), OTHER_BUILD),
        (lambda root: _country(root, "QQB", manifest="{not json"), "not valid JSON"),
        (lambda root: _country(root, "QQB", manifest={"build_id": BUILD, "country_iso3": "QQB"}), "data_as_of"),
        (lambda root: _country(root, "QQB", manifest=_manifest("QQC")), "QQC"),
        (lambda root: _country(root, "QQB", manifest=_manifest("QQB", OTHER_BUILD)), OTHER_BUILD),
        (lambda root: _country(root, "QQB", manifest=_manifest("QQB", coverage_by_month=[])), "coverage_by_month"),
    ],
    ids=["no-latest", "latest-missing-build", "bad-json", "missing-field", "iso3-mismatch", "build-id-mismatch", "no-months"],
)
def test_a_broken_country_is_a_status_row_and_never_hides_the_others(tmp_path, setup, expected):
    _country(tmp_path, "QQA")
    setup(tmp_path)

    entries = _by_iso3(scan_countries(environ=_environ(tmp_path)))

    assert entries["QQA"].problem is None
    broken = entries["QQB"]
    assert broken.figures is None
    assert expected in broken.problem


def test_only_three_letter_upper_case_folders_are_countries(tmp_path):
    _country(tmp_path, "QQA")
    (tmp_path / "archive").mkdir()
    (tmp_path / "QQ").mkdir()
    (tmp_path / ".QQB").mkdir()
    (tmp_path / ".DS_Store").write_text("")
    (tmp_path / ".build.lock").write_text("1 " + BUILD)

    assert [e.iso3 for e in scan_countries(environ=_environ(tmp_path))] == ["QQA"]


def test_a_missing_root_or_no_valid_country_raises(tmp_path):
    with pytest.raises(LedgerNotFoundError, match="No ledgers"):
        scan_countries(environ=_environ(tmp_path / "absent"))

    fake_build(tmp_path, "QQA", BUILD)
    with pytest.raises(LedgerNotFoundError, match="No ledgers"):
        scan_countries(environ=_environ(tmp_path))


def test_index_frame_puts_broken_countries_first_then_sorts_by_rows(tmp_path):
    _country(tmp_path, "QQA")
    small = [{"month_utc": "2026-11", "rows_total": 10, "rows_with_coords": 5, "schools_any": 1, "schools_with_coords": 1}]
    _country(tmp_path, "QQB", manifest=_manifest("QQB", coverage_by_month=small))
    fake_build(tmp_path, "QQC", BUILD)

    frame = index_frame(scan_countries(environ=_environ(tmp_path)), cached={"QQB"})

    assert frame["iso3"].tolist() == ["QQC", "QQA", "QQB"]
    assert frame["status"].iloc[0] != "OK"
    assert frame["status"].iloc[1:].tolist() == ["OK", "OK"]
    assert frame["audit_cached"].tolist() == [False, False, True]
    assert frame.loc[frame["iso3"] == "QQA", "rows_with_coords"].item() == 90
    assert pd.isna(frame.loc[frame["iso3"] == "QQC", "rows_with_coords"].item())


def test_index_summary_adds_valid_countries_and_counts_problems(tmp_path):
    _country(tmp_path, "QQA")
    _country(tmp_path, "QQB", manifest=_manifest("QQB", data_as_of="2026-12-01T09:00:00Z"))
    fake_build(tmp_path, "QQC", BUILD)

    summary = index_summary(scan_countries(environ=_environ(tmp_path)))

    assert (summary.countries, summary.problems) == (2, 1)
    assert (summary.rows_with_coords, summary.rows_total) == (180, 600)
    assert summary.coverage_pct == pytest.approx(30.0)
    assert summary.pins == 80
    assert (summary.data_as_of_min, summary.data_as_of_max) == ("2026-12-01T09:00:00Z", "2026-12-10T17:15:00Z")


def _clean_warnings(**overrides) -> dict:
    warnings = dict(_manifest("QQA")["warnings"])
    warnings.update(schools_without_pin=0, rows_without_pin=0, null_device_id_rows=0, zero_zero_rows=0)
    warnings.update(overrides)
    return warnings


def _clean_pins(**overrides) -> dict:
    return {"rows": 40, "warnings": {"out_of_range": 0, "zero_zero": 0, **overrides}}


def test_warning_flags_name_each_kind_of_warning_once(tmp_path):
    _country(tmp_path, "QQA")
    _country(tmp_path, "QQB", manifest=_manifest("QQB", warnings=_clean_warnings(null_device_id_rows=10), pins=_clean_pins()))

    entries = _by_iso3(scan_countries(environ=_environ(tmp_path)))

    assert warning_flags(entries["QQA"].figures) == ["Missing pins", "(0, 0) rows", "Pin warnings"]
    assert warning_flags(entries["QQB"].figures) == []


def test_a_drop_in_rows_is_a_warning_and_a_rise_is_not(tmp_path):
    _country(tmp_path, "QQA", manifest=_manifest("QQA", warnings=_clean_warnings(rows_vs_previous=-5), pins=_clean_pins()))
    _country(tmp_path, "QQB", manifest=_manifest("QQB", warnings=_clean_warnings(rows_vs_previous=5), pins=_clean_pins()))

    entries = _by_iso3(scan_countries(environ=_environ(tmp_path)))

    assert warning_flags(entries["QQA"].figures) == ["Row drop"]
    assert warning_flags(entries["QQB"].figures) == []


def test_index_frame_adds_the_overview_columns(tmp_path):
    _country(tmp_path, "QQA")
    _country(tmp_path, "QQB", manifest=_manifest("QQB", warnings=_clean_warnings(), pins=_clean_pins()))
    fake_build(tmp_path, "QQC", BUILD)

    frame = index_frame(scan_countries(environ=_environ(tmp_path))).set_index("iso3")

    assert frame.loc["QQA", "pins_with_coords_pct"] == pytest.approx(22.5)
    assert frame.loc["QQA", "span_utc"] == "2026-10 to 2026-11"
    assert frame.loc["QQA", "flags"] == "3 warnings"
    assert frame.loc["QQB", "flags"] == ""
    assert frame.loc["QQC", "flags"] == "Unreadable"
    assert pd.isna(frame.loc["QQC", "span_utc"])


def test_pins_with_coords_is_none_without_pins(tmp_path):
    _country(tmp_path, "QQA", manifest=_manifest("QQA", pins={"rows": 0, "warnings": {"out_of_range": 0, "zero_zero": 0}}))

    frame = index_frame(scan_countries(environ=_environ(tmp_path)))

    assert pd.isna(frame["pins_with_coords_pct"].item())


def test_a_single_month_span_is_that_month(tmp_path):
    months = [{"month_utc": "2026-11", "rows_total": 1, "rows_with_coords": 1, "schools_any": 1, "schools_with_coords": 1}]
    _country(tmp_path, "QQA", manifest=_manifest("QQA", coverage_by_month=months))

    assert index_frame(scan_countries(environ=_environ(tmp_path)))["span_utc"].item() == "2026-11"


def test_data_as_of_reads_as_one_time_or_a_range():
    assert format_data_as_of("2026-12-10T17:15:00Z", "2026-12-10T17:15:00Z") == "10 Dec 2026, 17:15 UTC"
    assert format_data_as_of("2026-12-01T09:00:00Z", "2026-12-10T17:15:00Z") == (
        "1 Dec 2026, 09:00 UTC to 10 Dec 2026, 17:15 UTC"
    )
    assert format_data_as_of(None, None) == "n/a"


def test_country_label_marks_a_cached_audit_and_needs_no_name():
    assert country_label("QQA", cached=False) == "QQA"
    assert country_label("QQA", cached=True) == "QQA · cached"


def test_selected_country_maps_a_table_row_to_its_iso3():
    assert selected_country([1], ["QQA", "QQB"]) == "QQB"
    assert selected_country([], ["QQA", "QQB"]) is None
    assert selected_country([5], ["QQA", "QQB"]) is None


# -------------------------------------------------------------------
# Ledger slices
# -------------------------------------------------------------------
D1, D2, D3 = date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 5)


def _ledger() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "local_date": [D1, D1, D2, D3, D3, D3],
            "app_version": ["2.0.3", "2.0.10", "2.0.9", "2.0.3", None, "2.0.3"],
            "school_id_giga": ["S1", "S1", "S2", "S3", "S3", "S1"],
            "device_id": ["d1", "d2", None, "d1", "d3", "d1"],
        }
    )


def test_versions_sort_by_number_with_missing_last():
    assert sort_versions(["2.0.9", MISSING_VERSION, "2.0.10", "2.0.3"]) == ["2.0.3", "2.0.9", "2.0.10", MISSING_VERSION]


def test_facets_count_rows_by_local_date_and_version_with_null_as_missing():
    facets = build_facets(_ledger())

    assert (facets.rows, facets.schools, facets.devices) == (6, 3, 3)
    assert (facets.min_date, facets.max_date) == (D1, D3)
    assert facets.versions == ("2.0.3", "2.0.9", "2.0.10", MISSING_VERSION)
    assert facets.version_rows == {"2.0.3": 3, "2.0.9": 1, "2.0.10": 1, MISSING_VERSION: 1}
    assert int(facets.counts["rows"].sum()) == 6


def test_slice_rows_include_both_end_days():
    facets = build_facets(_ledger())

    assert slice_rows(facets, (D1, D2), facets.versions) == 3
    assert slice_rows(facets, (D2, D3), ["2.0.3"]) == 2
    assert slice_rows(facets, (D2, D2), [MISSING_VERSION]) == 0


def test_a_choice_covering_the_whole_build_has_no_slice_key():
    facets = build_facets(_ledger())

    assert slice_key(facets, (D1, D3), reversed(facets.versions)) is None
    assert slice_key(facets, (D1, D2), facets.versions) == (D1, D2, facets.versions)
    assert slice_key(facets, (D1, D3), ["2.0.10", "2.0.3"]) == (D1, D3, ("2.0.3", "2.0.10"))


def test_slice_problems_block_run():
    facets = build_facets(_ledger())

    assert slice_problem(facets, (D1, D3), facets.versions) is None
    assert "end date" in slice_problem(facets, (D1,), facets.versions)
    assert "app version" in slice_problem(facets, (D1, D3), [])
    assert "No rows" in slice_problem(facets, (D2, D2), ["2.0.3"])


def test_a_single_day_build_is_the_whole_build_and_valid():
    ledger = _ledger()
    ledger["local_date"] = D2
    facets = build_facets(ledger)

    assert facets.min_date == facets.max_date == D2
    assert slice_key(facets, (D2, D2), facets.versions) is None
    assert slice_problem(facets, (D2, D2), facets.versions) is None


def test_apply_slice_keeps_matching_rows_and_none_keeps_everything():
    ledger = _ledger()

    assert apply_slice(ledger, None) is ledger
    sliced = apply_slice(ledger, (D2, D3, ("2.0.3", MISSING_VERSION)))
    assert sliced["local_date"].tolist() == [D3, D3, D3]
    assert sliced["app_version"].isna().sum() == 1
    assert sliced.index.tolist() == [0, 1, 2]
    assert len(ledger) == 6
