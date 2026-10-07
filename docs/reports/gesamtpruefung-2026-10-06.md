# Gesamtprüfung Marvelous Designer MCP – 2026-10-06

> **Umsetzungsstand (Nachtrag, gleicher Tag):** Phase 0 (Stabilisierung), Phase 1 (dauerhafte Bridge) und
> große Teile von Phase 2/3 (AAA-Werkzeuge) sind umgesetzt und live abgenommen – Details im Abschnitt
> „11. Umsetzung und Live-Abnahme“ am Ende. Die Befunde in Abschnitt 1–10 beschreiben den Ausgangsstand.

Prüfumfang: Code (`src/`, `bridge/`, `native/`, `qa/`, Tests), Umsetzungsplan vs. Ist-Stand,
Live-Verbindung Claude → MCP → Broker → MD 2026.1.149 (macOS arm64), Online-/GitHub-Recherche
zu vergleichbaren Projekten und zur offiziellen MD-/CLO-API. Keine Projektlogik wurde geändert;
neu sind nur dieser Bericht und drei lesende Prüfscripts unter [`research/poc/`](../../research/poc/).

---

## 1. Kurzfazit

1. **Aus Claude ist aktuell kein einziger MD-Aufruf möglich.** Jeder Befehl (auch `sys.info`) endet in
   `ACCESSIBILITY_REQUIRED`. Ursache ist die Architektur: Für *jeden* Befehl klickt der Swift-Helper per
   macOS-Bedienungshilfen den Run-Button im MD-Python-Editor. Unter Claude Desktop ist der verantwortliche
   Prozess das Node-Binary, das keine AX-Freigabe hat. Da Codex und Claude **denselben Broker** nutzen und
   dieser gerade von Claude gestartet wurde, ist sehr wahrscheinlich **auch Codex derzeit betroffen**.
2. **Funktionsabdeckung ≈ 10 %.** 30 Commands binden 65 von 656 im laufenden MD vorhandenen API-Funktionen.
   Für AAA-Assets zentrale Funktionen (FBX/Alembic/USD-Export, UV-Packing/UDIM, Partikelabstand, Layer/Dicke,
   Simulationseinstellungen, Steppnähte, Knöpfe, Reißverschlüsse, Grafiken, Posen/Animation, Renders) sind
   **vorhanden, aber nicht angebunden**.
3. **Zwei kritische Broker-Bugs** können den gesamten MCP dauerhaft blockieren (jeder `unknown`-Job sperrt den
   Writer für immer, auch über Neustarts; kein Auflöse-Tool).
4. **Simulation ist nicht produktionstauglich:** max. 10 Solver-Schritte pro Aufruf; laut Community-Messung
   setzt sich ein Drape erst nach ~600–800 Schritten.
5. **Plan-Status:** G0 erfüllt, **G1–G9 offen** (deckt sich mit der Eigenauskunft des Projekts). Der Aufwand floss
   überproportional in Evidenz-/Hash-/Vertragsdokumentation (7,7 MB `contracts.json`, 671 Evidenzdateien)
   statt in Funktionsbreite.
6. **Größter Hebel:** Eine **persistente Bridge** im MD-Mainthread ohne UI-Automation. Der in einem CLO3D-MCP
   unter macOS 2026.1 erprobte Weg (Qt-`processEvents` per `ctypes`) ist auf MD sehr wahrscheinlich übertragbar:
   MDs QtCore 6.10.3 exportiert das Symbol nachweislich (statisch geprüft). Prüfscript liegt bereit.

---

## 2. Live-Prüfung (MCP-Verbindung und MD)

| Prüfpunkt | Ergebnis |
| --- | --- |
| MCP-Server aus Claude | läuft (2 `dist/server.js`-Instanzen über `Claude.app/…/disclaimer`), 41 Tools, 4 Resources, 1 Prompt |
| Broker | läuft (eigener Node-Prozess), Socket `runtime/broker.sock` |
| MD-Prozess | `MarvelousDesigner_PER` 2026.1.149, PID 1031, UI-Sprache Englisch (passt zum UI-Profil), Plug-in „Marvelous MCP Bridge“ registriert, Einheit mm |
| `md_system_info`, `md_ui_inspect` | **fehlgeschlagen: `ACCESSIBILITY_REQUIRED`** |
| `md-helper info` | `accessibility:false`, `screen_capture:false` |
| Jobjournal | 116 Jobs: 108 succeeded, 4 partial, 4 failed, 0 unknown (Writer aktuell frei) |
| Offline-Tests | Node 30/30, Python 214/214 grün (Python 3.12); mit System-Python 3.9 1 Fehler (`tomllib`) |
| `dist/` ↔ `src/` | byte-identisch neu kompiliert |

**Ursache AX-Fehler:** Claude Desktop startet MCP-Server über `disclaimer`; macOS (TCC) prüft dann das
Node-Binary `/Users/adrian/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node`.
Der Helper ist zudem nur **ad-hoc signiert** – eine Freigabe hängt am cdhash und verfällt bei jedem Rebuild.
Die Fehlermeldung nennt „Codex/Terminal“ und ist für Claude irreführend.

