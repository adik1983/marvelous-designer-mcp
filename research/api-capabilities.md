# Marvelous Designer: API- und Integrationsrecherche

Stand: 2026-10-06, Europe/Berlin. Zielhost: Marvelous Designer Personal 2026.1.149, Revision r58486, auf Apple Silicon. Version und vorhandener Python Editor wurden im Hauptauftrag lokal beobachtet; diese Teilrecherche hat ausschließlich Quellen gelesen und keine App bedient oder Integration installiert.

## Ergebnis

Die tragfähige Grundlage ist eine eigene MCP-Schicht vor der **eingebetteten Python API von Marvelous Designer**, ergänzt um geprüfte Bedienung der nativen Oberfläche und validierten Dateiaustausch. Ein frei zugänglicher, offiziell dokumentierter MD-MCP-Server, ein aktueller Headless-Server oder ein vollständiger fernsteuerbarer REST-Server wurde bei der Recherche nicht gefunden. Das ist ein Recherchebefund, kein Beweis ihrer Nichtexistenz. „Jede Funktion“ ist erst nach einem Funktionsinventar des tatsächlichen Builds und erfolgreichen Prüfungen je Bedienpfad belegbar.

**Entscheidender Architekturpunkt:** Ein dauerhaft blockierender Python-Socket-Listener kann die GUI blockieren und damit gerade den benötigten UI-Pfad verhindern. Im inzwischen vorliegenden Read-only-Probe sind PySide2/PySide6 weder geladen noch auffindbar. Deshalb ist eine kurze, einzeln gestartete Python-Plug-in-Ausführung mit Datei-/Jobübergabe und AX-geprüfter Menüauslösung der empfohlene Erstpfad. Eine reaktionsfähige Host-Bridge ist vor der breiten Tool-Implementierung nachzuweisen; der bloße Entwurf ist kein Ausführungsnachweis.

Kennzeichnungen: **D** = offizielle Dokumentation, **O** = lokale Beobachtung des Hauptauftrags, **T** = Drittanbieterbehauptung, **P** = noch zu prüfender Entwurf.

## Belegte Einstiegspunkte

