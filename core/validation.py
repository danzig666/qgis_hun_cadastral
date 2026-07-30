"""Bemenet-ellenőrzés és a GCP-k térbeli eloszlásának diagnosztikája.

Ez a modul kizárólag NumPy-t használ (nincs SciPy-függőség), és nem importál
QGIS-modulokat, hogy önállóan tesztelhető legyen.

Fontos: az itt számított mutatók **diagnosztikák**, nem földmérési pontossági
garanciák.
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .fitting import condition_number
from .models import (
    CoverageDiagnostics,
    FitModel,
    GcpPair,
    GcpRole,
    RasterInput,
)

__all__ = [
    "convex_hull",
    "polygon_area",
    "nearest_neighbour_distances",
    "assess_coverage",
    "check_run_preconditions",
    "check_export_preconditions",
]

MIN_POINTS_ABSOLUTE = 4
MIN_POINTS_RECOMMENDED = 8
GOOD_POINTS_RECOMMENDED = 20


# ---------------------------------------------------------------------------
# Geometriai segédfüggvények
# ---------------------------------------------------------------------------

def convex_hull(points: Sequence[Sequence[float]]) -> List[Tuple[float, float]]:
    """Andrew-féle monoton lánc algoritmus, SciPy nélkül."""
    pts = sorted({(float(p[0]), float(p[1])) for p in points})
    if len(pts) <= 2:
        return list(pts)

    def cross(o: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: List[Tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: List[Tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def polygon_area(polygon: Sequence[Sequence[float]]) -> float:
    """Egyszerű poligon területe (abszolút érték)."""
    pts = list(polygon)
    if len(pts) < 3:
        return 0.0
    total = 0.0
    for i in range(len(pts)):
        x1, y1 = float(pts[i][0]), float(pts[i][1])
        x2, y2 = float(pts[(i + 1) % len(pts)][0]), float(pts[(i + 1) % len(pts)][1])
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def nearest_neighbour_distances(coords: np.ndarray) -> np.ndarray:
    """Minden ponthoz a legközelebbi szomszéd távolsága."""
    pts = np.asarray(coords, dtype=float)
    n = pts.shape[0]
    if n < 2:
        return np.zeros(n)
    diff = pts[:, None, :] - pts[None, :, :]
    dist = np.sqrt(np.sum(diff ** 2, axis=2))
    np.fill_diagonal(dist, np.inf)
    return np.min(dist, axis=1)


def _edge_coverage(pixels: np.ndarray, lines: np.ndarray,
                   width: int, height: int) -> float:
    """A raszter négy szélső sávjából hány van lefedve (0..1)."""
    if pixels.size == 0:
        return 0.0
    margin_x = width * 0.25
    margin_y = height * 0.25
    covered = 0
    if np.any(pixels <= margin_x):
        covered += 1
    if np.any(pixels >= width - margin_x):
        covered += 1
    if np.any(lines <= margin_y):
        covered += 1
    if np.any(lines >= height - margin_y):
        covered += 1
    return covered / 4.0


def _largest_gap(coords: np.ndarray) -> float:
    """A pontfelhő legnagyobb kontrollpontmentes "lyukának" közelítése.

    A konvex burok befoglaló téglalapját 8x8 cellára osztjuk, és megadjuk a
    legnagyobb összefüggő üres cellablokk átmérőjét.  Ez durva, de gyors és
    determinisztikus becslés.
    """
    pts = np.asarray(coords, dtype=float)
    if pts.shape[0] < 4:
        return float("nan")
    minx, miny = pts.min(axis=0)
    maxx, maxy = pts.max(axis=0)
    w = float(maxx - minx)
    h = float(maxy - miny)
    if w <= 0 or h <= 0:
        return float("nan")
    grid = 8
    occupied = np.zeros((grid, grid), dtype=bool)
    xi = np.clip(((pts[:, 0] - minx) / w * grid).astype(int), 0, grid - 1)
    yi = np.clip(((pts[:, 1] - miny) / h * grid).astype(int), 0, grid - 1)
    occupied[yi, xi] = True

    best = 0
    visited = np.zeros_like(occupied)
    for r in range(grid):
        for c in range(grid):
            if occupied[r, c] or visited[r, c]:
                continue
            stack = [(r, c)]
            visited[r, c] = True
            size = 0
            while stack:
                cr, cc = stack.pop()
                size += 1
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < grid and 0 <= nc < grid:
                        if not occupied[nr, nc] and not visited[nr, nc]:
                            visited[nr, nc] = True
                            stack.append((nr, nc))
            best = max(best, size)
    cell = math.hypot(w / grid, h / grid)
    return float(math.sqrt(max(best, 0)) * cell)


# ---------------------------------------------------------------------------
# Lefedettségi diagnosztika
# ---------------------------------------------------------------------------

def assess_coverage(
    gcps: Sequence[GcpPair],
    rasters: Sequence[RasterInput],
) -> CoverageDiagnostics:
    """A GCP-k mennyiségének és eloszlásának teljes értékelése."""
    diag = CoverageDiagnostics()
    diag.total_points = len(gcps)
    active = [g for g in gcps if g.enabled]
    diag.enabled_points = len(active)
    diag.control_points = len([g for g in active if g.role is GcpRole.CONTROL])
    diag.check_points = len([g for g in active if g.role is GcpRole.CHECK])

    raster_by_id = {r.raster_id: r for r in rasters}
    for r in rasters:
        diag.points_per_raster[r.raster_id] = 0
    for g in active:
        diag.points_per_raster[g.raster_id] = diag.points_per_raster.get(g.raster_id, 0) + 1

    if not active:
        diag.warnings.append("Nincs egyetlen engedélyezett illesztőpont sem.")
        diag.severe = True
        return diag

    eov = np.array([[g.eov_easting, g.eov_northing] for g in active], dtype=float)
    hull = convex_hull(eov.tolist())
    diag.hull_area_m2 = polygon_area(hull)

    nn = nearest_neighbour_distances(eov)
    finite_nn = nn[np.isfinite(nn)]
    if finite_nn.size:
        diag.min_nn_distance_m = float(finite_nn.min())
        diag.median_nn_distance_m = float(np.median(finite_nn))

    diag.largest_gap_m = _largest_gap(eov)

    # Kollinearitás: a pontfelhő fő- és melléktengelyének aránya
    centred = eov - eov.mean(axis=0)
    if centred.shape[0] >= 3:
        singular = np.linalg.svd(centred, compute_uv=False)
        if singular[0] > 0:
            diag.collinearity = float(1.0 - singular[-1] / singular[0])
        else:
            diag.collinearity = 1.0

    # Klaszterezettség: a legközelebbi szomszéd távolságok relatív szórása
    if finite_nn.size >= 3 and float(np.mean(finite_nn)) > 0:
        diag.clustering_index = float(np.std(finite_nn) / np.mean(finite_nn))

    conds: List[float] = []
    for rid, raster in raster_by_id.items():
        pts = [g for g in active if g.raster_id == rid]
        if not pts:
            diag.warnings.append(
                "A(z) „{0}” raszterhez egyetlen aktív pont sem tartozik.".format(
                    raster.name
                )
            )
            diag.edge_coverage_ratio_per_raster[rid] = 0.0
            diag.hull_area_ratio_per_raster[rid] = 0.0
            continue
        px = np.array([g.pixel for g in pts], dtype=float)
        ln = np.array([g.line for g in pts], dtype=float)
        hull_px = convex_hull(np.column_stack([px, ln]).tolist())
        area_px = polygon_area(hull_px)
        ratio = area_px / raster.pixel_area if raster.pixel_area > 0 else 0.0
        diag.hull_area_ratio_per_raster[rid] = float(ratio)
        diag.edge_coverage_ratio_per_raster[rid] = _edge_coverage(
            px, ln, raster.width, raster.height
        )
        if px.size >= 3:
            conds.append(condition_number(px, ln))
        if len(pts) < MIN_POINTS_RECOMMENDED:
            diag.warnings.append(
                "A(z) „{0}” raszteren csak {1} aktív pont van "
                "(ajánlott legalább {2}).".format(
                    raster.name, len(pts), MIN_POINTS_RECOMMENDED
                )
            )
        if ratio < 0.15:
            diag.warnings.append(
                "A(z) „{0}” raszteren a pontok a képfelület mindössze "
                "{1:.0%}-át fogják közre.".format(raster.name, ratio)
            )
        if diag.edge_coverage_ratio_per_raster[rid] < 0.75:
            diag.warnings.append(
                "A(z) „{0}” raszter szélei hiányosan lefedettek.".format(raster.name)
            )
    if conds:
        diag.condition_number = float(max(conds))

    # Globális figyelmeztetések
    if diag.enabled_points < MIN_POINTS_ABSOLUTE:
        diag.warnings.append(
            "Túl kevés aktív pont ({0}); az elemzés nem futtatható.".format(
                diag.enabled_points
            )
        )
        diag.severe = True
    elif diag.enabled_points < MIN_POINTS_RECOMMENDED:
        diag.warnings.append(
            "Kevés aktív pont ({0}); a vetületfelismerés eredménye "
            "megbízhatatlan lesz. Ajánlott legalább {1}, jellemzően 20–50.".format(
                diag.enabled_points, MIN_POINTS_RECOMMENDED
            )
        )
        diag.severe = True
    elif diag.enabled_points < GOOD_POINTS_RECOMMENDED:
        diag.warnings.append(
            "A pontok száma ({0}) az ajánlott 20–50 alatt van.".format(
                diag.enabled_points
            )
        )

    if np.isfinite(diag.collinearity) and diag.collinearity > 0.97:
        diag.warnings.append(
            "A pontok közel kollineárisak (kollinearitási mutató: "
            "{0:.3f}); a forgatás és a méretarány rosszul határozható meg.".format(
                diag.collinearity
            )
        )
        diag.severe = True

    if np.isfinite(diag.condition_number) and diag.condition_number > 1e4:
        diag.warnings.append(
            "A koordinátamátrix kondíciószáma nagyon nagy "
            "({0:.3g}); numerikusan instabil illesztés.".format(diag.condition_number)
        )

    if np.isfinite(diag.clustering_index) and diag.clustering_index > 1.2:
        diag.warnings.append(
            "A pontok erősen csomósodnak: sok az egymáshoz nagyon közeli pont, "
            "miközben nagy területek fedetlenek."
        )

    if finite_nn.size and diag.min_nn_distance_m < 1.0:
        diag.warnings.append(
            "Legalább két pont EOV-ban 1 méternél közelebb van egymáshoz; "
            "ellenőrizze, nem duplikált pontról van-e szó."
        )

    if np.isfinite(diag.largest_gap_m) and diag.hull_area_m2 > 0:
        span = math.sqrt(diag.hull_area_m2)
        if diag.largest_gap_m > 0.5 * span:
            diag.warnings.append(
                "Nagy kontrollpontmentes terület található a pontfelhő "
                "belsejében (~{0:.0f} m).".format(diag.largest_gap_m)
            )

    if len(raster_by_id) > 1:
        counts = [c for c in diag.points_per_raster.values() if c > 0]
        if counts and max(counts) > 5 * (sum(counts) - max(counts) + 1):
            diag.warnings.append(
                "Egyetlen raszter dominálja a pontkészletet; érdemes "
                "raszterenként azonos súlyozást választani."
            )
    return diag


# ---------------------------------------------------------------------------
# Előfeltételek
# ---------------------------------------------------------------------------

def check_run_preconditions(
    rasters: Sequence[RasterInput],
    gcps: Sequence[GcpPair],
    enabled_candidate_ids: Iterable[str],
    output_dir: Optional[str],
    model: FitModel = FitModel.SIMILARITY,
) -> List[str]:
    """A „Futtatás” gomb engedélyezésének feltételei.

    Üres lista = minden feltétel teljesül.
    """
    problems: List[str] = []
    if not rasters:
        problems.append("Nincs betöltve raszter.")
    active = [g for g in gcps if g.enabled]
    if len(active) < max(MIN_POINTS_ABSOLUTE, model.min_points + 1):
        problems.append(
            "Túl kevés aktív illesztőpont ({0}).".format(len(active))
        )
    raster_ids = {r.raster_id for r in rasters}
    orphan = {g.raster_id for g in active} - raster_ids
    if orphan:
        problems.append(
            "Ismeretlen raszterre hivatkozó pontok: {0}".format(", ".join(sorted(orphan)))
        )
    for rid in raster_ids:
        n = len([g for g in active if g.raster_id == rid])
        if 0 < n < model.min_points:
            problems.append(
                "A(z) {0} raszterhez kevesebb pont tartozik, mint amennyit a "
                "{1} modell igényel.".format(rid, model.label_hu)
            )
    for g in active:
        if not (400000.0 <= g.eov_easting <= 950000.0):
            problems.append(
                "A(z) {0} pont EOV keleti koordinátája ({1:.1f}) az EOV "
                "értelmezési tartományán kívül esik.".format(g.gcp_id, g.eov_easting)
            )
            break
    for g in active:
        if not (30000.0 <= g.eov_northing <= 400000.0):
            problems.append(
                "A(z) {0} pont EOV északi koordinátája ({1:.1f}) az EOV "
                "értelmezési tartományán kívül esik.".format(g.gcp_id, g.eov_northing)
            )
            break
    if not list(enabled_candidate_ids):
        problems.append("Nincs engedélyezett vetületi jelölt.")
    if output_dir is not None:
        import os
        if not output_dir:
            problems.append("Nincs megadva kimeneti mappa.")
        elif not os.path.isdir(output_dir):
            problems.append("A kimeneti mappa nem létezik: {0}".format(output_dir))
        elif not os.access(output_dir, os.W_OK):
            problems.append("A kimeneti mappa nem írható: {0}".format(output_dir))
    return problems


def check_export_preconditions(
    selected_candidate_id: Optional[str],
    candidate_definition_valid: bool,
    transform_available: bool,
    confidence_ok: bool,
    verified: bool,
    approved_unverified: bool,
) -> List[str]:
    """A „Georeferálás és EOV-export” gomb engedélyezésének feltételei."""
    problems: List[str] = []
    if not selected_candidate_id:
        problems.append("Nincs kiválasztott vetületi jelölt.")
    if not candidate_definition_valid:
        problems.append("A kiválasztott jelölt CRS-definíciója érvénytelen vagy hiányzik.")
    if not transform_available:
        problems.append(
            "Nincs működő koordinátaművelet a kiválasztott történeti CRS és az "
            "EPSG:23700 között."
        )
    if not confidence_ok:
        problems.append(
            "A bizonyossági szabály nem engedélyezi az exportot; kézi "
            "felülbírálás szükséges."
        )
    if not verified and not approved_unverified:
        problems.append(
            "A jelölt CRS-definíciója nem ellenőrzött; kifejezett felhasználói "
            "jóváhagyás szükséges."
        )
    return problems