**Codex und Claude teilen einen Broker – die AX-Freigabe hängt davon ab, wer ihn gestartet hat.**
Codex startet `bin/marvelous-mcp` (`startup_timeout_sec = 10`, `tool_timeout_sec = 130`), Claude Desktop startet
`dist/server.js` direkt. Beide verbinden sich mit demselben Broker; den startet der *erste* Client als eigenes
Kind (aktuell Broker-PID 1721 unter dem Claude-Server 1134). Der Helper läuft als Kind des Brokers, macOS
ordnet die AX-Prüfung also der Prozesskette des **startenden** Clients zu. Folgerung (aus Prozessbaum und
TCC-Logik abgeleitet, nicht per Codex-Aufruf geprüft): Solange der von Claude gestartete Broker läuft,
scheitern **auch Codex-Aufrufe** mit `ACCESSIBILITY_REQUIRED`; startet Codex den Broker zuerst, funktioniert
auch Claude. Jede Lösung muss deshalb clientunabhängig sein: Broker per `launchd`-LaunchAgent bzw. Helper
als eigenständiges, stabil signiertes `.app` (eigener verantwortlicher Prozess, eine Freigabe für alle
Clients) – oder die persistente Bridge aus Abschnitt 3, die pro Befehl gar keine AX-Rechte mehr braucht.
Weitere Codex-Randbedingungen: Broker-Kaltstart (~3–5 s, Bug 3) frisst einen Großteil von Codex' 10-s-
Startfenster; Broker-Deadline 125 s liegt knapp unter Codex' 130-s-Tooltimeout (beibehalten oder als Job
mit `md_job_get` arbeiten).

**Schema-Verlust auf Clientseite (verifiziert):** Der Server liefert korrekte JSON-Schemas (per Roh-JSON-RPC
geprüft), bei Claude kommen aber `const`, typlose `enum`, `pattern`, `minLength` nicht an. Beispiel
`md_pattern_create`: Claude sieht `units: {}`, `space: {}`, `outline[].kind: {}` – Pflichtwerte `"mm"`,
`"pattern_2d"`, `"corner"` sind unsichtbar; ebenso `object_type` und `weld`. Abhilfe serverseitig: immer
`{"type":"string","enum":[…]}` statt `const`, Konstanten serverseitig defaulten, erlaubte Werte zusätzlich in
`description`.

---

## 3. Architektur: persistente Bridge statt Klick pro Befehl

Heute: Broker schreibt `runtime/inbox/request.json` → `md-helper dispatch` aktiviert MD (Fokusraub), öffnet
Menüs, setzt Launcher-Text in den Python-Editor, drückt Run → Dispatcher läuft einmal → Outbox. Folgen:
AX-Pflicht, Sekunden-Latenz pro Befehl, offene Dialoge blockieren, Plug-in-Trigger intermittierend,
englische Menünamen hart kodiert.

