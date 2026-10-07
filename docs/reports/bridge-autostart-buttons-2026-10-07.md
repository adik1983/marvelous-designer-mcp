# Bridge-Autostart, Knöpfe und Erweiterungsrecherche – MD 2026.1.219 (2026-10-07)

Auftrag: (1) prüfen, ob das MCP um weitere Tools erweitert werden kann (Online-, GitHub- und lokale Recherche),
(2) endgültig klären, wie Knöpfe und Knopflöcher platziert werden, (3) einen soliden Weg finden, die Bridge ohne
Klick des Nutzers zu starten. Recherchenotizen der zwei Subagenten liegen nicht im Repository; ihre Kernaussagen mit
Quellen stehen unten.

## 1. Knöpfe und Knopflöcher – endgültiger Stand

| Weg | Status in 2026.1.219 | Beleg |
| --- | --- | --- |
| `AddButtonToPattern` / `AddButtonHoleToPattern` (einzeln) | **unmöglich**: nativer Platzhalter, immer `false` | Binäranalyse ([Slots](../../research/binary-slots-2026.1.219/README.md)); CLO führt beide erst in API V11.0.0 / CLO 2026.1.224 ein – MD 219 hat die Bindung ohne Implementierung |
| `md_button_pairs place/distribute` (`PlaceButtonPairsOnEdge`) | **funktioniert** | live 2026-10-07: 4 Paare, `counts_after` 4/4, Positionen gelesen |
| Einzelner Knopf / einzelnes Loch per Pattern-JSON (`ButtonHeadList` / `ButtonHoleList`) | **funktioniert** (vor dem Drapieren) | live 2026-10-07: +1 Knopf, +1 Loch → `GetButtonPairInfoAsJson` 5/5, Export bestätigt, Loch im 3D-Rendering sichtbar |

Warum es „mal geht, mal nicht“: Die Paar-Funktion hat harte Vorbedingungen, die der Broker vorab prüft und
mit Code ablehnt. Live reproduziert mit zwei Rechtecken:

1. Teile nicht miteinander vernäht → `NOT_SEAM_PAIRED`. Abhilfe: irgendeine Naht zwischen den Teilen; für eine offene
   Knopfleiste ein kurzer „Heftpunkt“ (je eine 6-mm-Innenlinie, miteinander vernäht – so in der Jacke v3).
2. Teile im Anordnungsstil „Curved“ (Standard!) → `CURVED_PATTERN_NOT_SUPPORTED`. Abhilfe: vorher
   `md_arrangement_set shape_style: Flat`, Knöpfe setzen, danach zurück auf Curved und simulieren. Flat platziert das
   Teil in 3D neu, also **vor** dem Drapieren.
3. Kein Knopf-/Lochstil vorhanden → Ablehnung (neue Szenen haben „Default Button“/„Default Buttonhole“).

Danach: `place` mit `distances_mm` (Abstand entlang der Kante ab `edge_origin`, `edge_offset_mm` Einzug von der
Kante) oder `distribute` mit `count` und Rändern. Ergebnis wird über die Zähler verifiziert.

Einzelne Knöpfe ohne Paar: Pattern-JSON exportieren, in `ButtonHeadList`/`ButtonHoleList` des Teils einen Eintrag
`{"fOffSetX": x, "fOffSetY": y, "fAngle": a}` ergänzen (mm im Rahmen von `md_pattern_create`; live passte ein
Knopf auf (100, 200) zum gemessenen Kantenabstand 100 mm), re-importieren. Grenzen (live): der Import **ersetzt die Szene** (Recovery wird vorher gespeichert), setzt die
Anordnung auf Curved zurück, legt einen zweiten Stoff an und verdoppelt die als Innenlinie mitgeführte Kontur (1 → 2
je Teil). MD prüft das JSON nicht. Daher nur für flache Schnitte vor Grafiken/Drapierung. Ein `fAngle` von 90° wurde
übernommen, im 3D-Bild aber nicht sichtbar gedreht – nicht geprüft.

Beobachtung ohne Klärung: Das per Bildschirmaufnahme erfasste 2D-Fenster zeigte den fünften Knopf nicht, auch nicht
nach Speichern/Neuladen, während Datenmodell, JSON-Export und MDs eigenes 3D-Rendering ihn bzw. das Loch zeigten.
Vermutlich zeichnet MD das verdeckte Fenster nicht neu (CLO dokumentiert, dass die Knopf-APIs die Ansichten nicht
aktualisieren). Für Belege `md_view_capture3d` oder die Zähler verwenden, nicht das Fensterbild.

