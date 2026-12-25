"""Projekt- és illesztőpont-be/kimenet.

Támogatott formátumok:

*   a plugin saját JSON projektformátuma (dokumentált sémával);
*   saját CSV-formátum;
*   egyszerű TSV;
*   QGIS Georeferencer ``.points`` fájl;
*   GeoPackage pont- vagy táblaréteg (GDAL/OGR szükséges);
*   korábbi elemzés JSON-jelentése (a pontok visszaolvasásához).

A JSON projekt sémája
---------------------
::

    {
      "schema": "hccd-project/1",
      "plugin_version": "1.0.0",
      "project_name": "...",
      "created_at": "ISO-8601",
      "gcp_reference_crs": "EPSG:23700",
      "rasters": [ RasterInput ],
      "gcps":    [ GcpPair ],
      "settings": AnalysisSettings,
      "export_settings": ExportSettings,
      "enabled_candidates": ["id", ...],
      "catalog_path": "...",
      "custom_candidates":  [ CrsCandidate ],   # a katalógusfájlhoz képest
                                                # új vagy módosított jelöltek
      "catalog_candidates": [ CrsCandidate ],   # saját katalógusfájl jelöltjei;
                                                # csak a fájl hiányában kellenek
      "selected_candidate_id": "id" | null,
      "manual_override": bool
    }
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import os
import shutil
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .models import (
    AnalysisSettings,
    CrsCandidate,
    EOV_AUTHID,
    ExportSettings,
    GcpPair,
    GcpRole,
    MapContext,
    PLUGIN_VERSION,
    PROJECT_SCHEMA_VERSION,
    RasterInput,
    new_id,
    sequential_gcp_id,
)

__all__ = [
    "ProjectIOError",
    "Project",
    "migrate_project_dict",
    "backup_path_for",
    "write_gcp_csv",
    "read_gcp_csv",
    "read_gcp_tsv",
    "read_qgis_points_file",
    "read_gcp_geopackage",
    "import_gcps",
    "atomic_write_text",
]

CSV_HEADER = [
    "gcp_id",
    "raster_id",
    "pixel",
    "line",
    "eov_easting",
    "eov_northing",
    "enabled",
    "role",
    "user_weight",
    "name",
    "note",
]


class ProjectIOError(RuntimeError):
    """Be- vagy kimeneti hiba."""


def atomic_write_text(path: str, text: str, encoding: str = "utf-8") -> str:
    """Atomi fájlírás ideiglenes fájlon keresztül."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, ".{0}.tmp".format(os.path.basename(path)))
    try:
        with open(tmp, "w", encoding=encoding, newline="") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


# ---------------------------------------------------------------------------
# Sémamigráció
# ---------------------------------------------------------------------------

def backup_path_for(path: str) -> str:
    """A projektfájl biztonsági másolatának útvonala."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    root, extension = os.path.splitext(path)
    return "{0}.backup_{1}{2}".format(root, stamp, extension)


def migrate_project_dict(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Régi projektfájl felhozatala az aktuális sémára.

    Amit a migráció **elvégez**:

    *   a séma 1. verziójában használt jelöltazonosítókat átnevezi
        (``budapest_stereo_500k`` -> ``stg_budapest`` stb.);
    *   beállítja a hiányzó ``schema_version`` értéket.

    Amit a migráció szándékosan **nem** tesz meg:

    *   nem értelmezi újra a korábbi elemzési eredményeket;
    *   nem dönt automatikusan STG vagy BÖV mellett olyan azonosítónál,
        amelyből ez nem állapítható meg – ilyenkor figyelmeztetést ad.
    """
    from .crs_catalog import migrate_candidate_id

    warnings: List[str] = []
    version = int(data.get("schema_version", 1) or 1)
    migrated = dict(data)
    if version >= PROJECT_SCHEMA_VERSION:
        return migrated, warnings

    def convert(candidate_id: Optional[str]) -> Optional[str]:
        if not candidate_id:
            return candidate_id
        new_value, warning = migrate_candidate_id(str(candidate_id))
        if warning:
            warnings.append(warning)
        elif new_value != candidate_id:
            warnings.append(
                "A(z) „{0}” jelöltazonosító átnevezve erre: „{1}”.".format(
                    candidate_id, new_value
                )
            )
        return new_value

    enabled = migrated.get("enabled_candidates") or []
    if enabled:
        migrated["enabled_candidates"] = [convert(cid) for cid in enabled]
    if migrated.get("selected_candidate_id"):
        migrated["selected_candidate_id"] = convert(migrated["selected_candidate_id"])
    migrated["schema_version"] = PROJECT_SCHEMA_VERSION
    migrated["schema"] = "hccd-project/{0}".format(PROJECT_SCHEMA_VERSION)
    warnings.insert(
        0,
        "A projekt a séma {0}. verziójáról a {1}. verzióra migrálva. A korábbi "
        "elemzési eredményeket a plugin nem értelmezi újra – futtassa le újra "
        "az elemzést.".format(version, PROJECT_SCHEMA_VERSION),
    )
    return migrated, warnings


