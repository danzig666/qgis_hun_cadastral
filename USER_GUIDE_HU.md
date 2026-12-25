# Kataszteri vetületfelismerő — magyar használati útmutató

Hungarian Cadastral CRS Detector 1.1.0

---

## Tartalom

1. [Telepítés](#1-telepítés)
2. [Raszterek hozzáadása](#2-raszterek-hozzáadása)
3. [Kontrollpontok kijelölése](#3-kontrollpontok-kijelölése)
4. [Megfelelő kontrollpontok kiválasztása](#4-megfelelő-kontrollpontok-kiválasztása)
5. [Vetületjelöltek kezelése](#5-vetületjelöltek-kezelése)
6. [Az elemzés futtatása](#6-az-elemzés-futtatása)
7. [A rangsor értelmezése](#7-a-rangsor-értelmezése)
8. [Bizonyossági kategóriák](#8-bizonyossági-kategóriák)
9. [Georeferálás](#9-georeferálás)
10. [EOV-export](#10-eov-export)
11. [A TPS és a polinomos korrekció veszélyei](#11-a-tps-és-a-polinomos-korrekció-veszélyei)
12. [Több raszter kezelése](#12-több-raszter-kezelése)
13. [Hibakeresés](#13-hibakeresés)
14. [Jelentések](#14-jelentések)
15. [Korlátozások](#15-korlátozások)
16. [Magyarországon előforduló kataszteri és topográfiai vetületek](#16-magyarországon-előforduló-kataszteri-és-topográfiai-vetületek)

---

## 1. Telepítés

**ZIP-ből:** QGIS → *Bővítmények* → *Bővítmények kezelése és telepítése* →
*Telepítés ZIP-fájlból* → válassza ki a `hungarian_cadastral_crs_detector.zip`
fájlt.

**Kézzel:** másolja a `hungarian_cadastral_crs_detector` mappát a QGIS
profilkönyvtárának `python/plugins` mappájába, majd indítsa újra a QGIS-t.

A telepítés után a *Raszter* menüben és az eszköztáron megjelenik a
**Kataszteri vetületfelismerő** ikon, a Processing eszköztárban pedig a
„Kataszteri vetületfelismerő” szolgáltató.

**Követelmények:** QGIS 3.34 vagy újabb. Nincs szükség internetkapcsolatra,
és nem kell semmilyen külön Python-csomagot telepíteni.

---

## 2. Raszterek hozzáadása

A **1. Raszterek** lapon:

*   **Raszter hozzáadása…** / **Több raszter hozzáadása…** – egy vagy több
    szkennelt szelvény betöltése.
*   **Eltávolítás** – a raszter és a hozzá tartozó pontok törlése.
*   **Átnevezés…** – megjelenítési név módosítása (a jelentésben és a
    fájlnevekben ez jelenik meg).
*   **Láthatóság a projektben** – a raszter be-/kikapcsolása a QGIS
    rétegfájában.

A táblázat megmutatja a raszter méretét, sávszámát, DPI-jét, NoData- és
alfaértékeit, valamint az esetleges **hozzávetőleges georeferáltságot**
(közelítő CRS és geotranszformáció).

> Ha korábban már hozzávetőlegesen az EOV-térkép alá helyezte a rasztert, a
> plugin ezt felismeri és megjeleníti, de **nem tekinti bizonyítéknak** a
> vetület azonosításakor, és nem befolyásolja a statisztikai rangsort.

Nagy állományoknál a nézet nem tölti be a teljes rasztert a memóriába: mindig
csak a látható ablakot olvassa be, a képernyő felbontására kicsinyítve. Ha a
raszterhez tartozik piramis (overviews), a megjelenítés érezhetően gyorsabb.
Piramist a QGIS *Rétegtulajdonságok → Piramisok* fülén készíthet.

---

## 3. Kontrollpontok kijelölése

A **2. Illesztőpontok** lapon.

### Pontpár felvétele

1. Válassza ki a fenti legördülőben a rasztert.
2. Kapcsolja be az **Új pontpár** gombot.
3. **1. lépés:** kattintson a szkennelt raszteren a pont helyére.
4. **2. lépés:** kattintson ugyanarra a pontra a **QGIS fő térképi vásznán**.
   (Jobb gomb: mégse.)

A raszteres kattintás **valódi pixel- és sorkoordinátát** rögzít, nem
képernyőkoordinátát. A referencia-pontot a plugin a projekt CRS-étől
függetlenül **mindig EPSG:23700-ba alakítja**.

### További műveletek

| Gomb | Funkció |
|---|---|
| **Kézi koordinátabevitel…** | pixel/sor és EOV keleti/északi számszerű megadása |
| **Visszavonás** | az utoljára felvett pont törlése |
| **Pont törlése** | a táblázatban kijelölt pontok törlése |
| **Kijelöltek ki-/bekapcsolása** | pontok ideiglenes kizárása az elemzésből |
| **Import…** | CSV, TSV, QGIS Georeferencer `.points`, GeoPackage, JSON |
| **CSV-export…** | a plugin saját CSV-formátuma |
| **Másolás** | a táblázat (vagy a kijelölés) vágólapra |

A raszternézeten a pontok **húzhatók** (mozgatás), és kattintással
kiválaszthatók; a kiválasztott pont a táblázatban is kijelölődik.

### Az illesztőpont-táblázat

Oszlopai: engedélyezve, raszter neve, pontazonosító, pixel, sor, EOV keleti,
EOV északi, súly, szerep, megjegyzés, automatikus outlier-jelölés, keleti hiba,
északi hiba, teljes hiba, standardizált hiba. A táblázat rendezhető, szűrhető,
másolható és CSV-be exportálható; a több soros kijelölés támogatott.

A hibaoszlopok az elemzés lefutása után a **kiválasztott jelölt** elsődleges
modelljének maradékhibáit mutatják. A kiugró pontok sora halványpirosan
kiemelve jelenik meg.

### Szerepek

*   **kontrollpont** – részt vesz az illesztésben,
*   **ellenőrzőpont** – felvehető olyan pont is, amelyet elsősorban
    ellenőrzésre szán; a szerep a jelentésben és a CSV-ben megjelenik.

---

## 4. Megfelelő kontrollpontok kiválasztása

Jó illesztőpont az, amely **azonos, változatlan terepi objektumot** jelöl a
történeti térképen és a mai referencián:

*   régi épületek sarkai, templomok, kápolnák, útkereszteződések geometriai
    metszéspontja,
*   hosszú, egyenes telekhatárok metszéspontja,
*   hidak, gátak, régi kutak.

**Kerülje**: időközben átépült területeket, fasorokat, partvonalakat,
digitalizált vonalak „körülbelüli” metszéspontjait.

### Mennyi pont kell?

*   **abszolút minimum:** 8 pont raszterenként,
*   **ajánlott:** 20–50 pont raszterenként,
*   egyenletesen elosztva, a szelvény **széleit is** lefedve.

### Az automatikus eloszlás-ellenőrzés

A táblázat alatt a plugin folyamatosan kiírja a lefedettségi diagnosztikát, és
jelzi, ha:

*   túl kevés a pont,
*   a pontok közel kollineárisak,
*   a pontok egy területre tömörülnek,
*   a raszter szélei hiányosan lefedettek,
*   valamelyik raszteren túl kevés pont van,
*   túl nagy a kontrollpontmentes terület,
*   túl sok az egymáshoz nagyon közeli pont.

Számított mutatók: a GCP-k konvex burkának területe, ennek aránya a raszter
teljes területéhez, legközelebbi szomszéd távolságok, a koordinátamátrix
kondíciószáma, raszterenkénti pontszám és lefedettség.

> Ezek **diagnosztikák**, nem földmérési pontossági garanciák.

---

## 5. Vetületjelöltek kezelése

A **3. Jelölt vetületek** lapon a katalógus jelöltjei **összecsukható
csoportokban** szerepelnek (lásd a [16.1. pontot](#161-a-jelöltek-csoportjai)).
A csoport jelölőnégyzete az egész csoportot ki- és bekapcsolja.

### A térkép ismert adatai

A lap tetején opcionálisan megadhatja:

*   a **térkép típusát** (automatikus/ismeretlen, kataszteri, topográfiai,
    katonai, városi felmérési, egyéb);
*   a **névleges méretarányt** (1:500 … 1:25 000, egyéb, ismeretlen);
*   az **eredeti felmérés évét**, a **kiadás/másolás évét** és az **utolsó
    változásvezetés évét** – mindegyiknél választható a „nem ismert”.

> Ezek az adatok **kizárólag** a jelöltek felületi sorrendjét és az „ajánlott
> jelöltek” listát befolyásolják. A statisztikai rangsort soha nem írják
> felül, és **egy 1975 utáni kiadási év sem zár ki történeti vetületet**.

### Ajánlott jelöltek kiválasztása

Az **Ajánlott jelöltek kiválasztása** gomb az alábbiak alapján állítja be a
listát:

*   az EOV-pontok földrajzi helyzete (centroid, befoglaló téglalap);
*   Budapest területére esik-e a raszter (a BÖV jelölthöz);
*   melyik UTM- és Gauss–Krüger-zónába esik a terület;
*   a megadott térképtípus, méretarány és évszámok;
*   a bekapcsolt csoportok.

A javaslat után a listát kézzel bármikor módosíthatja.

A jelölőnégyzettel engedélyezi vagy tiltja az egyes jelölteket.

A színkódolás:

*   **fehér háttér** – ellenőrzött definíció,
*   **halvány sárga** – nem ellenőrzött (`verified: false`) definíció,
*   **szürke** – a definíció hiányzik, a jelölt nem engedélyezhető,
*   **narancs betűszín** – a pontfelhő a jelölt érvényességi területén kívül
    esik.

A táblázat alatti panel részletesen megmutatja a jelölt paramétereinek
**forrásmegjelölését**.

### Műveletek

| Gomb | Funkció |
|---|---|
| **Hozzáadás QGIS CRS-választóból…** | bármely QGIS-ben ismert CRS felvétele jelöltként |
| **Definíció beillesztése…** | WKT2, PROJJSON, PROJ vagy EPSG definíció megadása |
| **PROJ-pipeline megadása…** | explicit jelölt → EPSG:23700 koordinátaművelet |
| **Kiválasztott validálása** | forward/inverz transzformáció, round-trip hiba, területi ellenőrzés |
| **Gauss-gömb rekonstrukció…** | hiányzó `lat_0` közelítése dokumentált konstrukcióból |
| **Törlés** | jelölt eltávolítása |
| **Katalógus importálása / exportálása…** | saját katalógus kezelése |

### Miért üres néhány definíció?

A plugin alapelve, hogy **nem talál ki vetületi vagy dátumparamétereket**.
Jelenleg egyetlen ilyen bejegyzés maradt: az **ivanicsi (Cassini) rendszer**,
amelyhez a szükséges paraméterek (a kezdőpont hiteles koordinátái, az
`x_0`/`y_0` konvenció, a dátumátszámítás) nem voltak ellenőrzött, hivatkozható
forrásból megszerezhetők. Ilyenkor a `definition` mező **szándékosan üres**, és
a bejegyzés tartalmazza:

*   amit hitelesen tudunk (vetületi típus, kezdőpont, korszak),
*   hogy pontosan mi hiányzik,
*   melyik forrásból pótolható.

Lásd a `FORRASOK.md` fájlt.

### A „Gauss-gömb alapú rekonstrukció” eszköz

A magyar hengervetületi rendszerek irodalmi kezdőszélessége **gömbi**
szélesség az első magyar Gauss-gömbön (R = 6 378 512,966 m), a PROJ `somerc`
vetülete viszont **ellipszoidi** `lat_0` értéket vár. A kettő között az EOV
példáján 2′39,8″ ≈ 5 km az eltérés, tehát a gömbi érték közvetlen
behelyettesítése hibás lenne.

Az eszköz a dokumentált konstrukcióból (Gauss-gömb sugara → normálparallelkör →
szögtartó szélességleképezés inverze) kiszámít egy ellipszoidi `lat_0`
becslést. A módszer helyességét az EOV ismert adatain ellenőrizzük (a
6 379 743,001 m gömbsugárból pontosan 47°10′00″ normálparallelkör adódik) — de
az eredmény **rekonstrukció, nem hiteles paraméter**, ezért:

*   a létrejövő jelölt neve tartalmazza a „REKONSTRUÁLT” szót,
*   `verified: false`,
*   alapból nincs engedélyezve,
*   kimenetet csak kifejezett jóváhagyással készít belőle a plugin.

### Területi előszűrés

A plugin az EOV-pontfelhő centroidját WGS84-be alakítja, és összeveti a jelölt
`area_of_use` értékével. A területen kívüli jelöltek figyelmeztetést kapnak, de
kérésre lefuttathatók. **A területi kizárás önmagában nem írja felül a
tényleges pontillesztési eredményt**: csak akkor számít, ha két jelölt
statisztikailag megkülönböztethetetlen.

---

## 6. Az elemzés futtatása

A **4. Elemzés** lapon:

| Beállítás | Jelentés |
|---|---|
| **Illesztési modellek** | Helmert, affin, vagy mindkettő (ajánlott) |
| **Keresztvalidáció** | automatikus / leave-one-out / térbeli blokkos / raszterenkénti kihagyás |
| **Térbeli foldok** | a blokkok száma (alapértelmezés 5) |
| **Bootstrap-ismétlések** | 0 = kikapcsolva; alapértelmezés 500 |
| **Gyors előnézeti mód** | kevesebb ismétlés, gyorsabb eredmény |
| **Raszterek súlyozása** | pontszám szerinti / raszterenként azonos / területi kiterjedés szerinti |
| **Kimeneti mappa** | ide kerülnek a jelentések és a raszterkimenetek |

A **Futtatás** gomb csak akkor aktív, ha van legalább egy raszter, elegendő
aktív GCP, érvényes EOV-koordináták, legalább egy érvényes jelölt, és a
kimeneti mappa írható. A hiányzó feltételeket a gomb alatt felsorolja a plugin.

Az elemzés háttérszálon fut (`QgsTask`): a folyamatjelző mutatja az állapotot,
a **Megszakítás** gombbal bármikor leállítható, és a részleges kimenet sosem
marad végleges fájlnév alatt.

### Haladó paraméterek (7. Beállítások lap)

*   robusztus súlyfüggvény (Huber / Tukey / nincs), Huber `k`, Tukey `c`,
    IRLS-iterációk;
*   RANSAC iterációszám, küszöb EOV-méterben, minimális inlier-arány,
    **véletlenmag** (alapértelmezett maggal az eredmény reprodukálható);
*   tükrözésvizsgálat be-/kikapcsolása;
*   a bizonyossági küszöbök;
*   az összetett pontszám komponenssúlyai;
*   projekt mentése / betöltése (JSON), a saját jelöltekkel együtt.

---

## 7. A rangsor értelmezése

A **5. Eredmények** lap rangsortáblája:

| Oszlop | Jelentés |
|---|---|
| **Helmert CV-RMSE** | a robusztus, térbeli keresztvalidációs EOV-hiba – **ez az elsődleges rangsorolási változó** |
| **Affin CV-RMSE** | ugyanaz az affin modellel |
| **Medián, P95, Max** | a hibaeloszlás jellemzői |
| **Inlier-arány** | a nem kiugrónak minősített pontok aránya |
| **Residual-trend** | 0 = szerkezet nélküli hiba, 1 = teljesen rendezett hibamező |
| **Affin anizotrópia** | a két főirányú méretarány hányadosa (1 = izotróp) |
| **Bootstrap P(best)** | a jelölt milyen arányban lett első a bootstrap-ismétlésekben |
| **Transzformáció** | van-e működő jelölt → EOV koordinátaművelet |

### A rangsorolás pontos logikája

1. Elsődlegesen a **robusztus, térbeli keresztvalidációs EOV-RMSE** dönt.
2. Ha két jelölt hibája **2%-on és 0,25 méteren belül** megegyezik,
   döntetlennek tekintjük őket, és a másodlagos szempontok sorrendjében
   döntünk: területi megfelelőség → P95 → residual-trend → affin anizotrópia →
   nyírás → inlier-arány → bootstrap-stabilitás → ellenőrzött definíció.
3. Az **összetett pontszám** csak tájékoztató; képlete dokumentált, súlyai
   módosíthatók, és soha nem takarja el, hogy két jelölt gyakorlatilag azonos
   hibát ad.

### Matematikailag egyenértékű jelöltek

Ha két jelölt ugyanazt a vetületet írja le eltérő hamis kezdőponttal (például
a budapesti sztereografikus rendszer +500 km-es és eltolás nélküli változata),
a Helmert-illesztés eltolása elnyeli a különbséget, és a maradékhibák
**pontonként azonosak**. A plugin ezeket egyetlen **egyenértékűségi
csoportként** kezeli: a bootstrap-győzelmi arányukat összegzi, és a
„második helyezettet” a csoporton kívülről választja. Enélkül két azonos jelölt
kölcsönösen elrontaná egymás bizonyosságát.

A közülük való választás **nem statisztikai, hanem forráskritikai kérdés**: azt
kell eldönteni, hogy a konkrét szelvényen alkalmaztak-e 500 km-es eltolást.

### Miért fontos a residual-trend?

A hibás vetület gyakran nem egyszerűen nagyobb *véletlen* hibát okoz, hanem
térben **rendezett** hibamezőt. Ezért a plugin kiszámítja a residualok
korrelációját a koordinátákkal, a centroidtól mért távolsággal, a lineáris és
másodfokú residual-trendet, valamint a raszterenkénti hibairányokat. A
másodfokú residual-modellt **csak diagnosztikára** használjuk; a
vetületfelismeréshez használt pontokat soha nem javítjuk vele.

A **Residual-rétegek a projektbe** gombbal EOV-rendszerű pont- és vonalréteg
készül; a vonal a tényleges ponttól a becsült pont felé mutat. A hibavektorok
nagyítási szorzóját a réteg szimbológiájában állíthatja — ez **csak a
megjelenítést** módosítja, az adatot nem.

---

## 8. Bizonyossági kategóriák

| Kategória | Felirat | Feltételek (alapértelmezetten) |
|---|---|---|
| **Magas** | „nagy valószínűséggel” | bootstrap-győzelmi arány ≥ 0,90; ≥ 15% relatív RMSE-javulás a második jelölthöz képest; a különbség ≥ 1,0 m; nincs súlyos lefedettségi figyelmeztetés; a CRS-definíció ellenőrzött; a jelölt → EOV transzformáció érvényes |
| **Közepes** | „valószínű” | bootstrap-győzelmi arány ≥ 0,70; ≥ 5% előny; a diagnosztikák többsége a legjobb jelöltet támogatja |
| **Bizonytalan** | „nem dönthető el egyértelműen” | a két legjobb eredmény statisztikailag nem különíthető el; instabil bootstrap-rangsor; túl kevés vagy rosszul eloszló pont; a helyi affin nullmodell hasonló vagy jobb eredményt ad |
| **Sikertelen** | „egyik vizsgált jelölt sem megfelelő” | egyik jelölt sem adott érvényes eredményt |

A küszöbök a **Beállítások** lapon módosíthatók.

**A plugin soha nem állítja, hogy a vetület „biztosan” azonosított.**

### Automatikus és kézi kiválasztás

*   **Magas bizonyosság** – a legjobb jelölt automatikusan előkiválasztódik.
*   **Közepes bizonyosság** – megerősítést kérő figyelmeztetés jelenik meg.
*   **Bizonytalan** – automatikus transzformáció **nem indul**.
*   A felhasználó kézzel bármely jelöltet kiválaszthatja, de a jelentésben
    rögzítjük, hogy **kézi felülbírálás** történt.
*   Nem ellenőrzött CRS-definícióból csak az *Exportálás* lapon található
    kifejezett jóváhagyással készíthető kimenet.

Az *Exportálás* lapon bekapcsolható a **„Magas bizonyosságnál automatikusan
indítsa el az exportot”** opció; ez alapértelmezetten **ki van kapcsolva**.

### A helyi affin nullmodell

A `local_affine_null_model` nem valódi CRS. A referencia-pontokat változatlanul,
EOV-ban hagyja, és közvetlenül elsőfokú affin transzformációt illeszt a
pixelkoordinátákról EOV-ra. Ha ez ugyanolyan jó vagy jobb keresztvalidációs
hibát ad, mint a legjobb vetületi jelölt, akkor **az adatok egyetlen konkrét
történeti vetületet sem támasztanak alá** — a plugin ilyenkor bizonytalan
eredményt jelez.

---

## 9. Georeferálás

A **6. Exportálás** lapon.

### A modell megválasztása

A plugin alapértelmezetten a **Helmert-modellt** használja, mert kevés
szabadságfokkal rendelkezik, így kevésbé képes elrejteni a hibás vetületből
származó alakváltozást. **Affin** modellre akkor vált, ha annak ellenőrzési
RMSE-je legalább 0,25 méterrel **és** legalább 15%-kal jobb — ez irányfüggő
szkennelési vagy papírtorzulásra utal. A választást és annak indoklását a
felület és a jelentés is kiírja.

### Beállítások

| Beállítás | Megjegyzés |
|---|---|
| **Újramintavételezés** | vonalas, fekete-fehér kataszteri térképnél `near` vagy `bilinear`; szürkeskálás szkennél `bilinear`. A felület röviden elmagyarázza a különbséget. |
| **Felbontás** | eredeti becsült talajfelbontás / automatikus négyzetes pixel / kézi pixelméret / referenciaraszter pixelmérete (a *Referenciaraszter* mezőben választott, méter alapú raszteré) |
| **Formátum** | GeoTIFF (alapértelmezett, `TILED=YES`, `BIGTIFF=IF_SAFER`, veszteségmentes tömörítés), COG, GeoPackage raszter, VRT |
| **Tömörítés** | DEFLATE / LZW / ZSTD / PACKBITS / NONE. **Veszteséges tömörítés (JPEG, WEBP) nem engedélyezett.** |
| **Belső overviews** | gyorsabb megjelenítés |

A plugin a beállítások alapján kiírja a **várható kimeneti méretet és nyers
fájlméretet**.

### Az első kimenet

`<szelvénynév>_georef_<jelöltazonosító>.tif` — **északra tájolt** GeoTIFF a
kiválasztott **történeti CRS-ben**. Beleíródik a CRS WKT2-definíciója, a
geotranszformáció, a NoData/alfa, a tömörítés, valamint metaadatként a plugin
verziója, a felhasznált GCP-k száma, a választott modell, az RMSE és az
elemzési projekt hivatkozása.

---

## 10. EOV-export

A második kimenet `<szelvénynév>_EOV.tif`, az `EPSG:23700` rendszerben.

A folyamat logikája:

```
szkennelt pixelrács
  → georeferálás a kiválasztott történeti CRS-ben
  → történeti CRS → EOV geodéziai transzformáció
  → EOV GeoTIFF
```

Ez **valódi koordináta-transzformáció**, nem CRS-hozzárendelés, és a köztes
történeti CRS-t soha nem ugorja át a plugin.

Az export után a plugin **visszaméri** a kontroll- és ellenőrzőpontokat a
kimeneti geotranszformáció alapján, és kiírja az így kapott RMSE-t és
maximális hibát — ennek egyeznie kell a jelentésben szereplő értékekkel.
Polinomos és TPS kimenetnél a visszamérés a ténylegesen torzított kimenetre
vonatkozik; a TPS az illesztőpontokon pontosan átmegy, ott a közel nulla hiba
nem a kimenet pontossága.

Ha az elemzés után módosulnak az illesztőpontok vagy eltávolít egy rasztert, az
eredmény csak új elemzés után exportálható.

### Mozaik

Több raszter esetén bekapcsolható a **közös EOV-mozaik**. Kezelhető az
átfedés, a raszterenkénti prioritás, a NoData/alfa és a vágási kiterjedés.

### Fontos technikai megjegyzés a dátumparaméterekről

A történeti dátum → WGS84 → HD72 átszámítás pontossága néhány méter. Ez a
**végeredményt gyakorlatilag nem érinti**, mert a georeferálás az
illesztőpontokhoz van kötve, és a dátumátszámítás oda-vissza (EOV → jelölt CRS
az illesztéskor, jelölt CRS → EOV az exportkor) kiesik. A jelölt vetületek
megkülönböztető ereje a **differenciális** (alakhű) torzításon alapul, nem az
abszolút helyzeten.

---

## 11. A TPS és a polinomos korrekció veszélyei

Három, világosan elkülönített kimeneti mód közül lehet választani:

**A – Vetülethű alapmód (alapértelmezett).**
Helmert vagy elsőfokú affin georeferálás, majd történeti CRS → EOV
transzformáció. Ez az egyetlen mód, amely tisztán vetületi átszámítás.

**B – Enyhe papírtorzulás-korrekció (másodfokú polinom).**
Külön figyelmeztetéssel. A kiválasztott vetület továbbra is dokumentálva marad,
de a kimenet **lokálisan korrigált** állomány.

**C – Gumilemez / TPS-korrekció.**
Csak kifejezett felhasználói választásra, erős figyelmeztetéssel. Ez **helyi
deformáció**, nem vetületi transzformáció.

> **A TPS-sel szinte bármely térkép helyileg ráhúzható a referenciaadatra.**
> Ezért a TPS-eredmény **soha nem használható a vetület azonosítására**, és nem
> bizonyít földmérési pontosságot. A plugin ezért a magasabb fokú modelleket
> nem is engedi be a vetületfelismerés elsődleges pontszámába — kizárólag a
> papír- vagy szkennelési torzulás diagnosztizálására használja őket.

---

## 12. Több raszter kezelése

Több, **azonos történeti vetületben** készült raszter együtt is elemezhető.

*   Minden raszternek saját pixelkoordináta-rendszere és saját Helmert- vagy
    affin paraméterei vannak.
*   A feltételezett történeti vetület **közös**.
*   A vetületi rangsort valamennyi raszter pontjai alapján, együtt határozzuk
    meg.
*   Hogy egyetlen sok ponttal rendelkező raszter ne nyomja el a többit,
    háromféle súlyozás választható: pontszám szerinti, raszterenként azonos,
    területi kiterjedés szerinti.
*   A térbeli foldok lehetőség szerint több rasztert is érintenek; ha ez a
    ponteloszlás miatt nem lehetséges, a plugin figyelmeztet.

### Leave-one-raster-out validáció

Opcionálisan egy teljes raszter kihagyható az összesített modell
kiértékelésekor.

> **Értelmezési korlát:** mivel minden raszternek külön illesztési paraméterei
> vannak, a kihagyott raszter paramétereit **nem** lehet a többi raszterből
> megjósolni. Ez a mutató ezért nem a kihagyott raszter georeferálási hibáját
> méri, hanem azt, hogy a **vetületi jelölt rangsora** mennyire általánosítható
> a raszterek között. A plugin nem jelenít meg értelmetlen mutatót csak azért,
> hogy legyen ilyen eredmény.

Végül minden raszterből külön georeferált GeoTIFF készülhet, továbbá
opcionálisan közös EOV-mozaik.

---

## 13. Hibakeresés

| Tünet | Ok és megoldás |
|---|---|
| A **Futtatás** gomb szürke | A gomb alatt felsorolt feltételek valamelyike nem teljesül (raszter, pontszám, EOV-tartomány, jelölt, írható mappa). |
| „A jelölthöz nem tartozik CRS-definíció” | Az ivanicsi bejegyzés szándékosan definíció nélküli. Illessze be a hiteles definíciót, vagy használja a rekonstrukciós eszközt. |
| „Nincs működő koordinátaművelet …” | A jelölt dátumához nincs érvényes transzformáció. Adjon meg explicit PROJ-pipeline-t, majd validálja. |
| „ballpark” figyelmeztetés | A PROJ csak közelítő transzformációt talált; a geodéziai pontosság nem garantált. |
| Minden jelölt hasonló hibát ad | A terület valószínűleg túl kicsi a megkülönböztetéshez. Vonjon be további szelvényeket. |
| A nullmodell nyer | Az adatok nem támasztanak alá vetületet: ellenőrizze a pontpárosítást, vagy fogadja el, hogy nem dönthető el. |
| „tükrözést igényel” figyelmeztetés | A raszter valószínűleg tükrözve lett beolvasva. Ellenőrizze a szkennelést. |
| Sok kiugró pont | Rossz pontpárosítás vagy időközben megváltozott objektumok. Nézze át a piros hátterű sorokat és a kizárás indokát. |
| Nagyon nagy kimeneti fájl | Válasszon nagyobb pixelméretet, vagy kapcsolja be a COG formátumot. |
| Lassú megjelenítés | Készítsen piramist (overviews) a forrásraszterhez. |
| Ékezetes vagy hosszú útvonal | A plugin UTF-8 útvonalakkal dolgozik; Windowson kerülje a 260 karakternél hosszabb útvonalakat. |

Részletes napló: QGIS → *Napló üzenetek* panel → **HCCD** fül, valamint a
kimeneti mappában a `*_naplo.txt` fájl.

---

## 14. Jelentések

Minden futtatás után elkészül:

1. **HTML-jelentés** – beágyazott SVG-diagramokkal, önálló fájl;
2. **JSON gépi jelentés** – a teljes eredmény strukturáltan;
3. **CSV-rangsor**;
4. **GCP CSV**;
5. **residual GeoPackage** (`residual_points` és `residual_vectors` réteg);
6. a felhasznált **CRS-definíciók másolata** (hash-sel és forrásmegjelöléssel);
7. **futtatási napló**;
8. opcionális PDF, ha extra függőség nélkül előállítható.

A HTML-jelentés tartalmazza a projekt nevét, a dátumot, a QGIS-, GDAL- és
PROJ-verziót, a bemeneti rasztereket, a GCP-k számát, a térbeli lefedettséget,
a kizárt pontokat, a vizsgált CRS-eket, a teljes rangsort, a kiválasztott
CRS-t, a bizonyosságot, a raszterenkénti Helmert- és affin paramétereket, a
residual-statisztikákat, a bootstrap-eredményt, a figyelmeztetéseket, a
kimeneti fájlokat, a kézi felülbírálás tényét, az alkalmazott warp-módot, a
kimeneti CRS WKT2-definícióját, a koordinátaművelet leírását, valamint az
adatminőségi és jogi korlátozásokat.

---

## 15. Korlátozások

*   **A legkisebb matematikai hiba nem automatikusan történeti bizonyíték.**
*   **Egyetlen, néhány kilométeres 1:2880-as szelvényen a jelölt vetületek
    jellemzően nem különíthetők el.** A konform vetületek közötti
    differenciális torzításkülönbség néhány kilométeren a szokásos mérési zaj
    alatt marad. A plugin ilyenkor „nem dönthető el egyértelműen” eredményt ad,
    és ez a **helyes** válasz. Megbízható megkülönböztetéshez több szelvényt
    átfogó, jellemzően több tíz kilométeres kiterjedés szükséges.
*   Hibás vagy időközben megváltozott térképi objektumok torzíthatják az
    eredményt.
*   Egy hibás történeti CRS-definíció **jó GCP-illesztés mellett is** hibás
    transzformációt adhat.
*   TPS-sel szinte bármely térkép helyileg ráhúzható a referenciaadatra, ezért
    a TPS nem használható a vetület azonosítására.
*   A nem ellenőrzött (`verified: false`) jelöltekből készült kimenet geodéziai
    pontossága nem garantált.
*   **A plugin nem helyettesíti a földmérési vagy ingatlan-nyilvántartási
    hitelesítést.**


---

## 16. Magyarországon előforduló kataszteri és topográfiai vetületek

Ez a fejezet a katalógusban szereplő rendszereket mutatja be. **Egyetlen
kiadási évhez sem tartozik egyetlen biztos vetület**: a rendszerek
használati ideje átfedi egymást, a régi szelvényeket pedig évtizedeken át
továbbvezették.

### 16.1. A jelöltek csoportjai

A *Jelölt vetületek* lapon a jelöltek összecsukható csoportokban jelennek meg:

| Csoport | Tartalom | Kataszteri munkafolyamatnál |
|---|---|---|
| **Magyar kataszteri és ingatlan-nyilvántartási rendszerek** | STG, HÉR, HKR, HDR, EOV (+ marosvásárhelyi, ivanicsi) | alapértelmezetten bekapcsolva |
| **Budapesti speciális rendszer** | BÖV | csak Budapest területén |
| **Helyi és vetület nélküli modellek** | VTN, helyi affin nullmodell | mindig bekapcsolva |
| **Topográfiai és katonai rendszerek** | Gauss–Krüger zónánként | alapértelmezetten kikapcsolva |
| **Modern UTM-rendszerek** | ETRS89/UTM és WGS84/UTM 33N, 34N | alapértelmezetten kikapcsolva |
| **Felhasználói CRS-ek** | amit Ön ad hozzá | – |

### 16.2. STG – budapesti sztereografikus rendszer

*   **Mi ez:** a 19. századi országos kataszteri felmérés vetülete, kettős
    (Gauss-gömbön át vezetett) sztereografikus vetítéssel, Gellérthegy
    kezdőponttal, Bessel 1841 ellipszoidon.
*   **Korszak:** kb. 1856–1908 felmérés; a szelvények továbbvezetése a
    2000-es évekig.
*   **Jellemző méretarány:** 1:2880, kisebb részben 1:1440.
*   **Két realizáció:** a **polgári (kataszteri)** változat vetületi
    középpontja 47°29'09,6380" / 19°02'56,9441", eltolás nélkül, HD1863
    dátumon, délnyugati tengelytájolással; a **katonai** változat középpontja
    19°03'07,5533" hosszúságon van, +500 km eltolással, északkeleti
    tájolással, a Gellérthegy Fasching-féle (1909) koordinátáihoz kötött
    dátumrealizáción. A két készletet **nem szabad keverni**.
*   A raszterillesztés szempontjából a kettő gyakorlatilag egyenértékű
    (a definíciók országos rácson 2,3 mm-en belül egymásba vihetők), ezért a
    plugin egy csoportba sorolja őket, és ilyenkor **nem ad „nagy”
    bizonyosságot** – a választás forráskritikai kérdés.
*   **Állapot:** `verified: true` (Timár et al. 2003; ICA Adv. 4:13, 2023).

### 16.3. HÉR, HKR, HDR – hengervetületi rendszerek

*   **Mi ez:** ferdetengelyű, érintő, szögtartó hengervetület (ugyanaz a
    konstrukciós család, mint az EOV), három szélességi zónában, közös
    Gellérthegy-meridiánnal.
*   **Zónák:** HÉR 47°55'-től északra, HKR 46°22'–47°55', HDR 46°22'-től
    délre. A plugin ezt csak **előzetes prioritásként** használja: a másik két
    hengervetületet nem zárja ki.
*   **Korszak:** 1908–1959 felmérés, továbbvezetés az 1990-es évekig.
*   **Paraméterezés:** vetületi középpontok szélessége 48°42'56,31789" (HÉR),
    47°08'46,72658" (HKR) és 45°34'36,58682" (HDR), közös hosszúság
    19°02'56,9441", k₀ = 1, eltolás nélkül, Bessel 1841 ellipszoidon, HD1909
    dátumon. PROJ-megfelelő: `somerc`.
*   **Állapot:** `verified: true`. Forrás: Timár G., Molnár G., Márta G.
    (2003): *A budapesti sztereografikus, ill. a régi magyarországi
    hengervetületek és geodéziai dátumaik paraméterezése a térinformatikai
    gyakorlat számára.* Geodézia és Kartográfia 55(3): 16–21. Részletek és a
    fennálló pontossági korlátok: `FORRASOK.md`, 1.5. szakasz.
*   **Korlát:** a vetületi középpont szélessége és a normálparalel valójában
    nem esik egybe; a GIS-parametrizálás ezt azonosnak veszi, ami legfeljebb
    2,5 cm hibát okoz a koordináta-oda-vissza számításban.

### 16.4. BÖV – Budapesti Önálló Vetületi rendszer

*   **Mi ez:** Budapest **önálló városi** vetületi rendszere, az 1930-as
    években kifejlesztett városi háromszögelési hálózaton.
*   **Miért nem azonos az STG-vel:** az alapfelület, a vetületi kezdőpont és
    a tengelytájolás megegyezik, de a **háromszögelési hálózat különböző**,
    ezért a két rendszer síkkoordinátái kis mértékben eltérnek. Az átszámítás
    közöttük nem szabatos. A BME hivatalos BÖV→EOV szolgáltatása **ötödfokú
    polinomot** használ, nem CRS-műveletet.
*   **Korszak:** felmérés 1941–1977, szelvények 1944–1986.
*   **Jellemző méretarány:** 1:1000 (800 × 600 m szelvények) és 1:5000.
*   **Állapot:** `verified: false` – nincs publikált BÖV PROJ-definíció, ezért
    a szállított definíció **származtatott**, és automatikus export nem
    engedélyezett belőle.
*   A plugin Budapesten kívül alapértelmezés szerint kikapcsolva indítja, de
    manuálisan bármikor bekapcsolható.

### 16.5. EOV – Egységes Országos Vetület

*   **EPSG:23700**, 1975-től napjainkig.
*   Mindig szerepel **kontrolljelöltként**, mert a térkép valóban készülhetett
    EOV-ban, vagy később EOV-ba dolgozhatták át.
*   Ha az EOV nyer, a plugin **közvetlenül** EOV-ban georeferál, és nem végez
    felesleges EOV → EOV újravetítést.
*   **Állapot:** `verified: true`.

### 16.6. VTN – vetület nélküli vagy helyi rendszer

*   **Nem valódi CRS.** Nincs és nem is lesz WKT-, EPSG- vagy PROJ-definíciója.
*   Jelentése: helyi síkkoordináta-rendszer, települési vagy térképművenként
    eltérő koordináta-kezdőponttal; ismeretlen vagy nem országos vetület;
    illetve olyan eset, amelyet egy similarity- vagy affin leképezés jobban
    magyaráz, mint bármely ismert országos CRS.
*   **Két nullmodell van:**
    *   **VTN (helyi similarity)** – eltolás, forgatás, egységes méretarány.
        Ez az **elsődleges** összehasonlítási alap, mert ugyanannyi
        szabadságfoka van, mint a vetületi jelöltek Helmert-modelljének.
    *   **Helyi affin** – plusz külön X/Y skála és nyírás. Ez **diagnosztika**:
        részben elnyeli a papír- és szkennelési torzulást, ezért túl nagy
        szabadságfoka elfedhetné a valódi vetületi eltéréseket.
*   Ha a VTN nyer, a plugin:
    *   **nem** állítja, hogy országos vetületet azonosított;
    *   **nem** végez történeti CRS → EOV geodéziai transzformációt;
    *   csak közvetlen, GCP-alapú EOV-georeferálást kínál fel;
    *   a kimenetet `..._local_gcp_to_EOV.tif` néven és
        „helyi GCP-alapú EOV-illesztés, az eredeti vetület nem azonosítható”
        megjelöléssel készíti el.

### 16.7. Gauss–Krüger

*   A magyar topográfiai és katonai térképezés rendszere, S-42 (Pulkovo 1942)
    dátumon, Kraszovszkij 1940 ellipszoiddal, **6 fokos zónákban**.
*   Magyarországot két zóna fedi, határuk **18°E**: a 3. zóna középmeridiánja
    15°E, a 4. zónáé 21°E.
*   A katalógus **zónánként külön** bejegyzést tartalmaz – „általános
    Gauss–Krüger” modell nem értelmezhető, ezért ilyet a plugin nem tesztel:
    EPSG:3835 és EPSG:3836 (S-42/83), valamint EPSG:3333 és EPSG:3334
    (S-42/58).
*   **Figyelem:** az EPSG:28403 elavult, az EPSG:28404 pedig nem fedi
    Magyarországot – ezeket a plugin szándékosan nem használja.
*   **Korszak:** 1950-es évektől a NATO-kompatibilis UTM-re való áttérésig
    (2004). Jellemző méretarányok: 1:10 000 – 1:100 000.
*   **Állapot:** `verified: true` (EPSG-forrás), de kataszteri
    munkafolyamatnál alapértelmezés szerint kikapcsolva.

### 16.8. ETRS89 / UTM és WGS84 / UTM

*   ETRS89/UTM 33N (EPSG:25833) és 34N (EPSG:25834); WGS84/UTM 33N
    (EPSG:32633) és 34N (EPSG:32634).
*   A zónahatár szintén **18°E**; Magyarország nyugati harmada a 33., keleti
    kétharmada – így Budapest is – a 34. zónába esik.
*   A plugin a pontfelhő centroidjának hosszúsága alapján emeli a releváns
    zóna prioritását; a másik zóna manuálisan továbbra is választható.
*   **Kataszteri térképeknél nem elsődleges jelöltek**, ezért alapértelmezés
    szerint kikapcsolva indulnak.

### 16.9. Amit a fejezet nem állít

*   Nem állítja, hogy egy adott kiadási évhez egyetlen biztos vetület tartozik.
*   Nem állítja, hogy az 1:2880 méretarány bizonyítja a történeti eredetet – a
    méretarány csak utal rá.
*   Nem állítja, hogy a legkisebb hibát adó rendszer a valóban használt
    rendszer: a vetületfelismerés **valószínűségi** eljárás.
*   Külön kell kezelni a **közvetlen GCP-alapú rektifikációt** (a raszter
    ráhúzása a referenciára) és a **valódi CRS-transzformációt** (geodéziai
    átszámítás két definiált rendszer között). Az előbbi mindig elvégezhető, de
    semmit nem bizonyít a vetületről.


