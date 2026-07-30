# Az ellenőrzött jelöltek forrásjegyzéke és a fennálló hiányok

Ez a dokumentum tételesen megadja, hogy a `data/crs_candidates.json`
katalógusban szereplő minden paraméter honnan származik, és pontosan mi az,
amit **nem** sikerült hiteles forrásból megszerezni.

A plugin alapelve: **vetületi vagy dátumparamétert nem találunk ki.** Ahol a
paraméter hiányzik, ott a `definition` mező üres marad.

---

## 1. Ellenőrzött (`verified: true`) bejegyzések

### 1.1. `stg_budapest` és `stg_budapest_origin` (STG)
**Budapesti (budai) sztereografikus rendszer — katonai és polgári változat**

A budapesti sztereografikus rendszernek **két, egymástól eltérően
paraméterezett realizációja** van. A kettőt nem szabad összekeverni: más a
vetületi középpont hosszúsága, más a dátumrealizáció és más a tengelytájolás.

#### `stg_budapest_origin` — polgári (kataszteri) változat

| Paraméter | Érték | Forrás |
|---|---|---|
| Vetületi módszer | kettős (Gauss-gömbön át vezetett) ferde sztereografikus, EPSG 9809 = PROJ `sterea` | Timár–Molnár–Márta (2003), 18. o. |
| Vetületi középpont Φ | 47°29′09,6380″ | ugyanott |
| Vetületi középpont Λ (Greenwich) | 19°02′56,9441″ | ugyanott |
| k₀ | 1 | ugyanott |
| x₀ = y₀ | 0 (a vetületi középpont vetületi koordinátái) | ugyanott |
| Tengelytájolás | délnyugati (X dél, Y nyugat) | ugyanott |
| Ellipszoid / dátum | Bessel 1841 / HD1863 | ugyanott |
| Dátumátszámítás HD1863 → WGS84 (1. táblázat 4. sor) | 595,75; 121,09; 515,40 m; forgatások *coordinate frame* konvencióban −8,226″; +1,5193″; −5,541″; k = −7,371 ppm | ugyanott |
| Ugyanaz PROJ `+towgs84` (*position vector*) alakban | `595.75,121.09,515.40,8.226,-1.5193,5.541,-7.371` | a cikk 2. pontja kifejezetten előírja a forgatási tagok előjelváltását |
| Közvetlenül HD72-be (1. táblázat 1. sor) | 543,07; 192,28; 529,37 m; −8,538″; +1,413″; −5,914″; −8,390 ppm | ugyanott |

#### `stg_budapest` — katonai változat (+500 km)

| Paraméter | Érték | Forrás |
|---|---|---|
| Vetületi középpont Φ | 47°29′09,6380″ | ICA Adv. 4:13 (2023); Timár et al. (2003), 19. o. |
| Vetületi középpont Λ (Greenwich) | 19°03′07,5533″ (= 36°42′53,5733″ Ferrótól, Albrecht 17°39′46,02″) | ugyanott |
| k₀ | 1 | ugyanott |
| x₀ = y₀ | 500 000 m | ugyanott |
| Tengelytájolás | **északkeleti** | Timár et al. (2003), 19. o. |
| Ellipszoid / dátum | Bessel 1841 / a Gellérthegy Fasching-féle (1909) koordinátáihoz kötött realizáció | ugyanott |
| Dátumátszámítás (PROJ `+towgs84`, position-vector) | 595,75; 121,09; 515,50; 8,2270; −1,5193; −5,0121; −2,6729 | ICA Adv. 4:13 (2023); közölt pontosság kb. 2 m, max. 5 m |
| Alternatív, dokumentált Molodensky-készlet | dX = +571 m; dY = −174 m; dZ = +572 m; da = +740 m; df = +1e−5 (HD1909 → WGS84) | Timár et al. (2003), 19. o.; átlagos hiba 6 m, maximum 12 m |

A katalógus a pontosabb, hét paraméteres készletet használja; a Molodensky-sor
a `parameter_provenance` mezőben dokumentálva van.

**Hivatkozások:**

*   *Parametrization of the Hungarian Stereographic Map Sheets.* Advances in
    Cartography and GIScience of the ICA, 4:13, 2023.
    <https://ica-adv.copernicus.org/articles/4/13/2023/>
