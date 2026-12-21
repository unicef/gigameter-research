"""
Replay two versions of the spatial methodology on the same ledger.

Each version runs in its own process against its own source tree: the
baseline from a private git archive, the candidate from this checkout.
Both national audits are saved as Parquet, and a Markdown report is saved
with flag counts, the Track 1 flag transition matrix, device classes,
hotspot-tagged BSSIDs, and selected facilities.

A `--build` resolves through the ledger store, and both versions' Track 3
reads that build's pins snapshot, so they compare on the same pins and a
replay never calls Delta Sharing. The report records the build_id.
An archived ledger alone cannot verify pins and is rejected.

Usage:
    python scripts/replay_versions.py --build XXX
    python scripts/replay_versions.py --build XXX@<build_id> --cases ID1,ID2

Outputs are private, including the device transitions. They stay under
data/v04-experiments/V04_GATE/local/replay/<ISO3> (ADR 0022). `--out`
may specify a subdirectory of the replay root; the country is appended
unless it is already the last path component.
"""

import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE_REF = "v0.3.2"

AUDIT_COLUMNS = (
    "school_id_giga",
    "school_name",
    "location_verification_flag",
    "location_confidence_score",
    "location_confidence_level",
    "recommended_action",
    "govt_displacement_m",
    "hardware_health_score",
    "hardware_anomaly_tags",
    "anchor_resolved_by",
    "strategy_agreement",
    "entity_attribution_flag",
    "distinct_devices",
    "methodology_version",
    "code_git_sha",
    "config_hash",
    "country_iso3",
    "effective_workdays",
    "entity_pins_source",
    "entity_pins_verified",
    "hardware_ssid_name_match",
    "contributing_centroids",
    "hardware_centroids",
    "real_device_count",
    "evidence_device_count",
    "support_basis",
    "action_hold_reason",
    "action_hold_reasons",
    "pin_offset_advisory",
    "g2_priority",
)


@dataclass(frozen=True)
class ReplayInputs:
    ledger: Path
    pins: Path
    build_id: str
    iso3: str


def output_dir(iso3: str, requested: Optional[str]) -> Path:
    """Confine both driver and worker writes, including explicit output paths."""
    private = REPO / "data/v04-experiments/V04_GATE/local/replay"
    directory = Path(requested).expanduser().absolute() if requested else private
    if directory.name != iso3:
        directory /= iso3
    if (
        not re.fullmatch("[A-Z]{3}", iso3)
        or not directory.is_relative_to(private)
        or directory.resolve() != directory
    ):
        raise ValueError(f"Use a private output directory under {private} without symlinks or traversal.")
    return directory


def _device_classes(frame):
    """Map legacy hardware into the typed namespace; missing identities never join."""
    if frame.empty:
        return frame.reindex(columns=["evidence_device_key", "mobility_class"])
    if "evidence_device_key" not in frame:
        frame = frame.dropna(subset=["device_id"])
        frame = frame.assign(evidence_device_key="hardware:" + frame["device_id"].astype(str))
    valid = frame["evidence_device_key"].str.startswith(("hardware:", "browser:"), na=False)
    return frame.loc[valid, ["evidence_device_key", "mobility_class"]]


