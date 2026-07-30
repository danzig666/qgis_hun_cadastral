# Hungarian Cadastral CRS Detector — Kataszteri vetületfelismerő

QGIS plugin régi, szkennelt **magyar kataszteri térképek** valószínű eredeti
vetületi rendszerének meghatározására EOV-koordinátájú illesztőpontok alapján,
majd a raszter georeferálására és **EOV-ba (EPSG:23700)** történő átvetítésére.

*   QGIS 3.34+ (Qt5), felkészítve QGIS 4.x / Qt6 használatára
*   csak `qgis.PyQt` importok, közvetlen `PyQt5`/`PyQt6` import nélkül
*   nem igényel SciPy, scikit-learn, OpenCV vagy pyproj csomagot
*   nem igényel internetkapcsolatot
*   nem futtat külső parancssori programot (`gdalwarp`, `gdal_translate`,
    `projinfo`); mindent a GDAL Python API-n és a QGIS API-n keresztül végez
*   a jelöltkatalógus séma 2. verziójú, de az 1. verziójú katalógusokat és
    projektfájlokat automatikusan migrálja
*   Linux, Windows, macOS

---

## Mit csinál

1. A felhasználó egy vagy több szkennelt raszteren illesztőpontokat (GCP-ket)
   jelöl ki, és ugyanazokat a pontokat megadja EOV-rendszerű
   referencia-térképen.
2. A plugin **minden jelölt történeti vetületre**:
   az EOV-pontokat visszatranszformálja a jelölt vetületébe → raszterenként
   robusztus Helmert- és affin transzformációt illeszt → az eredményt
   visszatranszformálja EOV-ba → **EOV-méterben** számol maradékhibát.
3. Térbeli blokkos keresztvalidációval és bootstrap-eljárással rangsorolja a
   jelölteket, és megbecsli, hogy a legjobb statisztikailag elkülönül-e.
4. A nyertes jelölt jellegétől függően **négyféle kimeneti stratégiát**
   választ:
   *   valódi történeti CRS → **kétlépcsős** export (történeti CRS-ű GeoTIFF,
       majd valódi koordináta-transzformáció EOV-ba);
   *   EOV → **közvetlen** EOV-georeferálás, felesleges dupla warp nélkül;
   *   VTN / helyi modell → **közvetlen, GCP-alapú EOV-illesztés**, hamis
       történeti CRS-ű kimenet nélkül;
   *   ellenőrizetlen definíció → automatikus export **tiltva**.
5. HTML-, JSON- és CSV-jelentést, residual GeoPackage-et, maradékhiba-rétegeket
   és futtatási naplót készít.

A vetületfelismerés **nem CRS-névkeresés**: a különböző jelölt vetületekben
elért, független ellenőrzési maradékhibák összehasonlításán alapul.

---

## Telepítés

### ZIP-ből

1. QGIS → *Bővítmények* → *Bővítmények kezelése és telepítése* →
   *Telepítés ZIP-fájlból*
2. Válassza ki a `hungarian_cadastral_crs_detector.zip` fájlt
3. *Bővítmény telepítése*

### Kézzel

Másolja a `hungarian_cadastral_crs_detector` mappát a QGIS profilkönyvtárába:

| Rendszer | Útvonal |
|---|---|
| Linux | `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/` |
| Windows | `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\` |
| macOS | `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/` |

Nincs fordítási lépés: a `resources.qrc` fájl lefordítása **nem kötelező**, az
ikon a fájlrendszerről töltődik be.

---

## Használat dióhéjban

1. **Raszterek** lap → *Raszter hozzáadása…*
2. **Illesztőpontok** lap → *Új pontpár* → kattintás a szkennelt raszteren,
   majd a QGIS fő térképi vásznán (a plugin a pontot mindig EPSG:23700-ba
   alakítja)
3. **Jelölt vetületek** lap → jelöltek engedélyezése
4. **Elemzés** lap → kimeneti mappa megadása → *Futtatás*
5. **Eredmények** lap → rangsor, diagramok, residual-rétegek
6. **Exportálás** lap → *Georeferálás és EOV-export*

Részletes magyar kézikönyv: [`USER_GUIDE_HU.md`](USER_GUIDE_HU.md)

---

## Processing algoritmusok

| Azonosító | Leírás |
|---|---|
| `hungariancadastral:detectcrs` | Vetületjelöltek elemzése és rangsorolása |
| `hungariancadastral:georeferenceraster` | Raszter georeferálása a kiválasztott CRS-ben |
| `hungariancadastral:warptoeov` | Georeferált raszter átvetítése EOV-ba |
| `hungariancadastral:detectandwarp` | Teljes automatikus munkafolyamat |

Példa Pythonból:

```python
import processing

