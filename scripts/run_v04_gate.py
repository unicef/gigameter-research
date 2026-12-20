"""ADR 0022 rehearsal. Run with python -B scripts/run_v04_gate.py [--freeze].

The reference worker runs archived source in a fresh interpreter. Never import
candidate modules at module level: the spawn workers also import this driver.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import importlib.metadata
import io
from itertools import combinations
import json
import multiprocessing
import os
from pathlib import Path
import platform
import subprocess
import sys
from unittest.mock import patch
import zipfile

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.v04_trace import capture, compare, unrelated

EXP = ROOT / "data/v04-experiments"
GATE = EXP / "V04_GATE"
LOCAL = GATE / "local"
PUBLIC = GATE / "shareable"
BUILD = "20261214T161056Z-775def5"
BASE = "8457c00c633661efb3930721a5cdd327716771fc"
FROZEN = LOCAL / "frozen"
PROTOCOL = ROOT / "docs/adr/0022-provenance-and-freeze-gate.md"
COUNTRIES = "ALB BIH BLZ BWA COG DJI DMA FJI GRD HND KAZ KEN LCA LKA LSO MDA MEX MNE MNG MOZ MWI NAM RWA SEN TCA TJK TTO TZA UGA UZB VCT ZAF ZMB".split()
TIER1 = "ALB FJI HND KAZ LKA MNG UZB ZAF".split()
SCHOOL = "school_id_giga"
FLAG = "location_verification_flag"
LEVEL = "location_confidence_level"
ACTION = "recommended_action"
SUBMIT = "SUBMIT_CORRECTION"
VERIFY = "FIELD_VERIFY"
COMMON = [SCHOOL, FLAG, LEVEL, ACTION, "location_confidence_score", "entity_attribution_flag"]


def slices():
    return [(c, "full") for c in COUNTRIES] + [(c, w) for c in TIER1 for w in ("early", "late")]


def classify_rebuild(production_action, reasons):
    if production_action not in (SUBMIT, VERIFY):
        raise ValueError("Unexpected action for pre-hold candidate")
    if not reasons:
        return "pass"
    return "expected_hold" if production_action == VERIFY else "failed_unheld"


def _prehold(self, flag, level, real, evidence, other_distance, hardware_match):
    """Frozen E7 action_hardware policy, injected only in isolated gate workers."""
    if flag in ("INSUFFICIENT_DATA", "UNSTABLE_MOBILE_ONLY"):
        return "AWAIT_DATA", []
    if flag == "AMBIGUOUS_MULTI_CLUSTER":
        return VERIFY, []
    if level == "LOW":
        return "AWAIT_DATA", []
    if flag == "VERIFIED_ACCURATE":
        return "NONE", []
    if flag == "GOVT_PIN_MISMATCH" and level == "HIGH" and real >= self.config.min_correction_real_devices:
        return SUBMIT, []
    return VERIFY, []


def _validate_actions(validator, audit, previous):
    """Recompute the contract from the score events and original hardware rows."""
    from src.spatial_intelligence.name_match import ssid_matches_name

    cfg = validator.config
    before = previous.set_index(SCHOOL)[ACTION]
    advisory = validator.country_iso3 in cfg.pin_offset_hold_countries
    checked(audit.entity_pins_verified.all() and audit.pin_offset_advisory.eq(advisory).all(),
            "Missing verification or incorrect advisory")
    candidates = []
    for row in audit.itertuples(index=False):
        school = row.school_id_giga
        pre = before.at[school]
        reasons = []
        priority = False
        if row.location_verification_flag == "GOVT_PIN_MISMATCH" and row.location_confidence_level == "HIGH":
            events = validator._cluster_events(school, row.score_cluster_id)
            rows = validator.spatial_profiler.fix_event_rows
            observed = rows[rows.fix_event_id.isin(events.fix_event_id) & rows.device_id.notna()]
            real = observed.device_id.nunique()
            count = events.evidence_device_key.nunique()
            checked((real, count) == (row.real_device_count, row.evidence_device_count), "Support count drift")
            checked((pre == SUBMIT) == (real >= cfg.min_correction_real_devices), "Hardware shadow mismatch")
            if advisory:
                reasons.append("COUNTRY_PIN_OFFSET")
            matches = {s for s in observed.detected_wifi_ssid.dropna().unique()
                       if ssid_matches_name([s], row.school_name, cfg)}
            pairs = observed.loc[observed.detected_wifi_ssid.isin(matches), ["device_id", "local_date"]]
            exempt = row.ssid_name_match and len(pairs.drop_duplicates()) >= cfg.min_support_device_days
            checked(exempt == row.hardware_ssid_name_match, "SSID provenance mismatch")
            if row.nearest_other_entity_distance_m <= cfg.other_entity_radius_m and not exempt:
                reasons.append("OTHER_ENTITY_NEARBY")
            if real < cfg.min_correction_real_devices:
                if count >= cfg.min_correction_real_devices:
                    reasons.append("STANDIN_ONLY_SUPPORT")
                    browsers = events[events.evidence_device_key.str.startswith("browser:")]
                    days = browsers.groupby("evidence_device_key").local_date.agg(set)
                    priority = any(len(a & b) >= cfg.g2_min_shared_days for a, b in combinations(days, 2))
                reasons.append("HARDWARE_GATE")
        checked(row.action_hold_reasons == reasons and row.g2_priority == priority, "Hold overlap or G2 drift")
        checked(row.action_hold_reason == reasons[0] if reasons else pd.isna(row.action_hold_reason),
                "Incorrect primary hold")
        checked(row.recommended_action == (VERIFY if reasons else pre), "Unexplained transition")
        if pre == SUBMIT:
            candidates.append(row)
    return candidates


def _rebuild(raw, build, candidates):
    from src.spatial_intelligence.facility_validator import FacilityValidator
    from src.spatial_intelligence.geo import haversine_m

    if not candidates:
        return []
    validator = FacilityValidator(raw[raw.device_id.notna()].copy(), country_iso3=build.iso3, entity_pins=build)
    cfg = validator.config
    records = []
    for row in candidates:
        hw = validator.evaluate_facility_location_confidence(row.school_id_giga)
        reasons = []
        if not hw.get("anchor_supported"):
            reasons.append("lost_anchor")
        else:
            distance = haversine_m(row.empirical_latitude, row.empirical_longitude,
                                   hw["empirical_latitude"], hw["empirical_longitude"])
            if not float(distance) <= 50:
                reasons.append("anchor_shift")
        if hw[LEVEL] != "HIGH":
            reasons.append("lost_high")
        if hw[FLAG] != "GOVT_PIN_MISMATCH":
            reasons.append("lost_mismatch")
        if hw["real_device_count"] < cfg.min_correction_real_devices:
            reasons.append("lost_hardware")
        if (hw["entity_attribution_flag"] == "OTHER_ENTITY_NEARBY"
                and row.entity_attribution_flag != "OTHER_ENTITY_NEARBY"):
            reasons.append("new_nearby")
        if (row.ssid_name_match and row.nearest_other_entity_distance_m <= cfg.other_entity_radius_m
                and not hw["hardware_ssid_name_match"]):
            reasons.append("lost_ssid")
        if (row.recommended_action == SUBMIT) != (hw[ACTION] == SUBMIT):
            reasons.append("eligibility_changed")
        records.append({SCHOOL: row.school_id_giga, "production": row.recommended_action,
                        "rebuilt": hw[ACTION], "reasons": "|".join(reasons),
                        "result": classify_rebuild(row.recommended_action, reasons)})
    return records


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def require_private_root(path):
    if path.resolve() != ROOT / "data/v04-experiments/V04_GATE/local":
        raise ValueError("Private output must stay in the ignored gate directory")
    if PUBLIC.resolve() != PUBLIC or any(p.is_symlink() for p in GATE.rglob("*")):
        raise ValueError("Gate output cannot follow symlinks")
    git("check-ignore", str(path), str(PUBLIC))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(paths):
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(paths) if p.is_file()}


def save_json(path, value):
    tmp = path.with_suffix(".partial")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")
    tmp.replace(path)


def checked(condition, message):
    if not condition:
        raise ValueError(message)


def folder(stage, country, window):
    return LOCAL / stage / country / window


def save_tables(path, tables):
    path.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_parquet(path / f"{name}.parquet", index=False)


def load_tables(path):
    tables = {p.stem: pd.read_parquet(p) for p in path.glob("*.parquet")}
    # Reconstruct the classifier's exact tie order from the ordered partition
    # and the corresponding event times. Never infer it from measurement IDs.
    movement = tables["mobility_membership"]
    times = tables["events"].set_index("measurement_id").first_seen_utc
    ordered = movement.measurement_id.map(times)
    checked(ordered.notna().all() and len(movement) == len(times), "Missing mobility events")
    position = movement.groupby(["evidence_device_key", ordered], sort=False).cumcount()
    if "tie_position" in movement:
        checked(movement.tie_position.eq(position).all(), "Parquet changed mobility event order")
    movement["tie_position"] = position
    return tables


def _reference_init():
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(FROZEN), str(EXP / "E7"), str(EXP / "_shared"), str(EXP / "E3")]
    from src.spatial_intelligence import facility_validator as frozen
    import e7_common as e7
    checked(Path(frozen.__file__).is_relative_to(FROZEN) and e7.FacilityValidator is frozen.FacilityValidator,
            "E7 imported the candidate")
    checked(e7.SpatialConfig().config_hash == "c4e92f6e477e" and e7.BUILD_ID == BUILD,
            "Unexpected frozen configuration or build")


def _reference(country, window):
    import e7_common as e7
    from v04_loader import _assign_window
    from src.utils.data_loader import TelemetryLoader
    from src.utils.ledger_store import resolve_ledger

    build = resolve_ledger(country, BUILD)
    pins = pd.read_parquet(build.pins_path)
    raw = TelemetryLoader().load(file_path=build.ledger_path)
    cut = None
    if country in TIER1:
        raw, cut = _assign_window(raw)
        if window != "full":
            raw = raw[raw["window"] == window].reset_index(drop=True)
    out = folder("reference", country, window)
    out.mkdir(parents=True, exist_ok=True)
    raw.to_parquet(out / "frame.parquet", index=False)
    for name in ("C0", "C4"):
        cfg, standin, shadow = e7.config_spec(name, country)
        validator, audit = e7.run_validator(
            raw, cfg, pins, use_standin=standin, use_hardware_shadow=shadow,
        )
        audit = audit.copy()
        audit[ACTION] = audit["action_hardware"]
        if name == "C0":
            archived = pd.read_parquet(EXP / f"E0/local/{country}/{window}_audit.parquet", columns=COMMON)
            checked(not compare({"analysis": archived}, {"analysis": audit[COMMON]}),
                    f"{country}/{window}: frozen C0 drift")
        else:
            save_tables(out / "trace", capture(validator, audit, reference=True))
        if window == "full":
            expected = pd.read_csv(EXP / "E7/shareable/factorial_summary_by_country.csv",
                                   keep_default_na=False).set_index(["iso3", "config"]).loc[country, name]
            counts = [len(audit), audit.anchor_supported.sum(), audit[LEVEL].eq("HIGH").sum(),
                      audit[ACTION].eq(SUBMIT).sum(), audit.action_g1.eq(SUBMIT).sum(), audit.standin_only.sum(),
                      *(audit[ACTION].eq(a).sum() for a in (VERIFY, "AWAIT_DATA", "NONE"))]
            checked(expected.tolist() == counts, f"{country}: {name} E7 aggregate drift")
        audit[COMMON].to_parquet(out / f"{name}.parquet", index=False)
        del validator
    return {"cut": str(cut) if cut is not None else None, "rows": len(raw)}


def run_pool(fn, jobs, workers, initializer=None):
    results = {}
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"),
                             initializer=initializer) as pool:
        futures = {pool.submit(fn, *job): job for job in jobs}
        for f in as_completed(futures):
            job = futures[f]
            try:
                results[job] = f.result()
            except Exception:
                for pending in futures:
                    pending.cancel()
                print("Failed:", job, flush=True)
                raise
            print(f"{len(results)}/{len(jobs)}", *job, flush=True)
    return results


def inputs():
    from src.spatial_intelligence.config import DEFAULT_CONFIG
    from src.spatial_intelligence.snapshots import verify_build
    from src.utils.ledger_store import ledger_root, resolve_ledger

    os.environ["GIGAMETER_LEDGER_DIR"] = str(ledger_root().resolve())
    countries = {}
    for country in COUNTRIES:
        build = resolve_ledger(country, BUILD)
        verify_build(build)
        m = build.manifest
        countries[country] = {
            "ledger_sha256": m["ledger"]["sha256"], "pins_sha256": m["pins"]["sha256"],
            "pins_row_count": m["pins"]["rows"], "ledger_rows": m["ledger"]["rows"],
            "effective_workdays": list(DEFAULT_CONFIG.for_country(country).workdays),
        }
    checked(sum(c["ledger_rows"] for c in countries.values()) == 914206, "Ledger population changed")
    return countries


def reference_stage(jobs, workers, countries, reuse):
    checked(not git("diff", "775def5", BASE, "--", "src/spatial_intelligence", "src/utils/data_loader.py"),
            "Unexpected spatial baseline")
    contract = {
        "baseline": BASE, "build": BUILD, "inputs": countries, "protocol": digest(PROTOCOL),
        "scripts": fingerprints(p for d in ("_shared", "E0", "E3", "E7") for p in (EXP / d).glob("*.py")),
        "artifacts": fingerprints([*(EXP / f"E0/local/{c}/{w}_audit.parquet" for c, w in jobs),
                                   *(EXP / "E7/shareable").glob("*.csv"),
                                   EXP / "E7/local/counterfactual_submit_cases.parquet"]),
    }
    stamp = LOCAL / "reference.json"
    if reuse:
        record = json.loads(stamp.read_text())
        checked(record["contract"] == contract and record["outputs"] == fingerprints(
            (LOCAL / "reference").rglob("*.parquet")), "Cannot reuse changed reference")
        return record
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", BASE, "src"))) as archive:
        archive.extractall(FROZEN)
    results = run_pool(_reference, jobs, workers, _reference_init)
    for c in TIER1:
        checked(len({results[c, w]["cut"] for w in ("full", "early", "late")}) == 1
                and results[c, "early"]["rows"] + results[c, "late"]["rows"] == results[c, "full"]["rows"],
                "Window cut or coverage differs")
    record = {"contract": contract, "outputs": fingerprints((LOCAL / "reference").rglob("*.parquet")),
              "cuts": {c: results[c, "full"]["cut"] for c in TIER1}}
    save_json(stamp, record)
    return record


def _roots(trace, raw, *, events, coalescing):
    """Identify eligible intervention sites independently of downstream changes."""
    rows = trace["measurements"]
    roots = set()
    if events:
        cross = rows.groupby("event_measurement_id")[SCHOOL].transform("nunique").gt(1)
        tied = rows.duplicated(["evidence_device_key", "created_timestamp_utc"], keep=False)
        unknown = rows.evidence_device_key.str.startswith("nullrow:")
        for reason, mask in (("boundary", cross), ("ties", tied), ("sentinels", unknown)):
            roots.update((mid, reason) for mid in rows.loc[mask, "measurement_id"])
    if coalescing:
        mapped = raw.groupby([SCHOOL, "browser_id"]).device_id.transform("nunique").eq(1)
        roots.update((mid, "coalescing") for mid in raw.loc[mapped & raw.device_id.isna(), "measurement_id"])
    return pd.DataFrame(sorted(roots), columns=["measurement_id", "cause"])


def _check_changes(before, after, raw, out, *, events=False, coalescing=False, final=False):
    changes = compare(before, after, allow_actions=final)
    counts = {name: len(diff) for name, diff in changes.items()}
    if changes:
        save_tables(out / "changes", changes)
        checked(events or coalescing, f"{out.name}: unexpected analytical differences {counts}")
        roots = _roots(before, raw, events=events, coalescing=coalescing)
        roots.to_parquet(out / "roots.parquet", index=False)
        unknown = unrelated(before, after, changes, root_measurement_ids=roots.measurement_id)
        if unknown:
            save_tables(out / "unexplained", unknown)
            raise ValueError(f"{out.name}: unrelated differences {list(unknown)}")
    return counts


def _candidate(stage, country, window):
    from src.spatial_intelligence import fix_events
    from src.spatial_intelligence.facility_validator import FacilityValidator
    from src.utils import data_loader
    from src.utils.ledger_store import resolve_ledger

    ref = folder("reference", country, window)
    raw = pd.read_parquet(ref / "frame.parquet")
    build = resolve_ledger(country, BUILD)
    out = folder(stage, country, window)
    out.mkdir(parents=True, exist_ok=True)
    final = stage == "production"
    events = stage in ("events", "combined", "production")
    coalescing = stage in ("coalescing", "combined", "production")
    action = FacilityValidator._recommended_action if final else _prehold
    with (patch.object(fix_events, "_EVENT_FIXES", events),
          patch.object(data_loader, "_COALESCE", coalescing),
          patch.object(FacilityValidator, "_recommended_action", action)):
        validator = FacilityValidator(raw, country_iso3=country, entity_pins=build)
        audit = validator.run_national_facility_audit()
        trace = capture(validator, audit)
    previous = "combined" if final else "reference" if stage == "identity" else "identity"
    before = load_tables(folder(previous, country, window) / "trace")
    changes = _check_changes(before, trace, raw, out, events=events and not final,
                             coalescing=coalescing and not final, final=final)
    result = {"diffs": changes}
    if not final:
        save_tables(out / "trace", trace)
        if stage == "combined":
            # Both marginal contrasts expose interactions between S4 fixes.
            for prior in ("events", "coalescing"):
                other = load_tables(folder(prior, country, window) / "trace")
                result[f"vs_{prior}"] = _check_changes(
                    other, trace, raw, out / f"vs_{prior}", events=prior == "coalescing",
                    coalescing=prior == "events",
                )
        return result

    candidates = _validate_actions(validator, audit, before["analysis"])
    fields = COMMON + [
        "contributing_centroids", "hardware_centroids", "real_device_count", "evidence_device_count",
        "action_hold_reasons", "action_hold_reason", "g2_priority", "pin_offset_advisory", "support_basis",
        "config_hash", "code_git_sha", "entity_pins_verified", "country_iso3", "effective_workdays",
    ]
    audit[fields].to_parquet(out / "audit.parquet", index=False)
    del before, trace, validator
    cases = _rebuild(raw, build, candidates)
    if cases:
        pd.DataFrame(cases).to_parquet(out / "counterfactual.parquet", index=False)
    result["tested"] = len(cases)
    result["expected_holds"] = sum(r["result"] == "expected_hold" for r in cases)
    result["failed_unheld"] = sum(r["result"] == "failed_unheld" for r in cases)
    result["held"] = sum(r["production"] == VERIFY for r in cases)
    result["submitted"] = len(cases) - result["held"]
    checked(not result["failed_unheld"], f"{country}/{window}: unheld hardware-only failure")
    return result


def _audits(stage, name):
    return pd.concat([
        pd.read_parquet(folder(stage, c, w) / name).assign(iso3=c, window=w)
        for c, w in slices()
    ], ignore_index=True)


def check_reference_stability():
    from scripts.v04_metrics import _index, _stability

    c0, c4 = (_index(_audits("reference", f"{name}.parquet")) for name in ("C0", "C4"))
    stats = _stability(c0, c4, c0.xs("full", level="window").index)
    pooled = stats[stats.iso3 == "ALL"].set_index("metric")
    fixed = pooled.loc["fixed_yield"]
    checked((fixed.c0_den, fixed.c0_stable, fixed.c4_stable) == (4743, 2383, 2436),
            "Reference stable yield drift")
    checked(tuple(pooled.loc["conditional", ["c0_den", "c4_den"]]) == (2568, 2626)
            and pooled.loc["paired_intersection", "c4_den"] == 2550, "Reference denominator drift")
    stats.to_csv(LOCAL / "reference_stability.csv", index=False)


def _source_hashes():
    return fingerprints(p for root in ("src", "tabs", "views", "scripts") for p in (ROOT / root).rglob("*.py"))


def _write_report(stats, clean):
    totals = stats["stage4_summary"].query("window == 'full'").sum(numeric_only=True)
    lines = [
        "# C4 equivalence gate", "",
        f"Build `{BUILD}`. " + ("Clean checkout." if clean else "Uncommitted rehearsal; not a release certificate."),
        "These are operational proxies. Early and late windows are independent cold starts.", "",
        "1. Frozen C0 and E7 C4 reproduced across 49 slices.",
        "2. Identity-only refactor: zero analytical differences.",
        "3. Event changes and coalescing: zero unexplained differences. "
        "See stage3_summary.csv for individual contrasts and their interactions.",
        "4. Production holds: unchanged analytical outputs. Full-window candidates: "
        f"{totals.tested} tested, {totals.held} held and {totals.submitted} submitted. "
        f"Adverse rebuilds: {totals.expected_holds} expected holds, "
        f"{totals.failed_unheld} failed unheld submissions.", "",
        "FIELD_VERIFY is an abstention, not a guarantee of field capacity.", "",
    ]
    for row in stats["stability"].query("iso3 == 'ALL'").itertuples():
        lines.append(f"- {row.metric}: C4 {row.c4_stable}/{row.c4_den} ({row.c4_pct:.2f}%) vs "
                     f"C0 {row.c0_stable}/{row.c0_den} ({row.c0_pct:.2f}%); "
                     f"{row.delta_pp:+.2f} pp [{row.ci_lo_pp:+.2f}, {row.ci_hi_pp:+.2f}].")
    (PUBLIC / "report.md").write_text("\n".join(lines) + "\n")


def candidate_stages(jobs, workers, record, local_clean):
    from scripts.v04_metrics import summarize
    from src.spatial_intelligence.config import DEFAULT_CONFIG

    contract = record["contract"]
    sources = _source_hashes()
    manifest = {
        **DEFAULT_CONFIG.provenance(), "git_clean": local_clean, "build_id": BUILD,
        "candidate_source_sha256": hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest(),
        "protocol_sha256": contract["protocol"], "reference_script_sha256": contract["scripts"],
        "reference_artifact_sha256": contract["artifacts"], "reference_commit": BASE,
        "countries": {c: {**v, "cut_utc": record["cuts"].get(c)} for c, v in contract["inputs"].items()},
        "python_version": platform.python_version(), "packages": {
            k: importlib.metadata.version(k) for k in ("pandas", "numpy", "scikit-learn", "pyarrow", "timezonefinder")
        },
        "stages": {"reference": {"slices": len(jobs)}},
    }
    check_reference_stability()
    manifest_path = LOCAL / "run_manifest.json"
    save_json(manifest_path, manifest)
    for stage in ("identity", "events", "coalescing", "combined", "production"):
        results = run_pool(_candidate, [(stage, c, w) for c, w in jobs], workers)
        checked(_source_hashes() == sources, "Candidate code changed during replay")
        manifest["stages"][stage] = {f"{c}/{w}": v for (_, c, w), v in results.items()}
        save_json(manifest_path, manifest)
        print(stage, "passed", flush=True)

    final = _audits("production", "audit.parquet")
    stats = summarize(_audits("reference", "C0.parquet"), final)
    stats["stage4_summary"] = pd.DataFrame([
        {"iso3": c, "window": w, **{k: v for k, v in row.items() if k != "diffs"}}
        for (_, c, w), row in results.items()
    ]).sort_values(["iso3", "window"])
    cases = pd.concat([
        pd.read_parquet(folder(stage, c, w) / "counterfactual.parquet").assign(iso3=c, window=w)
        for (_, c, w), counts in results.items() if counts["tested"]
    ], ignore_index=True)
    stats["counterfactual"] = (
        cases.groupby(["iso3", "window", "production", "rebuilt", "result", "reasons"])
        .size().reset_index(name="facilities")
    )
    stats["holds"] = (
        final.assign(reasons=final.action_hold_reasons.map(lambda x: "|".join(x) or "none"))
        .groupby(["iso3", "window", ACTION, "reasons"]).size().reset_index(name="facilities")
    )
    stats["stage3_summary"] = pd.DataFrame([
        {"contrast": name + "_" + contrast, "slice": key, "table": table, "changes": n}
        for name in ("events", "coalescing", "combined")
        for key, row in manifest["stages"][name].items()
        for contrast, changes in row.items() for table, n in changes.items()
    ], columns=["contrast", "slice", "table", "changes"]).sort_values(["contrast", "slice", "table"])
    checked(inputs() == contract["inputs"] and digest(PROTOCOL) == contract["protocol"],
            "Inputs changed during replay")
    checked(not local_clean or not git("status", "--porcelain"), "Checkout changed during replay")
    for name, frame in stats.items():
        checked(not {SCHOOL, "measurement_id", "device_id", "browser_id", "evidence_device_key"}.intersection(frame),
                "Private column in shareable output")
        frame.to_csv(PUBLIC / f"{name}.csv", index=False)
    _write_report(stats, local_clean)
    manifest["output_digests"] = fingerprints(
        p for p in GATE.rglob("*") if p != manifest_path and not p.is_relative_to(FROZEN)
        and not p.is_relative_to(LOCAL / "smoke")
    )
    save_json(manifest_path, manifest)
    for name in ("stability", "high", "queues"):
        print(stats[name].query("iso3 == 'ALL'").to_string(index=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--reference-only", action="store_true")
    parser.add_argument("--reuse-reference", action="store_true")
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    require_private_root(LOCAL)
    local_clean = not git("status", "--porcelain")
    if args.freeze:
        checked(local_clean and not args.reference_only and not args.reuse_reference,
                "Freeze requires a clean tree and all four fresh stages")
    os.environ.update(PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    LOCAL.mkdir(exist_ok=True, parents=True)
    PUBLIC.mkdir(exist_ok=True, parents=True)
    countries = inputs()
    jobs = sorted(slices(), key=lambda job: -countries[job[0]]["ledger_rows"])
    record = reference_stage(jobs, args.workers, countries, args.reuse_reference)
    print("Stage 1: reference reproduced", flush=True)
    if not args.reference_only:
        candidate_stages(jobs, args.workers, record, local_clean)


if __name__ == "__main__":
    main()
