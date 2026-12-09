"""scripts/three_way_report.py — 三方对照表：解析解 ↔ compute_geometry ↔ AutoCAD 实测。

数据来源：
- 解析值：tests/fixtures/expected/*.json（生成器内独立公式，非工具输出）；
- 工具值：cad_calc 读取路径（dxf_adapter + geometry 引擎）；
- CAD 值：golden_baseline.csv（COM 只读采集的 AutoCAD 原生 Area/Length/Circumference）。

cad_status（与判定分离）：
- ok：本行有匹配的 CAD 值（按 drawing_hash+handle+metric 命中）；
- BASELINE_STALE：基准文件在库，但当前夹具的 drawing_hash 在其中无记录 ——
  夹具被重新生成过，基准已过期，需重采集；
- NO_CAD_SAMPLE：根本未提供基准文件（--baseline 不存在）。

判定（数值精度门禁只看 PASS/FAIL）：
- PASS：工具 vs 解析 在桶阈值内（exact ≤1e-9；arc ≤1e-4 或 |Δ|≤1e-9），且（若有 CAD 值）
  工具 vs CAD 同样在阈值内；
- semantic_refusal：缺陷图形（not_closed/self_intersecting/duplicate_points）——工具按
  语义硬约束拒绝输出面积，CAD 原生查询仍会给值（开口按闭合、自交按两瓣和）。
  【不参与数值精度门禁】：既不计失败也不计通过，仅在报告中留痕语义差异。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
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
    drawing_hash: str = ""
    cad_status: str = ""  # ok / BASELINE_STALE / NO_CAD_SAMPLE
    sagitta: float | None = None       # 离散参数（仅 arc 桶）
    segments: int | None = None
    bound_m2: float | None = None      # 理论误差上界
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
               tolerance: float = 0.01,
               baseline_present: bool = True) -> tuple[list[Row], dict]:
    rows: list[Row] = []
    meta: dict = {"fixtures": 0, "cad_serialized": 0, "degraded": 0}
    baseline_hashes = {h for (h, _, _) in baseline}

    def _cad_status(fx_hash: str, found: bool) -> str:
        if found:
            return "ok"
        if not baseline_present:
            return "NO_CAD_SAMPLE"
        if fx_hash not in baseline_hashes:
            return "BASELINE_STALE"  # 夹具已重生成，基准过期
        return "CAD_ROW_MISSING"  # hash 在库但缺该句柄/指标行（如未采集）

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
                # 语义拒绝：工具按硬约束不给面积；CAD 原生值仅作参考记录。
                # semantic_refusal 不参与数值精度门禁。
                cad_v = baseline.get((snap.drawing_hash, handle or "", "area"))
                rows.append(Row(
                    fx, shape["name"], "semantic", None, None,
                    cad_v * _M2 if cad_v is not None else None,
                    None, None, "semantic_refusal",
                    drawing_hash=snap.drawing_hash,
                    cad_status=_cad_status(snap.drawing_hash, cad_v is not None),
                    note=f"期望状态={shape['status']}，工具状态="
                         f"{item.status.value if item else 'N/A'}，单位={unit}"))
                continue
            ana_m2 = exp_area * _M2
            tool_m2 = item.area_m2 if item else None
            if tool_m2 is None:
                rows.append(Row(
                    fx, shape["name"], "exact", ana_m2, None, None, None, None,
                    "FAIL", drawing_hash=snap.drawing_hash,
                    cad_status=_cad_status(snap.drawing_hash, False),
                    note=f"工具未返回面积："
                         f"item={'missing' if item is None else item.status.value}"
                         f"（期望 locator={loc}）"))
                continue
            cad_v = baseline.get((snap.drawing_hash, handle or "", "area"))
            cad_m2 = cad_v * _M2 if cad_v is not None else None
            bucket = "arc" if (item and item.approx) else "exact"
            rel = abs(tool_m2 - ana_m2) / ana_m2
            abse = abs(tool_m2 - ana_m2)
            thr_ok = (rel <= REL_ARC or abse <= ABS_FLOOR) if bucket == "arc" \
                else (rel <= REL_EXACT)
            cad_ok = True
            if cad_m2 is not None:
                cad_rel = abs(tool_m2 - cad_m2) / max(abs(cad_m2), 1e-300)
                cad_ok = cad_rel <= REL_ARC if bucket == "arc" else cad_rel <= REL_EXACT
                note = f"tool_vs_cad_rel={cad_rel:.2e}"
            else:
                note = _cad_status(snap.drawing_hash, False)
            verdict = "PASS" if (thr_ok and cad_ok) else "FAIL"
            rows.append(Row(
                fx, shape["name"], bucket, ana_m2, tool_m2, cad_m2, rel, abse,
                verdict, drawing_hash=snap.drawing_hash,
                cad_status=_cad_status(snap.drawing_hash, cad_m2 is not None),
                sagitta=(item.approx_tolerance if bucket == "arc" else None),
                segments=(item.approx_segments if bucket == "arc" else None),
                bound_m2=(item.approx_area_error_bound_m2 if bucket == "arc" else None),
                note=note))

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
                            drawing_hash=snap.drawing_hash,
                            cad_status=_cad_status(snap.drawing_hash,
                                                   cad_total is not None and cad_total > 0),
                            note="CAD=Σ300 行 LINE.Length"))
    return rows, meta


def _fmt(v, spec="{:.9g}"):
    return spec.format(v) if isinstance(v, float) else ("—" if v is None else str(v))


def write_outputs(rows: list[Row], meta: dict, out_csv: Path, out_md: Path,
                  params_note: str) -> bool:
    # 数值精度门禁只统计 PASS/FAIL；semantic_refusal 是语义差异留痕，不进门禁
    all_pass = all(r.verdict in ("PASS", "semantic_refusal") for r in rows)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["fixture", "shape", "bucket", "drawing_hash", "analytical_m2",
                    "tool_m2", "cad_m2", "rel_tool_ana", "abs_tool_ana",
                    "sagitta_tolerance_drawing_units", "segments",
                    "theoretical_bound_m2", "cad_status", "verdict", "note",
                    "effective_params"])
        for r in rows:
            w.writerow([r.fixture, r.shape, r.bucket, r.drawing_hash,
                        _fmt(r.analytical), _fmt(r.tool), _fmt(r.cad),
                        _fmt(r.rel_tool_ana, "{:.3e}"), _fmt(r.abs_tool_ana, "{:.3e}"),
                        r.sagitta, r.segments,
                        _fmt(r.bound_m2, "{:.3e}") if r.bound_m2 else "",
                        r.cad_status, r.verdict, r.note, params_note])

    lines = [
        "# 三方对照报告（合成黄金夹具；非真实图纸验收）",
        "",
        f"- 生成时间：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- 夹具：{meta['fixtures']} 个（真实 CAD 序列化 {meta['cad_serialized']}，"
        f"ezdxf 降级 {meta['degraded']}）",
        f"- 生效参数：{params_note}",
        f"- 阈值：exact rel≤{REL_EXACT:g}；arc rel≤{REL_ARC:g} 或 |Δ|≤{ABS_FLOOR:g}",
        f"- 总判定（数值精度门禁，semantic_refusal 不参与）："
        f"**{'PASS' if all_pass else 'FAIL'}**"
        f"（PASS {sum(1 for r in rows if r.verdict == 'PASS')}；"
        f"FAIL {sum(1 for r in rows if r.verdict == 'FAIL')}；"
        f"semantic_refusal "
        f"{sum(1 for r in rows if r.verdict == 'semantic_refusal')}）",
        f"- cad_status：ok {sum(1 for r in rows if r.cad_status == 'ok')}；"
        f"BASELINE_STALE {sum(1 for r in rows if r.cad_status == 'BASELINE_STALE')}；"
        f"NO_CAD_SAMPLE {sum(1 for r in rows if r.cad_status == 'NO_CAD_SAMPLE')}；"
        f"CAD_ROW_MISSING {sum(1 for r in rows if r.cad_status == 'CAD_ROW_MISSING')}",
        "",
        "| 夹具 | 形状 | 桶 | 解析 | 工具 | CAD | rel(工具/解析) | 离散参数 | cad_status | 判定 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    def _disc(r: Row) -> str:
        if r.bucket != "arc":
            return "—"
        return (f"sagitta={_fmt(r.sagitta)}mm, seg={r.segments}, "
                f"bound={_fmt(r.bound_m2, '{:.2e}')}m²")

    for r in rows:
        lines.append(
            f"| {r.fixture} | {r.shape} | {r.bucket} | {_fmt(r.analytical)} | "
            f"{_fmt(r.tool)} | {_fmt(r.cad)} | "
            f"{_fmt(r.rel_tool_ana, '{:.2e}')} | {_disc(r)} | "
            f"{r.cad_status or '—'} | {r.verdict} |")

    # 逐夹具 drawing_hash（三元组版本绑定：夹具↔期望值↔基准）
    lines += ["", "## 夹具版本绑定（drawing_hash）", ""]
    seen: set[str] = set()
    for r in rows:
        if r.drawing_hash and r.fixture not in seen:
            seen.add(r.fixture)
            lines.append(f"- `{r.fixture}`：`{r.drawing_hash}`")
    lines += [
        "",
        "> semantic_refusal：缺陷图形（not_closed/self_intersecting/duplicate_points）"
        "工具按语义硬约束拒绝输出面积；AutoCAD 原生 AREA 对开口多段线按闭合处理、"
        "对自交多段线给两瓣绝对值和——语义差异如实记录，"
        "**不参与数值精度门禁**（门禁只统计 PASS/FAIL）。",
        "> BASELINE_STALE：基准文件在库但当前夹具哈希无记录（夹具已重生成，需重采集）；"
        "NO_CAD_SAMPLE：未提供基准文件。两者分离，不互相冒充。",
        "> 本报告为合成夹具对照，不构成『真实图纸验收通过』结论。",
    ]
    out_md.parent.mkdir(parents=True, exist_ok=True)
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
    ap.add_argument("--archive", type=Path, default=None,
                    help="归档目录（如 docs/reports）：以日期戳落盘并入库留证")
    args = ap.parse_args()

    baseline = _load_baseline(args.baseline)
    baseline_present = args.baseline.is_file()
    rows, meta = build_rows(args.golden, args.expected, baseline,
                            tolerance=args.tolerance,
                            baseline_present=baseline_present)
    params_note = (f"tolerance={args.tolerance}(drawing_units), holes_mode=none, "
                   f"unit=auto/header")
    out_csv, out_md = args.out_csv, args.out_md
    if args.archive is not None:
        stamp = datetime.now().strftime("%Y%m%d")
        out_csv = args.archive / f"three_way-{stamp}.csv"
        out_md = args.archive / f"three_way-{stamp}.md"
    ok = write_outputs(rows, meta, out_csv, out_md, params_note)
    print(json.dumps({
        "rows": len(rows),
        "pass": sum(1 for r in rows if r.verdict == "PASS"),
        "fail": sum(1 for r in rows if r.verdict == "FAIL"),
        "semantic_refusal": sum(1 for r in rows if r.verdict == "semantic_refusal"),
        "cad_status_ok": sum(1 for r in rows if r.cad_status == "ok"),
        "baseline_stale": sum(1 for r in rows if r.cad_status == "BASELINE_STALE"),
        "no_cad_sample": sum(1 for r in rows if r.cad_status == "NO_CAD_SAMPLE"),
        "all_pass": ok,
        "csv": str(out_csv), "md": str(out_md),
    }, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
