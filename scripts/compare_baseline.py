"""scripts/compare_baseline.py — compute 结果与 baseline.csv 自动比对（相对误差 + 阈值判定）。

用法：
  python scripts/compare_baseline.py baseline.csv --dxf 图纸.dxf [--unit mm]
      [--tolerance 0.01] [--holes-mode none] [--out report.csv] [--md report.md]

阈值（决策点 3，分桶不混用）：
- 纯多段线/圆/线段（exact 桶）：相对误差 ≤ 1e-9（固定，不放宽）；
- 含弧边界（arc 桶）：相对误差 ≤ 1e-4，另有绝对误差兜底 |Δ| ≤ 1e-9（小面积场景）；
- arc 桶每行成组输出：sagitta 容差、离散段数、理论误差上界、实测相对误差；
  实测误差超过自报理论上界 → status=unexplained_error（离散解释不了 = 疑似真 bug）。
退出码：0 全部通过；1 存在 fail/unexplained/missing；2 用法错误。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from cad_calc.adapters import load_drawing  # noqa: E402
from cad_calc.core.models import LengthUnit, PolylineGeom  # noqa: E402
from cad_calc.core.units import to_meters, to_sq_meters  # noqa: E402
from cad_calc.geometry import compute_polygons, entity_length_drawing_units  # noqa: E402

REL_PURE = 1e-9
REL_ARC = 1e-4
ABS_FLOOR = 1e-9  # m（长度）/ m²（面积）的绝对误差兜底


@dataclass
class CompareRow:
    handle: str
    entity_type: str
    metric: str
    bucket: str  # exact | arc
    baseline_m: float
    calc_m: float
    abs_err: float
    rel_err: float
    status: str  # pass | fail | unexplained_error
    sagitta_tolerance: float | None = None
    segments: int | None = None
    theoretical_bound: float | None = None
    note: str = ""


@dataclass
class CompareReport:
    rows: list[CompareRow] = field(default_factory=list)
    missing_handles: list[str] = field(default_factory=list)
    passed: bool = True
    unit: str = ""

    def summary(self) -> dict:
        n_pass = sum(1 for r in self.rows if r.status == "pass")
        return {
            "total": len(self.rows),
            "pass": n_pass,
            "fail": sum(1 for r in self.rows if r.status == "fail"),
            "unexplained_error": sum(1 for r in self.rows
                                     if r.status == "unexplained_error"),
            "missing_handles": len(self.missing_handles),
            "exact_bucket": sum(1 for r in self.rows if r.bucket == "exact"),
            "arc_bucket": sum(1 for r in self.rows if r.bucket == "arc"),
            "thresholds": {"rel_pure": REL_PURE, "rel_arc": REL_ARC,
                           "abs_floor": ABS_FLOOR},
            "passed": self.passed,
        }


def _unit_of_baseline(row: dict) -> LengthUnit:
    raw = (row.get("unit") or "").strip().lower()
    # COM 模式记录 drawing_units：换算单位由 --unit 提供（入口已传入 snapshot 单位）
    try:
        return LengthUnit(raw)
    except ValueError:
        raise SystemExit(f"baseline 行单位无法识别：{raw!r}（需 mm/cm/m）")


def run_compare(baseline_rows: list[dict], dxf_path: Path, *,
                unit: str | None = None, tolerance: float = 0.01,
                holes_mode: str = "none") -> CompareReport:
    snapshot = load_drawing(dxf_path, unit=unit)
    u = snapshot.unit
    if u is None:
        raise SystemExit("图纸单位未知且未显式提供 --unit；禁止默认猜测。")
    report = CompareReport(unit=u.value)

    poly_result = compute_polygons(snapshot, tolerance=tolerance, holes_mode=holes_mode)
    poly_by_handle = {i.handle: i for i in poly_result.items}

    for row in baseline_rows:
        handle = str(row.get("handle") or "").strip()
        metric = str(row.get("metric") or "").strip()
        raw_value = str(row.get("value") or "").strip()
        if not handle or not raw_value:
            continue  # 模板示例行/缺值行跳过（缺失句柄单独统计）
        try:
            base_value = float(raw_value)
        except ValueError:
            report.rows.append(CompareRow(
                handle, row.get("entity_type", "?"), metric, "exact",
                0.0, 0.0, 0.0, 0.0, "fail", note="baseline 值非数值"))
            report.passed = False
            continue
        bu = _unit_of_baseline(row)
        if metric == "area":
            baseline_m = to_sq_meters(base_value, bu)
            item = poly_by_handle.get(handle)
            if item is None or item.area_m2 is None:
                report.missing_handles.append(handle)
                report.passed = False
                continue
            calc_m = item.area_m2
            bucket = "arc" if item.approx else "exact"
            tol_used = item.approx_tolerance
            segments = item.approx_segments
            bound = item.approx_area_error_bound_m2
        elif metric == "length":
            baseline_m = to_meters(base_value, bu)
            rec = next((r for r in snapshot.entities if r.handle == handle), None)
            if rec is None:
                report.missing_handles.append(handle)
                report.passed = False
                continue
            length_du = entity_length_drawing_units(rec)
            if length_du is None:
                report.missing_handles.append(handle)
                report.passed = False
                continue
            calc_m = to_meters(length_du, u)
            # 决策点 3：含 ARC/弧段的实体一律落入含弧桶（禁止改桶通过测试）。
            # 长度本身是解析式精确值（note 说明），但桶归属按实体是否含弧划分。
            is_arcish = rec.entity_type == "ARC" or (
                isinstance(rec.geometry, PolylineGeom) and rec.geometry.has_arcs)
            bucket = "arc" if is_arcish else "exact"
            tol_used = segments = bound = None
        else:
            report.rows.append(CompareRow(
                handle, row.get("entity_type", "?"), metric, "exact",
                0.0, 0.0, 0.0, 0.0, "fail", note=f"未知 metric: {metric}"))
            report.passed = False
            continue

        abs_err = abs(calc_m - baseline_m)
        rel_err = abs_err / max(abs(baseline_m), 1e-300)
        if bucket == "exact":
            status = "pass" if rel_err <= REL_PURE else "fail"
        else:
            within = rel_err <= REL_ARC or abs_err <= ABS_FLOOR
            explainable = bound is None or abs_err <= bound * 1.05
            if within and explainable:
                status = "pass"
            elif within and not explainable:
                status = "unexplained_error"  # 过阈值但离散解释不了 → 可疑
            else:
                status = "fail"
        if status != "pass":
            report.passed = False
        report.rows.append(CompareRow(
            handle=handle, entity_type=row.get("entity_type", "?"),
            metric=metric, bucket=bucket, baseline_m=baseline_m, calc_m=calc_m,
            abs_err=abs_err, rel_err=rel_err, status=status,
            sagitta_tolerance=tol_used, segments=segments,
            theoretical_bound=bound,
        ))
    return report


def write_csv(report: CompareReport, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["handle", "entity_type", "metric", "bucket", "baseline_m",
                    "calc_m", "abs_err", "rel_err", "status",
                    "sagitta_tolerance_drawing_units", "segments",
                    "theoretical_bound_m", "note"])
        for r in report.rows:
            w.writerow([r.handle, r.entity_type, r.metric, r.bucket,
                        f"{r.baseline_m:.12g}", f"{r.calc_m:.12g}",
                        f"{r.abs_err:.3g}", f"{r.rel_err:.3g}", r.status,
                        r.sagitta_tolerance, r.segments,
                        f"{r.theoretical_bound:.3g}" if r.theoretical_bound else "",
                        r.note])


def write_markdown(report: CompareReport, out: Path, dxf: Path) -> None:
    s = report.summary()
    lines = [
        "# 数值基准比对报告",
        "",
        f"- 图纸：`{dxf}`",
        f"- 单位：{report.unit}",
        f"- 阈值：纯直线/解析 exact 桶 rel≤{REL_PURE:g}；含弧面积 arc 桶 "
        f"rel≤{REL_ARC:g} 或 |Δ|≤{ABS_FLOOR:g}",
        f"- 结果：**{'全部通过' if report.passed else '存在失败项'}** "
        f"（pass {s['pass']} / fail {s['fail']} / unexplained {s['unexplained_error']}"
        f" / missing {s['missing_handles']}；exact 桶 {s['exact_bucket']}，"
        f"arc 桶 {s['arc_bucket']}）",
        "",
        "## 含弧桶成组输出（sagitta 容差 / 离散段数 / 理论误差上界 / 实测相对误差）",
        "",
        "| handle | metric | 容差(图纸单位) | 段数 | 理论上界(m²) | 实测 rel |",
        "|---|---|---|---|---|---|",
    ]
    for r in report.rows:
        if r.bucket == "arc":
            bound_txt = f"{r.theoretical_bound:.3g}" if r.theoretical_bound else \
                "—（解析式长度，无离散误差）"
            lines.append(
                f"| {r.handle} | {r.metric} | {r.sagitta_tolerance} | "
                f"{r.segments} | {bound_txt} | {r.rel_err:.3g} |")
    lines += ["", "## 明细", "",
              "| handle | 类型 | metric | 桶 | baseline | calc | rel | 状态 |",
              "|---|---|---|---|---|---|---|---|"]
    for r in report.rows:
        lines.append(
            f"| {r.handle} | {r.entity_type} | {r.metric} | {r.bucket} | "
            f"{r.baseline_m:.9g} | {r.calc_m:.9g} | {r.rel_err:.3g} | {r.status} |")
    if report.missing_handles:
        lines += ["", f"缺失句柄（计算侧找不到）：{', '.join(report.missing_handles)}"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="compute 结果与 baseline.csv 比对")
    ap.add_argument("baseline", type=Path)
    ap.add_argument("--dxf", type=Path, required=True)
    ap.add_argument("--unit", default=None, help="mm|cm|m（图纸单位未知时必须提供）")
    ap.add_argument("--tolerance", type=float, default=0.01,
                    help="sagitta 容差（图纸单位，仅含弧面积）")
    ap.add_argument("--holes-mode", choices=["none", "auto"], default="none")
    ap.add_argument("--out", type=Path, default=Path("compare_report.csv"))
    ap.add_argument("--md", type=Path, default=Path("compare_report.md"))
    args = ap.parse_args()

    with open(args.baseline, encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f)
                if not (r.get("handle") or "").startswith("（")]
    report = run_compare(rows, args.dxf, unit=args.unit,
                         tolerance=args.tolerance, holes_mode=args.holes_mode)
    write_csv(report, args.out)
    write_markdown(report, args.md, args.dxf)
    print(json.dumps({"summary": report.summary(),
                      "csv": str(args.out), "md": str(args.md)},
                     ensure_ascii=False, indent=2))
    raise SystemExit(0 if report.passed else 1)


if __name__ == "__main__":
    main()
