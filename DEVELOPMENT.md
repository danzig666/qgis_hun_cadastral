# Fejlesztői dokumentáció

Hungarian Cadastral CRS Detector 1.1.0

---

## 1. Architektúra

```
hungarian_cadastral_crs_detector/
├── __init__.py              classFactory
├── metadata.txt             QGIS plugin metaadatok
├── plugin.py                menü, eszköztár, panel, Processing-provider
├── compat.py                QGIS/Qt verziókezelés (minden verziófüggés ITT)
├── resources.qrc / .py      ikon (fordítás nem kötelező)
├── icons/icon.svg
├── ui/                      GRAFIKUS FELÜLET – üzleti logika nélkül
│   ├── dock_widget.py       7 lapos munkafelület
│   ├── raster_view.py       ablakos GDAL-olvasású raszternézet
│   ├── gcp_table_model.py   QAbstractTableModel + szűrő proxy
│   ├── candidate_model.py   jelöltkatalógus modellje
│   ├── results_widget.py    rangsortábla + összefoglaló
│   ├── charts_widget.py     natív Qt-rajzolású diagramok
│   ├── map_tools.py         QgsMapTool az EOV-pontokhoz
│   └── tasks.py             QgsTask háttérfeldolgozás
├── core/                    MATEMATIKAI ÉS ADATMAG – Qt-független
│   ├── models.py            tipizált adatmodellek (dataclass)
│   ├── recommendation.py    földrajzi előszűrés és jelöltajánlás
│   ├── gdal_utils.py        GDAL-elérés Qt/QGIS nélkül
│   ├── project_io.py        JSON projekt, CSV/TSV/.points/GPKG import
│   ├── crs_catalog.py       jelöltkatalógus + Gauss-gömb rekonstrukció
│   ├── coordinate_ops.py    QGIS / OSR / pyproj háttér, validáció
│   ├── fitting.py           similarity, affin, polinom2, TPS, felbontás
│   ├── robust.py            RANSAC + IRLS (Huber/Tukey)
│   ├── cross_validation.py  LOO, térbeli blokk (saját k-means), LORO
│   ├── bootstrap.py         rétegzett bootstrap
│   ├── residual_analysis.py térbeli residual-diagnosztika
│   ├── scoring.py           hibamutatók, rangsor, bizonyosság
│   ├── analysis.py          az elemzés vezérlője (Analyzer)
│   ├── raster_georeference.py  georeferálás a történeti CRS-ben
│   ├── raster_warp.py       EOV-warp, mozaik, visszamérés
│   ├── export_pipeline.py   a teljes export egy helyen
│   ├── charts.py            SVG-diagramok (függőség nélkül)
│   ├── report.py            HTML/JSON/CSV/GPKG jelentések
│   └── validation.py        lefedettségi diagnosztika, előfeltételek
├── processing/              PROCESSING – ugyanazt a magot használja
│   ├── provider.py
│   ├── base_algorithm.py    közös paraméterek és beolvasás
│   ├── detect_crs_algorithm.py
│   ├── georeference_algorithm.py
│   ├── warp_to_eov_algorithm.py
│   └── detect_and_warp_algorithm.py
├── data/                    jelöltkatalógus + JSON séma
├── templates/report.html    HTML-jelentés sablonja
├── i18n/                    fordítások (.qm) helye
└── tests/                   önálló unittest-ek + adatgenerátor
```

**Alapszabály:** a `core/` csomag nem importál `qgis.PyQt`-t és nem függ a
grafikus felülettől. A `ui/` csomag nem tartalmaz üzleti logikát. A
`processing/` algoritmusok GUI nélkül is **pontosan ugyanazt** a magot hívják.

---

## 2. Konvenciók

### Koordináták

*   Raszter: `(pixel, line) = (oszlop, sor)`, a `line` **lefelé** növekszik.
    A GDAL-konvenciót követjük: a raszter bal felső **sarka** `(0.0, 0.0)`, a
    bal felső **pixel középpontja** `(0.5, 0.5)`.
*   Terep: mindig `(x, y) = (easting, northing)`. A magyar földmérési
    gyakorlatban használt `Y, X` elnevezést a belső modell **sehol** nem
    használja.

### A lineáris modell és a GDAL geotranszformáció

`TransformParams` alakja:

```
x = a0 + a1 * pixel + a2 * line
y = b0 + b1 * pixel + b2 * line
```