*   Timár G., Molnár G., Márta G. (2003): *A budapesti sztereografikus, ill. a
    régi magyarországi hengervetületek és geodéziai dátumaik paraméterezése a
    térinformatikai gyakorlat számára.* Geodézia és Kartográfia 55(3): 16–21.
    <http://lazarus.elte.hu/puff/Geodezia_es_Kartografia_archiv/FOMI_szerverrol/geodkart/magyar/szaklap/2003/03/4.pdf>

**Ismert pontossági korlát.** A definíció origóját EOV-ba visszatranszformálva
kb. 130 m-re esik Gellérthegy mai helyzetétől. Ez a történeti dátum globális
illesztésének korlátja. A plugin munkafolyamatában ez nem okoz eltolást a
végeredményben, mert a georeferálás az illesztőpontokhoz kötött, és a
dátumátszámítás oda-vissza kiesik; a jelölt megkülönböztető ereje a
differenciális torzításon alapul.

**Megjegyzés a két változatról.** Az illesztés szempontjából a két bejegyzés
gyakorlatilag egyenértékű: a rögzített, országos referenciarácson mérve a
definícióik egyetlen hasonlósági transzformációval **2,3 mm** eltéréssel
egymásba vihetők, tehát semmilyen illesztőpont-készlet nem választja szét
őket. A plugin ezért egy egyenértékűségi csoportba sorolja őket, és ilyenkor
nem ad „nagy” bizonyosságot: a választás forráskritikai kérdés.

A plugin belső modellje mindig kelet/észak irányítású, ezért mindkét bejegyzés
ÉK-tájolású WKT-t kap. A délnyugati tájolás 180°-os elforgatás, amelyet a
raszterillesztés maradéktalanul elnyel; archív koordinátajegyzék beolvasásakor
viszont az előjeleket kézzel kell megfordítani.

### 1.2. `eov` (EOV)
**HD72 / EOV**

| Paraméter | Érték | Forrás |
|---|---|---|
| EPSG-kód | 23700 | EPSG regiszter |
| PROJ | `+proj=somerc +lat_0=47.1443937222222 +lon_0=19.0485717777778 +k_0=0.99993 +x_0=650000 +y_0=200000 +ellps=GRS67 +towgs84=52.17,-71.82,-14.9,0,0,0,0` | epsg.io/23700 |
| Elsődleges magyar definícióval egyezik | Φ₀ = 47°08′39,8174″, Λ₀ = 19°02′54,8584″, m₀ = 0,99993, X_EOV = x + 200000, Y_EOV = y + 650000 | MFTTT/BME előadásanyag (Mihály Sz.) |
| Gauss-gömb | R = 6 379 743,001 m, normálparallelkör 47°10′00″ | ugyanott |

**Ismert korlát.** A PROJ `somerc` az EOV-t kb. **1,5 mm** maradékkal közelíti,
mert az EOV konstrukciójában a Gauss-gömb normálparallelköre (47°10′) és a
vetületi kezdőpont gömbi szélessége (47°06′) egymástól függetlenek, amit a
`somerc` nem tud kifejezni. (Molnár G. & Tóth S., FIG 2022.) Ez a plugin
céljaira elhanyagolható.

### 1.3. Gauss–Krüger bejegyzések (`gk_s42_83_zone3/4`, `gk_s42_58_zone3/4`)

| Bejegyzés | EPSG | Középmeridián | Forrás |
|---|---|---|---|
| `gk_s42_83_zone3` | 3835 | 15°E | https://epsg.io/3835 |
| `gk_s42_83_zone4` | 3836 | 21°E | https://epsg.io/3836 |
| `gk_s42_58_zone3` | 3333 | 15°E | https://epsg.io/3333 |
| `gk_s42_58_zone4` | 3334 | 21°E | https://epsg.io/3334 |