# ---------------------------------------------------------------------------
# Saját jelöltek
# ---------------------------------------------------------------------------

def split_catalog_changes(
    catalog: Any,
) -> Tuple[List[CrsCandidate], List[CrsCandidate]]:
    """A katalógusnak a projektben is tárolandó jelöltjei.

    Az első lista a katalógusfájlhoz képest új vagy módosított jelölteké, a
    második a saját katalógusfájlból származóké (amelyek a beépített
    katalógusban nincsenek meg ugyanígy).
    """
    from .crs_catalog import CatalogError, CrsCatalog, default_catalog_path

    def entries(path: str) -> Dict[str, Dict[str, Any]]:
        try:
            return {c.candidate_id: c.to_dict() for c in CrsCatalog.load(path)}
        except CatalogError:
            return {}

    builtin = entries(default_catalog_path())
    stored = entries(catalog.source_path) if catalog.source_path else builtin
    custom: List[CrsCandidate] = []
    external: List[CrsCandidate] = []
    for candidate in catalog:
        data = candidate.to_dict()
        if data == builtin.get(candidate.candidate_id) and (
            data == stored.get(candidate.candidate_id) or not stored
        ):
            continue
        if data == stored.get(candidate.candidate_id):
            external.append(candidate)
        else:
            custom.append(candidate)
    return custom, external


def _read_candidates(items: Any, problems: List[str]) -> List[CrsCandidate]:
    candidates: List[CrsCandidate] = []
    for item in items or []:
        try:
            candidates.append(CrsCandidate.from_dict(item))
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            problems.append(
                "A projekt egyik saját jelöltje hibás, ezért kimaradt: "
                "{0!r}".format(exc)
            )
    return candidates


# ---------------------------------------------------------------------------
# Projekt
# ---------------------------------------------------------------------------