Ez **pontosan** a GDAL geotranszformáció `(GT0..GT5)`, ezért közvetlenül
átvehető — nincs félpixeles eltolás. Erre külön teszt van
(`tests/test_similarity.py::PixelConventionTest`).

### Tükrözés

A raszter `line` tengelye lefelé mutat, ezért egy északra tájolt,
tükrözésmentes térképnél a `(pixel, line) → (E, N)` mátrix determinánsa
**negatív**. Az illesztés és a felbontás belsőleg a jobbsodrású
`(u, w = -line)` rendszerben dolgozik, így a `LinearDecomposition.determinant`
a tükrözésmentes esetben **pozitív**, `is_mirrored` pedig `False`.

---

## 2b. Jelöltcsoportok, prioritás és nullmodellek

### Csoportok és típusok

Minden jelöltnek van **kategóriája** (`CandidateCategory`: felületi
csoportosítás) és **típusa** (`CandidateType`: mit lehet vele csinálni). A
kettő független: például a BÖV kategóriája `budapest_local`, típusa
`projected_crs`, míg a VTN kategóriája `local_unknown`, típusa
`local_null_model`.

A `local_null_model` típus **nem valódi CRS**: nincs definíciója, a
`transformable_to_eov` kötelezően hamis, és a katalógusvalidátor visszautasítja,
ha bárki definíciót adna neki.

### Prioritás vs. statisztikai rangsor

Két, szigorúan elkülönülő fogalom:

*   **`effective_priority`** (`core/recommendation.py`) – csak a **felületi
    sorrendet** és az „ajánlott jelöltek” listát határozza meg:

    ```
    effective = base_priority * (0.1 + 1.8 * combined) * category_fit
    ```

    ahol `combined` a térképtípus-, méretarány-, korszak- és földrajzi
    relevancia átlaga, `category_fit` pedig a térképtípus és a jelöltcsoport
    illeszkedésének szorzója (1,25 / 1,0 / 0,5).

*   **`cv_rmse`** (`core/scoring.py`) – a **statisztikai rangsor**. Ezt a
    prioritás soha nem módosítja.

Egyetlen kivétel a döntetlenkezelés: statisztikailag megkülönböztethetetlen
eredményeknél a területi megfelelőség előbbre sorol – ez dokumentált, és nem
írja felül az érdemi hibakülönbséget.

### Két nullmodell

| Azonosító | Illesztés | Szerep |
|---|---|---|
| `vtn_local` | similarity (4 szabadságfok) | **elsődleges** összehasonlítási alap; ugyanannyi szabadságfok, mint a vetületi jelöltek Helmert-modelljében |
| `local_affine_null_model` | affin (6 szabadságfok) | diagnosztika; elnyeli a papír- és szkennelési torzulás egy részét |

A `classify_confidence` **kizárólag** a similarity-nullmodellhez viszonyít.
Az affin nullmodell jó eredménye önmagában nem ronthatja el a bizonyosságot,
mert nagyobb szabadságfoka miatt elfedhetné a valódi vetületi eltéréseket.

### Kimeneti stratégiák

A `decide_export_mode()` (`core/export_pipeline.py`) négy módot ad:

| Mód | Mikor | Kimenet |
|---|---|---|
| `HISTORICAL_TWO_STEP` | valódi történeti CRS | `..._georef_<jelölt>.tif` + `..._EOV.tif` |
| `DIRECT_EOV` | a nyertes maga az EOV | `..._EOV.tif` (nincs dupla warp) |
| `LOCAL_GCP_TO_EOV` | VTN vagy helyi affin nullmodell | `..._local_gcp_to_EOV.tif` |
| `BLOCKED` | nincs definíció vagy koordinátaművelet | – |

---

## 3. A statisztikai döntési módszer

### 3.1. Az alapelv

A vetületfelismerés **nem CRS-névkeresés**. Minden `C` jelöltre:

```
c_i = T(EOV → C)(q_i)          # a referencia-pont a jelölt vetületében
ĉ_i = F_r(p_i)                 # raszterenkénti Helmert/affin illesztés
q̂_i = T(C → EOV)(ĉ_i)          # vissza EOV-ba
r_i = q̂_i − q_i                # maradékhiba, EOV-méterben
```