| Option | Status | Bewertung |
| --- | --- | --- |
| **A: Qt-Eventloop-Pumpe** – Dispatcher bleibt einmal gestartet in einer `select()`-Schleife und ruft `QCoreApplication::processEvents` per `ctypes.CDLL(None)` | In [clo3d-mcp (larpingvibecoder)](https://github.com/larpingvibecoder/clo3d-mcp/blob/main/bridge/clo_bridge.py) auf CLO 2026.1/macOS erprobt; Symbol in MDs `QtCore.framework` (6.10.3) **statisch nachgewiesen** | **Favorit.** Ein Start pro MD-Sitzung (Plug-in-Menü oder einmaliger AX-Klick), danach Unix-Socket/TCP, kein Fokusraub, keine AX-Pflicht pro Befehl |
| **B: `rest_api.CallbackRestRequest` Long-Poll** – MD fragt den Broker per HTTP, Callback führt Befehl aus und pollt erneut | Signatur im Build bestätigt: `CallbackRestRequest(CloApiRestRequest, Callable[[CloApiRestResponse], None])`; Callback-Thread/Async-Verhalten unbekannt | Alternative, falls A scheitert. Plan hatte `rest_api` nur als „ausgehendes HTTP“ verworfen |
| C: Status quo (AX-Klick) | funktioniert nur mit AX-Freigabe | als Fallback behalten; Helper als signiertes `.app`-Bundle mit stabiler Identität ausliefern |

Prüfscripts (lesend, verändern die Szene nicht; einmal manuell im MD-Python-Editor ausführen):
- [`research/poc/qt_eventloop_probe.py`](../../research/poc/qt_eventloop_probe.py) – 20 s Eventloop-Pumpe, misst Latenzen, macht lesende API-Aufrufe zwischen den Pumps; GUI-Reaktion beobachten.
- [`research/poc/rest_callback_probe.py`](../../research/poc/rest_callback_probe.py) + [`rest_callback_server.py`](../../research/poc/rest_callback_server.py) – prüft Async-Verhalten, Callback-Thread, API-Nutzbarkeit im Callback und Verkettung.

**Nachtrag 2026-10-06:** Option A ist live belegt: Das Prüfscript pumpte 20 s im MainThread
(928 Iterationen, Pump-Median 0,31 ms, Lücke p95 21 ms) und führte 9/9 API-Aufrufe aus. Laut Community-Messung
ruft MD nach Scriptende kein Python mehr zurück, Option B (`rest_api`-Callbacks) ist daher verworfen.
Umsetzung: [`bridge/persistent_bridge.py`](../../bridge/persistent_bridge.py), Einrichtung:
[`docs/setup/persistent-bridge.md`](../setup/persistent-bridge.md).

Risiken A: Reentranz (Nutzer startet anderes Script), Verhalten bei Modals, sauberes Beenden bei MD-Quit,
Mutationen nur zwischen Pumps (nicht während). Die bestehenden Guards (`expected_observation`) bleiben nötig.

---

## 4. Umsetzungsplan vs. Realität

| Paket / Gate | Stand | Wesentliche Lücken |
| --- | --- | --- |
| M-00 / G0 | erfüllt (Planungsgate) | – |
| M-01 / G1 | teilweise, live für schmale Fälle | Plug-in-Trigger intermittierend, Lifecycle, CPU/GPU, Stop-/Blockierverhalten |
| M-02 / G2 | teilweise | **kein MD-Aufruf aus Claude-Chat** (jetzt Ursache gefunden: AX), Rechteentzug, Mehr-Host |
| M-03 / G3 | teilweise | Cloth-/Solver-Roundtrip, Missing-Asset/Crash, Dialog-Zustandsmaschine, **Auflösen von unknown-Jobs fehlt** |
| M-04 / G4 | Prototyp (Vierbahnrock) | Qualitätsprofil, Passform/Konvergenz, verlustfreier Reload |
| M-05 / G5 | nur Struktur | Semantik/Units/Defaults, 727 Artikelverträge |
| M-06 / G6 | früh (~10 %) | 0 Commands/Symbole voll E2E-verifiziert |
| M-07 / G7 | fehlt | Zielprofil, Golden-Suite (Shirt/Jacke/Falten/Zipper) |
| M-08 / G8 | nur offline | Live-Cancel/Restart/Benchmark (Kap. 10 nicht begonnen) |
| M-09 / G9 | teilweise | Paketierung, saubere Neuinstallation, maschinenspezifische Pfade |

Gegenüber Kap. 6 fehlen ganz: Trims, Animation, Topologie, Workflow-Start/Preview, Dialog-Inspect/Resolve;
Resources (Environment, Scene-Summary, Jobs, Qualitätsprofile, Artefakte); 3 von 4 Prompts;
`waiting_for_input`, Fortschritts-/Phasenmeldungen, Lease/Nutzerübernahme.

---

## 5. Bugs (nach Schwere)

`[v]` = vom Hauptprüfer im Code nachverifiziert, `[r]` = vom Audit-Agenten in Scratch-Kopie reproduziert.

### Kritisch / Hoch
1. **`unknown` blockiert den Writer dauerhaft** `[v][r]` – `writerBlocked()` (`src/broker.ts:111`) sperrt bei jedem
   `unknown`-Job alle weiteren Jobs (auch lesende), `reconcileOnce` überspringt `unknown`-Resultate (`:255–259`),
   `unknown` ist kein Endzustand (`:37`), `md_job_cancel` setzt nur `cancel_requested`, kein Resolve-Tool,
   überlebt Neustart. Auslöser u. a.: Ablauf mitten in `simulation.step` (Dispatcher kennt die Schrittzahl,
   meldet trotzdem `unknown`), stiller Plug-in-Trigger, native Exception nach erster Mutation.
   `tests/recovery.mjs` verdeckt das, weil der Test die Outbox mit `succeeded` überschreibt.
2. **Crash zwischen Batch-Schritten → dauerhaft blockiert** `[v][r]` – `running` ohne `active_step` wird nach Neustart
   `unknown` (`broker.ts:88`) und vom Abgleich übersprungen, obwohl der Zustand nachweislich sicher ist.
3. **Kaltstart nahe am Client-Timeout** `[r]` – `prepare()` startet pro Journal-Hash einen eigenen Python-Prozess
   (`bridge.ts:20–35`); 116 Jobs ≈ 3,3–4,9 s gegen 5 s Wartezeit (`client.ts:52`); Journale werden nie bereinigt.
4. **AX-Bedienungshilfen-Architektur** `[v]` – siehe Abschnitt 2/3; Helper ad-hoc signiert; irreführende Meldung.
5. **Schema-Verlust bei Claude** `[v]` – siehe Abschnitt 2.

### Mittel
6. Übergroße/defekte Resultdatei macht `md_job_get` für **alle** Jobs unbrauchbar (`bridge.ts:131`, Reconcile wirft).
7. `AX_ACTION_FAILED` fehlt in den Pre-Dispatch-Safe-Codes (`bridge.ts:101`) → unnötiges `unknown`.
8. Envelope-Fehler (`wrong_thread`, ungültige ID) landen in `outbox/bridge-error.json` statt in der Job-Datei
   (`dispatcher.py:1039–1043, 1124–1129`) → Timeout → `unknown`.
9. Beobachtungs-Guard sieht keinen 3D-/UV-Zustand (`GetClothPositions` liefert leere Liste, `dispatcher.py:289–303`);
   zwei Agenten können parallel `simulation.step`/`uv.fit_all` auf demselben Token ausführen.
10. `md_ui_inspect` wird verweigert, während ein Job läuft/blockiert – gerade dann, wenn ein Dialog inspiziert werden müsste.
11. `AssignFabricToPattern(fi, pi, 1)` – drittes Argument undokumentiert, Seite/Face wird nicht geprüft (`dispatcher.py:888`).
12. Pfadpolitik erlaubt Überschreiben in `evidence/`, `docs/`, `research/`, `scripts/` (`bridge.ts:55`); Capture nur `artifacts/` – inkonsistent.
13. Lange Aufrufe (bis 125 s) mit auto-generierter Operation-ID: bei Client-Timeout ist die ID verloren → Mutationen sollten explizite `operation_id` erzwingen.
14. `simulation.step` max. 10 Schritte – fachlich unbrauchbar für ein gesetztes Drape.

### Niedrig
15. Fehlgeschlagener Save hinterlässt 0-Byte-`.zprj` (`dispatcher.py:654–661`).
16. Helper: Capture legt keine Unterordner an; feste 2×-Skalierung; englische Menütitel/Qt-Objektnamen, Bundle-ID nur Personal-Edition hart kodiert; `activate()` raubt Fokus.
17. Lockfiles: PID-Wiederverwendung nach Reboot; verwaister `broker.startup.lock` → `BROKER_STARTING` für immer.
18. Unix-Socketpfad > 104 Byte bei langen Workspace-Pfaden (EINVAL).
19. `qa/quality.py`: `mtllib`/Texturpfade mit Leerzeichen, unbalancierte Quotes brechen den Bericht.
20. Jeder Befehl berechnet vollen `state()` vorher/nachher inkl. SHA-256 aller Texturen auf dem Mainthread (`state.get` 3×); Ergebnis doppelt (Text + structuredContent).
21. Inkonsistenzen: Fehlercodes klein/groß gemischt; Zod-Fehler als `INTERNAL_ERROR`; `host_verified:false` vs. `execution_verified:true`.

---

## 6. Fehlende Funktionen für AAA-Garment-Assets

Alle genannten Funktionen existieren im laufenden Build (Runtime-Probe), sind aber nicht als MCP-Tool angebunden.
Neuere Funktionen sind nur in der **CLO-API-Doku** beschrieben (MD-Doku endet bei 2025.1.201).

### P0 – ohne diese keine Studio-Assets
| Fähigkeit | API im Build | Hinweise |
| --- | --- | --- |
| Simulation bis zur Konvergenz | `Simulate(n)`, `SetSimulationQuality(q, cpu/gpu)`, `SetSimulationTimeStep`, `…CGIterationCount`, `…SelfCollision*`, `…LayerBasedCollisionDetection`, `GetClothPositions` | als Job in Chunks (50–200 Schritte), Abbruch bei Bewegung < Schwelle; GPU (Metal) ab 2026.1 – API-Modus 1 unverifiziert |
| Partikelabstand / Mesh | `SetParticleDistanceOfPattern(s)`, `SetMeshType(i,"Triangle"/"Quad")`, `GetMeshCountByType` | Grob→fein (20 mm Aufbau, ≤5 mm Final) |
| FBX/Alembic/USD-Export | `ExportFBX(path, ImportExportOption)`, `ExportAlembic`, `ExportUSD(path, opt, ExportUSDOption)` | Optionen: `bThin`, `weldType`, `bSingleObject`, `scale`, `axis*`/`bInvert*`, `bCreateClothCacheAnimation`, `fbxSdkVersion`, USD `m_metersPerUnit`/`m_upAxis`/`m_bExportSimulationData` (UE Chaos Cloth). **Immer Options-Overload** (ohne Optionen hing `ExportOBJ` laut Community 300 s) |
| UV-Layout | `UVPacking(all, fixScale, advanced, padding, fidelity, rotations)`, `FitPatternUVToUDIM`, `MovePatternsToUVSpace`, `Set{Back,Side}UVExpansion`, `ResetUVTo2DArrangement` | Texeldichte selbst aus OBJ messen |
| Textur-Bake | `BakeUVTexture`, Optionsfelder `unifiedTextureBakeMargin`, `…FillSeamSize`, `bCreateMetallicRoughnessMap`, `bUnified{Normal,Roughness,Metalness,Opacity,Displacement}Map` | heute sind Roughness/Metal/Opacity/Displacement hart deaktiviert (`dispatcher.py:951`) |
| Layer / Dicke / Freeze | `SetPatternLayer`, `SetAddlThicknessCollision`, `SetPatternFreeze`, `SetPatternStrengthen`, `SetPatternPieceSolidify(+Strengthen)`, `SetPatternLock`, `SetPatternHide3D` | `SetPatternFreeze` ohne Readback |
| Stoffphysik & PBR | `AddFabric(.jfab)` mit `mapPhysical` (Stretch/Bend/Dichte/Dicke), `SetNormalMapIntensity`, `SetRoughness*`, `SetMetalness`, `SetReflection*`, `SetMaterialProperties`/`GetMaterialPropertiesAsJson`, `SetMaterialTextureTransformations`, `ImportSubstanceFile`, `CreateZfabFromTextures` | `ChangeFabricWithJson` existiert in MD nicht; `SetFabricPBRMaterialBaseColor` Seite 1 crashte MD (Windows-Messung) |
| Kurven im Schnitt | `CreatePatternWithPoints` kann Punkttypen, Schema erlaubt nur `"corner"` | Ausschnitte/Armlöcher heute unmöglich |
| Visuelle QA für das LLM | `SetCamViewPoint(0..9)`, `Refresh3DWindow`, `ExportThumbnail3D`, `ExportSnapshot3D`, `ExportTurntableImages`, `SetRenderingProperties` | Mehrwinkel-Capture ohne Screen-Recording-Recht möglich |

### P1 – Konstruktionsdetails, Avatar, Animation
- **Schnittbearbeitung:** `MovePatternPoint`, `DeletePoint/Line/PatternPiece`, `SymmetryPatternPiece`, `UnfoldPatternPiece`, `MergeSewnPatterns`, `CopyPatternPiecePos`, `LayerClonePatternPiecePos`, `SetPatternPieceGrainDirection`, **`Import/ExportPatternJSON`** (einziger Weg zu Knipsen, Nahtzugabe, Fold-Daten).
- **Nähte:** `AddSeamlinePairGroup` Overloads mit 7/8 Argumenten (Segmentnähte).
- **Innenlinien:** `CreateInternalShapeWithPoints`, `OffsetAsInternalLine`, `CutPatternAlongInternalShapes`, `TraceBaselineAsInternalShape`.
- **Schrumpf/Elastik/Kräuseln/Tape:** `Set{Width,Height}ShrinkagePercentage`, `SetPatternPieceElastic*`, `…Shirring*`, `…Seamtaping`.
- **Steppnähte:** `AddSeamlineTopstitch`, `AddSegmentTopstitch`, `PlaceTopstitchOnInternalLine`, `SetTopStitch*`.
- **Trims:** `AddButtonToPattern`, `AddButtonHoleToPattern`, `ImportTrim`, `utility_api.GenerateZippersFromObj`, `SetZipper*`.
- **Grafiken/Prints:** `ImportAsGraphic`, `AddGraphicStyleToPattern(V2)`, `SetGraphicStylePositionOnPattern`, `TransformAOPOnFabric`.
- **Avatar/Größen:** `ImportFBX/ImportOBJ` (Avatar/Kollision/Trim), `ImportAvatarMeasurement`, `GetAvatarMeasurements`, Grading-Funktionen, `ReDrape3DArrangement`, `AutoHang`.
- **Animation:** `ImportPose`, `ImportAlembic`, `SetAnimationRecording`, `RunAnimationRecording`, `Set*AnimationFrame`, `ExportAnimationVideo`.
- **Projekt:** `NewProject`, `CheckZPRJForUnsavedChanges`, `Get/SetMetaDataForCurrentGarment`.

### Nicht per API erreichbar → UI-Fallback oder Blender-Pipeline
EveryWear (Auto-Retopo + Skinning), Remesh/Quad-Grid, Retopologie-Linien, LODs, Druck (Pressure),
Tacking, Pin-Erzeugung, Fold-Winkel (nur via Pattern-JSON), Strain-/Stress-Maps, Colorway-Wechsel, Undo,
glTF/GLB-Export. **Empfehlung:** Retopo/LOD/Bake in Blender (Blender-MCP ist in dieser Umgebung bereits
angebunden) nach dem AC9-Prinzip: flache Pattern-Kopie retopologisieren, auf das 3D-Drape projizieren.

---

## 7. Vergleich mit anderen Projekten

| Projekt | Anbindung | Was wir übernehmen sollten |
| --- | --- | --- |
| [matty/marvelous-designer-plugins](https://github.com/matty/marvelous-designer-plugins) | TCP-Listener im MD-Mainthread (Windows) | **[md-conventions.md](https://github.com/matty/marvelous-designer-plugins/blob/main/docs/md-conventions.md)**: ~780 Zeilen gemessene API-Eigenheiten (MD 2026.0) – jede Aussage als Testfall auf 2026.1/macOS übernehmen |
| [larpingvibecoder/clo3d-mcp](https://github.com/larpingvibecoder/clo3d-mcp) | Qt-`processEvents` per `ctypes`, macOS 2026.1 | persistente Bridge (Option A) |
| [Laboon2501/MarvelousDesigner-MCP](https://github.com/Laboon2501/MarvelousDesigner-MCP) | Win32-Timer, 42 Tools | lokaler SQLite-Index der offiziellen Doku, `doctor`, Stale-Reference-Fehler |
| [ttiimmaacc/mcp-for-clo3d](https://github.com/ttiimmaacc/mcp-for-clo3d) | C++-Plugin (CLO) | Mehrwinkel-Captures, 2D-Schnittbild mit **nummerierten Linien** fürs LLM, Nähen über Endpunkte, Stoffphysik via `.jfab` |
| [marcoleder/clo3d-mcp](https://github.com/marcoleder/clo3d-mcp) | Dateiübergabe, macOS | Diagnose-ZIP inkl. Crashreports, Test-Harness mit Szenen-Backup/Restore |
| [lupin4/MD_Tools](https://github.com/lupin4/MD_Tools) | Scripte | USD-Export mit Simulationsdaten für UE5 Chaos Cloth |
| [ynput/ayon-marvelous-designer](https://github.com/ynput/ayon-marvelous-designer) | AYON-Pipeline | versionierte Workfiles, Cache-Publish, Validatoren |
| [openfashion-labs/ac9_cloth_retopo](https://github.com/openfashion-labs/ac9_cloth_retopo) | Blender-Addon | Garment-Retopo auf flachem Schnitt + Projektion |

Unsere Stärken gegenüber allen: Broker mit Journal/Idempotenz, Pfad-Confinement, Beobachtungs-Guards,
unabhängige QA. Schwäche: Breite und Bedienbarkeit. Fast alle anderen bieten zusätzlich einen generischen
`md_call`/`run_python`-Notausgang; unser Projekt verbietet das bewusst. Ein Mittelweg wäre ein
**allowlist-basiertes `md_api_call`** (zunächst nur lesende Funktionen; Schreibfunktionen per expliziter
Freigabe), um die 600 ungebundenen Funktionen sofort nutzbar zu machen, während typisierte Tools entstehen.

---

## 8. Bekannte API-Fallstricke (Community-Messungen, auf macOS 2026.1 zu verifizieren)
- API arbeitet immer in **mm**, unabhängig von der UI-Einheit; Exporte explizit skalieren.
- `Simulate(n)` liefert immer `True`; Schritte akkumulieren; Drape ~600–800 Schritte.
- `GetFabricCount` unzuverlässig → `GetFabricStyleNameList`; `AddFabric` mit Nicht-Pfad liefert 0 (sieht wie Erfolg aus).
- `SetArrangementPosition` ohne Wirkung; `SetArrangementOrientation` in Grad (Default 180).
- Löschen eines Patterns verschiebt Indizes; `Symmetry`/`InstancePatternPiece` liefern keinen neuen Index.
- Linienindex `-1` = alle Kanten; Steppnähte erscheinen im OBJ als eigene `Topstitch_*`-Gruppen.
- `ExportCustomViewSnapshot`/`ExportTurntableImages` lieferten unter Windows `[]` ohne Datei.
- Lizenz: Personal ist für Einzelpersonen/Freelancer; Studios benötigen Enterprise (MD-Support, nur Suchzusammenfassung geprüft).

---

## 9. Repo-Hygiene
- 97 MiB getrackt ohne Git-LFS (10 × ~4,4 MB `.zprj`, PNGs, `.blend` + `.blend1`-Backups, 22 Logs, 7,7 MB `contracts.json`).
- `artifacts/recovery/` (4,4 MB `.zprj`, Session-Cache, Autosaves) untracked – ignorieren oder bewusst committen.
- MD-Bibliotheksassets (Poplin-Texturen, FV2.1-Avatar in ZPRJs) sind committed – Lizenzrisiko bei Veröffentlichung.
- Harte Pfade: `src/config.ts:20` (Codex-Python; Fallback `/usr/bin/python3` = 3.9 → zu alt), `bin/node-runtime:8`, `config/*.example.*`, `acceptance/*.json`, Swift `/Applications/MarvelousDesigner.app`; hunderte `/Users/adrian` in `evidence/`/`docs/`.
- `runtime/` 90 MB ohne Rotation; Jobjournale werden nie bereinigt (verlängert Kaltstart).
- Frischer Clone benötigt `pnpm build` + `native/build.sh` (dist/build nicht versioniert).

---

## 10. Empfohlene Roadmap

**Phase 0 – Stabilisieren (sofort)**
1. `unknown`-Deadlock: Resolve-Tool (`md_job_resolve` mit Nutzerbestätigung + frischem State-Readback), sichere Zustände automatisch auflösen (Crash zwischen Schritten), `simulation.step`-Teilfortschritt als `partial` melden, Test in `tests/recovery.mjs` realistisch machen.
2. `AX_ACTION_FAILED` als Pre-Dispatch-Code; Envelope-Fehler in die Job-Outbox schreiben; Größenlimit im Dispatcher.
3. Hashing im Node-Prozess statt Python-Spawn pro Job; Journal-Rotation; Startup-Lock-Heilung.
4. LLM-freundliche Schemas (enum mit Typ statt `const`, Konstanten defaulten) – kompatibel mit Claude **und** Codex; `operation_id` für Mutationen erzwingen; Fehlermeldung „Claude/Codex/Terminal“.
5. Clientunabhängige Rechte: Broker/Helper aus der Prozesskette des startenden Clients lösen (LaunchAgent oder signiertes Helper-`.app`), damit Codex und Claude unabhängig von der Startreihenfolge funktionieren. **Jede Änderung mit beiden Clients abnehmen** (Codex: `bin/marvelous-mcp`; Claude: direkter Node-Start).

**Phase 1 – Persistente Bridge**
6. Prüfscripts ausführen; bei Erfolg Dispatcher als Dauer-Loop (Option A) mit Unix-Socket, einmaliger Start pro MD-Sitzung, AX-Pfad nur noch als Starthilfe/Fallback; Helper als signiertes `.app`.

**Phase 2 – AAA-P0-Tools**
7. `simulation.run` (konvergenzgesteuert, Job-basiert), Simulations-/Partikel-/Mesh-/Layer-/Dicken-Tools.
8. `export.fbx`, `export.alembic`, `export.usd` mit Rezepten (Hi-Poly-Bake, Flat-2D für Retopo, UE-Chaos-USD, Alembic-Cache).
9. `uv.pack`, `uv.udim`, `bake.textures` (alle PBR-Maps, Margin/Padding), Texeldichte-Messung in `qa/quality.py`.
10. Stoffphysik via `.jfab`-Erzeugung + PBR-Setter; Mehrwinkel-Snapshots + nummeriertes 2D-Schnittbild.

**Phase 3 – Konstruktion & Details**
11. Kurvenpunkte, Punkt-/Linienbearbeitung, Segmentnähte, Innenlinien, Pattern-JSON-Roundtrip, Steppnähte, Knöpfe/Knopflöcher, Reißverschlüsse, Grafiken, Elastik/Kräuseln/Schrumpf.

**Phase 4 – Avatar & Bewegung**
12. Avatar-/Kollisions-Import (FBX/OBJ), Posen, Animationsaufnahme, Alembic-/USD-Caches.

**Phase 5 – Pipeline & Qualität (G7)**
13. Blender-Übergabe (Retopo nach AC9-Prinzip, LODs, Bakes) über den vorhandenen Blender-MCP; verbindliches Zielprofil (Engine, Units/Axes, Polybudget, Texel-Dichte, Map-Set); Golden-Suite (Shirt, Hose, Jacke mit Zipper, Faltenrock).
14. Dokumentations-/Evidenzaufwand auf das Nötige begrenzen und Funktionsbreite priorisieren.

---

## 11. Umsetzung und Live-Abnahme (2026-10-06)

### Umgesetzt
| Bereich | Ergebnis |
| --- | --- |
| Bridge | `bridge/persistent_bridge.py` (Qt-Pump im MainThread), Heartbeat + explizite Claim-Übergabe, Autostart durch den Broker (`md-helper start-persistent`), Stop per Plug-in-Toggle/Stopdatei/`md_bridge_stop`/MD-Quit-Erkennung; Tools `md_bridge_status`, `md_bridge_stop` |
| Broker | `md_job_resolve` + Status `resolved`; Lesen trotz `unknown` nach Karenzzeit; Crash zwischen Schritten → `partial`/`failed`/`succeeded`; fehlerhafte Resultdateien isoliert; `pre_run`-Kennzeichnung des Helpers; ein Python-Prozess für alle Journal-Hashes, Journal-Rotation, Lock-Heilung, 20 s Startfenster |
| Server | LLM-taugliche Schemas (`src/schema.ts`), serverseitiges Ergänzen fester Werte, kompakte Sammel-Schemas (Toolliste 152 KB statt ~330 KB), Inline-Bilder, Prompt `aaa_garment_workflow`, Schreibpfade nur `artifacts/` |
| Dispatcher | 29 neue + 5 erweiterte Commands (59 gesamt, 173 API-Symbole); Fixes F1–F5 (Envelope-Fehler je Operation, `partial` mit `steps_completed`, 3-MiB-Kappung, keine 0-Byte-Reste, Textur-Hash-Cache) |
| Tests | Node 54/54, Python 296/296 |

### Live-Abnahme (MD 2026.1.149, macOS arm64)
| Schritt | Ergebnis |
| --- | --- |
| Autostart der Bridge + `md_system_info` | erfolgreich, 2,5 s inkl. Start; danach 0,44 s je vollständigem Toolaufruf (Adapter `persistent-bridge`, kein AX-Klick) |
| Avatar-Import (FV2.1), Arrangement-Liste | 110 Arrangement-Punkte |
| Spline-Schnittteile | 4 adressierbare Linien je Teil, Saum 743,9 mm (Sehne 740), Seiten 578,7 mm gleich lang |
| Arrangement (Curved), 2 Nähte (True/False), Stoff | readback-verifiziert; Drape geschlossen, Nähte nicht verdreht (Bildprüfung) |
| `md_simulation_run` | 1.000 Schritte/5,9 s (20 mm) und 1.500 Schritte/62,8 s (8 mm), Konvergenzprobe via OBJ (letzte Bewegung 0,91 mm) |
| Steppnaht Saum, Material (Farbe/Rauheit) | per Zähler bzw. Readback verifiziert |
| UV-Reset + Packing (Padding 0,004, 4 Rotationen) | exportierte UVs 0,004–0,996 |
| ZPRJ-Master, OBJ (2K Diffuse/Normal/Roughness), FBX 7700, USD (Crate) | geschrieben und formatgeprüft; OBJ-Qualitätsprüfung bestanden |
| `md_view_capture3d` | 3D-Bilder aus 2–4 Blickwinkeln, inline in der Toolantwort |

### Live gefundene Restpunkte
1. `GetClothPositions` füllt keine Liste → Konvergenz über OBJ-Probe (bei feinem Mesh langsam); Probe seltener ausführen oder eigenen Messweg finden.
2. `GetMaterialPropertiesAsJson` meldet „No fabric at object index 1“ (anderer Indexraum) – Feld als `available:false` markiert.
3. `uv.pack` meldet `all_bboxes_within_unit_tile:false`, obwohl die exportierten UVs in 0..1 liegen – Semantik von `GetPatternUVSpace` klären.
4. Simulation stand vorher auf GPU; CPU/GPU (Metal) Geschwindigkeit vergleichen.
5. Claude Desktop muss einmal neu gestartet werden, damit der Chat die 73 Tools sieht; Codex lädt sie beim nächsten Start.
6. Weiterhin offen: Reißverschlüsse, Grafiken, Elastik/Kräuseln, Retopologie/LOD (Blender-Pipeline), Zielprofil + Golden-Suite (G7).

### 11.b Live-Verifikation weiterer Werkzeuge (nach MD-/Claude-Neustart)

Start der Bridge per **Plugins → Plug-in → Marvelous MCP Bridge** (ein Klick pro Sitzung); erster MD-Aufruf direkt
aus dem Claude-Chat erfolgreich (G2-Lücke geschlossen). Die Bridge erkannte das vorherige Beenden von MD selbst
(`stop_reason: app_quit`, 61 bediente Anfragen).

| Werkzeug | Live-Ergebnis |
| --- | --- |
| `md_pattern_json_export` / `_import` | OK (2 Teile, 2 Nahtgruppen, Avatar bleibt) |
| `md_internal_line_create` (offset/points) | OK (Saum-Versatzlinie; gerade Linie 420 mm exakt) |
| `md_uv_expansion_set`, `md_uv_udim` | OK (Readback, Kachel 1002) |
| `md_simulation_settings_set` CPU/GPU | OK; GPU ohne messbaren Vorteil (je ~1,1 s/100 Schritte) |
| `md_export_alembic` | OK (Ogawa, 5,5 MB) |
| `md_pattern_symmetry` (copy_and_flip) | OK; Schemafehler `with_sewing`-Default gemeldet |
| `md_pattern_delete` | OK; **MD ändert nach dem Löschen die nativen UUIDs aller Teile** (Kurz-IDs) – Vorbedingung blockierte korrekt |
| `md_avatar_pose_import` | OK (MD-T-Pose) |
| `md_button_add` / `_buttonhole_add` | MD liefert `false`: Koordinaten im Pseudo-BBox-Rahmen (Y nach unten) nötig **und** vermutlich kein Standard-Knopfstil in der Szene |
| `md_pattern_point_move` | **Fehler**: anderer Koordinatenrahmen → Selbstüberschneidung → blockierender MD-Dialog (Nutzer musste OK klicken); Vorvalidierung wird ergänzt |
| `md_import_mesh` (collision) | Box korrekt in mm importiert, **ersetzte aber den Avatar** (Anhängen-Flag fehlt) |
| `md_document_open` | lädt korrekt; Vergleich zu streng (MD verwirft unbenutzte Stoffe beim Speichern → Indexverschiebung; UUID-Wechsel) |
| nicht live geprüft | `md_sewing_create_segment`, `md_animation_record` |

Vorfall: Ein automatischer Editor-Start per Menü ließ das Plugins-Menü in einer frischen MD-Sitzung hängen
(MD nahm keine Klicks an, Neustart nötig). Konsequenz: Autostart standardmäßig aus, Menüs werden im Fehlerfall
geschlossen, keine Menü-Automation mehr ohne ausdrückliche Zustimmung.

### 11.c Runde 2: neue Detailwerkzeuge und Korrekturen (live)

| Werkzeug / Korrektur | Live-Ergebnis |
| --- | --- |
| `md_document_open` Identitätsvergleich + normalisierte Geometrie-Signatur | **verified** nach Speichern/Neuöffnen (vorher Fehlalarm durch Rohdaten-Hash und Freitexte) |
| `md_pattern_point_move` | **verified**: `MovePatternPoint` nutzt den absoluten Schnittrahmen (Y nach oben); Vorvalidierung aktiv |
| `md_import_mesh` (collision, append) | OK: Avatar bleibt, Kollisionsobjekt kommt hinzu |
| `md_uv_pack` | OK: Prüfung über exportierte UVs (0,004–0,996) |
| `md_simulation_run` mit `probe_every_chunks` | 600 Schritte in 7,9 s (vorher 1.500 Schritte in 63 s mit Probe je Chunk) |
| `md_trim_styles_list`, `md_zipper_styles_get`, `md_graphic_list`, `md_fabric_material_get` | OK |
| `md_pattern_edge_set` (Gummizug Bund) | Aufruf OK, MD bietet keinen Readback (observed) |
| `md_graphic_add` / `_remove` / `_list` | **OK nach Korrektur**: Bestand über die Objekt-Browser-Grafikliste (`GetGraphicStyleCount` zählt nur die aktuelle Farbvariante); Print 150 × 150 mm mittig auf dem Vorderteil, Name nach dem Platzieren gesetzt |
| `md_button_add` / `_buttonhole_add` | **API in MD 2026.1.149 nicht funktionsfähig**: `false` mit Stil, auf geradem Teil, in beiden Rahmen, auch nach Werkzeugnutzung in der Oberfläche. Manueller Knopf per 2D-Button-Werkzeug funktioniert (Pattern-JSON: `ButtonHeadList` mit absoluten Koordinaten). JSON-Reimport als Umweg speichert Knöpfe, ist aber destruktiv (Grafiken verloren, Drapierung zurückgesetzt/verschlechtert) → Knöpfe per Hand setzen |
| `md_pattern_create` / `md_pattern_symmetry` | **Korrektur**: Mit Knopf in der Szene liefert `CreatePatternWithPoints` einen Index der Gesamt-Objektliste (Trims zählen mit) → echter Index = letzter Teile-Index; ein dadurch ausgelöster `unknown`-Job wurde mit `md_job_resolve` (applied) sauber aufgelöst |
| Native IDs | ändern sich nicht nur nach dem Löschen, sondern auch nach anderen Bearbeitungen (Punktverschiebung/Knopfversuch) – IDs immer frisch lesen |

### 11.d Praxistest T-Shirt

Vier Schnittteile mit Spline-Kurven, 10 Nähte, Steppnähte, Print, Material, UV, ZPRJ/OBJ/FBX/USD – vollständig
per MCP, Qualitätsprüfung bestanden. Rezept und Ergebnisse: [T-Shirt-Workflow](../workflows/tshirt.md),
reproduzierbar über `acceptance/run-flow.mjs` + `acceptance/tshirt-recipe.json`.

### 11.e MD 2026.1.219 und Härtetest Jacke

MD aktualisierte sich auf 2026.1.219. Die geprüfte Hostversion steht seitdem nur noch in `config/host.json`.
Der T-Shirt-Lauf auf 219 lieferte ein identisches Ergebnis (44/44 Schritte, gleiches Netz).

Härtetest Jacke (11 Teile, 29 Nähte, 91/91 Schritte, Qualitätsprüfung bestanden):
[Jacken-Workflow](../workflows/jacket.md). Damit ist **`md_sewing_create_segment` live belegt**: aufgesetzte
Taschen auf Lage 1 mit je 3 Kanten an eine Innenform genäht, ohne MD-Dialog und ohne Verdrehung. Knöpfe und
Knopflöcher bleiben auch auf 219 ohne Wirkung (`false` selbst auf geradem Teil). Offen: Ruhelage der Jacke
(~10 mm Restbewegung, diagonale Rückenfalte) und `md_animation_record`.

### 11.f Vollabdeckung, Audit und AAA-Jacke v3 (2026-10-06 abends)

- **Abdeckung:** alle 680 Runtime-Symbole von MD 2026.1.219 entschieden (563 gebunden, 76 Alias, 41 begründet
  ausgeschlossen, 0 offen); 29 Extension-Commands in sieben Modulen (`bridge/ext/`), Semantik gegen die
  CLO-Referenz auditiert (~70 Korrekturen), 94 von 98 Commands mit Live-Evidence.
- **Neue Live-Befunde (alle im Code abgesichert):**
  - `ImportPatternJSON` mit Knöpfen legt die Knopfköpfe als Objekte an, die den Pattern-Index einiger APIs
    verschieben (Grafik: „Pattern at index 0 is not a real pattern“, Kollisionsdicke liest Knöpfe) →
    `md_sewing_remove` verweigert solche Dokumente; Knopfleisten werden mit einem Heftpunkt genäht.
  - Nach einem JSON-Import listet `GetInternalShapeInformation` nichts, neue Innenformen starten bei Kind 3.
  - `PlaceButtonPairsOnEdge` verlangt flache, vernähte Teile; frische Teile sind „Curved“. `FastenButtons`
    liefert 0 ohne Fehler, wenn die Seiten weiter als die Reichweite auseinander liegen.
  - `SetButtonHeadStyleColor` mit Mesh-Index −1 ändert nichts (Kopf und Faden einzeln setzen).
  - `AddButtonToPattern`/`AddButtonHoleToPattern` liefern auch auf flachen Teilen mit Stilen `false`.
  - `AddColorSwatch` braucht für jede PLM-ID einen Metadaten-Eintrag (sonst Rückgabe "").
  - `SetAvatarSoftBodyStiffness` wirkt nur bei eingeschalteter Soft-Body-Simulation; `SetAvatarProperties`
    schaltet sie beim FV2.1-Mannequin nicht ein → als Host-Grenze gemeldet.
  - Bei verknüpftem Material bleibt `UseSameColorAsFront` aus (Farbe ist dann impliziert).
  - Über die API erzeugte Baselines (`CreateBaseShapeWithPoints`, `ConvertToBaseLine`) erscheinen nicht in
    `GetPatternBaselinePoints` → `trace_baseline` nur für GUI-/Import-Baselines.
  - `ImportAlembic` versucht standardmäßig Arrangement-Punkte anzupassen und öffnet bei Nicht-A/T-Pose einen
    blockierenden Hinweis → standardmäßig aus; `AlembicUnit` liefert Werte nur über eine Instanz; der Import
    ersetzt den Avatar (Anzahl bleibt gleich).
  - Alembic hat keine Einheiten: Standard jetzt Skalierung 0,001 (Meter); ein importierter animierter Avatar
    wird immer mit in den Cache geschrieben.
  - Ausblenden von „strengthen“ in der Farbcodierung lässt die Tönung stehen, „all“ entfernt sie.
  - Der Accessibility-Durchlauf von `md_ui_inspect` dauert ~18 s (Budget jetzt 45 s).
- **Robustheit:** abgeschlossene Journal-Einträge aus einem älteren Schema blockieren den Broker-Start nicht
  mehr; der AAA-QA-Check bewertet Slivers nur am Stoff und meldet MD-Trims (Standardknopf ~17 % Slivers) getrennt.
- **Jacke v3** ([Workflow](../workflows/jacket.md)): Knopfleiste mit sechs Paaren, schrittweises Zuknöpfen,
  AAA-QA bestanden, FBX/USD in echter Größe; Animation mit Video und Alembic-Cache in Metern.