*   Datum: S-42 (Pulkovo 1942), Kraszovszkij 1940 ellipszoid, 6 fokos zónák.
*   Magyarországot a **3. és a 4. zóna** fedi, határuk **18°E**. Források:
    Varga J. (BME) topográfiai jegyzet; Völgyesi L.: `gkvetful.pdf`;
    Timár G., Kubány Cs., Molnár G. (2003), Geodézia és Kartográfia 55(7)
    (a NIMA-féle magyarországi 3 paraméteres eltolás: 28, −121, −77 m —
    ez pontosan egyezik az EPSG:3836 `towgs84` értékeivel).
*   **Fontos:** az **EPSG:28403 elavult**, az **EPSG:28404 pedig nem fedi
    Magyarországot** (érvényességi területe Belarusz, a Baltikum és Ukrajna).
    Ezért ezeket a plugin szándékosan **nem** használja.
*   Nincs Magyarország nevét viselő EPSG-kód Gauss–Krügerre; az
    ESRI:37257 „S-42 Hungary” csak **geografikus** CRS, vetületi változata
    nincs, és `towgs84` sincs hozzá publikálva.

### 1.4. UTM bejegyzések

| Bejegyzés | EPSG | Középmeridián | Forrás |
|---|---|---|---|
| `etrs89_utm33n` | 25833 | 15°E | https://epsg.io/25833 |
| `etrs89_utm34n` | 25834 | 21°E | https://epsg.io/25834 |
| `wgs84_utm33n` | 32633 | 15°E | https://epsg.io/32633 |
| `wgs84_utm34n` | 32634 | 21°E | https://epsg.io/32634 |

*   Zónahatár **18°E**; Magyarország 16,11°E–22,90°E között fekszik, tehát a
    nyugati harmada a 33., a keleti kétharmada – Budapesttel együtt – a 34.
    zónába esik.
*   **Megjegyzés az EPSG metaadatokról:** az EPSG *országlistája* az
    ETRS89/UTM 33N és 34N bejegyzéseknél nem sorolja fel Magyarországot, a
    kiterjedési poligon viszont lefedi. A plugin ezért **befoglaló téglalap
    alapján** szűr, nem országlista alapján.

### 1.5. `her`, `hkr`, `hdr` (HÉR, HKR, HDR)
**Magyar hengervetületi rendszerek (1908–1959)**

Elsődleges forrás: **Timár G., Molnár G., Márta G. (2003)**, Geodézia és
Kartográfia **55(3): 16–21**, 18. o. és 1. táblázat.
<http://lazarus.elte.hu/puff/Geodezia_es_Kartografia_archiv/FOMI_szerverrol/geodkart/magyar/szaklap/2003/03/4.pdf>

| Paraméter | HÉR | HKR | HDR |
|---|---|---|---|
| Vetületi középpont Φ (ellipszoidi) | 48°42′56,31789″ | 47°08′46,72658″ | 45°34′36,58682″ |
| Vetületi középpont Λ (Greenwich) | 19°02′56,9441″ | 19°02′56,9441″ | 19°02′56,9441″ |
| k₀ | 1 | 1 | 1 |
| x₀ = y₀ | 0 | 0 | 0 |
| Hotine-parametrizáláshoz („Erdas”) False Easting | −10 021 876,015 m | −10 020 047,154 m | −10 018 211,249 m |
| Hotine False Northing | 0 | 0 | 0 |

*   **Vetületi típus:** ferdetengelyű, érintő, szögtartó hengervetület. A cikk
    „Hotine Oblique Mercator”, „Laborde”, ill. „Rectified Skew Orthomorphic”
    néven hivatkozza; a PROJ-megfelelő a `somerc`, EPSG-metódus **9815**
    (azimut 90°, rektifikálási szög 90°).
*   **Ellipszoid / dátum:** Bessel 1841 / **HD1909** (Fasching-féle elforgatott
    dátum).
*   **Dátumátszámítás HD1909 → WGS84** (1. táblázat 5. sor): 595,48; 121,69;
    515,35 m; forgatások *coordinate frame* konvencióban −4,115″; +2,9383″;
    −0,853″; k = −3,408 ppm. PROJ `+towgs84` (*position vector*) alakban:
    `595.48,121.69,515.35,4.115,-2.9383,0.853,-3.408`.
*   **Közvetlenül HD72-be** (1. táblázat 2. sor): 542,80; 192,88; 529,32 m;
    −4,427″; +2,832″; −1,226″; k = −4,427 ppm.