A hibákat **mindig EOV-méterben** számoljuk, hogy a jelöltek
összehasonlíthatók legyenek.

### 3.2. Miért a Helmert az elsődleges modell?

A Helmert (similarity) modellnek négy szabadságfoka van (két eltolás, egységes
méretarány, forgatás). Ezért **nem képes elrejteni** a hibás vetületből
származó alakváltozást. Az affin modell (hat szabadságfok) elnyelné az
irányfüggő torzítás egy részét, a másodfokú polinom és a TPS pedig szinte
bármit — ezért ez utóbbiakat a plugin **soha** nem engedi be az elsődleges
pontszámba.

### 3.3. Robusztus becslés

1. **RANSAC**: minimális mintakészletekből illesztünk, és a beállított EOV-méter
   küszöbön belüli, súlyozott inlier-számot maximalizáljuk. Kis pontszámnál az
   összes kombinációt determinisztikusan felsoroljuk; nagynál a megadott
   véletlenmagból generálunk mintákat. Azonos maggal az eredmény
   **reprodukálható**.
2. **IRLS**: Huber- vagy Tukey-súlyokkal, MAD-alapú robusztus skálával.
3. A kiugró pontokat **nem töröljük**, csak megjelöljük; a jelentés tartalmazza
   az eredeti és a robusztus súlyt, az inlier/outlier státuszt, a kizárás
   indokát, valamint a kizárás előtti és utáni hibát.

*Megjegyzés az outlier-küszöbről:* a küszöb a maradékhiba **hosszára**
vonatkozik. Ha a két komponens független, azonos szórású normális eloszlású, a
hossz Rayleigh-eloszlású, amelynek MAD-alapú skálája kb. 0,82-szerese a
komponensek szórásának — ezért a normális eloszlásnál szokásos 2–2,5 helyett
kb. 4-es küszöböt használunk.

### 3.4. Keresztvalidáció

*   ≤ 40 pontnál **leave-one-out**;
*   nagyobb pontszámnál **térbeli blokkos** keresztvalidáció saját,
    determinisztikus NumPy k-means-szel (nem véletlen foldok!), így közeli
    pontok nem kerülnek szükségszerűen külön tanító- és tesztcsoportba;
*   opcionálisan **leave-one-raster-out** (dokumentált értelmezési korláttal).

A rangsorolás alapja a **robusztus** keresztvalidációs hiba: az aggregáláskor a
pontsúlyt a teljes illesztésből befagyasztott robusztus súllyal szorozzuk.

### 3.5. Bootstrap

Raszterenként rétegzett újramintavételezés visszatevéssel; a hibát a mintából
**kimaradt** (out-of-bag) pontokon mérjük. Gyorsítás: a robusztus súlyok
befagyasztva, így ismétlésenként egyetlen súlyozott legkisebb négyzetes
illesztés kell raszterenként. A raszter nem kerül újraolvasásra, és nem készül
új QGIS-réteg.

Kimenetek: `P(best)` jelöltenként, rangstabilitás (top-3 arány), a legjobb és a
második jelölt hibakülönbségének mediánja és 95%-os konfidenciaintervalluma,
valamint instabilitás-jelzés.

### 3.6. Egyenértékűségi csoportok

Két jelölt akkor kerül közös egyenértékűségi csoportba, ha a **két
CRS-definíció** egyetlen hasonlósági (Helmert-) transzformációval
`EQUIVALENCE_TOLERANCE_M` (1 cm) alatti eltéréssel egymásba vihető egy
rögzített, a történeti Magyarországot lefedő 6 × 6 pontos EOV-rácson
(`analysis.equivalence_reference_grid()`).

Az összehasonlítás **szándékosan nem a felhasználó illesztőpontjain** történik.
Az egyenértékűség a definíciók tulajdonsága, nem a szelvény méretéé: egy 3 km-es
szelvényen az EOV és a budapesti sztereografikus rendszer maradékhibái is
milliméterre megegyeznek, de ez nem definíciós egyenértékűség, hanem a kis
kiterjedés következménye – azt a helyzetet a „nem dönthető el egyértelműen”
eredménynek kell jeleznie, nem csoportösszevonásnak.

A küszöb választása mérésen alapul: az alapkatalógusban a valóban egyenértékű
párok (STG polgári ↔ katonai; ETRS89/UTM ↔ WGS84/UTM) eltérése legfeljebb
2,3 mm, a legközelebbi ténylegesen különböző vetületpáré 38 mm.