# ----------------------------------------------------------------------
# Worker: runs inside one source tree
# ----------------------------------------------------------------------
def run_worker(root: Path, inputs: ReplayInputs, directory: Path) -> None:
    import pandas as pd

    from src.spatial_intelligence.facility_validator import FacilityValidator
    from src.utils.data_loader import TelemetryLoader

    directory = output_dir(inputs.iso3, str(directory))
    candidate = root == REPO
    if candidate:
        # v0.3.2 has neither ledger_store nor snapshots. Keep these imports local.
        from src.spatial_intelligence.snapshots import verify_build
        from src.utils.ledger_store import LEDGER_DIR_ENV, resolve_ledger

        build = resolve_ledger(
            inputs.iso3, inputs.build_id, environ={LEDGER_DIR_ENV: str(inputs.ledger.parents[2])}
        )
        if build.ledger_path != inputs.ledger or build.pins_path != inputs.pins:
            raise ValueError("Worker paths differ from the selected build.")
        verify_build(build)
        pins = build
    else:
        pins = pd.read_parquet(inputs.pins)

    df = TelemetryLoader().load(file_path=inputs.ledger)
    validator = FacilityValidator(telemetry_df=df, country_iso3=inputs.iso3, entity_pins=pins)
    audit = validator.run_national_facility_audit().copy()
    if candidate:
        if audit.empty or not audit["entity_pins_verified"].fillna(False).all():
            raise ValueError("Replay requires verified build pins for every facility.")
        audit = audit[list(AUDIT_COLUMNS)]
    else:
        audit = audit.reindex(columns=AUDIT_COLUMNS)
    audit["hardware_anomaly_tags"] = audit["hardware_anomaly_tags"].map(
        lambda tags: tags if isinstance(tags, str) else ", ".join(tags or []) or "NONE"
    )

    profiler_df = validator.spatial_profiler.df
    devices = _device_classes(validator.mobility_analyzer.generate_facility_mobility_report())
    hotspot_bssids = profiler_df.loc[
        profiler_df["is_mobile_hotspot"].astype(bool), "detected_wifi_bssid"
    ].dropna()
    stats = {
        "rows": int(len(df)),
        "facilities": int(df["school_id_giga"].nunique()),
        "devices": int(df["device_id"].nunique()),
        "bssids": int(df["detected_wifi_bssid"].nunique()),
        "hotspot_rows": int(profiler_df["is_mobile_hotspot"].astype(bool).sum()),
        "hotspot_bssids": int(hotspot_bssids.nunique()),
        "device_classes": devices["mobility_class"].value_counts().to_dict(),
        "pins_source": getattr(validator, "entity_pins_source", None),
    }
    stem = "candidate_audit" if candidate else "baseline_audit"
    # Replace files, never follow existing output-file symlinks or hard links.
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        stage = Path(tmp)
        audit.to_parquet(stage / f"{stem}.parquet", index=False)
        devices.to_parquet(stage / f"{stem}_devices.parquet", index=False)
        (stage / f"{stem}.json").write_text(json.dumps(stats))
        for path in stage.iterdir():
            path.replace(directory / path.name)


# ----------------------------------------------------------------------
# Driver
# ----------------------------------------------------------------------
def _run_version(root: Path, inputs: ReplayInputs, directory: Path) -> dict:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--root", str(root),
        "--build", f"{inputs.iso3}@{inputs.build_id}",
        "--worker-ledger", str(inputs.ledger),
        "--pins", str(inputs.pins),
        "--out", str(directory),
    ]
    subprocess.run(cmd, cwd=root, check=True)
    name = "candidate_audit.json" if root == REPO else "baseline_audit.json"
    return json.loads((directory / name).read_text())


def _md_table(frame) -> str:
    header = "| " + " | ".join(str(c) for c in [frame.index.name or ""] + list(frame.columns)) + " |"
    rule = "| " + " | ".join("---" for _ in range(len(frame.columns) + 1)) + " |"
    rows = [
        "| " + " | ".join([str(idx)] + [str(v) for v in row]) + " |"
        for idx, row in zip(frame.index, frame.itertuples(index=False))
    ]
    return "\n".join([header, rule, *rows])