Artefakte: `artifacts/live-2026-10-07/btn-test/` (Pattern-JSON vor/nach, ZPRJ, 3D-Bilder) wurden beim Aufräumen am
2026-10-07 entfernt; das Paar-Export-JSON liegt neu erzeugt unter `tests/fixtures/pattern-review/pairs.json`.

## 2. Bridge ohne Klick starten

### Ergebnis

`md-helper start-persistent` löst **Plugins → Plug-in → Marvelous MCP Bridge** per `AXPress` im *geschlossenen*
Menü aus. Live belegt: kein Menü öffnet sich, MD wird nicht aktiviert, `serving` nach ~2–3,5 s beim ersten
Python-Start einer MD-Sitzung, ~60 ms danach. Der Broker nutzt das automatisch (Standard an); neues Tool
`md_bridge_start`. Details: [Einrichtung](../setup/persistent-bridge.md).

Schutzmaßnahmen: Start-Marke `runtime/persistent-autostart.json` (MD-PID, 15 s) – der automatische Druck startet
nur, stoppt nie (live: Druck auf laufende Bridge → weiter `serving`, Marke verbraucht). Vorprüfung auf offene
Dialoge, registrierten Eintrag und gesperrte Menüs (live: MD sperrt nach dem Start ~14 s, `MD_STARTING`). Kein
heimlicher Neustart nach bewusstem Stopp in derselben MD-Sitzung. Nur ein Druck gleichzeitig.

Einmalige Voraussetzung: macOS-Bedienungshilfen. Live-Befund nach MD-Neustart: der Broker wird dem `node` des
MCP-Servers zugerechnet (ermittelt mit `responsibility_get_pid_responsible_for_pid`), der keine Freigabe hat →
`ACCESSIBILITY_REQUIRED`. Diesem allgemeinen `node` sollte man keine Freigabe geben. Deshalb `helper_mode: app`
(`config/local.json`): Die Freigabe gilt nur für „Marvelous MCP Helper“ (`build/MDHelper.app`). `native/build.sh`
baut die App nur bei Quelländerung neu (sonst bliebe die cdhash-gebundene Freigabe nicht erhalten; swiftc-Ausgabe ist
nicht reproduzierbar). **Offen bis zur Freigabe durch den Nutzer:** der Autostart aus Claude/Codex heraus in einer
frischen MD-Sitzung; der Startmechanismus selbst ist live belegt (aus einem freigegebenen Prozess).

### Verworfene Wege (geprüft)

| Weg | Befund |
| --- | --- |
| Startup-Plug-in `libStartupPlugin1.0.0.dylib` | toter Code ohne Aufrufer (Binäranalyse) |
| `pluginSettings.json` / CLO „Python Plugin Auto-Load“ | registriert nur Menüeinträge, führt nichts aus |
| `.pth` / `sitecustomize.py` | wirkungslos: MDs Python startet erst beim ersten Plug-in-Aufruf (frische Sitzung: 0 `lib-dynload`-Module, nach Start 4); `~/Documents/md/Configuration/python311` ist eine Windows-Kopie |
| `DYLD_INSERT_LIBRARIES` | durch Hardened Runtime blockiert (kein `allow-dyld-environment-variables`) |
| `-headless` | lizenzgebunden, keine GUI-Sitzung |
| AppleScript/System Events | braucht dieselbe Bedienungshilfen-Freigabe, kein Vorteil |
| früherer Weg über Menü-Öffnen/Python Editor | öffnete sichtbar Menüs, Ursache der gefangenen Menüleiste – ersetzt |

### Nebenbefund behoben

Beim Bridge-Start wurde die letzte, längst beantwortete Anfrage aus der Inbox erneut „bedient“ (nur
Journal-Wiederholung, schrieb aber das Ergebnis neu). Jetzt übersprungen, wenn ein Ergebnis mit gleichem
`arguments_hash` vorliegt (live nach dem Fix: kein erneutes Bedienen).

## 3. Erweiterungsmöglichkeiten (Recherche)

Online (offizielle CLO/MD-Doku, Community): Die Bridge referenziert bereits 606 API-Symbole; MD 219 hat kaum
unerschlossene Laufzeitfunktionen. Sinnvolle Kandidaten:

1. Ansicht aktualisieren nach Mutationen (`UpdatePropertyWindow`, `Refresh3DWindow`) – passt zum Fensterbild-Befund oben.
2. Treffertest Bildpunkt → Schnittteil (`GetPatternIndexFrom2DView` / `…3DView`).
3. UV-Textur-Bake (`BakeUVTexture`).
4. Nur über Pattern-JSON erreichbar: Nahtfaltwinkel/-stärke (`FoldData`), Knipse (`NotchList`), Nahtzugabe
   (`OuterSeamAllowanceList`), einzelne Knöpfe (siehe oben) – als typisiertes JSON-Bearbeitungstool mit Validierung.