A csoportosítás következményei:

*   a bizonyosság számításakor a csoport `P(best)` értékeit összegezzük, és a
    „második helyezettet” a csoporton kívülről választjuk;
*   ha a győztes csoportban egynél több jelölt van, a bizonyosság **nem lehet
    „nagy”**: a vetületcsalád azonosított, de a konkrét bejegyzés kiválasztása
    forráskritikai döntés;
*   a **nullmodellek soha nem kerülnek közös csoportba** vetületi jelölttel.

### 3.7. Rangsor és bizonyosság

Lásd `core/scoring.py` modul-docstringjét; a teljes logika ott, egy helyen,
dokumentáltan szerepel. Nincs rejtett „mesterséges intelligencia pontszám”.

---

## 4. Példák Pythonból

### 4.1. Az elemzési mag közvetlen használata (QGIS nélkül is)

```python
from hungarian_cadastral_crs_detector.core.analysis import Analyzer
from hungarian_cadastral_crs_detector.core.crs_catalog import CrsCatalog
from hungarian_cadastral_crs_detector.core.models import (
    AnalysisSettings, CvStrategy, FitModel, GcpPair, RasterInput,
)
from hungarian_cadastral_crs_detector.core.report import write_reports

katalogus = CrsCatalog.load()
jeloltek = [c for c in katalogus if c.enabled_by_default]

rasterek = [RasterInput("r1", "/adat/szelveny.tif", 12000, 9000, display_name="Település")]
pontok = [
    GcpPair("P1", "r1", 1234.5, 5678.25, 701234.567, 191234.567),
    # ...
]

beallitasok = AnalysisSettings(
    models=(FitModel.SIMILARITY, FitModel.AFFINE),
    cv_strategy=CvStrategy.SPATIAL_BLOCK,
    cv_folds=5,
    bootstrap_iterations=500,
    random_seed=20240101,
)

eredmeny = Analyzer(rasterek, pontok, jeloltek, beallitasok).run()
print(eredmeny.confidence.label_hu)
for c in eredmeny.ranked:
    print(c.rank, c.candidate_name, c.cv_rmse, c.bootstrap_win_probability)

write_reports(eredmeny, jeloltek, "/adat/eredmeny")
```

### 4.2. Processing algoritmusok