def report(
    base,
    cand,
    base_stats: dict,
    cand_stats: dict,
    cases: list,
    base_dev=None,
    cand_dev=None,
    *,
    build_id: Optional[str] = None,
) -> str:
    import pandas as pd

    lines = []
    lines.append("## Ledger\n")
    lines.append(f"Build: `{build_id}`.\n" if build_id else "Build: none; an archived ledger file.\n")
    lines.append(
        f"{cand_stats['rows']:,} rows, {cand_stats['facilities']} facilities, "
        f"{cand_stats['devices']} hardware devices, {cand_stats['bssids']} BSSIDs. "
        f"Track 3 pins: baseline {base_stats['pins_source']}, candidate {cand_stats['pins_source']}.\n"
    )

    lines.append("## Track 1 flag counts\n")
    counts = pd.DataFrame(
        {
            "baseline": base["location_verification_flag"].value_counts(),
            "candidate": cand["location_verification_flag"].value_counts(),
        }
    ).fillna(0).astype(int)
    counts.index.name = "flag"
    lines.append(_md_table(counts) + "\n")

    merged = base.merge(
        cand, on="school_id_giga", how="outer", suffixes=("_base", "_cand"),
        indicator=True, validate="one_to_one",
    )
    matrix = pd.crosstab(
        merged["location_verification_flag_base"].fillna("(absent)"),
        merged["location_verification_flag_cand"].fillna("(absent)"),
    )
    matrix.index.name = "baseline \\ candidate"
    lines.append("## Flag transition matrix\n")
    lines.append(_md_table(matrix) + "\n")

    both = merged[merged["_merge"] == "both"]
    same = int((both["location_verification_flag_base"] == both["location_verification_flag_cand"]).sum())
    dist = (both["govt_displacement_m_cand"] - both["govt_displacement_m_base"]).abs()
    lines.append(
        f"Same flag: {same} of {len(both)} facilities. Median change in distance to pin: "
        f"{dist.median():,.0f} m; changes over 1 km: {int((dist > 1000).sum())}.\n"
    )

    lines.append("## Device classes and hotspot tags\n")
    lines.append("Classes count evidence identities. Browser stand-ins are not hardware.\n")
    classes = pd.DataFrame(
        {"baseline": base_stats["device_classes"], "candidate": cand_stats["device_classes"]}
    ).fillna(0).astype(int)
    classes.index.name = "class"
    lines.append(_md_table(classes) + "\n")
    if base_dev is not None and cand_dev is not None:
        devices = _device_classes(base_dev).merge(
            _device_classes(cand_dev), on="evidence_device_key", how="outer",
            suffixes=("_base", "_cand"), validate="one_to_one",
        )
        device_matrix = pd.crosstab(
            devices["mobility_class_base"].fillna("(absent)"),
            devices["mobility_class_cand"].fillna("(absent)"),
        )
        device_matrix.index.name = "baseline \\ candidate"
        lines.append(_md_table(device_matrix) + "\n")
    lines.append(
        f"Hotspot-tagged rows: {base_stats['hotspot_rows']:,} -> {cand_stats['hotspot_rows']:,}. "
        f"Hotspot-tagged BSSIDs: {base_stats['hotspot_bssids']} -> {cand_stats['hotspot_bssids']}.\n"
    )

    if cand.get("recommended_action") is not None:
        lines.append("## Candidate actions and confidence\n")
        tiers = pd.crosstab(cand["location_verification_flag"], cand["location_confidence_level"])
        tiers.index.name = "flag"
        lines.append(_md_table(tiers) + "\n")
        actions = cand["recommended_action"].value_counts().to_frame("facilities")
        actions.index.name = "action"
        lines.append(_md_table(actions) + "\n")

    if cases:
        lines.append("## Cases\n")
        keep = [
            "location_verification_flag", "location_confidence_score", "govt_displacement_m",
            "hardware_anomaly_tags", "location_confidence_level", "recommended_action",
            "anchor_resolved_by", "entity_attribution_flag",
            "real_device_count", "evidence_device_count", "support_basis", "action_hold_reasons", "g2_priority",
        ]
        for case in cases:
            row = merged[merged["school_id_giga"] == case]
            if row.empty:
                lines.append(f"`{case}`: not in either audit.\n")
                continue
            row = row.iloc[0]
            lines.append(f"### `{case}`\n")
            for column in keep:
                lines.append(
                    f"- {column}: {row.get(column + '_base')} -> {row.get(column + '_cand')}"
                )
            lines.append("")
    return "\n".join(lines)