@dataclass
class Project:
    """A plugin munkafájlja."""

    project_name: str = ""
    rasters: List[RasterInput] = field(default_factory=list)
    gcps: List[GcpPair] = field(default_factory=list)
    settings: AnalysisSettings = field(default_factory=AnalysisSettings)
    export_settings: ExportSettings = field(default_factory=ExportSettings)
    enabled_candidates: List[str] = field(default_factory=list)
    catalog_path: str = ""
    selected_candidate_id: Optional[str] = None
    manual_override: bool = False
    created_at: str = ""
    map_context: MapContext = field(default_factory=MapContext)
    migration_warnings: List[str] = field(default_factory=list)
    custom_candidates: List[CrsCandidate] = field(default_factory=list)
    catalog_candidates: List[CrsCandidate] = field(default_factory=list)
    load_warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": "hccd-project/{0}".format(PROJECT_SCHEMA_VERSION),
            "schema_version": PROJECT_SCHEMA_VERSION,
            "plugin_version": PLUGIN_VERSION,
            "project_name": self.project_name,
            "created_at": self.created_at
            or datetime.datetime.now().isoformat(timespec="seconds"),
            "gcp_reference_crs": EOV_AUTHID,
            "map_context": self.map_context.to_dict(),
            "rasters": [r.to_dict() for r in self.rasters],
            "gcps": [g.to_dict() for g in self.gcps],
            "settings": self.settings.to_dict(),
            "export_settings": self.export_settings.to_dict(),
            "enabled_candidates": list(self.enabled_candidates),
            "catalog_path": self.catalog_path,
            "custom_candidates": [c.to_dict() for c in self.custom_candidates],
            "catalog_candidates": [c.to_dict() for c in self.catalog_candidates],
            "selected_candidate_id": self.selected_candidate_id,
            "manual_override": self.manual_override,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "Project":
        if not isinstance(data, dict):
            raise ProjectIOError("A projektfájl gyökéreleme nem objektum.")
        schema = str(data.get("schema", ""))
        if schema and not schema.startswith("hccd-project/"):
            raise ProjectIOError(
                "Ismeretlen projektséma: {0}".format(schema)
            )
        data, warnings = migrate_project_dict(data)
        project = Project(
            project_name=str(data.get("project_name", "")),
            rasters=[RasterInput.from_dict(d) for d in data.get("rasters", [])],
            gcps=[GcpPair.from_dict(d) for d in data.get("gcps", [])],
            settings=AnalysisSettings.from_dict(data.get("settings", {})),
            export_settings=ExportSettings.from_dict(data.get("export_settings", {})),
            enabled_candidates=list(data.get("enabled_candidates", [])),
            catalog_path=str(data.get("catalog_path", "")),
            selected_candidate_id=data.get("selected_candidate_id"),
            manual_override=bool(data.get("manual_override", False)),
            created_at=str(data.get("created_at", "")),
            map_context=MapContext.from_dict(data.get("map_context")),
        )
        project.migration_warnings = warnings
        project.custom_candidates = _read_candidates(
            data.get("custom_candidates"), project.load_warnings
        )
        project.catalog_candidates = _read_candidates(
            data.get("catalog_candidates"), project.load_warnings
        )
        return project

    def save(self, path: str, make_backup: bool = True) -> str:
        """Mentés; meglévő fájlnál előbb biztonsági másolatot készít."""
        if make_backup and os.path.isfile(path):
            try:
                shutil.copy2(path, backup_path_for(path))
            except OSError as exc:  # pragma: no cover - jogosultsági hiba
                raise ProjectIOError(
                    "A biztonsági másolat nem készíthető el: {0}".format(exc)
                ) from exc
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        try:
            return atomic_write_text(path, text)
        except OSError as exc:
            raise ProjectIOError(
                "A projekt nem menthető ide: {0} ({1}). Válasszon írható "
                "mappát vagy másik fájlnevet.".format(path, exc.strerror or exc)
            ) from exc

    @staticmethod
    def load(path: str) -> "Project":
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ProjectIOError(
                "A projektfájl nem olvasható ({0}): {1}".format(path, exc)
            ) from exc
        try:
            return Project.from_dict(data)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProjectIOError(
                "A projektfájl hibás vagy hiányos ({0}): {1!r}".format(path, exc)
            ) from exc


# ---------------------------------------------------------------------------
# CSV / TSV
# ---------------------------------------------------------------------------