```python
import processing

# 1) Csak elemzés
elemzes = processing.run("hungariancadastral:detectcrs", {
    "RASTERS": "/adat/a.tif;/adat/b.tif",
    "GCP_TABLE": "/adat/gcp.csv",
    "GCP_REFERENCE_CRS": "EPSG:23700",
    "CATALOG": "",                       # üres = beépített katalógus
    "CANDIDATES": "",                    # üres = az ajánlórendszer dönt
    "MAP_TYPE": 1,                       # 0=ismeretlen 1=kataszteri 2=topográfiai
    "NOMINAL_SCALE": "1:2880",
    "ORIGINAL_SURVEY_YEAR": 0,           # 0 = nem ismert
    "MAP_PUBLICATION_YEAR": 1985,
    "LAST_UPDATE_YEAR": 0,
    "CANDIDATE_GROUPS": [],              # üres = a csoportkapcsolók döntenek
    "ENABLE_CADASTRAL_SYSTEMS": True,
    "ENABLE_TOPOGRAPHIC_SYSTEMS": False,
    "ENABLE_MODERN_UTM": False,
    "ENABLE_LOCAL_NULL_MODELS": True,
    "GEOGRAPHIC_PREFILTER": True,
    "ALLOW_UNVERIFIED_CRS": True,
    "MODELS": 2, "LOSS": 0,
    "RANSAC_ITERATIONS": 500, "RANSAC_THRESHOLD": 5.0, "RANSAC_MIN_INLIER": 0.5,
    "SEED": 20240101, "CV": 0, "CV_FOLDS": 5, "BOOTSTRAP": 500,
    "WEIGHTING": 0, "ALLOW_MIRRORING": False,
    "OUTPUT_FOLDER": "/adat/eredmeny",
})

# 2) Georeferálás a kiválasztott CRS-ben
processing.run("hungariancadastral:georeferenceraster", {
    "RASTERS": "/adat/a.tif",
    "GCP_TABLE": "/adat/gcp.csv",
    "GCP_REFERENCE_CRS": "EPSG:23700",
    "CANDIDATE_ID": elemzes["BEST_CANDIDATE"],   # régi azonosító is elfogadott
    "WARP_MODE": 0,          # A – vetülethű
    "RESAMPLING": 1,         # bilinear
    "RESOLUTION_MODE": 1,    # automatikus négyzetes pixel
    "FORMAT": 0,             # GTiff
    "APPROVE_UNVERIFIED": False,
    "MODELS": 2, "LOSS": 0, "RANSAC_ITERATIONS": 500,
    "RANSAC_THRESHOLD": 5.0, "RANSAC_MIN_INLIER": 0.5, "SEED": 20240101,
    "CV": 0, "CV_FOLDS": 5, "BOOTSTRAP": 0, "WEIGHTING": 0,
    "ALLOW_MIRRORING": False,
    "OUTPUT": "/adat/eredmeny/a_georef.tif",
})

# 3) EOV-ba vetítés
processing.run("hungariancadastral:warptoeov", {
    "INPUT": "/adat/eredmeny/a_georef.tif",
    "RESAMPLING": 1, "PIXEL_SIZE": 0.0,
    "COORDINATE_OPERATION": "", "FORMAT": 0, "OVERVIEWS": True,
    "OUTPUT": "/adat/eredmeny/a_EOV.tif",
})

# 4) Teljes automatikus munkafolyamat
processing.run("hungariancadastral:detectandwarp", {
    "RASTERS": "/adat/a.tif;/adat/b.tif",
    "GCP_TABLE": "/adat/gcp.csv",
    "GCP_REFERENCE_CRS": "EPSG:23700",
    "MODELS": 2, "LOSS": 0, "RANSAC_ITERATIONS": 500,
    "RANSAC_THRESHOLD": 5.0, "RANSAC_MIN_INLIER": 0.5, "SEED": 20240101,
    "CV": 0, "CV_FOLDS": 5, "BOOTSTRAP": 500, "WEIGHTING": 0,
    "ALLOW_MIRRORING": False,
    "WARP_MODE": 0, "RESAMPLING": 1, "RESOLUTION_MODE": 1,
    "FORMAT": 0, "BUILD_MOSAIC": True,
    "APPROVE_UNVERIFIED": False, "ALLOW_UNCERTAIN": False,
    "OUTPUT_FOLDER": "/adat/eredmeny",
})
```

### 4.3. `qgis_process` parancssorból

```bash
qgis_process run hungariancadastral:detectcrs -- \
    RASTERS='/adat/a.tif' \
    GCP_TABLE='/adat/gcp.csv' \
    GCP_REFERENCE_CRS='EPSG:23700' \
    BOOTSTRAP=500 SEED=20240101 \
    OUTPUT_FOLDER='/adat/eredmeny'
```

A `detectandwarp` algoritmus bizonytalan eredménynél **kontrollált hibával**
áll le (nem nulla kilépési kóddal), miután elkészítette a jelentést. Az
`ALLOW_UNCERTAIN=true` paraméterrel a döntés kézzel felülbírálható; ez a
jelentésben kézi felülbírálásként jelenik meg.

---

## 5. Tesztek

```bash
# minden teszt
python3 -m unittest discover -s hungarian_cadastral_crs_detector/tests -t . -p "test_*.py"

# egyetlen modul
python3 -m unittest hungarian_cadastral_crs_detector.tests.test_similarity -v
```

