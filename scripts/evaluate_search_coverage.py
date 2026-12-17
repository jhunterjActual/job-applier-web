"""Offline before/after search coverage & quality benchmark CLI (COV-12, COV-15)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

APP_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = APP_ROOT / "backend"
SCRIPTS_DIR = APP_ROOT / "scripts"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import search_benchmark  # noqa: E402


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%"


def _fmt_num(value: Any, decimals: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{decimals}f}"
    return str(value)


def _summarize_v1_cells(cells: Any) -> str:
    if not isinstance(cells, dict) or not cells:
        return "0 cells evaluated"
    values = list(cells.values())
    recalls = [float(c["known_set_recall"]) for c in values if c.get("known_set_recall") is not None]
    dups = [float(c["duplicate_rate"]) for c in values if c.get("duplicate_rate") is not None]
    stales = [float(c["stale_rate"]) for c in values if c.get("stale_rate") is not None]
    if recalls:
        min_r, max_r = min(recalls), max(recalls)
        recall_str = f"{min_r:.2f}" if min_r == max_r else f"{min_r:.2f}–{max_r:.2f}"
    else:
        recall_str = "n/a"
    max_dup_str = _fmt_pct(max(dups)) if dups else "n/a"
    max_stale_str = _fmt_pct(max(stales)) if stales else "n/a"
    return f"{len(values)} cells: recall {recall_str}, max dup {max_dup_str}, max stale {max_stale_str}"


def render_markdown_report(report: dict[str, Any]) -> str:
    v1_filters = report["reference_v1_filters"]
    v1_obs = report["reference_v1_observations"]
    v2 = report["reference_expanded_v2"]
    b_agg = v2["baseline"]["aggregate"]
    u_agg = v2["updated"]["aggregate"]
    deltas = v2["deltas"]
    v1_filters_outcome = _summarize_v1_cells(v1_filters.get("after_cells"))
    v1_obs_outcome = _summarize_v1_cells((v1_obs.get("after_report") or {}).get("cells"))

    lines: list[str] = [
        "# Offline Search Coverage & Quality Benchmark Report",
        "",
        f"- **Generated (UTC):** `{report['generated_at']}`",
        f"- **Execution Mode:** 100% offline deterministic transport & isolated temp SQLite DB",
        f"- **v1 Reference:** `{v1_filters['reference_version']}`",
        f"- **v2 Reference:** `{v2['reference_version']}` (dated `{v2['dated']}`)",
        "",
        "## 1. `reference-v1.json` Regression & Pipeline Verification",
        "",
        "| Check | `non_regression_pass` | `improvement_pass` | `accepted` | Key Outcome |",
        "| --- | --- | --- | --- | --- |",
        (
            f"| `--filters` (`candidate_filters.py` vs baseline) | "
            f"`{v1_filters['comparison']['non_regression_pass']}` | "
            f"`{v1_filters['comparison']['improvement_pass']}` | "
            f"`{v1_filters['comparison']['accepted']}` | "
            f"{v1_filters_outcome} |"
        ),
        (
            f"| `--observations` (`title_and_duties` + dedup + stale) | "
            f"`{v1_obs['comparison']['non_regression_pass']}` | "
            f"`{v1_obs['comparison']['improvement_pass']}` | "
            f"`{v1_obs['comparison']['accepted']}` | "
            f"{v1_obs_outcome} |"
        ),
        "",
        "## 2. `reference-expanded-v2.json` Aggregate Before vs. After",
        "",
        "| Metric | Baseline (`hybrid_feeds`) | Updated (`expanded`) | Delta |",
        "| --- | ---: | ---: | ---: |",
        f"| Discovered candidates | {b_agg['discovered_count']} | {u_agg['discovered_count']} | {deltas['discovered_count_delta']:+d} |",
        f"| Unique eligible jobs | {b_agg['unique_eligible_count']} | {u_agg['unique_eligible_count']} | {deltas['unique_eligible_count_delta']:+d} |",
        f"| Employer diversity | {b_agg['employer_diversity']} | {u_agg['employer_diversity']} | {deltas['employer_diversity_delta']:+d} |",
        f"| Duplicate count (saved) | {b_agg['duplicate_count']} | {u_agg['duplicate_count']} | {u_agg['duplicate_count'] - b_agg['duplicate_count']:+d} |",
        f"| Cross-source duplicates merged | {b_agg['dedup_merged_count']} | {u_agg['dedup_merged_count']} | +{u_agg['dedup_merged_count'] - b_agg['dedup_merged_count']} |",
        f"| Uncertain duplicates preserved | {b_agg['uncertain_duplicates_count']} | {u_agg['uncertain_duplicates_count']} | +{u_agg['uncertain_duplicates_count'] - b_agg['uncertain_duplicates_count']} |",
        f"| Duplicate rate (saved) | {_fmt_pct(b_agg['duplicate_rate'])} | {_fmt_pct(u_agg['duplicate_rate'])} | {deltas['duplicate_rate_delta'] * 100:+.1f} pp |",
        f"| Stale/expired filtered | {b_agg['stale_filtered_count']} | {u_agg['stale_filtered_count']} | {u_agg['stale_filtered_count'] - b_agg['stale_filtered_count']:+d} |",
        f"| Avg Precision@10 | {_fmt_num(b_agg['avg_precision_at_10'], 3)} | {_fmt_num(u_agg['avg_precision_at_10'], 3)} | {deltas['avg_precision_at_10_delta']:+.3f} |",
        f"| Avg Known-set Recall | {_fmt_pct(b_agg['known_set_recall'])} | {_fmt_pct(u_agg['known_set_recall'])} | {deltas['known_set_recall_delta'] * 100:+.1f} pp |",
        f"| Keyless deterministic scored | {b_agg['keyless_scored_count']} | {u_agg['keyless_scored_count']} | {deltas['keyless_scored_count_delta']:+d} |",
        f"| Match explanation coverage | {_fmt_pct(b_agg['match_explanation_coverage'])} | {_fmt_pct(u_agg['match_explanation_coverage'])} | {deltas['match_explanation_coverage_delta'] * 100:+.1f} pp |",
        f"| Dealbreakers detected | {b_agg['dealbreaker_detection_count']} | {u_agg['dealbreaker_detection_count']} | {deltas['dealbreaker_detection_count_delta']:+d} |",
        f"| Freshness badges populated | {b_agg['freshness_badge_count']} | {u_agg['freshness_badge_count']} | {deltas['freshness_badge_count_delta']:+d} |",
        f"| Contributing sources | {b_agg['source_count']} | {u_agg['source_count']} | {deltas['source_count_delta']:+d} |",
        f"| Detail success rate | {_fmt_pct(b_agg['detail_success_rate'])} | {_fmt_pct(u_agg['detail_success_rate'])} | — |",
        f"| HTTP attempts (mocked) | {b_agg['http_attempts']} | {u_agg['http_attempts']} | {u_agg['http_attempts'] - b_agg['http_attempts']:+d} |",
        f"| Requests per usable result | {_fmt_num(b_agg['requests_per_usable_result'])} | {_fmt_num(u_agg['requests_per_usable_result'])} | — |",
        f"| Wall-clock runtime (ms) | {_fmt_num(b_agg['latency_ms'], 1)} | {_fmt_num(u_agg['latency_ms'], 1)} | — |",
        "",
        "## 3. Per-Profile Before vs. After Breakdown",
        "",
        "| Profile | Mode | Discovered | Eligible | Employers | Recall | P@10 | Dup Rate | Stale Filtered | Keyless Scored | Dealbreakers | Sources |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    for b_prof, u_prof in zip(v2["baseline"]["profiles"], v2["updated"]["profiles"]):
        lines.append(
            f"| {b_prof['label']} | Baseline | {b_prof['discovered_count']} | {b_prof['unique_eligible_count']} | "
            f"{b_prof['employer_diversity']} | {_fmt_pct(b_prof['known_set_recall'])} | {_fmt_num(b_prof['precision_at_10'], 2)} | "
            f"{_fmt_pct(b_prof['duplicate_rate'])} | {b_prof['stale_filtered_count']} | {b_prof['keyless_scored_count']} | "
            f"{b_prof['dealbreaker_detection_count']} | {b_prof['source_count']} |"
        )
        lines.append(
            f"| {u_prof['label']} | Updated | {u_prof['discovered_count']} | {u_prof['unique_eligible_count']} | "
            f"{u_prof['employer_diversity']} | {_fmt_pct(u_prof['known_set_recall'])} | {_fmt_num(u_prof['precision_at_10'], 2)} | "
            f"{_fmt_pct(u_prof['duplicate_rate'])} | {u_prof['stale_filtered_count']} | {u_prof['keyless_scored_count']} | "
            f"{u_prof['dealbreaker_detection_count']} | {u_prof['source_count']} |"
        )

    lines.extend([
        "",
        "## 4. Keyless End-to-End Check (`keywords=\"\"`, `api_key=\"\"`)",
        "",
        "| Profile | Baseline (`hybrid_feeds`) | Updated (`expanded` deterministic) |",
        "| --- | --- | --- |",
    ])
    kc = v2["keyless_comparison"]
    for kb, ku in zip(kc["baseline_profiles"], kc["updated_profiles"]):
        b_status = f"Failed (`{kb['failure_code']}`, 0 scored)"
        u_status = (
            f"Success (`{ku['outcome']}`, {ku['unique_eligible_count']} eligible, "
            f"{ku['keyless_scored_count']} scored, {_fmt_pct(ku['match_explanation_coverage'])} explained)"
        )
        lines.append(f"| {kb['label']} | {b_status} | {u_status} |")

    if "pre_edit_baseline_comparison" in report:
        pre = report["pre_edit_baseline_comparison"]
        lines.extend([
            "",
            "## 5. Pre-Edit `baseline-pipeline.json` Snapshot Comparison",
            "",
            "| Metric | Pre-Edit Baseline (3 profiles) | Updated (`expanded`, 4 profiles) |",
            "| --- | ---: | ---: |",
            f"| Avg Precision@10 | {_fmt_num(pre['before_avg_precision_at_10'], 3)} | {_fmt_num(pre['after_avg_precision_at_10'], 3)} |",
            f"| Avg Known-Set Recall | {_fmt_pct(pre['before_avg_known_set_recall'])} | {_fmt_pct(pre['after_avg_known_set_recall'])} |",
            f"| Total Keyless Scored | {pre['before_total_keyless_scored']} | {pre['after_total_keyless_scored']} |",
            f"| Total Duplicates Saved | {pre['before_total_duplicates_saved']} | {pre['after_total_duplicates_saved']} |",
        ])

    lines.extend([
        "",
        "## Scope Note",
        "",
        "This benchmark verifies `COV-01`–`COV-15` engineering quality offline with deterministic mocked transport and isolated SQLite storage. Live/hosted acceptance windows remain separate when external deployment or paid provider credentials are absent.",
        "",
    ])
    return "\n".join(lines)


def build_report(
    *,
    v2_reference: Path,
    v1_reference: Path,
    before_path: Path | None = None,
) -> dict[str, Any]:
    v1_filters = search_benchmark.run_v1_filter_check(v1_reference)
    v1_observations = search_benchmark.run_v1_observations_comparison(v1_reference)
    v2_bench = search_benchmark.run_expanded_v2_benchmark(v2_reference)

    report: dict[str, Any] = {
        "benchmark_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "offline_only": True,
        "reference_v1_filters": v1_filters,
        "reference_v1_observations": v1_observations,
        "reference_expanded_v2": v2_bench,
    }

    if before_path is not None:
        pre_doc = json.loads(before_path.read_text(encoding="utf-8"))
        pre_agg = pre_doc.get("aggregate_pipeline_metrics") or {}
        u_agg = v2_bench["updated"]["aggregate"]
        report["pre_edit_baseline_comparison"] = {
            "before_path": str(before_path),
            "before_avg_precision_at_10": pre_agg.get("avg_precision_at_10"),
            "after_avg_precision_at_10": u_agg["avg_precision_at_10"],
            "before_avg_known_set_recall": pre_agg.get("avg_known_set_recall"),
            "after_avg_known_set_recall": u_agg["known_set_recall"],
            "before_total_keyless_scored": pre_agg.get("total_keyless_scored"),
            "after_total_keyless_scored": u_agg["keyless_scored_count"],
            "before_total_duplicates_saved": pre_agg.get("total_duplicates_saved"),
            "after_total_duplicates_saved": u_agg["duplicate_count"],
        }

    u_agg = v2_bench["updated"]["aggregate"]
    kc_agg = v2_bench["keyless_comparison"]["updated_aggregate"]
    v1_obs_after_cells = v1_observations["after_report"]["cells"]
    if not isinstance(v1_obs_after_cells, dict):
        raise TypeError(f"Expected dict for after_report['cells'], got {type(v1_obs_after_cells).__name__}")
    v1_obs_cell_values = list(v1_obs_after_cells.values())
    report["summary"] = {
        "v1_filters_accepted": bool(v1_filters["comparison"]["accepted"]),
        "v1_observations_accepted": bool(v1_observations["comparison"]["accepted"]),
        "v1_observations_zero_duplicates": bool(v1_obs_cell_values) and all(
            (c.get("duplicate_rate") or 0.0) == 0.0 for c in v1_obs_cell_values
        ),
        "v1_observations_full_recall": bool(v1_obs_cell_values) and all(
            (c.get("known_set_recall") or 0.0) == 1.0 for c in v1_obs_cell_values
        ),
        "v2_pipeline_accepted": bool(v2_bench["comparison"]["accepted"]),
        "zero_cross_source_duplicates": u_agg["duplicate_rate"] == 0.0 and u_agg["dedup_merged_count"] > 0,
        "expired_filtered": u_agg["stale_filtered_count"] > 0,
        "keyless_mode_operational": kc_agg["keyless_scored_count"] > 0 and kc_agg["unique_eligible_count"] > 0,
        "dealbreaker_detection_active": u_agg["dealbreaker_detection_count"] > 0,
        "expected_dealbreakers_matched": bool(v2_bench["updated"].get("dealbreakers_verified")),
        "match_explanations_complete": u_agg["match_explanation_coverage"] == 1.0,
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reference",
        type=Path,
        default=search_benchmark.DEFAULT_V2_REFERENCE,
        help="Path to expanded v2 benchmark reference JSON.",
    )
    parser.add_argument(
        "--v1-reference",
        type=Path,
        default=search_benchmark.DEFAULT_V1_REFERENCE,
        help="Path to reference-v1.json.",
    )
    parser.add_argument(
        "--before",
        type=Path,
        default=None,
        help="Optional pre-edit baseline-pipeline.json reference path.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Destination path for JSON report.",
    )
    parser.add_argument(
        "--markdown",
        type=Path,
        default=None,
        help="Destination path for Markdown comparison table.",
    )
    args = parser.parse_args()

    report = build_report(
        v2_reference=args.reference,
        v1_reference=args.v1_reference,
        before_path=args.before,
    )
    md_text = render_markdown_report(report)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if args.markdown is not None:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(md_text + "\n", encoding="utf-8")

    print(md_text)
    print("SUMMARY:", json.dumps(report["summary"]))
    return 0 if all(report["summary"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