*   **Zónahatárok** (előzetes prioritás, nem kizárás): HÉR 47°55′-tól északra;
    HKR 46°22′–47°55′; HDR 46°22′-tól délre.
*   **Tengelytájolás:** délnyugati (X dél, Y nyugat). A katalógus ÉK-tájolású
    WKT-t szállít; a különbséget a raszterillesztés elnyeli.

**Független numerikus ellenőrzés.** A cikk Hotine-parametrizáláshoz megadott
False Easting értékei **milliméterre** megegyeznek a −R·π/2 értékkel, ahol
R = a·√(1−e²)/(1−e²·sin²Φ₀) a vetületi középpont szélességén vett Gauss-féle
középsugár:

| Rendszer | −R·π/2 (számított) | cikkbeli False Easting | eltérés |
|---|---|---|---|
| HÉR | −10 021 876,015 m | −10 021 876,015 m | 0,000 m |
| HKR | −10 020 047,154 m | −10 020 047,154 m | 0,000 m |
| HDR | −10 018 211,249 m | −10 018 211,249 m | 0,000 m |

Ez igazolja, hogy a kezdővonal azimutja pontosan 90°, a gömbsugár pedig a
vetületi középpont szélességén vett érték – vagyis a rendszer a `somerc`
(Rosenmund-féle) konstrukció, nem pedig valamely más ferde Mercator-változat.
Az ellenőrzést a `tests/test_crs_roundtrip.py` regressziós tesztként futtatja.

**Fenntartott korlátok.**

1.  A vetületi középpont szélessége és a normálparalel a valóságban **nem**
    esik egybe (a középpontok a normálparalelektől északra – SZT, HÉR, HKR –,
    illetve délre – HDR – vannak). A GIS-szoftverek ezt azonosnak tételezik
    fel; a cikk szerint az ebből eredő hiba a földrajzi ↔ vetületi oda-vissza
    számításban legfeljebb 2,5 cm (HÉR), 1,7 cm (SZT) és fél cm (HKR, HDR).
2.  A vetületi középpont **greenwichi** hosszúságára a szerzők sem találtak
    egységes definíciót, ezért a 19°02′56,9441″ értéket önkényesen, de a
    dátumparaméterekkel **együtt**, 66 alappontra illesztve rögzítették.
    A vetületi hosszúságot és a dátumparamétereket ezért csak együtt szabad
    használni; más forrásból vett értékkel keverve több száz méteres hiba
    keletkezik.
3.  A dátumátszámítás hibája a cikk saját mérése szerint az átlagos vízszintes
    eltérésben 1,5 m, maximumban 4,5 m (a 3. sorszámú, tisztán elforgatási
    jellegű transzformációnál); a HD72→ETRS89 lépés ehhez átlagosan további
    2 m-t, maximum 5 m-t ad.

---

## 2. Nem ellenőrzött (`verified: false`), de definícióval szállított bejegyzés

### 2.1. `marosvasarhely_stereo_600k`
**Marosvásárhelyi sztereografikus rendszer**

| Paraméter | Érték | Forrás |
|---|---|---|
| Alappont | Kesztej-hegy | ICA Adv. 4:13 (2023) |
| φ₀ | 46°33′06,4273″ | ugyanott |
| λ₀ (Ferro) | 42°03′20,9550″ | ugyanott |
| λ₀ (Greenwich) | 24°23′34,9350″ | ugyanott |
| k₀ | 1 | ugyanott |
| x₀ = y₀ | 600 000 m | ugyanott |
| Ellipszoid | Bessel 1841 | ugyanott |
| Dátumátszámítás | 588,85; −162,55; 580,45; −14,002; −6,350; −16,231; 0 | ugyanott |

**Miért `verified: false`?** A **vetületi** paraméterek jól alátámasztottak, a
**dátum** paraméterei viszont a forrás saját közlése szerint mindössze egyetlen
ellenőrző pontból származnak, a léptéktényezőt adathiány miatt nullára
rögzítették, és a közölt pontosság jellemzően 15 m körüli. Mai magyarországi
települést ábrázoló kataszteri térképnél ez a jelölt területileg sem indokolt,
ezért alapból nincs engedélyezve.

