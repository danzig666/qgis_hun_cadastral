# Változásnapló

A projekt a [Semantic Versioning](https://semver.org/lang/hu/) elveit követi.

## [1.1.4] – 2026-12-25

### Javítva

- a NoData és átlátszóság nélküli, elforgatott szkennek nem kapnak fekete sarkokat, és a mozaikban nem takarják ki a szomszédos szelvényt; a rajz fekete vonalai változatlanok (az ilyen szkennek kimenete átlátszósági sávot kap)
- a mezőben maradt kézi pixelméret a mozaikra akkor is érvényes volt, ha más felbontási mód volt kiválasztva
- működik a „referenciaraszter pixelmérete” felbontás; a referenciaraszter az Exportálás lapon és a Processing-algoritmusokban választható ki
- „eredeti” felbontásnál a méretbecslés 0 m pixelméretet mutatott
- a „Nem ellenőrzött CRS-definíciók vizsgálata” kikapcsolásának nem volt hatása
- a helyi affin nullmodell Helmert-illesztéssel került exportálásra
- a polinomos és TPS kimenet illesztőpont-ellenőrzése a tényleges kimenetre vonatkozik
- a saját vetületi jelöltek a projektfájlba is bekerülnek
- érthető üzenet, ha a projekt a választott helyre nem menthető
- pontok módosítása vagy raszter eltávolítása után az elavult elemzési eredmény már nem exportálható

## [1.1.3] – 2026-12-25

### Javítva

- a bővítmény panelje QGIS 4 alatt nem nyílt meg
- kikapcsolt történeti CRS-kimenet mellett az export a kész EOV-állományt is törölte (EOV és helyi nullmodell jelölteknél)
- a különböző mappákban lévő, azonos nevű raszterek felülírták egymás kimenetét
- a VRT-export mindig hibára futott; a mozaik kiterjesztése mostantól a választott formátumot követi
- másik projekt betöltése után az előző projekt elemzése még exportálható volt
- a kézzel választott vetület automatikus eredményként szerepelhetett a jelentésben
- a projektben mentett elemzési és exportbeállítások betöltéskor elvesztek
- vetületi jelölt felvétele, szerkesztése vagy törlése visszaállította a kijelölt jelölteket
- a szerkesztett transzformációs pipeline nem mentődött el
- az újabb QGIS .points fájljai és a Windows-1250 kódolású CSV-k beolvasása; a GeoPackage-import megtartja az aktív állapotot, a szerepet, a súlyt, a nevet és a megjegyzést; sérült fájlnál érthető hibaüzenet jelenik meg
- az Export gomb nem követte a jóváhagyás, a kézi felülbírálás és a korrekciós mód változását
- futó feladat közben újabb elemzés volt indítható
- a panel bezárása és újranyitása után eltűnt a szkennelt raszter és a pontjelölők
- a bővítmény kikapcsolása után is megjelenő üzenetek, valamint a bekapcsolva maradó pontfelvételi eszköz

### Módosítva

- A bővítmény QGIS 4-ben is telepíthető (`qgisMaximumVersion=4.99`).

## [1.1.2] – 2026-07-30

### Javítva

- **Az Elemzés lap „Futtatás” gombja hibára futott QGIS-ben**
  (`TypeError: AnalysisTask.__init__() got an unexpected keyword argument
  'map_context'`). Az 1.1.0-ban a térkép-metaadatok bekerültek az `Analyzer`-be
  és a felület át is adta őket, de a köztes `ui/tasks.py` `AnalysisTask`
  konstruktora nem ismerte a paramétert. A `map_context` mostantól végigmegy a
  felület → háttérfeladat → elemzési mag láncon.

### Új teszt: statikus API-konzisztencia

A `ui/` és `processing/` modulok QGIS és Qt nélkül nem importálhatók, ezért a
fenti hiba nem derülhetett ki futtatható tesztből. Az új
`tests/test_api_consistency.py` ezt forráskód-szinten (`ast`, import nélkül)
pótolja:

- minden modul szintaktikai értelmezhetősége;
- a csomagon belüli, egyértelműen feloldható hívások kulcsszavas argumentumai
  léteznek-e a célfüggvényben vagy `__init__`-ben (a `@dataclass`-ok generált
  konstruktorát is beleértve, öröklődéssel együtt);
- pozicionális argumentumszám és kötelező argumentumok;
- relatív importok célnevei (a `try/except` blokkban álló, szándékosan
  opcionális importok kivételével).

A teszt visszamenőleg reprodukálja a fenti hibát. A teljes csomagon jelenleg
nincs további eltérés. Összesen 178 teszt fut le.

## [1.1.1] – 2026-07-29

### A magyar hengervetületek hiteles paraméterezése

Beérkezett a hiányzó elsődleges forrás: **Timár G., Molnár G., Márta G.
(2003): *A budapesti sztereografikus, ill. a régi magyarországi
hengervetületek és geodéziai dátumaik paraméterezése a térinformatikai
gyakorlat számára.* Geodézia és Kartográfia 55(3): 16–21.**

**Katalógus**

- **HÉR, HKR, HDR**: teljes, hiteles WKT2:2019 definíciót kaptak
  (`somerc` / EPSG-metódus 9815, azimut 90°, Bessel 1841, HD1909),
  `verified: true`, `transformable_to_eov: true`. A `reconstruction_hint`
  ezekből törölve – többé nincs rá szükség.
- **`stg_budapest_origin`** javítva: ez a rendszer **polgári (kataszteri)**
  változata (Λ = 19°02′56,9441″, HD1863, eltolás nélkül), nem pedig a katonai
  változat eltolás nélküli mása. A korábbi definíció a katonai realizáció
  hosszúságát használta.
- **`stg_budapest`** megjelölve **katonai** változatként; számértékei
  változatlanok, kiegészültek a 2003-as cikk megerősítő adataival és az
  alternatív Molodensky-készlettel.
- Minden érintett bejegyzés `parameter_provenance` mezője megadja a
  forrásoldalt, a dátumkonvenciót és az elvégzett előjelváltást.

**Elemzési mag**

- Az **egyenértékűségi csoportok** meghatározása a maradékhibák helyett a
  **CRS-definíciók** összehasonlítására épül, rögzített országos
  referenciarácson (`equivalence_reference_grid()`, küszöb 1 cm). Így a
  csoportosítás független a szelvény kiterjedésétől: kis szelvényen az EOV és
  az STG többé nem olvad egy csoportba, a két STG-változat viszont minden
  kiterjedésnél egy csoportban marad.
- A **nullmodellek** soha nem kerülnek közös csoportba vetületi jelölttel.
- Ha a győztes csoport egynél több jelöltet tartalmaz, a bizonyosság
  **nem lehet „nagy”** – a vetületcsalád azonosított, a konkrét változat
  kiválasztása forráskritikai kérdés.

**Tesztek**

- Új: a HÉR/HKR/HDR paraméterek tételes ellenőrzése a WKT-ben.
- Új: a cikk Hotine-féle False Easting értékei = −R·π/2 azonosság regressziós
  tesztje (ez igazolja a 90°-os azimutot és a `somerc` konstrukciót).
- Új: az egyenértékűségi csoportosítás kiterjedésfüggetlenségének tesztje,
  a nullmodell-elkülönítés tesztje és a „kis szelvény → bizonytalan” teszt.
- Összesen 173 teszt fut le (Qt nélkül is), mindkét CRS-háttérrel.

**Dokumentáció**

- `FORRASOK.md`: új 1.5. szakasz a hengervetületekről, átdolgozott 1.1.
  szakasz a polgári/katonai szétválasztással, bővített dátumtáblázat.
- `README.md`, `USER_GUIDE_HU.md` (16.2., 16.3.), `DEVELOPMENT.md` (3.6.)
  frissítve.
- Definíció nélkül már csak az `ivanic_cassini` bejegyzés marad.

## [1.1.0] – 2026-07-29

### Vetületi katalógus és kiválasztási logika bővítése

**Katalógus (séma 2. verzió, visszafelé kompatibilis)**

- Funkcionális csoportok: magyar kataszteri, budapesti speciális, helyi és
  vetület nélküli, topográfiai és katonai, modern UTM, felhasználói.
- Új mezők: `short_name`, `category`, `candidate_type`, `priority`,
  `transformable_to_eov`, `historical_period`, `typical_map_types`,
  `typical_scales`, `geographic_priority`, `source_references`, `warnings`,
  `null_model_fit`. A `to_eov_pipeline` új neve `to_eov_operation`; mindkettő
  elfogadott.
- **STG** és **BÖV** külön jelöltként – a kettő nem azonos: a BÖV Budapest
  önálló városi háromszögelési hálózatán áll.
- **VTN** (`vtn_local`) helyi nullmodellként, valódi CRS-definíció nélkül.
- **Gauss–Krüger** zónánként: EPSG:3835/3836 (S-42/83) és EPSG:3333/3334
  (S-42/58). Az elavult EPSG:28403 és a Magyarországot nem fedő EPSG:28404
  szándékosan kimarad.
- **UTM**: ETRS89 (EPSG:25833/25834) és WGS84 (EPSG:32633/32634).
- Régi jelöltazonosítók automatikus feloldása és migrációja.

**Kiválasztási logika**

- Új `core/recommendation.py` modul: földrajzi előszűrés (centroid, befoglaló
  téglalap, Budapest-teszt, UTM- és GK-zóna), térképtípus-, méretarány- és
  évszámalapú relevancia, „Ajánlott jelöltek kiválasztása”.
- A prioritás **soha nem írja felül** a statisztikai rangsort.
- A kiadási év **nem kizáró** feltétel: a régi szelvényeket évtizedeken át
  továbbvezették.
- Két nullmodell: **helyi similarity** (elsődleges összehasonlítási alap) és
  **helyi affin** (diagnosztika).
- Új mutató: a nullmodellhez képesti relatív javulás.

**Kimenet**

- Négy kimeneti stratégia: kétlépcsős történeti CRS-export, közvetlen
  EOV-georeferálás (dupla warp nélkül), helyi GCP-alapú EOV-illesztés
  (`..._local_gcp_to_EOV.tif`), illetve tiltott export.
- Ellenőrizetlen CRS-definícióból soha nincs automatikus export.

**Felület**

- Összecsukható vetületi csoportok fanézetben.
- Térképtípus, névleges méretarány és három évszámmező.
- „Ajánlott jelöltek kiválasztása” gomb és magyarázó figyelmeztetések.
- A rangsortábla 27 oszlopra bővült (csoport, rövidítés, jelölttípus,
  relevanciák, javulás a helyi modellhez képest, javasolt exportmód,
  automatikus export engedélyezhetősége).

**Processing**

- Új, opcionális paraméterek: `MAP_TYPE`, `NOMINAL_SCALE`,
  `ORIGINAL_SURVEY_YEAR`, `MAP_PUBLICATION_YEAR`, `LAST_UPDATE_YEAR`,
  `CANDIDATE_GROUPS`, `ENABLE_*`, `GEOGRAPHIC_PREFILTER`,
  `ALLOW_UNVERIFIED_CRS`.
- Új kimenetek: `BEST_CANDIDATE_TYPE`, `BEST_CANDIDATE_CATEGORY`,
  `BEST_CANDIDATE_VERIFIED`, `TRANSFORMABLE_TO_EOV`,
  `LOCAL_NULL_MODEL_RESULT`, `IMPROVEMENT_OVER_LOCAL`,
  `RECOMMENDED_EXPORT_MODE`.
- A régi modellek és batch-folyamatok változatlanul futnak.

**Projekt**

- `schema_version: 2`, automatikus migráció, biztonsági másolat mentéskor.
- A migráció nem értelmezi újra a korábbi eredményeket, és nem dönt
  automatikusan STG vagy BÖV között.

**Tesztek és dokumentáció**

- 166 automatikus teszt (60 új): katalógus-, típusbiztonsági, prioritás-,
  nullmodell-, továbbvezetett térkép- és exportmód-tesztek.
- Új fejezet a magyar használati útmutatóban a hazai vetületekről, valamint
  `MIGRACIO.md` migrációs jegyzet.

---

## [1.0.0] – 2026-07-29

### Első nyilvános kiadás

**Matematikai mag**

- Tipizált adatmodellek (`dataclass`), laza dictionary-struktúrák nélkül.
- Kétdimenziós Helmert- (similarity) és elsőfokú affin illesztés, a raszter
  lefelé növekvő sorirányának helyes kezelésével.
- Diagnosztikai másodfokú polinom és Thin Plate Spline modell – szigorúan a
  vetületfelismerés elsődleges pontszámán kívül.
- Az affin mátrix SVD- és QR-felbontása: forgatás, két főirányú skála, nyírás,
  determináns, tükrözés, anizotrópia.
- Reprodukálható RANSAC-kezdőbecslés + IRLS-finomítás Huber- vagy
  Tukey-súlyozással; a kiugró pontokat megjelöli, de nem törli.
- Leave-one-out, térbeli blokkos (saját, determinisztikus NumPy k-means) és
  leave-one-raster-out keresztvalidáció.
- Raszterenként rétegzett, out-of-bag bootstrap `P(best)`, rangstabilitás és
  konfidenciaintervallum számításával.
- A residual-mező térbeli szerkezetének teljes diagnosztikája.
- Dokumentált rangsorolási logika, döntetlenkezelés, összetett pontszám
  módosítható súlyokkal, négy bizonyossági kategória.
- Matematikailag egyenértékű jelöltek automatikus felismerése és csoportos
  kezelése.
- Helyi affin nullmodell mint statisztikai összehasonlítási alap.

**CRS és GDAL**

- Szerkeszthető jelöltkatalógus JSON-ban, dokumentált sémával.
- QGIS-, GDAL/OSR- és pyproj-háttér a koordinátaműveletekhez, round-trip
  validációval, területi előszűréssel és „ballpark” felismeréssel.
- Gauss-gömb alapú rekonstrukciós segédeszköz a hiányzó `lat_0` becslésére,
  kifejezetten rekonstrukcióként megjelölve.
- Georeferálás a kiválasztott történeti CRS-ben, északra tájolt GeoTIFF-fel,
  teljes metaadat-készlettel.
- Valódi koordináta-transzformáció EOV-ba (EPSG:23700), a köztes történeti CRS
  átugrása nélkül.
- Három, világosan elkülönített kimeneti mód (vetülethű / másodfokú / TPS).
- Mozaikkészítés, atomi fájlírás, veszteséges tömörítés tiltása,
  kontrollpont-visszamérés a kimeneten.

**Processing**

- `hungariancadastral:detectcrs`
- `hungariancadastral:georeferenceraster`
- `hungariancadastral:warptoeov`
- `hungariancadastral:detectandwarp`

**Grafikus felület**

- Dokkolható, nem modális, hét lapos munkafelület, állapotjelzővel.
- Memóriatakarékos, ablakos GDAL-olvasású raszternézet; a teljes raszter soha
  nem kerül egyetlen `QImage` objektumba.
- Kettős pontkijelölő munkafolyamat; a referencia-pont mindig EPSG:23700-ba
  alakul.
- Szűrhető, rendezhető, másolható illesztőpont-táblázat residual-oszlopokkal.
- Natív Qt-rajzolású, nem blokkoló diagramok.
- Háttérfeldolgozás `QgsTask`-kal, megszakítással és tiszta leállással.

**Jelentések**

- HTML (beágyazott SVG-diagramokkal), JSON, CSV-rangsor, GCP CSV, residual
  GeoPackage, CRS-definíciók másolata, futtatási napló, opcionális PDF.

**Dokumentáció és tesztek**

- Magyar használati útmutató, fejlesztői dokumentáció, forrásjegyzék.
- 105 automatikus teszt, szintetikus tesztadat-generátorral.

### Ismert korlátok

Lásd a `DEVELOPMENT.md` 8. fejezetét és a `FORRASOK.md` fájlt. A legfontosabb:
a HÉR/HKR/HDR hengervetületi rendszerek és az ivanicsi rendszer definíciója
szándékosan üres, mert a hiteles paraméterek nem voltak ellenőrzött forrásból
megszerezhetők.
