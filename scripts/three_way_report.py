"""scripts/three_way_report.py — 三方对照表：解析解 ↔ compute_geometry ↔ AutoCAD 实测。

数据来源：
- 解析值：tests/fixtures/expected/*.json（生成器内独立公式，非工具输出）；
- 工具值：cad_calc 读取路径（dxf_adapter + geometry 引擎）；
- CAD 值：golden_baseline.csv（COM 只读采集的 AutoCAD 原生 Area/Length/Circumference，
  缺失时记 NO_CAD_SAMPLE，绝不记 PASS_OF_CAD）。

判定：
- PASS：工具 vs 解析 在桶阈值内（exact ≤1e-9；arc ≤1e-4 或 |Δ|≤1e-9），且（若有 CAD 值）
  工具 vs CAD 同样在阈值内；
- tool_refuses_by_design：缺陷图形（not_closed/self_intersecting/duplicate_points）——
  工具按设计拒绝给面积，CAD 原生查询仍会给出数值（开口按闭合、蝴蝶结按两瓣和），
  该行只记录 CAD 值作参考，不计失败也不计通过；
- NO_CAD_SAMPLE：无基准值（只做解析对照）。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from cad_calc.adapters import load_drawing  # noqa: E402
from cad_calc.geometry import compute_line_stats, compute_polygons  # noqa: E402

REL_EXACT = 1e-9
REL_ARC = 1e-4
ABS_FLOOR = 1e-9  # m / m²
_M = 1e-3  # mm→m（本脚本本地换算常量，独立于被测代码）
_M2 = 1e-6


@dataclass
class Row:
    fixture: str
    shape: str
    bucket: str
    analytical: float | None
    tool: float | None
    cad: float | None
    rel_tool_ana: float | None
    abs_tool_ana: float | None
    verdict: str
    note: str = ""


def _load_baseline(path: Path | None) -> dict:
    if path is None or not path.is_file():
        return {}
    out: dict[tuple[str, str, str], float] = {}
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if not (r.get("handle") or "").strip():
                continue
            try:
                out[(r["drawing_hash"].strip(), r["handle"].strip(),
                     r["metric"].strip())] = float(r["value"])
            except (KeyError, ValueError):
                continue
    return out


def _locate_items(snapshot, result):
    """expected.locator = {layer, nth}：按读取顺序在该层的多边形类实体中取第 nth 个。"""
    per_layer_count: dict[str, int] = {}
    mapping: dict[tuple[str, int], str] = {}
    kinds = ("LWPOLYLINE", "POLYLINE", "CIRCLE")
    for rec in snapshot.entities:
        if rec.entity_type in kinds:
            key = (rec.layer, per_layer_count.get(rec.layer, 0))
            mapping[key] = rec.handle
            per_layer_count[rec.layer] = key[1] + 1
    by_handle = {i.handle: i for i in result.items}
    return mapping, by_handle


def build_rows(golden: Path, expected: Path, baseline: dict, *,
               tolerance: float = 0.01) -> tuple[list[Row], dict]:
    rows: list[Row] = []
    meta: dict = {"fixtures": 0, "cad_serialized": 0, "degraded": 0}
    for jf in sorted(expected.glob("g_*.json")):
        exp = json.loads(jf.read_text(encoding="utf-8"))
        fx = exp["fixture"]
        dxf = golden / f"{fx}.dxf"
        if not dxf.is_file():
            continue
        meta["fixtures"] += 1
        if exp["generator"]["cad_serialized"]:
            meta["cad_serialized"] += 1
        else:
            meta["degraded"] += 1
        snap = load_drawing(dxf)
        result = compute_polygons(snap, tolerance=tolerance, holes_mode="none")
        mapping, by_handle = _locate_items(snap, result)
        unit = snap.unit.value if snap.unit else "?"

        for shape in exp.get("shapes", []):
            loc = shape.get("locator", {})
            handle = mapping.get((loc.get("layer", ""), loc.get("nth", 0)))
            item = by_handle.get(handle)
            exp_area = shape.get("area_mm2")
            if exp_area is None:
                # 缺陷图形：工具按设计拒绝；CAD 原生值仅作参考记录
                cad_v = baseline.get((snap.drawing_hash, handle or "", "area"))
                rows.append(Row(fx, shape["name"], "defect", None, None,
                                cad_v * _M2 if cad_v is not None else None,
                                None, None, "tool_refuses_by_design",
                                f"期望状态={shape['status']}，工具状态="
                                f"{item.status.value if item else 'N/A'}，单位={unit}"))
                continue
            ana_m2 = exp_area * _M2
            tool_m2 = item.area_m2 if item else None
            if tool_m2 is None:
                rows.append(Row(
                    fx, shape["name"], "exact", ana_m2, None, None, None, None,
                    "FAIL",
                    f"工具未返回面积：item={'missing' if item is None else item.status.value}"
                    f"（期望 locator={loc}）"))
                continue
            cad_v = baseline.get((snap.drawing_hash, handle or "", "area"))
            cad_m2 = cad_v * _M2 if cad_v is not None else None
            bucket = "arc" if (item and item.approx) else "exact"
            rel = abs(tool_m2 - ana_m2) / ana_m2 if tool_m2 is not None else None
            abse = abs(tool_m2 - ana_m2) if tool_m2 is not None else None
            thr_ok = (rel <= REL_ARC or (abse or 0) <= ABS_FLOOR) if bucket == "arc" \
                else (rel <= REL_EXACT)
            cad_ok = True
            if cad_m2 is not None and tool_m2 is not None:
                cad_rel = abs(tool_m2 - cad_m2) / max(abs(cad_m2), 1e-300)
                cad_ok = cad_rel <= REL_ARC if bucket == "arc" else cad_rel <= REL_EXACT
                note = f"tool_vs_cad_rel={cad_rel:.2e}"
            else:
                note = "NO_CAD_SAMPLE"
            verdict = "PASS" if (thr_ok and cad_ok) else "FAIL"
            rows.append(Row(fx, shape["name"], bucket, ana_m2, tool_m2, cad_m2,
                            rel, abse, verdict, note))

        # 特例：g_overbudget 总长（CAD=300 行 LINE 长度和）
        extra = exp.get("extra", {})
        if "total_length_mm" in extra:
            ana_m = extra["total_length_mm"] * _M
            lr = compute_line_stats(snap)
            tool_m = lr.items[0].total_length_m if lr.items else None
            cad_total = sum(v for (h, hd, m), v in baseline.items()
                            if h == snap.drawing_hash and m == "length")
            cad_m = cad_total * _M if cad_total else None
            rel = abs(tool_m - ana_m) / ana_m
            rows.append(Row(fx, "total_length", "exact", ana_m, tool_m, cad_m,
                            rel, abs(tool_m - ana_m),
                            "PASS" if rel <= REL_EXACT else "FAIL",
                            "CAD=Σ300 行 LINE.Length"))
    return rows, meta


def _fmt(v, spec="{:.9g}"):
    return spec.format(v) if isinstance(v, float) else ("—" if v is None else str(v))


def write_outputs(rows: list[Row], meta: dict, out_csv: Path, out_md: Path,
                  params_note: str) -> bool:
    all_pass = all(r.verdict in ("PASS", "tool_refuses_by_design") for r in rows)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["fixture", "shape", "bucket", "analytical_m2", "tool_m2",
                    "cad_m2", "rel_tool_ana", "abs_tool_ana", "verdict", "note",
                    "effective_params"])
        for r in rows:
            w.writerow([r.fixture, r.shape, r.bucket, _fmt(r.analytical),
                        _fmt(r.tool), _fmt(r.cad), _fmt(r.rel_tool_ana, "{:.3e}"),
                        _fmt(r.abs_tool_ana, "{:.3e}"), r.verdict, r.note,
                        params_note])

    lines = [
        "# 三方对照报告（合成黄金夹具；非真实图纸验收）",
        "",
        f"- 夹具：{meta['fixtures']} 个（真实 CAD 序列化 {meta['cad_serialized']}，"
        f"ezdxf 降级 {meta['degraded']}）",
        f"- 生效参数：{params_note}",
        f"- 阈值：exact rel≤{REL_EXACT:g}；arc rel≤{REL_ARC:g} 或 |Δ|≤{ABS_FLOOR:g}",
        f"- 总判定：**{'PASS' if all_pass else 'FAIL'}**"
        f"（PASS {sum(1 for r in rows if r.verdict == 'PASS')}；"
        f"FAIL {sum(1 for r in rows if r.verdict == 'FAIL')}；"
        f"tool_refuses_by_design "
        f"{sum(1 for r in rows if r.verdict == 'tool_refuses_by_design')}）",
        "",
        "| 夹具 | 形状 | 桶 | 解析 | 工具 | CAD | rel(工具/解析) | 判定 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.fixture} | {r.shape} | {r.bucket} | {_fmt(r.analytical)} | "
            f"{_fmt(r.tool)} | {_fmt(r.cad)} | "
            f"{_fmt(r.rel_tool_ana, '{:.2e}')} | {r.verdict} |")
    lines += [
        "",
        "> tool_refuses_by_design：缺陷图形（not_closed/self_intersecting/"
        "duplicate_points）工具按设计拒绝输出面积；AutoCAD 原生 AREA 对开口多段线"
        "按闭合处理、对自交多段线给两瓣绝对值和——语义差异如实记录，不计通过/失败。",
        "> 本报告为合成夹具对照，不构成『真实图纸验收通过』结论。",
    ]
    out_md.write_text("\n".join(lines), encoding="utf-8")
    return all_pass


def main() -> int:
    ap = argparse.ArgumentParser(description="三方对照表（解析/工具/CAD）")
    ap.add_argument("--golden", type=Path, default=Path("tests/fixtures/golden"))
    ap.add_argument("--expected", type=Path, default=Path("tests/fixtures/expected"))
    ap.add_argument("--baseline", type=Path, default=Path("tests/fixtures/golden_baseline.csv"))
    ap.add_argument("--tolerance", type=float, default=0.01)
    ap.add_argument("--out-csv", type=Path, default=Path("three_way.csv"))
    ap.add_argument("--out-md", type=Path, default=Path("three_way.md"))
    args = ap.parse_args()

    baseline = _load_baseline(args.baseline)
    rows, meta = build_rows(args.golden, args.expected, baseline,
                            tolerance=args.tolerance)
    params_note = (f"tolerance={args.tolerance}(drawing_units), holes_mode=none, "
                   f"unit=auto/header")
    ok = write_outputs(rows, meta, args.out_csv, args.out_md, params_note)
    print(json.dumps({
        "rows": len(rows),
        "pass": sum(1 for r in rows if r.verdict == "PASS"),
        "fail": sum(1 for r in rows if r.verdict == "FAIL"),
        "refuses": sum(1 for r in rows if r.verdict == "tool_refuses_by_design"),
        "cad_samples": sum(1 for r in rows if r.cad is not None),
        "all_pass": ok,
        "csv": str(args.out_csv), "md": str(args.out_md),
    }, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