### 2.2. `bov_budapest` — Budapesti Önálló Vetületi rendszer (BÖV)

| Paraméter | Érték | Forrás |
|---|---|---|
| Vetület | sztereografikus vetítés a régi magyar Gauss-gömbről | Varga J. (BME): http://www.agt.bme.hu/staff_h/varga/vetulettan/katvet.html |
| Alapfelület, kezdőpont, tengelytájolás | **megegyezik** a budapesti sztereografikus (országos) rendszerével | ugyanott |
| x₀ = y₀ | **0** – „a Gellért-hegyi alappont a koordináta-rendszer origója, ott mind a keleti, mind az északi koordinátaérték nulla” | Timár G. és mtsai (2024): Catastrum 11(1): 41–48, https://epa.oszk.hu/04300/04359/00039/pdf/EPA04359_catastrum_2024_01_041-048.pdf |
| Ellipszoid / dátum | Bessel 1841, pre-HD72 magyar dátum | ugyanott |
| Szelvényméretarányok | 1:1000 (800 × 600 m) és 1:5000 (1600 × 2400 m) | Catastrum 11(1), 2024 |
| Korszak | városi háromszögelés az 1930-as években; felmérés 1941–1977; szelvények 1944–1986 | katvet.html + Catastrum 11(1), 2024 |

**Miért `verified: false`, holott minden komponens forrásolt?**

1. **Publikált BÖV PROJ-definíció nem létezik.** A katalógusban szereplő
   definíció **származtatott**: a forrásolt komponensekből állítottuk össze.
2. **A BÖV önálló háromszögelési hálózaton áll.** Varga J. kifejezetten
   rögzíti, hogy a síkkoordináták az eltérő hálózat miatt kis mértékben
   eltérnek az országos rendszerétől, és „az átszámítás csak azonos pontok
   felhasználásával – nem szabatos módon – végezhető”. Ezt egy PROJ-string
   elvileg sem tudja modellezni.
3. **A BME hivatalos BÖV→EOV szolgáltatása ötödfokú polinomot használ**
   (Gellérthegy 20 km-es környezetében, centiméteres megbízhatósággal):
   https://www.agt.bme.hu/on_line/bov2eov/bov2eov_doc.html — a polinom
   együtthatói nincsenek publikálva.
4. **Ellentmondás a tengelytájolásban:** Varga délnyugati tájolást ír le
   (X dél, Y nyugat), a validált PROJ-string viszont alapértelmezett
   kelet/észak tengelyeket használ. Ezt nem oldottuk fel csendben, hanem
   figyelmeztetésként rögzítettük.
5. **Nincs EPSG- vagy ESRI-kód** sem a BÖV-re, sem a budapesti
   sztereografikusra (epsg.io keresés: 0 találat).

**Következmény a pluginban:** a BÖV külön jelölt marad az STG mellett, csak
Budapest területén kap magas prioritást, és **automatikus export nem
készíthető belőle** – kizárólag kifejezett felhasználói jóváhagyással.

---

## 3. Definíció nélkül szállított bejegyzések

Ezeknél a `definition` mező **szándékosan üres**. Az alábbi leírás megadja,
amit hitelesen tudunk, és amit nem.

> A HÉR/HKR/HDR bejegyzések a Timár–Molnár–Márta (2003) cikk beszerzése óta
> hiteles paraméterezésűek; leírásuk az **1.5.** szakaszban található.

### 3.1. `ivanic_cassini`
**Ivanicsi (Kloštar Ivanić) rendszer**

**Fontos pontosítás:** ez **nem** sztereografikus rendszer. A szakirodalom
szerint „vetület nélküli”, azaz Cassini-vetületű rendszer, a Kloštar Ivanić-i
kolostortorony kezdőponttal; nincs bizonyíték arra, hogy sztereografikus
rendszert építettek volna ki hozzá.

*   Használat: 1855–1863-tól, Horvát–Szlavónország, a Határőrvidék és a
    Muraköz kataszteri felmérése. A mai Magyarország területéből néhány tíz km²
    esik ide.
