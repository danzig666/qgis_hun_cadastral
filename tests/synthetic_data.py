"""Szintetikus tesztadat-generátor.

A generátor ismert vetületből, ismert raszter-transzformációból és ismert
zajmodellből állít elő GCP-készleteket, amelyekkel a vetületfelismerés
ellenőrizhető.  Nem igényel QGIS-t.

Használat parancssorból::

    python -m hungarian_cadastral_crs_detector.tests.synthetic_data \
        --candidate stg_budapest --points 40 --out gcps.csv
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG_PARENT = os.path.dirname(os.path.dirname(_HERE))
if _PKG_PARENT not in sys.path:  # pragma: no cover - importálási kényelem
    sys.path.insert(0, _PKG_PARENT)

from hungarian_cadastral_crs_detector.core.coordinate_ops import (  # noqa: E402
    build_transform,
)
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog  # noqa: E402
from hungarian_cadastral_crs_detector.core.models import (  # noqa: E402
    GcpPair,
    GcpRole,
    RasterInput,
)

__all__ = [
    "SyntheticScenario",
    "make_eov_grid",
    "make_scenario",
    "write_gcp_csv",
]

# Egy jellemző alföldi település közepe EOV-ban
DEFAULT_CENTRE = (700000.0, 190000.0)


@dataclass
class SyntheticScenario:
    """Egy generált tesztforgatókönyv."""

    rasters: List[RasterInput]
    gcps: List[GcpPair]
    true_candidate_id: str
    truth: Dict[str, object]


def make_eov_grid(
    n_points: int,
    centre: Tuple[float, float] = DEFAULT_CENTRE,
    extent_m: float = 4000.0,
    seed: int = 12345,
    jitter: float = 0.35,
) -> Tuple[np.ndarray, np.ndarray]:
    """Kváziszabályos, enyhén véletlenített EOV-pontháló."""
    rng = np.random.default_rng(seed)
    side = int(math.ceil(math.sqrt(max(1, n_points))))
    xs = np.linspace(-extent_m / 2.0, extent_m / 2.0, side)
    ys = np.linspace(-extent_m / 2.0, extent_m / 2.0, side)
    gx, gy = np.meshgrid(xs, ys)
    pts = np.column_stack([gx.ravel(), gy.ravel()])[:n_points]
    step = extent_m / max(1, side - 1)
    pts = pts + rng.uniform(-jitter, jitter, size=pts.shape) * step
    return pts[:, 0] + centre[0], pts[:, 1] + centre[1]


def _apply_inverse_similarity(
    x: np.ndarray,
    y: np.ndarray,
    scale_m_per_px: float,
    rotation_deg: float,
    origin: Tuple[float, float],
    anisotropy: float = 1.0,
    shear: float = 0.0,
) -> Tuple[np.ndarray, np.ndarray]:
    """Vetületi koordinátákból pixel/sor koordináták.

    A képi sortengely lefelé növekszik, ezért a leképezés determinánsa
    negatív.
    """
    theta = math.radians(rotation_deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    # pixel -> vetület mátrix
    sx = scale_m_per_px * math.sqrt(anisotropy)
    sy = scale_m_per_px / math.sqrt(anisotropy)
    a = np.array(
        [
            [sx * cos_t, sx * shear * cos_t - sy * sin_t],
            [sx * sin_t, sx * shear * sin_t + sy * cos_t],
        ]
    )
    # w = -line irányban dolgozunk, ezért a második oszlopot negáljuk
    a = a @ np.array([[1.0, 0.0], [0.0, -1.0]])
    inv = np.linalg.inv(a)
    dx = x - origin[0]
    dy = y - origin[1]
    u = inv[0, 0] * dx + inv[0, 1] * dy
    v = inv[1, 0] * dx + inv[1, 1] * dy
    return u, v


def make_scenario(
    candidate_id: str = "stg_budapest",
    n_points: int = 40,
    n_rasters: int = 1,
    extent_m: float = 4000.0,
    centre: Tuple[float, float] = DEFAULT_CENTRE,
    scale_m_per_px: float = 0.6,
    rotation_deg: float = 3.0,
    noise_m: float = 0.35,
    anisotropy: float = 1.0,
    shear: float = 0.0,
    n_outliers: int = 0,
    outlier_m: float = 25.0,
    paper_distortion_m: float = 0.0,
    mirrored: bool = False,
    seed: int = 20240101,
    catalog: Optional[CrsCatalog] = None,
) -> SyntheticScenario:
    """Teljes forgatókönyv előállítása.

    A pontokat EOV-ban generáljuk, átszámítjuk a valódi történeti vetületbe,
    ott alkalmazzuk az ismert raszter-transzformációt, majd a képi
    koordinátákra ültetjük a zajt és a hibákat.
    """
    catalog = catalog or CrsCatalog.load()
    candidate = catalog.get(candidate_id)
    if candidate is None:
        raise ValueError("Ismeretlen jelölt: {0}".format(candidate_id))
    transform = build_transform(candidate)

    rng = np.random.default_rng(seed)
    rasters: List[RasterInput] = []
    gcps: List[GcpPair] = []
    truth: Dict[str, object] = {
        "candidate_id": candidate_id,
        "scale_m_per_px": scale_m_per_px,
        "rotation_deg": rotation_deg,
        "anisotropy": anisotropy,
        "shear": shear,
        "noise_m": noise_m,
        "rasters": {},
    }

    per_raster = max(4, n_points // max(1, n_rasters))
    counter = 0
    for r_index in range(n_rasters):
        offset_x = (r_index % 2) * extent_m * 1.05
        offset_y = (r_index // 2) * extent_m * 1.05
        e, n = make_eov_grid(
            per_raster,
            centre=(centre[0] + offset_x, centre[1] + offset_y),
            extent_m=extent_m,
            seed=seed + 977 * r_index,
        )
        tx, ty, invalid = transform.eov_to_target(e, n)
        if np.any(invalid):
            raise RuntimeError("A szintetikus pontok transzformációja meghiúsult.")
        origin = (float(tx.mean()), float(ty.mean()))
        rot = rotation_deg + 1.7 * r_index
        u, v = _apply_inverse_similarity(
            tx, ty, scale_m_per_px, rot, origin, anisotropy, shear
        )
        if mirrored:
            u = -u
        # nullpont eltolás, hogy pozitív pixelkoordináták legyenek
        u = u - u.min() + 50.0
        v = v - v.min() + 50.0
        width = int(u.max() + 50.0)
        height = int(v.max() + 50.0)

        if paper_distortion_m > 0:
            un = (u - u.mean()) / max(1.0, np.ptp(u))
            vn = (v - v.mean()) / max(1.0, np.ptp(v))
            bulge = paper_distortion_m / max(scale_m_per_px, 1e-6)
            u = u + bulge * (un ** 2 - 0.25)
            v = v + bulge * (vn ** 2 - 0.25)

        u = u + rng.normal(0.0, noise_m / max(scale_m_per_px, 1e-9), size=u.shape)
        v = v + rng.normal(0.0, noise_m / max(scale_m_per_px, 1e-9), size=v.shape)

        outlier_idx = set()
        if n_outliers > 0:
            k = min(n_outliers, max(0, u.size - 4))
            if k > 0:
                picked = rng.choice(u.size, size=k, replace=False)
                for i in picked:
                    angle = rng.uniform(0, 2 * math.pi)
                    magnitude = outlier_m / max(scale_m_per_px, 1e-9)
                    u[i] += magnitude * math.cos(angle)
                    v[i] += magnitude * math.sin(angle)
                    outlier_idx.add(int(i))

        raster_id = "raster{0}".format(r_index + 1)
        rasters.append(
            RasterInput(
                raster_id=raster_id,
                path="<szintetikus>/{0}.tif".format(raster_id),
                width=max(width, 10),
                height=max(height, 10),
                display_name="Szintetikus szelvény {0}".format(r_index + 1),
                band_count=1,
            )
        )
        truth["rasters"][raster_id] = {  # type: ignore[index]
            "rotation_deg": rot,
            "origin_target": origin,
            "outlier_indices": sorted(outlier_idx),
        }
        for i in range(u.size):
            counter += 1
            gcps.append(
                GcpPair(
                    gcp_id="P{0}".format(counter),
                    raster_id=raster_id,
                    pixel=float(u[i]),
                    line=float(v[i]),
                    eov_easting=float(e[i]),
                    eov_northing=float(n[i]),
                    role=GcpRole.CONTROL,
                    user_weight=1.0,
                    name="szintetikus {0}".format(counter),
                    note="outlier" if i in outlier_idx else "",
                )
            )
    return SyntheticScenario(
        rasters=rasters, gcps=gcps, true_candidate_id=candidate_id, truth=truth
    )


def write_gcp_csv(scenario: SyntheticScenario, path: str) -> str:
    """A generált pontok kiírása a plugin saját CSV-formátumában."""
    from hungarian_cadastral_crs_detector.core.project_io import write_gcp_csv as _w

    return _w(scenario.gcps, path)


def _main(argv: Optional[Sequence[str]] = None) -> int:  # pragma: no cover - CLI
    parser = argparse.ArgumentParser(
        description="Szintetikus illesztőpont-készlet generálása."
    )
    parser.add_argument("--candidate", default="stg_budapest")
    parser.add_argument("--points", type=int, default=40)
    parser.add_argument("--rasters", type=int, default=1)
    parser.add_argument("--extent", type=float, default=4000.0)
    parser.add_argument("--noise", type=float, default=0.35)
    parser.add_argument("--outliers", type=int, default=0)
    parser.add_argument("--seed", type=int, default=20240101)
    parser.add_argument("--out", default="szintetikus_gcp.csv")
    args = parser.parse_args(argv)
    scenario = make_scenario(
        candidate_id=args.candidate,
        n_points=args.points,
        n_rasters=args.rasters,
        extent_m=args.extent,
        noise_m=args.noise,
        n_outliers=args.outliers,
        seed=args.seed,
    )
    path = write_gcp_csv(scenario, args.out)
    print("Kiírva: {0} ({1} pont)".format(path, len(scenario.gcps)))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