| Modul | Mit fed le |
|---|---|
| `test_similarity.py` | Helmert-paraméterek visszaállítása, sorirány, tükrözés, súlyozás, degenerált eloszlás, **félpixeles konvenció** |
| `test_affine.py` | affin paraméterek, SVD/QR-felbontás, anizotrópia, nyírás, polinom2, TPS |
| `test_robust.py` | Huber/Tukey súlyok, MAD-skála, RANSAC+IRLS, outlier-jelölés, reprodukálhatóság |
| `test_cross_validation.py` | k-means determinizmus, térbeli foldok, LORO, lefedettségi diagnosztika, előfeltételek |
| `test_candidate_scoring.py` | rangsorolás, döntetlenkezelés, bizonyossági kategóriák, végponttól végpontig tartó felismerés, hibás definíció, több raszter |
| `test_crs_roundtrip.py` | katalógus és séma, round-trip hiba, területi ellenőrzés, Gauss-gömb rekonstrukció |
| `test_gdal_output.py` | north-up kimenet, CRS, geotranszformáció, pixelméret, NoData, EOV-warp, mozaik, GCP-visszamérés, Unicode útvonalak |
| `test_project_io.py` | CSV/TSV/.points/JSON import, magyar tizedesvessző, projekt-roundtrip, jelentések |
| `test_catalog_groups.py` | katalógus 2. sémaverzió, csoportok, típusbiztonság (VTN nem CRS, STG ≠ BÖV), régi azonosítók feloldása |
| `test_recommendation.py` | térbeli környezet, prioritási forgatókönyvek, nullmodellek, továbbvezetett térkép |
| `test_export_modes.py` | a négy kimeneti stratégia, valódi GDAL-kimenettel; projektmigráció |
| `test_api_consistency.py` | **statikus** API-ellenőrzés a teljes csomagra: hívások kulcsszavas és pozicionális argumentumai, `@dataclass`-konstruktorok, relatív importok |

### A `test_api_consistency.py` szerepe

A `ui/` és a `processing/` modulok QGIS és Qt nélkül **nem importálhatók**,
ezért a szokásos egységtesztek nem futnak le rajtuk. Egy elmaradt paraméter így
csak QGIS-ben, futásidőben derülne ki – ez történt az 1.1.1-ben az
`AnalysisTask(..., map_context=...)` hívással.

Ez a teszt `ast`-tal, importálás nélkül elemzi a forrást, és csak azokat a
neveket vizsgálja, amelyek a csomagban **egyértelműen egyszer** szerepelnek –
így nem ad téves riasztást azonos nevű QGIS- vagy Qt-osztályokra. Ha a
felület és a mag között új paramétert vezet be, ezt a tesztet is futtassa.

A matematikai mag tesztjei QGIS nélkül is lefutnak (a `coordinate_ops` modul
tartalék OSR- vagy pyproj-háttérrel dolgozik). A raszterkimeneti tesztek
GDAL-t igényelnek; ha nincs, automatikusan kimaradnak.

Szintetikus adat generálása:

```bash
python3 -m hungarian_cadastral_crs_detector.tests.synthetic_data \
    --candidate budapest_stereo_500k --points 40 --rasters 2 \
    --extent 60000 --noise 0.3 --outliers 3 --out gcp.csv
```

---

## 6. Kódstílus és kompatibilitás

*   Python 3, `from __future__ import annotations` mindenhol (QGIS 3.34 még
    Python 3.9-cel is futhat).
*   Csak `qgis.PyQt` importok. Közvetlen `PyQt5`/`PyQt6` import **tilos** —
    ezt a `tests` és a CI-ellenőrzés is figyeli:

    ```bash
    grep -rn "^\s*\(from\|import\) PyQt[56]" --include=*.py .
    ```

*   Qt-enumok: mindig a `compat` modul konstansait használja
    (`compat.DisplayRole`, `compat.AlignRight`, …), mert Qt6-ban kötelező a
    hatókörös alak.
*   GDAL: mindig `core.gdal_utils.gdal_modules()`. Külső parancssori program
    hívása tilos.
*   Hosszú műveletek: `QgsTask` (GUI) vagy Processing feedback (headless).
    UI-objektumot **soha** ne módosítson worker threadből — az eredmény
    jelzésen (signal) keresztül jut vissza a fő szálra.
*   Fájlírás: mindig ideiglenes fájlon keresztül, atomi mozgatással.

---

## 7. Naplózás

A strukturált napló a QGIS *Napló üzenetek* panel **HCCD** fülén, valamint a
kimeneti mappa `*_naplo.txt` fájljában jelenik meg. Naplózzuk a
pluginverziót, a QGIS/GDAL/PROJ verziót, a raszter metaadatait, a jelölt
CRS-definíció hash-ét, a használt koordinátaműveletet, az illesztési
paramétereket, a kizárt pontokat, a véletlenmagot, a CV-foldokat, a
bootstrap-paramétereket, az exportparamétereket, a GDAL-figyelmeztetéseket és a
kimeneti fájlokat. A napló nem tartalmaz felesleges vagy érzékeny felhasználói
adatot.

---

## 7b. Séma- és projektmigráció