| Pfad | Befund | Bedeutung für die Umsetzung |
|---|---|---|
| Eingebetteter Python Editor | **D/O:** Der Hersteller dokumentiert Script → Python; der Zielhost zeigt Plugins → Python Editor. | Erster ausführbarer API-Einstieg; tatsächliche Menüstruktur vor Ort verwenden. [Python Script](https://support.marvelousdesigner.com/hc/en-us/articles/47358277921177-Python-Script), [Python API](https://developer.marvelousdesigner.com/python.html). |
| Python-Plug-in | **D:** `.py` ist auf Windows und macOS dokumentiert; Registrierung im Plug-in Manager und Aufruf im Plugin-Menü. | Geeigneter sichtbarer Startpunkt für eine eigene Bridge. Die Quelle verspricht keinen dauerhaften Server, Autostart oder Event-Dispatcher. [Plug-in Management](https://developer.marvelousdesigner.com/register.html). |
| Python-Module | **D:** MD veröffentlicht sechs Modulgruppen und `ApiTypes`. | Offizielle API als erste Ebene; Modulverfügbarkeit und Signaturen im installierten Build erfassen. [API-Startseite](https://developer.marvelousdesigner.com/), [ApiTypes](https://developer.marvelousdesigner.com/optiontype.html). |
| In-App-Szenarien | **D:** Der Hersteller zeigt Patternerzeugung, Simulation, Animation und Substance-Verwendung. | Gute minimale Nachweisketten; Beispiele sind keine vollständigen Studiospezifikationen. [API Scenario](https://developer.marvelousdesigner.com/scenario.html). |
| Native GUI | **O:** Anwendung geöffnet, Plugins-Menü und Python Editor erreichbar. | Lückenschließung für nicht nachgewiesene API-Funktionen. Ein Menüeintrag allein belegt noch keinen zuverlässig automatisierten Fachablauf. |

## Dokumentierte API-Oberfläche, keine Laufzeitabnahme

Die am 2026-10-06 gelesene [API-Liste](https://developer.marvelousdesigner.com/list.html) enthält folgende, maschinell gezählte Deklarationen:

| Gruppe | `def`-Vorkommen | Eindeutige Namen einschließlich `W`-Varianten |
|---|---:|---:|
| `EXPORT_API` | 49 | 35 |
| `IMPORT_API` | 24 | 21 |
| `PATTERN_API` | 150 | 138 |
| `FABRIC_API` | 126 | 97 |
| `UTILITY_API` | 235 | 215 |
| `REST_API` | 3 | 3 |
| Gesamt | **587** | **509** |

Überladungen, Duplikate und Unicode-Varianten sind enthalten; dies sind **keine 509 unterschiedlichen Produktfunktionen**. Import-/Export-, Schnitt-/Naht-, Material-, Simulations-, Animations-, UV- und Ansichtsoperationen sind vertreten. Beispiele: `CreatePatternWithPoints`, `AddSeamlinePairGroup`, `ExportPatternJSON`, `ImportPatternJSON`, `UVPacking`, `Simulate`, `ExportZPrj`, `ExportOBJ`, `ExportFBX`, `ExportUSD`. `ImportFile` und `ExportSnapshot3D` können Dialoge öffnen. Optionsvarianten sind teils dialogfrei dokumentiert. `REST_API` führt ausgehende HTTP-Aufrufe aus; sie beschreibt keinen MD-Steuerserver. Ein universeller Menübefehl-Dispatcher, Undo-/Redo-, Cancel- oder Main-thread-Hook ist in dieser Liste nicht dokumentiert. `SetSimulationQuality` unterscheidet CPU/GPU-Modi. Quellzählung und Aussageumfang: Dokumentationsanalyse, nicht Import-/Lizenz-/Funktionsprüfung.

### Read-only-Laufzeitprobe des Hauptauftrags

Der gespeicherte [Laufzeitbefund](runtime-capabilities.json) vom 2026-10-06 bestätigt Imports, Version `[2026, 1, 149]`, Python **3.11.8**, Architektur **arm64**, Threadname **MainThread** und Patterncount **0**. PySide2 und PySide6 wurden weder geladen noch per Modulsuche gefunden. Keine Bekleidung wurde erzeugt oder geändert.

| Modul | Als callable beobachtete Namen | Davon Destruktor-Exports | Weitere Kandidaten | Nur in Runtime gegenüber öffentlicher Liste |
|---|---:|---:|---:|---:|
| `import_api` | 22 | 1 | 21 | 0 |
| `export_api` | 37 | 1 | 36 | 1 |
| `pattern_api` | 183 | 0 | 183 | 45 |
| `fabric_api` | 112 | 1 | 111 | 14 |
| `utility_api` | 299 | 0 | 299 | 84 |
| `rest_api` | 3 | 0 | 3 | 0 |
| Gesamt | **656** | **3** | **653** | **144** |

`ApiTypes` ist ebenfalls importierbar; es enthält 65 als callable erfasste Namen/Klassen. Alle 509 Namen aus der öffentlichen API-Liste sind in dieser Runtime vorhanden. Drei intern wirkende Destruktor-Exports werden nicht zu Authoring-Tools erklärt. Die übrigen 653 Namen sind **Kandidaten**, weder 653 fachliche Funktionen noch getestete Aufrufe oder vollständige UI-Abdeckung. Argumente, Rückgabewerte und Lizenz-/Versionsgrenzen zusätzlicher Namen bleiben zu prüfen.

Besonders relevante Runtime-Erweiterungen sind `GenerateZippersFromObj`, `RegisterPythonScript`, `ValidateCLOFile`, Rendering-/Material-Getter und Setter, `GetPatternOutlinePoints`, `GetPatternLineInfo`, `MergeSewnPatterns`, `CutPatternAlongInternalShapes` sowie Pattern-CPX-Import/Export. Auch potenziell gute Diagnosen können side effects haben; Signatur/Docstring und kontrollierte Prüfung gehen einer Freischaltung voraus. Dies ist lokale Introspection, kein öffentlicher Herstellervertrag.

## Versions-, Betriebssystem- und Produktgrenzen

1. **MD-Dokumentation ist älter als der Zielbuild.** Das öffentliche API-Changelog endet bei MD 2025.1.201. Dort wird ein macOS-Menüregistrierungsfehler behoben; 2025.1.107 ergänzt `.py`-Plug-ins. Die dokumentierte integrierte `pip`-Erweiterung betrifft ausdrücklich Windows. Daraus folgt weder das Fehlen noch die Verfügbarkeit von `pip` auf diesem Mac. [MD Changelog](https://developer.marvelousdesigner.com/changelog.html).

2. **macOS GPU Simulation gehört zu MD 2026.1.** Die Featureliste vom 2026-08-24 nennt sie ausdrücklich. Die Systemanforderungen von April 2026 mit CUDA-Hinweisen dürfen nicht als Beleg dienen, dass der aktuelle Mac nur CPU-Simulation könne. Derselbe neue Artikel nennt Global Menu Search ausdrücklich **für Windows**. GPU-Modus, Hardwareunterstützung, Ergebnisqualität und API-Ansteuerbarkeit bleiben lokal zu prüfen. [MD 2026.1 New Feature List](https://support.marvelousdesigner.com/hc/en-us/articles/59743730927129-Marvelous-Designer-2026-1-New-Feature-List), [System Requirements, April 2026](https://support.marvelousdesigner.com/hc/en-us/articles/47358219834649-System-Requirements-April-2026).

3. **Neue UI-Funktionen benötigen eigene Abdeckung.** Die 2026.1-Liste nennt unter anderem Pinching, variable Fold Angles, Seamline Rip, Lacing-Erweiterungen und Blend Shape Animation. Nicht aus allgemein vorhandenen Pattern- oder Animationsmethoden auf direkte API-Unterstützung schließen. [2026.1-Featureliste](https://support.marvelousdesigner.com/hc/en-us/articles/59743730927129-Marvelous-Designer-2026-1-New-Feature-List). Lacing erzeugt laut eigenem Manual normale editierbare Schnittteile; dies eröffnet Folgeoperationen, belegt aber keinen API-Einstieg in das eigentliche Lacing-Werkzeug. [Lacing](https://support.marvelousdesigner.com/hc/en-us/articles/55655183639193-Lacing).

4. **CLO SDK ist kein nachgewiesenes MD SDK.** CLO dokumentiert C++-Plug-ins, `.dll`/`.dylib`, Event- und Library-Erweiterungen sowie versionierte SDK-Pakete für Windows/macOS. Das aktuelle Paket v11.0.0 ist CLO 2026.1.224 zugeordnet. Die MD-Plug-in-Seite dokumentiert dagegen `.py`. Methoden- oder Codeähnlichkeit begründet keine MD-Loader-, ABI-, Lizenz- oder Thread-Kompatibilität. [CLO API](https://developer.clo3d.com/), [CLO SDK Download](https://developer.clo3d.com/download.html), [CLO Plug-in Registration](https://developer.clo3d.com/register.html), [CLO Event Plug-in](https://developer.clo3d.com/eventplugin.html).

5. **Qt-Versionen dürfen nicht geraten werden.** CLOs Buildanleitung nennt für CLO 2026 Qt 6.10.3, während ältere CLO-Abschnitte noch Qt 5.15 erwähnen. Diese Angaben sind kein Nachweis für MD 2026.1.149. Nur tatsächlich geladene Host-Bindings und geprüfte ABI-Zuordnung verwenden; keinen zweiten Qt-Runtime in MD injizieren. [CLO Environment Setup](https://developer.clo3d.com/environment.html), [CLO Library API](https://developer.clo3d.com/library.html).

## Alle untersuchten Integrationspfade

| Pfad | Status am 2026-10-06 | Planungsempfehlung |
|---|---|---|
| Eigene typisierte MCP-Tools → eingebettete MD-Python-API | Dokumentierte Basis, Bridge noch nicht gebaut | **P0/P1:** Hauptpfad; zentrale Capability Registry, Schemas, Einheiten, Preconditions und Resultatprüfung. |
| Einmaliges `.py`-Plug-in, externe Datei-/Jobübergabe, native Menüauslösung | Dokumentierte Plug-in-Grundlage, Jobbrücke **P** | **P0:** Prototyp für einen reaktionsfähigen Mac-Hybridpfad. Begrenzte Ausführung kehrt zur GUI zurück; Ergebnisse außerhalb des UI-Kontexts verarbeiten. |
| Persistente Python-Bridge mit Qt-Timer/Dispatcher | Read-only-Probe: PySide2/PySide6 weder geladen noch auffindbar; Dispatcher fehlt | Aktuell kein tragfähiger Erstpfad. Nur bei neuem belastbarem Host-Hook weiter prüfen; Einzelausführung verwenden, keinen Qt-Runtime nachladen. |
| Blocking Socket/`exec` im eingebetteten Interpreter | Existiert als Community-Kandidat; GUI-Freeze und Modaldialogrisiken ausdrücklich beschrieben | Nur Referenz/Diagnose. Kein fertiger Studio-Hybridpfad. |
| Native C++-/`.dylib`-Bridge | Für CLO dokumentiert, für diesen MD-Build nicht nachgewiesen | Bedingte Forschungsoption; Herstellerpaket/Loader/ABI zuerst bestätigen. Nicht auf den kritischen Weg setzen. |
| REST/HTTP-Steuerung | MD-API beschreibt ausgehende Requests, kein Steuerprotokoll | Eigene Loopback-Brücke ist mögliches Design, aber kein vorhandenes Herstellerangebot. |
| Offizieller MCP | In Herstellerdokumentation und gezielter Suche nicht gefunden | Eigenen MCP entwickeln bzw. Community-Code nach Prüfung gezielt wiederverwenden. |
| CLI/Headless/Batch-Simulator | Kein aktueller offizieller 2026.1-Nachweis gefunden | GUI-Host als Baseline. Headless als offenen Nachweisauftrag halten; keine erfundenen Startparameter. |
| CLI-Installation bzw. Terminalstart | Silent Install und Linux-GUI-Start sind offiziell dokumentiert | Kein Nachweis für Headless-Authoring oder Simulationsjobs. |
| Dateiaustausch | Native Projekte, Pattern-JSON, Mesh-/Material-/Animationsformate dokumentiert | Ergänzender Automation-/Validierungspfad; keine Garantie, dass alle editierbaren MD-Zustände erhalten bleiben. |
| AX-/UI-/Tastatur-/Maussteuerung | Native Oberfläche verfügbar, konkrete Abdeckung noch zu prüfen | Gleichberechtigte zweite Ausführungsebene; Auswahl-, Layout-, Modal- und Ergebniszustände prüfen. |
| Reverse Engineering, Binary-Patches, Runtimeersatz | Keine erforderliche unterstützte Grundlage | Nicht als Baseline einplanen; zuerst dokumentierte API, UI und Herstellerwege ausschöpfen. |
| Webkonto / CONNECT / CLO-SET | Webseiten-Login vom Nutzer angegeben | Separater Konto-/Assetpfad; daraus keinen Zugriff auf die lokale MD-Simulation oder den Desktop-API-Host ableiten. |

Zum CLI-Befund: Der Hersteller verneinte am **2022-06-29** in einer Supportantwort Headless-Sitzungen und extern zugreifbares MVPython. Dieser alte Befund beweist keine Unmöglichkeit in 2026; es fehlt ein aktueller positiver Nachweis. [Python Command Line Example](https://support.marvelousdesigner.com/hc/en-us/community/posts/48272742764441-Python-Command-Line-Example?page=1). [Silent Install](https://support.marvelousdesigner.com/hc/en-us/articles/22890429168665-Marvelous-Designer-Silent-Install-No-GUI-Installation) betrifft Installation, [Linux Setup](https://support.marvelousdesigner.com/hc/en-us/articles/50922660869401-Setup-Guide-for-Marvelous-Designer-on-Linux) den Start einer AppImage-GUI.

Beim Formatpfad müssen Geometrie, Einheiten/Achsen, Materialreferenzen, Texturen, Nahtsemantik, UVs, Thickness, Animation und Avatar getrennt geprüft werden. FBX dokumentiert beispielsweise Beschränkungen für mitexportierte Joints; Trim-Import ist kein kollidierender Avatarersatz. [FBX Import/Export](https://support.marvelousdesigner.com/hc/en-us/articles/47358232885017-3D-File-FBX-Import-Export). Projekt-Roundtrips bleiben zusätzlich erforderlich.

## Community-MCPs: geprüfte Kandidaten, keine eigene Liveabnahme

### `ysk424/marvelous-designer-mcp`

[Repository](https://github.com/ysk424/marvelous-designer-mcp), [C++-Status](https://github.com/ysk424/marvelous-designer-mcp/blob/master/cpp_plugin/README.md), [MIT-Lizenz](https://raw.githubusercontent.com/ysk424/marvelous-designer-mcp/master/LICENSE), abgerufen 2026-10-06.

**T:** Externer stdio-MCP kommuniziert per Loopback-TCP mit eingebettetem Python. Das README beschreibt freien Python-Code, einige Wrapper und einen blockierenden Listener, der die GUI anhält. Modaldialoge können festhängen. Ein Windows-MD-Test verneint DLL-Ladung; das ist kein Test des Mac-Builds. Der C++-Teil ist Win32/WinSock-basiert und als CLO-only/experimentell beschrieben. Zudem behauptet das Haupt-README einen getesteten CLO-Weg, während die C++-Datei CLO-Tests ausdrücklich verneint.

**Bewertung:** Discovery-/Interpreter-/Transportideen übernehmen, sofern konkret geprüft. GUI-Freeze, beliebiges `exec` und fehlende Mac-Abnahme schließen eine ungeprüfte Übernahme als vollständige Studio-Lösung aus. MIT ist geprüft; damit sind MD-Host-/SDK-/Assetrechte nicht bestätigt.

### `dcc-mcp/dcc-mcp-marvelous-designer`

[Repository](https://github.com/dcc-mcp/dcc-mcp-marvelous-designer), [MIT-Lizenz](https://raw.githubusercontent.com/dcc-mcp/dcc-mcp-marvelous-designer/main/LICENSE), abgerufen 2026-10-06.

**T:** Kleine typisierte Oberfläche für Inventar, Rechteck, Import, Simulation und Export. Das Projekt sagt ausdrücklich, dass lizenzierte Host- und Engine-Abnahme fehlen. Optionaler Bootstrap setzt ein bereits geladenes Qt-Binding samt laufender Qt-App voraus; MD-Verfügbarkeit ist unbestätigt. Die Tests mit Attrappen belegen Verträge, keine Clothphysik. Simulation ist synchron; Timeout belegt keinen Abbruch.

**Bewertung:** Gute Kandidaten für typed contracts, Pfad-/Artefaktkontrolle und Lifecycle. Der dokumentierte kleine Umfang erfüllt nicht „jede Funktion“. Hostthread- und Liveannahmen zuerst isoliert validieren.

## Lizenz und Betriebsmodus

Der Zielhost wurde als **Personal** beobachtet. Offizielle Python-/Plug-in-Seiten nennen keine Enterprise-Pflicht; konkrete API-Verfügbarkeit muss am eigenen Build getestet werden. Herstellerregeln unterscheiden Einzelpersonen/Freelancer von Unternehmen; die aktuelle Lizenzübersicht trennt unter anderem Online-, Floating-, Linux- und Academic-Produkte. Keine Enterprise-/Linux-/Farmfähigkeiten aus einer Personal-Mac-Sitzung ableiten und keinen Kauf allein wegen eines unbestätigten SDK-Pfads empfehlen. [License Types](https://support.marvelousdesigner.com/hc/en-us/articles/47358269350041-What-kind-of-licenses-does-Marvelous-Designer-offer), [Personal vs Enterprise](https://support.marvelousdesigner.com/hc/en-us/articles/47358297616153-What-is-the-difference-between-Personal-and-Enterprise-License).

Für veröffentlichte Bridges separat prüfen: verwendete SDK-Bedingungen, Weitergabe von Herstellerdateien, Abhängigkeiten sowie Nutzungsrechte an Avataren, Stoffen und Store-Assets. Die Implementierung sollte grundsätzlich gegen die installierte Host-API arbeiten und keine proprietären Herstellerpakete ungeprüft mitliefern. Kontoaktivierung, Lizenzverwaltung und Einkäufe sind keine automatisch autorisierten Authoring-Jobs.

## Gezielte PoCs und Prioritäten

Diese Prüfungen sind vorgeschlagen, **hier nicht ausgeführt**. Schreibende Fälle in neuen Wegwerfprojekten mit Schutz des geöffneten Originals.

| Priorität | PoC | Abschlusskriterium |
|---|---|---|
| P0 | Build/Python/Modulinventar rein lesend | Basis bereits belegt in `runtime-capabilities.json`; Signaturen/Docstrings und Zusatznamen vervollständigen. Callables nicht mit Fachabdeckung gleichsetzen. |
| P0 | Hostthread und reaktionsfähige Bridge | Heartbeat, Read-only-Job, Ergebnis und erneute GUI-Bedienung gelingen; keine fremden Qt-/Python-Runtimes; keine API-Aufrufe auf unbewiesenen Workerthreads. |
| P0 | Einzelskript-Bridge als Alternative | Job-ID atomar gelesen, genau einmal abgearbeitet, Resultat atomar geschrieben, Plug-in kehrt zurück; native Bedienung funktioniert danach. |
| P0 | Dialog-/Timeout-/Crashzustände | Fehlerzustand erkennbar; Timeout führt nicht zum blinden Wiederholen; Original geschützt; Recovery dokumentiert. Kein behauptetes Cancel ohne Hostnachweis. |
| P1 | Vollständiger Authoring-Minimalpfad | Avatar → zwei Teile → Naht → Stoff → Anordnung → Simulation → neues ZPRJ → Reopen → überprüfbarer Mesh-/Materialexport. |
| P1 | Pattern-/Material-Roundtrip | Native Projektkopie und Pattern-JSON erhalten definierte Felder; nicht erhaltene Felder explizit dokumentiert. |
| P1 | Mac CPU/GPU | Beide auswählbaren Wege am tatsächlichen Host prüfen; Laufzeit, Stabilität, Geometrie-/Collisionqualität messen. Fehlende Modusfähigkeit präzise melden. |
| P1 | API-/UI-Abdeckungsregister | Jede Produktoperation trägt einen konkreten Pfad, Preconditions, Beobachtung, Verifikation und Ergebnisstatus. Nachweisstatus je Build/OS. |
| P2 | Komplexe Funktionen | Je ein isolierter Fall für Lacing, Fold, Pinching, Ripping, Zipper, Animation, UV/Bake, Trims und Topstitching; anschließend kombinierter Studiogarmentfall. |
| P2 | Optionale native/Headless-Brücke | Nur nach neuem belastbarem Hersteller-/Laufzeitbeleg; keine CLO-Annahme als MD-Abschluss ausweisen. |

## Umsetzungskonsequenzen für den Hauptplan

- Funktionserfassung braucht zwei Nenner: **Hersteller-/Build-Produktinventar** und **Laufzeit-APIinventar**. Sie dürfen nicht gleichgesetzt werden. Inaktive, Beta-, OS- und Lizenzfunktionen separat markieren; auch eine Grenze zählt als dokumentierter Befund, aber nicht als agentisch nutzbar.
- Eine Capability Registry darf Zustände wie `documented`, `runtime_present`, `tested`, `unavailable`, `blocked` führen. Ein vorhandener Callable ist noch kein nutzbares Tool. Öffentliche Fähigkeiten nur mit geprüften Signaturen und Ergebniskontrollen freischalten.
- Keine pauschale Python-Shell als vollständigen MCP verkaufen. Für große APIflächen generierte allowlisted Dispatch-Verträge mit fachlichen Tools kombinieren; unbekannte Signaturen und Typen zuerst prüfen. Entwicklungsdiagnosen von Authoring-Tools trennen.
- Modelle austauschbar anbinden: MCP stellt strukturierte Operationen, Artefakte, Zustandsauszüge und Bilder bereit. Weder Modellname noch Prompt garantiert CAD-, Schnittkonstruktions- oder Studioqualität.
- Effizienz mit Jobs/Batches, Wiederverwendung geprüfter Blöcke/Materialien, Dirty-State-Prüfung, gezielten Bildern und grob-zu-fein-Simulation erreichen. Nur Änderungen am selben MD-Host serialisieren; Analyse außerhalb des Hosts parallelisieren.
- Qualität über fachliche Benchmarks belegen: Schnitt-/Nahtkonsistenz, Drapierung, Collisionfreiheit, Materialplausibilität, UV-/Texelanforderungen, Topologie/Export, Wiederöffnen und Ziel-DCC-Import. „Alle Buttons erreichbar“ genügt nicht.
- Bedarf an externem DCC für Retopologie, Rigging, Finalrender oder besondere Detailarbeit offen führen. Ein MD-MCP sollte den MD-Anteil vollständig beherrschen; industrielle Lieferfähigkeit wird am vereinbarten Endprodukt gemessen.

## Noch ungewiss

1. Signaturen, Semantik und Optionsklassen von MD 2026.1.149, besonders 144 zusätzlich beobachtete Namen. Namenvergleich und Modulimports sind bereits belegt.
2. Reaktionsfähiger Einmal-Dispatcher, Eventloop und sichere komplette Jobausführung auf diesem Mac. Python 3.11.8/MainThread sind belegt; PySide2/PySide6 wurden nicht gefunden.
3. Verfügbarkeit/Qualität aller UI-only und 2026.1-Funktionen unter automatisierter Steuerung.
4. Aktuelle offizielle MD-native-SDK-, Startup-, Event-, CLI- oder Headless-Angebote außerhalb öffentlicher Quellen.
5. Umfang des Pattern-JSON und native Zustands-/Rollbackmöglichkeiten.
6. Mac-GPU-APIkontrolle, Abbruchmöglichkeiten und große Simulationsjobs.
7. Signatur-/Dokumentationstypfehler und Unterschiede zwischen `ApiTypes` und historisch CLO-benannten Typen.

Diese Punkte sind konkrete Implementierungs-/Prüfaufträge. Sie rechtfertigen keinen pauschalen Stopp der Planung und keine Behauptung bereits erreichter lückenloser Nutzung.