*   Forrás: Timár G. (2024): *A mai Magyarország kataszteri térképei az
    ivanicsi rendszerben.* Catastrum 11(2): 39–46.
    <https://real.mtak.hu/233154/>
*   **A kezdőpont koordinátáira talált másodlagos forrás hosszúsági értéke
    ellentmondásos** (kb. 15 km-rel a település mellé esik), ezért nem került
    be a katalógusba.
*   A paraméterezést tartalmazó elsődleges forrás: Timár G., Markovinović D.,
    Kovács B. (2006): *Az ivanicsi (ivanići) rendszer paraméterezése a
    térinformatikai alkalmazásokban.* Geodézia és Kartográfia 58(8): 27–31.

---

## 4. Miért nem szerepel a katalógusban a Gusterberg és a St. Stephan rendszer?

Mindkettő Cassini–Soldner rendszer, EPSG-kóddal (Gusterberg Grid: 8040 / 8044
Ferro-változat; St. Stephen Grid (Ferro): 8045), Zach 1812 ellipszoiddal, és
mindkettő EPSG szerinti érvényességi területe **Ausztria és Csehország**, nem
Magyarország. A magyar koronaterületek kataszteri felmérése saját kezdőpontokat
használt (Gellérthegy, Kloštar Ivanić, Kesztej-hegy).

Ha a plugint az egykori Habsburg Birodalom teljes területére kívánja használni,
ezeket a *Jelölt vetületek* lapon néhány kattintással hozzáadhatja a QGIS
CRS-választójából (EPSG:8044, EPSG:8045).

---

## 5. Dátumátszámítások összefoglalása

| Dátum | Paraméterek | Konvenció | Forrás |
|---|---|---|---|
| HD1863 (budapesti sztereografikus, **katonai** +500 km változat) | 595,75; 121,09; 515,50; 8,2270; −1,5193; −5,0121; −2,6729 | PROJ `+towgs84` (position vector) | ICA Adv. 4:13 (2023) |
| HD1863 (budapesti sztereografikus, **polgári** változat) | 595,75; 121,09; 515,40; 8,226; −1,5193; 5,541; −7,371 | PROJ `+towgs84` (position vector) | Timár et al. (2003), 1. táblázat 4. sor |
| Marosvásárhelyi helyi dátum | 588,85; −162,55; 580,45; −14,002; −6,350; −16,231; 0 | PROJ `+towgs84` | ugyanott |
| HD1909 (EPSG:3819) | dX 595,48; dY 121,69; dZ 515,35; rX −4,115″; rY 2,9383″; rZ −0,853″; ds −3,408 ppm; pontosság 3,0 m | **coordinate frame** (EPSG) | EPSG regiszter |
| HD72 (EPSG:23700) | 52,17; −71,82; −14,9; 0; 0; 0; 0 | PROJ | EPSG regiszter |

> A HD1909 paraméterei **nem** helyettesíthetők a HD1863 értékeivel: az
> eltolások kb. 1 méterrel, a forgatások érdemben eltérnek.

**Független megerősítés a konvenciókról.** Az EPSG regiszter HD1909-hez
tartozó értékei számjegyre megegyeznek a Timár et al. (2003) 1. táblázat
5. sorával, és a regiszter is *coordinate frame* konvenciót jelöl. Ez
megerősíti, hogy a PROJ `+towgs84` / EPSG:9606 (*position vector*) alakhoz a
három forgatási tag előjelét meg kell fordítani – a katalógus így jár el.

---

## 6. Hogyan egészítse ki a katalógust

1. Szerezze be a hiteles paramétereket a fenti hivatkozott forrásokból.
2. A *Jelölt vetületek* lapon → **Definíció beillesztése…**
3. Adja meg a WKT2:2019 vagy PROJJSON definíciót (egyszerű PROJ-string csak
   kompatibilitási tartalék legyen).
4. Töltse ki a **Forrás** mezőt, és csak akkor pipálja be az „ellenőrzött”
   jelölőt, ha minden paraméter hiteles, hivatkozott geodéziai forrásból
   származik.
5. **Kiválasztott validálása** – ellenőrizze a forward/inverz transzformációt,
   a round-trip hibát és a területi érvényességet.
6. **Katalógus exportálása…** – így a kiegészített katalógus megosztható.