eredmeny = processing.run("hungariancadastral:detectcrs", {
    "RASTERS": "/adat/szelveny_01.tif;/adat/szelveny_02.tif",
    "GCP_TABLE": "/adat/illesztopontok.csv",
    "GCP_REFERENCE_CRS": "EPSG:23700",
    # üresen hagyva a plugin az ajánlórendszert használja
    "CANDIDATES": "",
    "MAP_TYPE": 1,               # kataszteri
    "NOMINAL_SCALE": "1:2880",
    "MAP_PUBLICATION_YEAR": 1985,
    "MODELS": 2,                 # Helmert + affin
    "CV": 2,                     # térbeli blokkos
    "CV_FOLDS": 5,
    "BOOTSTRAP": 500,
    "SEED": 20240101,
    "OUTPUT_FOLDER": "/adat/eredmeny",
})
print(eredmeny["BEST_CANDIDATE"], eredmeny["BEST_CANDIDATE_CATEGORY"])
print(eredmeny["CONFIDENCE"], eredmeny["IMPROVEMENT_OVER_LOCAL"])
print(eredmeny["RECOMMENDED_EXPORT_MODE"])
```

További példák: [`DEVELOPMENT.md`](DEVELOPMENT.md).

---

## Jelöltkatalógus

A jelölt vetületek **nem** a Python-kódba égetve, hanem szerkeszthető
katalógusban vannak: [`data/crs_candidates.json`](data/crs_candidates.json),
sémája [`data/crs_candidates.schema.json`](data/crs_candidates.schema.json).

Az alapkatalógus **funkcionális csoportokba** rendezve:

**Magyar kataszteri és ingatlan-nyilvántartási rendszerek**

| Azonosító | Rövidítés | Rendszer | `verified` | Alapból be |
|---|---|---|---|---|
| `stg_budapest` | STG | Budapesti sztereografikus – katonai változat (+500 km) | **igen** | igen |
| `stg_budapest_origin` | STG₀ | Budapesti sztereografikus – polgári (kataszteri) változat | **igen** | igen |
| `her` | HÉR | Hengervetületi északi rendszer | **igen** | igen |
| `hkr` | HKR | Hengervetületi középső rendszer | **igen** | igen |
| `hdr` | HDR | Hengervetületi déli rendszer | **igen** | igen |
| `eov` | EOV | HD72 / EOV (EPSG:23700), kontrolljelölt | igen | igen |
| `marosvasarhely_stereo_600k` | MV-STG | Marosvásárhelyi sztereografikus | nem | nem |
| `ivanic_cassini` | IVA | Ivanicsi (Cassini) rendszer | nem (**definíció hiányzik**) | nem |

**Budapesti speciális rendszer**

| Azonosító | Rövidítés | Rendszer | `verified` | Alapból be |
|---|---|---|---|---|
| `bov_budapest` | BÖV | Budapesti Önálló Vetületi rendszer | nem | csak Budapesten |

**Helyi és vetület nélküli modellek** (nem valódi CRS-ek)

| Azonosító | Rövidítés | Modell | Illesztés | Szerep |
|---|---|---|---|---|
| `vtn_local` | VTN | Vetület nélküli / helyi rendszer | similarity | **elsődleges nullmodell** |
| `local_affine_null_model` | VTN-affin | Helyi affin rendszer | affin | diagnosztika |

**Topográfiai és katonai rendszerek** (alapból kikapcsolva)

| Azonosító | EPSG | Rendszer | `verified` |
|---|---|---|---|
| `gk_s42_83_zone3` | 3835 | Pulkovo 1942(83) / Gauss-Krüger 3. zóna (15°E) | igen |
| `gk_s42_83_zone4` | 3836 | Pulkovo 1942(83) / Gauss-Krüger 4. zóna (21°E) | igen |
| `gk_s42_58_zone3` | 3333 | Pulkovo 1942(58) / Gauss-Krüger 3. zóna | igen |
| `gk_s42_58_zone4` | 3334 | Pulkovo 1942(58) / Gauss-Krüger 4. zóna | igen |

**Modern UTM-rendszerek** (alapból kikapcsolva)

| Azonosító | EPSG | Rendszer |
|---|---|---|
| `etrs89_utm33n` | 25833 | ETRS89 / UTM 33N |
| `etrs89_utm34n` | 25834 | ETRS89 / UTM 34N |
| `wgs84_utm33n` | 32633 | WGS 84 / UTM 33N |
| `wgs84_utm34n` | 32634 | WGS 84 / UTM 34N |

> **A plugin nem talál ki vetületi vagy dátumparamétereket.** Azoknál a
> rendszereknél, amelyek hiteles paraméterezését nem sikerült ellenőrzött
> forrásból megszerezni, a `definition` mező szándékosan **üres**, és a
> bejegyzés a forrásmegjelöléssel együtt tartalmazza, mi hiányzik és honnan
> pótolható. Jelenleg egyetlen ilyen bejegyzés maradt: `ivanic_cassini`.
> A HÉR/HKR/HDR rendszerek paraméterei a Timár–Molnár–Márta (2003),
> Geodézia és Kartográfia 55(3): 16–21. cikkből származnak. A hiányzó definíciót a felület *Jelölt vetületek* lapján lehet
> beilleszteni, vagy — kifejezetten rekonstrukcióként megjelölve — a
> „Gauss-gömb alapú rekonstrukció” segédeszközzel közelíteni.

A jelöltek forrásjegyzéke és a hiányzó paraméterek pontos listája:
[`FORRASOK.md`](FORRASOK.md).

---

## Korlátozások (olvassa el)

*   **A legkisebb matematikai hiba nem automatikusan történeti bizonyíték.**
*   **Egyetlen, néhány kilométeres 1:2880-as szelvényen a jelölt vetületek
    jellemzően NEM különíthetők el.** A konform vetületek közötti
    differenciális torzításkülönbség néhány km-en a mérési zaj alatt marad,
    ezért a plugin ilyenkor „nem dönthető el egyértelműen” eredményt ad — és ez
    a helyes válasz. Megbízható megkülönböztetéshez több szelvényt átfogó,
    jellemzően **több tíz kilométeres** kiterjedés kell.
*   Hibás vagy időközben megváltozott térképi objektumok torzíthatják az
    eredményt.
*   Egy hibás történeti CRS-definíció jó GCP-illesztés mellett is hibás
    transzformációt adhat.
*   TPS-sel szinte bármely térkép helyileg ráhúzható a referenciaadatra, ezért
    a TPS **nem** használható a vetület azonosítására.
*   A plugin **nem helyettesíti** a földmérési vagy ingatlan-nyilvántartási
    hitelesítést.

---

## Tesztek

```bash
python3 -m unittest discover -s hungarian_cadastral_crs_detector/tests -t . -p "test_*.py"
```

A matematikai mag tesztjei QGIS nélkül is lefutnak. A raszterkimeneti tesztek
GDAL-t igényelnek; ha nincs, automatikusan kimaradnak.

Szintetikus tesztadat generálása:

```bash
python3 -m hungarian_cadastral_crs_detector.tests.synthetic_data \
    --candidate budapest_stereo_500k --points 40 --out gcp.csv
```

---

## Licenc

GNU General Public License v3.0 vagy újabb — lásd [`LICENSE`](LICENSE).
