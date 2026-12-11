"""
Replay two versions of the spatial methodology on the same ledger.

Each version runs in its own process against its own source tree: the
baseline from a temporary git worktree, the candidate from this checkout.
Both national audits are saved as Parquet, and a Markdown report is printed
with flag counts, the Track 1 flag transition matrix, device classes,
hotspot-tagged BSSIDs, and selected facilities.

A `--build` resolves through the ledger store, and both versions' Track 3
reads that build's pins snapshot, so they compare on the same pins and a
replay never calls Delta Sharing. The report records the build_id.
`--ledger` replays an archived ledger file.

Usage:
    python scripts/replay_versions.py --build XXX
    python scripts/replay_versions.py --build XXX@<build_id> --cases ID1,ID2
    python scripts/replay_versions.py --ledger /path/to/archived_ledger.csv

Outputs go to `--out` (default `/tmp/gigameter-replay`), never into the
repository, because they contain facility and device identifiers.
"""

import argparse
import json
import subprocess
import sys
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
)


# ----------------------------------------------------------------------
# Worker: runs inside one source tree
# ----------------------------------------------------------------------
def run_worker(root: str, ledger: str, out: str, pins: str) -> None:
    import warnings

    warnings.filterwarnings("ignore")
    sys.path.insert(0, root)
    import pandas as pd

    from src.spatial_intelligence.facility_validator import FacilityValidator
    from src.utils.data_loader import TelemetryLoader

    df = TelemetryLoader().load(file_path=ledger)
    kwargs = {"telemetry_df": df}
    if pins:
        kwargs["entity_pins"] = pd.read_parquet(pins)
    validator = FacilityValidator(**kwargs)
    audit = validator.run_national_facility_audit().copy()
    for column in AUDIT_COLUMNS:
        if column not in audit.columns:
            audit[column] = None
    audit = audit[list(AUDIT_COLUMNS)]
    audit["hardware_anomaly_tags"] = audit["hardware_anomaly_tags"].map(
        lambda tags: tags if isinstance(tags, str) else ", ".join(tags or []) or "NONE"
    )
    audit.to_parquet(out)

    profiler_df = validator.spatial_profiler.df
    report = validator.mobility_analyzer.generate_facility_mobility_report()
    report[["device_id", "mobility_class"]].to_parquet(Path(out).with_name(Path(out).stem + "_devices.parquet"))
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
        "device_classes": report["mobility_class"].value_counts().to_dict() if not report.empty else {},
        "pins_source": getattr(validator, "entity_pins_source", None),
    }
    Path(out).with_suffix(".json").write_text(json.dumps(stats))


# ----------------------------------------------------------------------
# Driver
# ----------------------------------------------------------------------
def _run_version(root: Path, ledger: Path, out: Path, pins: Optional[Path]) -> dict:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--root", str(root),
        "--ledger", str(ledger),
        "--audit-out", str(out),
        "--pins", str(pins or ""),
    ]
    subprocess.run(cmd, cwd=root, check=True)
    return json.loads(out.with_suffix(".json").read_text())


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
        f"{cand_stats['devices']} devices, {cand_stats['bssids']} BSSIDs. "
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

    merged = base.merge(cand, on="school_id_giga", how="outer", suffixes=("_base", "_cand"), indicator=True)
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
    classes = pd.DataFrame(
        {"baseline": base_stats["device_classes"], "candidate": cand_stats["device_classes"]}
    ).fillna(0).astype(int)
    classes.index.name = "class"
    lines.append(_md_table(classes) + "\n")
    if base_dev is not None and cand_dev is not None:
        devices = base_dev.merge(cand_dev, on="device_id", how="outer", suffixes=("_base", "_cand"))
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


@dataclass(frozen=True)
class ReplayInputs:
    """What one replay reads: a ledger, the Track 3 pins both versions use, and the build they came from."""

    ledger: Path
    pins: Optional[Path]
    build_id: Optional[str]


def _parse_build_ref(value: str) -> Tuple[str, Optional[str]]:
    """`ISO3` or `ISO3@build_id`."""
    iso3, at, build_id = value.partition("@")
    if not iso3 or (at and not build_id):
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
    source.add_argument("--ledger", help="Archived CSV or Parquet ledger file, pre-enriched.")
    parser.add_argument("--baseline-ref", default=DEFAULT_BASELINE_REF, help="Git ref of the baseline version.")
    parser.add_argument("--cases", default="", help="Comma-separated facility IDs to list in detail.")
    parser.add_argument("--out", default="/tmp/gigameter-replay", help="Output directory.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--root", help=argparse.SUPPRESS)
    parser.add_argument("--audit-out", help=argparse.SUPPRESS)
    parser.add_argument("--pins", default="", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def resolve_inputs(args: argparse.Namespace, *, environ: Optional[Mapping[str, str]] = None) -> ReplayInputs:
    """
    The ledger and pins a replay reads.

    A `--build` resolves through the ledger store to that build's ledger and
    pins snapshot. A `--ledger` file has no pins snapshot or build_id.

    Raises:
        LedgerNotFoundError: The build does not resolve.
    """
    if args.ledger:
        return ReplayInputs(ledger=Path(args.ledger).resolve(), pins=None, build_id=None)
    from src.utils.ledger_store import resolve_ledger

    iso3, build_id = args.build
    build = resolve_ledger(iso3, build_id, environ=environ)
    return ReplayInputs(ledger=build.ledger_path.resolve(), pins=build.pins_path.resolve(), build_id=build.build_id)


def main() -> None:
    args = parse_args()

    if args.worker:
        run_worker(args.root, args.ledger, args.audit_out, args.pins)
        return

    import pandas as pd

    sys.path.insert(0, str(REPO))
    from src.utils.ledger_store import LedgerNotFoundError

    try:
        inputs = resolve_inputs(args)
    except LedgerNotFoundError as error:
        sys.exit(f"replay_versions: {error}")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gigameter-baseline-") as tmp:
        worktree = Path(tmp) / "baseline"
        subprocess.run(
            ["git", "worktree", "add", "--detach", "-q", str(worktree), args.baseline_ref],
            cwd=REPO,
            check=True,
        )
        try:
            base_stats = _run_version(worktree, inputs.ledger, out / "baseline_audit.parquet", inputs.pins)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=REPO, check=True)
    cand_stats = _run_version(REPO, inputs.ledger, out / "candidate_audit.parquet", inputs.pins)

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
    (out / "report.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
