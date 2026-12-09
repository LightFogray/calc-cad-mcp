"""geometry — 确定性几何计算引擎（纯函数：输入 DrawingSnapshot，无 IO/无 COM/无副作用）。"""

from .lines import compute_line_stats, entity_length_drawing_units
from .polygons import (
    compute_polygons,
    detect_holes,
    evaluate_polygon,
    is_closed_polyline,
)

__all__ = [
    "compute_polygons",
    "compute_line_stats",
    "entity_length_drawing_units",
    "is_closed_polyline",
    "evaluate_polygon",
    "detect_holes",
]