5. Selbstregistrierung der Bridge (`RegisterPythonScript`), nur aus einem Top-Level-Lauf.
6. Status ohne Modaldialog (`Set3DWindowTitle`, Fortschrittsanzeige).
7. `RemovePatternFromAvatarMeasure`.
8. Beobachtungsliste CLO-only-APIs (Colorways, Stress-/Strain-Maps, Render, GLTF, DXF, Grading), die bei einem
   MD-Update automatisch freigeschaltet werden könnten; `md_sys_api_inventory` nach jedem Update.

GitHub (~20 Repos geprüft, u. a. [ttiimmaacc/mcp-for-clo3d](https://github.com/ttiimmaacc/mcp-for-clo3d),
[matty/marvelous-designer-plugins](https://github.com/matty/marvelous-designer-plugins),
[Laboon2501/MarvelousDesigner-MCP](https://github.com/Laboon2501/MarvelousDesigner-MCP),
[ysk424/marvelous-designer-mcp](https://github.com/ysk424/marvelous-designer-mcp),
[larpingvibecoder/clo3d-mcp](https://github.com/larpingvibecoder/clo3d-mcp),
[marcoleder/clo3d-mcp](https://github.com/marcoleder/clo3d-mcp), [ffniners/Clo-MCP](https://github.com/ffniners/Clo-MCP)):

- Kein öffentliches Projekt setzt Knöpfe per API; keine Treffer für die Paar-Funktionen. Alle öffentlichen
  `ButtonHeadList` sind leer. matty (MD 2026.0.315): Knopfplatzierung nur über Pattern-JSON, MD validiert es nicht.
- Kein öffentliches MD-Projekt startet seine Bridge ohne Nutzeraktion; `pluginSettings.json` erzeugt überall nur den
  Menüeintrag. Ein behauptetes `--script`-Argument existiert in 219 nicht (nur `-headless`, `-headlessconfig`,
  `-python`).
- Funktionslücken mit Nutzen für die Bedienbarkeit: Nahtprüfung (verdrehte Nähte, Längenabweichung, offene Kanten,
  verwaiste Teile); 2D-Schnittbild mit nummerierten Linien und farbigen Nähten; Modaldialoge sicher beantworten (nicht
  nur lesen); MD starten/neu starten mit Wiederherstellung; Schnittkonstruktion aus Körpermaßen; Konstruktionshelfer
  (Saumstreifen, Aufhängen an Stange); Preset-Browser (Stoffe, Avatare, Posen, Trims); Diagnose-ZIP bei
  abgestürztem MD.
- Zu prüfende Fallen aus matty (auf 2026.0.315 gemessen): `SetFabricPBRMaterialBaseColor` Seite 1 beendete MD;
  `ExportOBJ` ohne Optionsobjekt hing 300 s; `ExportTurntableImages`/`ExportCustomViewSnapshot` lieferten nichts.
- Nicht übertragbar (fehlt in MDs Python-API): Colorways, Stress-/Strain-Maps, Nesting, GLB/glTF, Techpack, DXF.

Empfohlene Reihenfolge, falls umgesetzt: (1) Ansicht aktualisieren, (2) Nahtprüfung, (3) nummeriertes 2D-Schnittbild,
(4) typisiertes Pattern-JSON-Werkzeug für Einzelknöpfe/Knipse/Nahtzugabe/Faltwinkel, (5) Dialog sicher beantworten.
Keine davon ist in diesem Auftrag umgesetzt.

## 4. Prüfungen

- Node: 84/84 (4 neue: Autostart-Standard, kein Neustart nach Nutzerstopp + `md_bridge_start`, sofortige
  Wiederholung bei `MD_STARTING`, nur ein Druck bei Parallelstart).
- Python: `tests/test_persistent_bridge.py` 29/29 (neu: Start-Marke startet/stoppt nicht, fremde/abgelaufene Marke,
  beantwortete Anfrage nicht erneut). Übrige Python-Tests unberührt (keine Abhängigkeit), nicht erneut ausgeführt.
- Live (MD 2026.1.219): Druck auf laufende Bridge, Start aus gestopptem Zustand, Start in frisch gestarteter
  MD-Sitzung, Menüsperre beim Start, Knopf-Ablehnungen und -Erfolge wie oben.