def _parse_build_ref(value: str) -> Tuple[str, Optional[str]]:
    """`ISO3` or `ISO3@build_id`."""
    iso3, at, build_id = value.partition("@")
    if not re.fullmatch("[A-Z]{3}", iso3) or (at and not re.fullmatch("[a-zA-Z0-9_-]+", build_id)):
        raise argparse.ArgumentTypeError(f"expected ISO3 or ISO3@build_id, got {value!r}")
    return iso3, build_id or None


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--build",
        type=_parse_build_ref,
        metavar="ISO3[@build_id]",
        help="Build to replay, LATEST unless a build_id is given. Both versions' Track 3 reads its pins snapshot.",
    )
    source.add_argument("--ledger", help=argparse.SUPPRESS)
    parser.add_argument("--baseline-ref", default=DEFAULT_BASELINE_REF, help="Git ref of the baseline version.")
    parser.add_argument("--cases", default="", help="Comma-separated facility IDs to list in detail.")
    parser.add_argument("--out", help="Private replay subdirectory, scoped by country.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--root", help=argparse.SUPPRESS)
    parser.add_argument("--worker-ledger", help=argparse.SUPPRESS)
    parser.add_argument("--pins", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker and not (args.root and args.build and args.build[1] and args.worker_ledger and args.pins):
        parser.error("Workers require a source tree and exact build with ledger and pins.")
    return args


def resolve_inputs(args: argparse.Namespace, *, environ: Optional[Mapping[str, str]] = None) -> ReplayInputs:
    """
    The ledger and pins a replay reads.

    Verify the specific immutable build before starting either worker.

    Raises:
        LedgerNotFoundError: The build does not resolve.
    """
    if args.ledger is not None:
        raise ValueError("v0.4 replay requires --build with verified ledger and pins.")
    from src.spatial_intelligence.snapshots import verify_build
    from src.utils.ledger_store import resolve_ledger

    iso3, build_id = args.build
    build = resolve_ledger(iso3, build_id, environ=environ)
    verify_build(build)
    return ReplayInputs(build.ledger_path.resolve(), build.pins_path.resolve(), build.build_id, build.iso3)


def main() -> None:
    args = parse_args()

    if args.worker:
        root = Path(args.root).resolve()
        sys.path.insert(0, str(root))
        iso3, build_id = args.build
        inputs = ReplayInputs(Path(args.worker_ledger), Path(args.pins), build_id, iso3)
        run_worker(root, inputs, output_dir(iso3, args.out))
        return

    import pandas as pd

    sys.path.insert(0, str(REPO))
    from src.utils.ledger_store import LedgerNotFoundError

    try:
        inputs = resolve_inputs(args)
        out = output_dir(inputs.iso3, args.out)
    except (LedgerNotFoundError, ValueError) as error:
        sys.exit(f"replay_versions: {error}")
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Each country gets a distinct frozen source tree, without shared worktree locks.
    with tempfile.TemporaryDirectory(dir=out, prefix="baseline-") as tmp:
        archive = subprocess.check_output(["git", "archive", "--format=tar", "--", args.baseline_ref, "src"], cwd=REPO)
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            source.extractall(tmp, filter="data")
        base_stats = _run_version(Path(tmp), inputs, out)
    cand_stats = _run_version(REPO, inputs, out)

    text = report(
        pd.read_parquet(out / "baseline_audit.parquet"),
        pd.read_parquet(out / "candidate_audit.parquet"),
        base_stats,
        cand_stats,
        [c for c in args.cases.split(",") if c],
        pd.read_parquet(out / "baseline_audit_devices.parquet"),
        pd.read_parquet(out / "candidate_audit_devices.parquet"),
        build_id=inputs.build_id,
    )
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        path = Path(tmp) / "report.md"
        path.write_text(text)
        path.replace(out / path.name)
    print(f"{inputs.iso3}@{inputs.build_id}: {out / 'report.md'}")


if __name__ == "__main__":
    main()