*   `CATALOG_SCHEMA_VERSION = 2`, `PROJECT_SCHEMA_VERSION = 2`
    (`core/models.py`).
*   A katalógus 1. verziójú bejegyzései változatlanul betölthetők:
    `CrsCandidate.from_dict()` minden új mezőt opcionálisként kezel, és a
    `to_eov_pipeline` / `source_reference` régi neveket is elfogadja.
*   `LEGACY_ID_MAP` és `migrate_candidate_id()` (`core/crs_catalog.py`) végzi
    az azonosító-átnevezést. Kétértelmű, „budapest” jellegű azonosítónál a
    plugin **nem dönt**, hanem figyelmeztetést ad vissza.
*   `migrate_project_dict()` (`core/project_io.py`) hozza fel a projektfájlt,
    és soha nem értelmezi újra a korábbi eredményeket. Mentés előtt
    `backup_path_for()` szerinti biztonsági másolat készül.
*   Részletes migrációs jegyzet: [`MIGRACIO.md`](MIGRACIO.md).

---

## 8. Fennálló, valódi műszaki korlátok

0. **A BÖV definíciója származtatott, nem publikált.** A vetületi komponensek
   forrásoltak, de a BÖV önálló háromszögelési hálózaton áll, amit egy
   PROJ-string elvileg sem tud modellezni; a BME hivatalos átszámítása
   ötödfokú polinom, amelynek együtthatói nincsenek publikálva. Ezért
   `verified: false`, és automatikus export nem készíthető belőle.
1. **A HÉR/HKR/HDR és az ivanicsi rendszer definíciója hiányzik.** A hiányzó
   paramétereket lezáró elsődleges forrásokat a `FORRASOK.md` megnevezi. Amíg
   ezek nincsenek meg, ezek a jelöltek nem értékelhetők ki.
2. **A marosvásárhelyi rendszer dátumparaméterei gyengék** (kb. 15 m), ezért a
   bejegyzés `verified: false`.
3. **A PROJ `somerc` az EOV-t kb. 1,5 mm maradékkal közelíti.** A plugin
   céljaira elhanyagolható, de pontos geodéziai munkához ismerni kell.
4. **Kis területen a vetületek elvi okból nem különböztethetők meg.** Ez nem a
   plugin hiányossága, hanem a feladat természete: a konform vetületek közötti
   differenciális torzításkülönbség néhány km-en a mérési zaj alatt marad.
5. **A leave-one-raster-out mutató értelmezése korlátos**, mert a kihagyott
   raszter illesztési paraméterei nem jósolhatók meg a többiből.
6. **A PDF-jelentés csak korlátozottan készül el.** A Qt egyszerű HTML-motorja
   nem rendereli az SVG-diagramokat; teljes értékű változat a HTML-jelentés.
   A Qt WebEngine nem minden QGIS-telepítésben érhető el, ezért nem tettük
   függőséggé.
7. **Nagyon hosszú Windows-útvonalak** (260 karakter felett) a GDAL
   verziójától és a rendszerbeállítástól függően problémát okozhatnak.
8. **A raszternézet nem tud tetszőleges vetületben megjeleníteni**: a
   forrásraszter mindig a saját pixelrácsában látszik — ez szándékos, mert így
   a kattintás valódi pixel/sor koordinátát ad.
9. **A bootstrap befagyasztott robusztus súlyokkal dolgozik.** Ez lényegesen
   gyorsabb, de a súlyok bizonytalanságát nem propagálja; a `P(best)` így
   enyhén optimista lehet nagyon szennyezett pontkészleteknél.

---

## 9. Fordítás (i18n)

A felület alapnyelve magyar. Fordítás készítéséhez:

```bash
pylupdate5 $(find . -name "*.py") -ts i18n/hccd_en.ts
lrelease i18n/hccd_en.ts
```

A `.qm` fájlokat az `i18n/` mappába helyezze `hccd_<nyelvkód>.qm` néven; a
plugin a QGIS területi beállítása alapján automatikusan betölti.

---

## 10. Kiadás

```bash
cd <szülőkönyvtár>
zip -r hungarian_cadastral_crs_detector.zip hungarian_cadastral_crs_detector \
    -x "*/__pycache__/*" "*.pyc" "*/.git/*"
```

A ZIP gyökerében a `hungarian_cadastral_crs_detector` mappának kell lennie,
benne a `metadata.txt` fájllal.