def write_gcp_csv(gcps: Sequence[GcpPair], path: str) -> str:
    """A plugin saját CSV-formátuma (UTF-8, pontosvesszős fejléccel)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for g in gcps:
        writer.writerow(
            [
                g.gcp_id,
                g.raster_id,
                "{0:.6f}".format(g.pixel),
                "{0:.6f}".format(g.line),
                "{0:.4f}".format(g.eov_easting),
                "{0:.4f}".format(g.eov_northing),
                "1" if g.enabled else "0",
                g.role.value,
                "{0:.6g}".format(g.user_weight),
                g.name,
                g.note,
            ]
        )
    return atomic_write_text(path, buffer.getvalue())


def _sniff_delimiter(sample: str, default: str = ";") -> str:
    for delimiter in (";", "\t", ",", "|"):
        if delimiter in sample.splitlines()[0] if sample.splitlines() else False:
            return delimiter
    return default


def _to_float(value: Any) -> float:
    text = str(value).strip().replace(" ", "")
    if not text:
        raise ValueError("üres szám")
    # magyar tizedesvessző elfogadása, ha nincs pont a szövegben
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    return float(text)


_ALIASES: Dict[str, Tuple[str, ...]] = {
    "gcp_id": ("gcp_id", "id", "pont", "pontazonosito", "point_id", "name_id"),
    "raster_id": ("raster_id", "raster", "sourcefile", "source", "szelveny", "file"),
    "pixel": ("pixel", "col", "column", "oszlop", "mapx_pixel", "sourcex", "x_pixel"),
    "line": ("line", "row", "sor", "sourcey", "y_line"),
    "eov_easting": (
        "eov_easting", "easting", "east", "eov_y", "y_eov", "mapx", "x", "kelet",
    ),
    "eov_northing": (
        "eov_northing", "northing", "north", "eov_x", "x_eov", "mapy", "y", "eszak",
    ),
    "enabled": ("enabled", "aktiv", "active", "use", "include"),
    "role": ("role", "szerep", "type"),
    "user_weight": ("user_weight", "weight", "suly", "sulyozas"),
    "name": ("name", "nev", "label", "pontnev"),
    "note": ("note", "megjegyzes", "comment", "remark"),
}


def _normalise_header(header: Sequence[str]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    cleaned = [
        str(h).strip().lower().replace("-", "_").replace(" ", "_").lstrip("﻿")
        for h in header
    ]
    for field_name, aliases in _ALIASES.items():
        for alias in aliases:
            if alias in cleaned:
                mapping[field_name] = cleaned.index(alias)
                break
    return mapping


def _rows_to_gcps(
    rows: Iterable[Sequence[str]],
    mapping: Dict[str, int],
    default_raster_id: str,
    existing_ids: Optional[List[str]] = None,
) -> Tuple[List[GcpPair], List[str]]:
    gcps: List[GcpPair] = []
    problems: List[str] = []
    used_ids = list(existing_ids or [])
    for line_no, row in enumerate(rows, start=2):
        if not row or all(not str(v).strip() for v in row):
            continue
        try:
            pixel = _to_float(row[mapping["pixel"]])
            line = _to_float(row[mapping["line"]])
            east = _to_float(row[mapping["eov_easting"]])
            north = _to_float(row[mapping["eov_northing"]])
        except (KeyError, IndexError, ValueError) as exc:
            problems.append("{0}. sor: {1}".format(line_no, exc))
            continue
        gcp_id = ""
        if "gcp_id" in mapping and mapping["gcp_id"] < len(row):
            gcp_id = str(row[mapping["gcp_id"]]).strip()
        if not gcp_id:
            gcp_id = sequential_gcp_id(used_ids)
        used_ids.append(gcp_id)
        raster_id = default_raster_id
        if "raster_id" in mapping and mapping["raster_id"] < len(row):
            value = str(row[mapping["raster_id"]]).strip()
            if value:
                raster_id = value
        enabled = True
        if "enabled" in mapping and mapping["enabled"] < len(row):
            enabled = str(row[mapping["enabled"]]).strip().lower() not in (
                "0", "false", "nem", "no", "n", "",
            )
        role = GcpRole.CONTROL
        if "role" in mapping and mapping["role"] < len(row):
            value = str(row[mapping["role"]]).strip().lower()
            if value in ("check", "ellenorzo", "ellenőrző", "ellenorzopont"):
                role = GcpRole.CHECK
        weight = 1.0
        if "user_weight" in mapping and mapping["user_weight"] < len(row):
            try:
                weight = _to_float(row[mapping["user_weight"]])
            except ValueError:
                weight = 1.0
        name = ""
        if "name" in mapping and mapping["name"] < len(row):
            name = str(row[mapping["name"]]).strip()
        note = ""
        if "note" in mapping and mapping["note"] < len(row):
            note = str(row[mapping["note"]]).strip()
        try:
            gcps.append(
                GcpPair(
                    gcp_id=gcp_id, raster_id=raster_id, pixel=pixel, line=line,
                    eov_easting=east, eov_northing=north, enabled=enabled,
                    role=role, user_weight=max(weight, 1e-9), name=name, note=note,
                )
            )
        except ValueError as exc:
            problems.append("{0}. sor: {1}".format(line_no, exc))
    return gcps, problems


def read_gcp_csv(
    path: str, default_raster_id: str = "raster1", delimiter: Optional[str] = None
) -> Tuple[List[GcpPair], List[str]]:
    """CSV beolvasása; visszatér a pontokkal és a hibaüzenetekkel."""
    try:
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as handle:
                content = handle.read()
        except UnicodeDecodeError:
            # a magyar Excel a CSV-t Windows-1250 kódolással menti
            with open(path, "r", encoding="cp1250", errors="replace", newline="") as handle:
                content = handle.read()
    except OSError as exc:
        raise ProjectIOError("A fájl nem olvasható: {0}".format(exc)) from exc
    if not content.strip():
        return [], ["A fájl üres."]
    delim = delimiter or _sniff_delimiter(content)
    reader = csv.reader(io.StringIO(content), delimiter=delim)
    rows = list(reader)
    if not rows:
        return [], ["A fájl üres."]
    mapping = _normalise_header(rows[0])
    required = ("pixel", "line", "eov_easting", "eov_northing")
    missing = [r for r in required if r not in mapping]
    if missing:
        return [], [
            "Hiányzó oszlopok: {0}. Elvárt fejléc (bármely alias): {1}".format(
                ", ".join(missing), ", ".join(CSV_HEADER)
            )
        ]
    return _rows_to_gcps(rows[1:], mapping, default_raster_id)


def read_gcp_tsv(
    path: str, default_raster_id: str = "raster1"
) -> Tuple[List[GcpPair], List[str]]:
    return read_gcp_csv(path, default_raster_id, delimiter="\t")


def read_qgis_points_file(
    path: str, default_raster_id: str = "raster1"
) -> Tuple[List[GcpPair], List[str]]:
    """QGIS Georeferencer ``.points`` fájl beolvasása.

    A formátum fejléce jellemzően::

        mapX,mapY,pixelX,pixelY,enable[,dX,dY,residual]

    Az újabb QGIS-verziók a ``pixelX``/``pixelY`` helyett ``sourceX``/
    ``sourceY`` oszlopnevet írnak.  A ``pixelY`` a QGIS-ben **negatív**
    sorindex, ezért az abszolút értékét vesszük.  A ``mapX``/``mapY`` a
    georeferálás célrendszerében értendő; a plugin ezeket EOV-koordinátaként
    veszi át, ezért a beolvasás előtt győződjön meg róla, hogy a fájl EOV-ban készült.
    """
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            lines = [ln for ln in handle.read().splitlines() if ln.strip()]
    except OSError as exc:
        raise ProjectIOError("A fájl nem olvasható: {0}".format(exc)) from exc
    if not lines:
        return [], ["A fájl üres."]
    start = 0
    if lines[0].startswith("#"):
        start = 1
    if start >= len(lines):
        return [], ["A fájl csak fejlécet tartalmaz."]
    reader = csv.reader(io.StringIO("\n".join(lines[start:])))
    rows = list(reader)
    header = [h.strip().lower() for h in rows[0]]
    try:
        i_mapx = header.index("mapx")
        i_mapy = header.index("mapy")
        i_px = header.index("pixelx" if "pixelx" in header else "sourcex")
        i_py = header.index("pixely" if "pixely" in header else "sourcey")
    except ValueError:
        return [], [
            "Nem QGIS Georeferencer .points fájl (hiányzó mapX/mapY/pixelX/pixelY)."
        ]
    i_enable = header.index("enable") if "enable" in header else None
    gcps: List[GcpPair] = []
    problems: List[str] = []
    used: List[str] = []
    for line_no, row in enumerate(rows[1:], start=start + 2):
        if len(row) <= max(i_mapx, i_mapy, i_px, i_py):
            continue
        try:
            east = _to_float(row[i_mapx])
            north = _to_float(row[i_mapy])
            pixel = _to_float(row[i_px])
            line = abs(_to_float(row[i_py]))
        except ValueError as exc:
            problems.append("{0}. sor: {1}".format(line_no, exc))
            continue
        enabled = True
        if i_enable is not None and i_enable < len(row):
            enabled = str(row[i_enable]).strip() not in ("0", "false", "")
        gcp_id = sequential_gcp_id(used)
        used.append(gcp_id)
        gcps.append(
            GcpPair(
                gcp_id=gcp_id, raster_id=default_raster_id, pixel=pixel, line=line,
                eov_easting=east, eov_northing=north, enabled=enabled,
                note="QGIS Georeferencer .points",
            )
        )
    return gcps, problems


def read_gcp_geopackage(
    path: str,
    layer_name: Optional[str] = None,
    default_raster_id: str = "raster1",
) -> Tuple[List[GcpPair], List[str]]:
    """GeoPackage pont- vagy táblaréteg beolvasása (GDAL/OGR szükséges).

    Pontréteg esetén a geometria X/Y koordinátáját használjuk EOV-ként (a
    réteg CRS-ének EOV-nak kell lennie), és a ``pixel``/``line`` mezőket az
    attribútumokból vesszük.
    """
    try:
        from osgeo import ogr  # noqa: WPS433

        ogr.UseExceptions()
    except Exception as exc:  # pragma: no cover
        raise ProjectIOError(
            "A GeoPackage olvasásához GDAL/OGR szükséges: {0}".format(exc)
        ) from exc
    try:
        source = ogr.Open(path)
    except RuntimeError as exc:
        raise ProjectIOError(
            "A GeoPackage nem nyitható meg: {0} ({1})".format(path, exc)
        ) from exc
    if source is None:
        raise ProjectIOError("A GeoPackage nem nyitható meg: {0}".format(path))
    layer = (
        source.GetLayerByName(layer_name)
        if layer_name
        else source.GetLayer(0)
    )
    if layer is None:
        raise ProjectIOError("A réteg nem található: {0}".format(layer_name))
    defn = layer.GetLayerDefn()
    fields = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    mapping = _normalise_header(fields)
    gcps: List[GcpPair] = []
    problems: List[str] = []
    used: List[str] = []
    for feature in layer:
        values = [feature.GetField(i) for i in range(defn.GetFieldCount())]
        geometry = feature.GetGeometryRef()
        east = north = None
        if geometry is not None and geometry.GetGeometryType() in (
            ogr.wkbPoint, ogr.wkbPoint25D, ogr.wkbPointM, ogr.wkbPointZM,
        ):
            east, north = geometry.GetX(), geometry.GetY()
        try:
            pixel = _to_float(values[mapping["pixel"]])
            line = _to_float(values[mapping["line"]])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            problems.append("FID {0}: {1}".format(feature.GetFID(), exc))
            continue
        if east is None or north is None:
            try:
                east = _to_float(values[mapping["eov_easting"]])
                north = _to_float(values[mapping["eov_northing"]])
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                problems.append("FID {0}: {1}".format(feature.GetFID(), exc))
                continue
        gcp_id = ""
        if "gcp_id" in mapping and values[mapping["gcp_id"]]:
            gcp_id = str(values[mapping["gcp_id"]])
        if not gcp_id:
            gcp_id = sequential_gcp_id(used)
        used.append(gcp_id)
        raster_id = default_raster_id
        if "raster_id" in mapping and values[mapping["raster_id"]]:
            raster_id = str(values[mapping["raster_id"]])
        # A többi mező (enabled, role, user_weight, name, note) értelmezése
        # közös a CSV-olvasóval; a NULL érték az alapértéket jelenti.
        row = ["" if v is None else str(v) for v in values]
        columns = {
            key: i for key, i in mapping.items() if values[i] is not None
        }
        for key, value in (
            ("gcp_id", gcp_id), ("raster_id", raster_id),
            ("pixel", repr(pixel)), ("line", repr(line)),
            ("eov_easting", repr(float(east))),
            ("eov_northing", repr(float(north))),
        ):
            columns[key] = len(row)
            row.append(value)
        parsed, errors = _rows_to_gcps([row], columns, raster_id)
        gcps.extend(parsed)
        problems.extend(
            "FID {0}: {1}".format(feature.GetFID(), e) for e in errors
        )
    source = None
    return gcps, problems


def import_gcps(
    path: str, default_raster_id: str = "raster1"
) -> Tuple[List[GcpPair], List[str]]:
    """Formátumfelismerő importőr."""
    lower = path.lower()
    if lower.endswith(".points"):
        return read_qgis_points_file(path, default_raster_id)
    if lower.endswith((".gpkg", ".sqlite")):
        return read_gcp_geopackage(path, None, default_raster_id)
    if lower.endswith(".tsv"):
        return read_gcp_tsv(path, default_raster_id)
    if lower.endswith(".json"):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ProjectIOError("A JSON nem olvasható: {0}".format(exc)) from exc
        if isinstance(data, dict) and "gcps" in data:
            try:
                return [GcpPair.from_dict(d) for d in data["gcps"]], []
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                raise ProjectIOError(
                    "A JSON pontlistája hibás: {0!r}".format(exc)
                ) from exc
        raise ProjectIOError("A JSON nem tartalmaz 'gcps' listát.")
    return read_gcp_csv(path, default_raster_id)
