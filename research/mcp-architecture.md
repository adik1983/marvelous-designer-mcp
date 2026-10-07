# MCP-Architektur für Marvelous Designer auf macOS

Recherche und Architekturvorschlag vom **2026-10-06**. Zielversion laut Nutzerreferenz und lokalem Read-only-Probe: **Marvelous Designer Personal 2026.1, Build 2026.1.149**. Dieser Teilbericht liefert einen Plan. Der Hauptagent hat die eingebettete Python-Runtime und Module lesend geprüft; keine Bekleidungsbearbeitung, Simulation, Vollabdeckung oder Studioqualität wurde damit abgenommen.

## 1. Ergebnis und Grenzen

Ein sehr leistungsfähiger MCP sollte **fachliche Befehle mit überprüfbaren Ergebnissen** anbieten und die Marvelous-Anbindung austauschbar halten. Reihenfolge der Ausführung: belegte öffentliche Hersteller-API bzw. belegtes Scripting, anschließend semantische macOS-UI-Steuerung, zuletzt kontrollierte visuelle Eingaben. Ein reiner Screenshot-/Maus-MCP ist für präzise Schnitte, große Produktionsserien und sichere Wiederaufnahme zu schwach. Die lokale Basis ist bereits besser: die [Runtime-Evidenz](runtime-capabilities.json) bestätigt Python 3.11.8, arm64, `MainThread`, alle sechs API-Module und `ApiTypes`; `GetPatternCount` ergab im unberührten Dokument null. Sie enthält 656 rohe callable Namen über die sechs Module sowie 65 in `ApiTypes`; Aliase, Destruktoren und Typen sind keine 721 verschiedenen Fachfunktionen. Importierbarkeit und Namensinventar beweisen noch keine korrekte Signatur, Semantik oder vollständige Coverage.

**„Jede Funktion“ ist ein messbares Ziel, keine derzeit belegte Eigenschaft.** Insbesondere custom-gezeichnete 2D-/3D-Ansichten, nicht exponierte Objektzustände, Lizenz-/Plattformgrenzen, neue Funktionen und nicht beobachtbare Simulationszustände können Lücken verursachen. Ein allgemeines Klickwerkzeug macht eine Funktion erreichbar, beweist jedoch weder zuverlässige Nutzung noch Fachqualität. Bleibt eine Funktion technisch nicht steuerbar oder ihr Ergebnis nicht verifizierbar, bleibt das Vollabdeckungsgate offen; eine manuelle Restliste schließt es nicht.

Das Serverdesign ist unabhängig vom Modell. „Codex“, „Opus 5.5“ und andere Agenten bezeichnen vom Nutzer gewünschte Zugänge. Die tatsächlich verfügbaren **Host-, Client- und Modellversionen** werden separat erfasst; eine konkrete Modellbezeichnung beweist keine MCP-, Bild-, Ressourcen- oder Task-Unterstützung des Hosts. Der Server benötigt keine eigene Inferenz und wechselt keine Anbieter.

## 2. Verifizierte Protokollgrundlage

- Die veröffentlichte [MCP-Spezifikation 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) verwendet JSON-RPC 2.0 und bietet Tools, Resources und Prompts. Diese Revision arbeitet mit Versions-/Capability-Metadaten je Request; frühere Revisionen verwenden `initialize`. [Versionierung und Kompatibilität](https://modelcontextprotocol.io/specification/2026-07-28/basic/lifecycle).
- Der offizielle [TypeScript-SDK-v2-Zweig](https://ts.sdk.modelcontextprotocol.io/v2/) ist laut aktueller Dokumentation die stabile Linie für diese Revision. Die [v1-Linie](https://ts.sdk.modelcontextprotocol.io/) unterstützt bis 2025-11-25. SDK-, Runtime- und Paketversionen bei Projektbeginn konkret pinnen, nicht `latest` in Produktionsstarts benutzen.
- [SDK v2: Legacy-Clients](https://ts.sdk.modelcontextprotocol.io/v2/serving/legacy-clients.html) dokumentiert Kompatibilität. Bei stdio kann eine 2025-Verbindung auf den Legacy-Pfad festgelegt werden. Nicht behaupten, alle Hosts würden dadurch automatisch funktionieren; Handshake, Schemas, Bilder, Abbruch und Fehlerfälle müssen pro realem Host geprüft werden.
- [2026-Tasks](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks) sind eine opt-in Extension `io.modelcontextprotocol/tasks`; Abbruch ist kooperativ. Ihre Formen und Semantik unterscheiden sich von [2025-Tasks](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks). Diese beiden Profile niemals vermischen.
- [Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) unterstützen Input-/Output-Schemas und strukturierte Ergebnisse. Der Kern wird als typisierter Vertrag mit zusätzlich kurzen Textresultaten für ältere Hosts entworfen.

**Entscheidung:** Lokales stdio-Frontend auf dem aktuellen geprüften SDK-v2-Stand; separate Wire-Profile je Protokollgeneration. Dauerhafte Marvelous-Sitzung und Jobs gehören in einen gemeinsamen lokalen Broker, unabhängig von der Lebensdauer eines Host-Frontends. Langläufer funktionieren auch ohne native MCP-Tasks über normale `md_job_start`-, `md_job_get`- und `md_job_cancel`-Tools. Das ist ein expliziter Anwendungskontrakt, keine erfundene MCP-Methode. Tasks werden erst nach bestandenem Host-PoC zusätzlich angeboten.

## 3. Architektur und Zuständigkeiten

```mermaid
flowchart TD
  A[Codex / Claude-Host / anderer MCP-Host] --> B[stdio-Frontend und Protokollprofile]
  B --> C[Lokaler Broker: Policy, Queue, Lease, Jobjournal]
  C --> D[Typisierte Fachbefehle und Workflow-Rezepte]
  D --> E[Capability-Router]
  E --> F[Belegter MD-API- oder Scripting-Adapter]
  E --> G[Swift-Helper: Accessibility und UI-Aktionen]
  E --> H[Begrenzte visuelle Canvas-Steuerung]
  F --> I[Marvelous Designer]
  G --> I
  H --> I
  I --> J[Beobachtung: Native Daten / AX / Bilder / Dateien]
  J --> C
  C --> K[Checkpoints, Exporte und Prüfnachweise]
```

| Baustein | Verantwortung | Verbotene Abkürzung |
| --- | --- | --- |
| MCP-Frontend, TypeScript | Protokollprofil, Tool-/Resource-/Prompt-Katalog, Schemafehler, Host-Fähigkeiten | Modellnamen als Capability-Schalter verwenden |
| Broker, TypeScript | Ein gemeinsamer Writer pro MD-Prozess, Queue, Autorisierung, Jobjournal, Lease und Wiederaufnahme | Jeder Host startet einen unabhängigen Controller für dieselbe App |
| Fachkern | Einheiten, Objektbezüge, Invarianten, Wiederholbarkeit, Vor-/Nachbedingungen, Rezepte | Fachresultat aus einem erfolgreichen Klick ableiten |
| Herstelleradapter | Nur konkret belegte Funktionen, Parameter, Versionen, Plattform und Lizenz | Eine CLO-Funktion ungeprüft Marvelous zuordnen; freie Python-/Shell-Evaluation anbieten |
| Nativer Helper, Swift | Prozessidentität, AX-Baum, Werte/Aktionen, Fenster, fokussierte Eingaben, ScreenCaptureKit | Private APIs, TCC-Umgehung oder systemweite uneingeschränkte Agentensteuerung |
| Visueller Adapter | Frische App-Aufnahme, lokale Anker, kalibrierte Koordinaten, kontrollierte Gesten | Feste Bildschirmkoordinaten und nicht geprüfte Blindklickketten |
| Artefakt-/QA-Schicht | Sichere Pfade, Save/Open-Beweis, Exportprüfung, Reports und Content-Hashes | Eigenes Scene-Read-Model als vollständigen proprietären App-Zustand ausgeben |

Broker und Swift-Helper kommunizieren über eine zugangsbeschränkte lokale IPC-Verbindung, beispielsweise Unix-Domain-Socket. Nachrichten tragen Protocol-Version, Operation-ID, Sequenznummer und erlaubte Operationsart. Ein Broker-Lock und OS-Prozessidentitätsprüfung verhindern zwei aktive Controller. Der Helper erhält nur die minimalen Befehle und den konkreten MD-Prozess; kein allgemeines System-Control-API als Produktionswerkzeug.

**Aktuelle Herstelleradapterentscheidung:** Externer Broker erstellt kurze, typisierte, versionierte Python-Batches mit Command-/Resultdateien. Der bestätigte offizielle Script-/Plugin-Einstieg wird über AX-verifizierte UI ausgelöst; die API-Batches laufen auf dem MD-Host-Mainthread. UI-Fallback nutzt denselben seriellen Scheduler. Die [Runtime-Evidenz](runtime-capabilities.json) zeigt weder `PySide6` noch `PySide2` als discoverable oder bereits geladen. Deshalb keinen vorhandenen PySide-/QTimer-Dispatcher behaupten und keine permanente Mainthread-Pollingschleife starten, die den MD-Eventloop blockiert. Einen offiziell erlaubten nicht blockierenden Event-/Native-Dispatcher als späteren gezielten Upgrade-PoC prüfen; er ist keine Voraussetzung für den ersten vollständigen Workflow.

Der Batchcompiler akzeptiert nur bekannte Commands und verweist auf ein festes Bridge-Modul; keine freie Scriptdatei vom Modell übernehmen. Request-/Resultdateien sind auf Nutzer/Projekt beschränkt, atomar vollständig sichtbar und tragen Operation-ID, Argument-Hash und Status. Start-/Resultmarker unterscheiden noch nicht gestartete, laufende und unklare Ausführung. Nach einem Crash keine Datei blind erneut triggern. Der bestätigte Moduleinstieg ersetzt nicht die Prüfung jedes Command-Wrappers, seiner Mainthread-Anforderungen, Parameter und Nachbedingungen. Herstellerdokumentation, Lizenz-/Verteilungsrechte und Grenzen bleiben verbindlich.

## 4. Beobachtung und referenzierbare Zustände

`md_state_get` liefert kompakte strukturierte Daten mit `observed_at`, Prozess-/App-Build, Dokumentreferenz, geöffnete Fenster, aktive Ansicht/Tool/Selektion, modalen Zustand, Simulationsstatus, verfügbaren Objektinformationen und **Datenquelle je Feld**. Fehlende Werte sind `unknown`, nicht erfundene Defaults. Große Objektlisten sind paginiert; Detailabfragen und Ansichtsaufnahmen werden gezielt geladen. Diff-Resources liefern nur Änderungen seit einer geprüften Beobachtung.

Priorität der Evidenz: dokumentierte native Abfrage → eindeutig beobachtbares UI-Attribut → unabhängig geprüfter Datei-/Exportinhalt → visuelle Beobachtung. Jede Beobachtung erklärt ihren Umfang. Eine native Zahl ist nicht automatisch korrekt, ein Bild beweist keine unsichtbare Nahttopologie und eine exportierte Meshzahl nicht den laufenden Simulationszustand.

Objektbezüge tragen mindestens `document_id`, `object_id` beziehungsweise belegten nativen Index, `kind` und `observed_revision`. Dokumentwechsel, Undo, Import, Objektlöschung und Neuladen können Referenzen ungültig machen. Fehlen persistente native IDs, muss die Bridge Indizes und selbst vergebene IDs neu auflösen; sie darf nicht behaupten, diese seien Hersteller-UUIDs.

Eine Broker-Revision zählt beobachtete Änderungen. **Sie ist keine echte MD-Transaktionsrevision**, wenn die Software nicht alle Änderungen meldet. Deshalb vor kritischen Aktionen zusätzlich frische, operationsbezogene Vorbedingungen prüfen. Bei nicht beobachtbarer gleichzeitiger Benutzeränderung Writer anhalten und Zustand neu synchronisieren. Eine rein visuelle Prüfung kann vollständige Optimistic-Concurrency-Sicherheit nicht ersetzen.

Apple bietet [AXUIElement](https://developer.apple.com/documentation/applicationservices/axuielement_h) zur Abfrage verfügbarer Attribute/Aktionen sowie [AXIsProcessTrustedWithOptions](https://developer.apple.com/documentation/applicationservices/1459186-axisprocesstrustedwithoptions?changes=_6) für den Trust-Status. Welche Elemente MD tatsächlich exponiert, bleibt ein lokaler PoC. [ScreenCaptureKit](https://developer.apple.com/documentation/screencapturekit?changes=_1_3&language=objc) erlaubt gezielte Aufnahme und setzt die Benutzerberechtigung für Screen Recording voraus. Berechtigungen werden mit ihrem realen Status erfasst; der erste Dialog gewährt sie nicht automatisch.

## 5. Befehls- und MCP-Vertrag

Alle folgenden Namen sind **vorgeschlagene eigene Tools**, keine Behauptung über vorhandene MD-APIs:

| Toolfamilie | Zweck |
| --- | --- |
| `md_system_info`, `md_capabilities_query` | Installations-/Host-/Adapterstand und begründete Funktionsverfügbarkeit |
| `md_state_get`, `md_objects_query`, `md_view_capture` | Zustand, paginierte Objekte und konkrete 2D-/3D-Ansichten |
| `md_document_open`, `md_checkpoint_create`, `md_checkpoint_restore`, `md_document_save` | Dokument-/Wiederherstellungsabläufe mit Pfad- und Ergebnisprüfung |
| `md_pattern_*`, `md_sewing_*`, `md_fabric_*`, `md_avatar_*`, `md_trim_*` | Fachlich typisierte Operationen, soweit belegte Adapter existieren |
| `md_command_apply`, `md_batch_apply` | Discriminated-Union aus versioniertem erlaubtem Command-Katalog; kein freier Befehlsstring |
| `md_job_start`, `md_job_get`, `md_job_cancel` | Langläufer und Workflow-Jobs über alle kompatiblen Hosts |
| `md_dialog_inspect`, `md_dialog_resolve` | Bekannte Dialogzustände und erlaubte, begründete Antworten |
| `md_export_*`, `md_quality_check`, `md_artifacts_query` | Exportprofile, unabhängige Prüfungen und greifbare Resultate |

Ein Tool darf nur aktiviert werden, wenn mindestens ein dazu passender Adapter auf dem aktuellen Profil geprüft ist. Verfügbare Tools behalten deterministische Reihenfolge und stabile Schemas. Ein versionsgebundener Katalog und `capabilities_query` erlauben gezielte Suche, ohne hunderte unbekannte Funktionen in jeden Modellkontext zu laden. Änderungen der Toolliste nutzen nur die vom Host unterstützte Notification-Form.

Ein Schreibrequest enthält `schema_version`, `operation_id`, `document_id`, `expected_observation`, typisierte `command`, Zielreferenzen, Einheiten, Timeout-/Wiederherstellungsregel und optional eine autorisierte Checkpointreferenz. Schemas begrenzen Koordinaten/Anzahlen, Größen, akzeptierte Enumerationen, Dateitypen und zusätzliche Felder. Mengeneinheiten werden an allen Grenzen explizit normalisiert; Kamera-/Bildpunkte, 2D-Schnittkoordinaten und 3D-Weltkoordinaten bleiben unterscheidbar.

Ein Ergebnis enthält `outcome` (`verified`, `failed`, `partial`, `unknown`, `blocked`), den verwendeten Adapter, tatsächliche Vor-/Nachzustände, erzeugte Objektreferenzen, Job-/Checkpoint-ID, Warnungen, fachliche Prüfresultate und Evidenzlinks. Fehler mit Wiederholungs-/Recovery-Klasse: `STALE_STATE`, `APP_BUSY`, `MODAL_BLOCKED`, `UNSUPPORTED_CAPABILITY`, `PERMISSION_DENIED`, `PRECONDITION_FAILED`, `POSTCONDITION_FAILED`, `OUTCOME_UNKNOWN`, `CANCEL_PENDING`. Protokollfehler bleiben von korrekt ausgeführten Toolresultaten mit `isError` unterscheidbar. Keine pauschalen „success“-Strings.

Resources: `md://environment`, `md://capabilities/{build}`, `md://document/{id}/summary`, `md://objects/{id}`, `md://job/{id}`, `md://artifact/{id}`, `md://workflow/{recipe}/requirements`. Zugriff bleibt dokument-/nutzergebunden; ein erratener URI darf keine fremden Daten liefern. Prompts dienen als anwählbare Arbeitsrezepte etwa für Schnittplanung, Stoffkalibrierung, Fehlersuche und Übergabe. Prompts ersetzen keine serverseitigen Regeln. Die [Resource](https://modelcontextprotocol.io/specification/2025-11-25/server/resources)- und [Prompt](https://modelcontextprotocol.io/specification/2025-11-25/server/prompts)-Prinzipien werden mit den entsprechenden Wire-Profilen umgesetzt.

## 6. Zuverlässige Ausführung, Checkpoints und Recovery

1. Identität/Berechtigung/Capability prüfen, Writer-Lease erwerben, Dokument und aktuelle operationsbezogene Beobachtung bestätigen.
2. Eingaben semantisch validieren und konkrete Schritte planen; nötige Postconditions und Wiederherstellbarkeit vor dem ersten Eingriff bestimmen.
3. Vor riskanter Mutation ein **verifizierbares vollständiges Projektcheckpoint** erstellen, soweit die aktuelle App dies unterstützt. Erst Save-As/Open-Roundtrip samt erforderlicher Abhängigkeiten beweist Wiederherstellbarkeit. Ein Screenshot oder Mesh-Export ist kein Ersatz für ein editierbares Projekt.
4. Schritt ausführen, begrenzt auf echte Zustandsänderung warten, Resultat unabhängig nachlesen. Bei jedem irreversiblen/unsicheren Zwischenschritt separat journalisieren.
5. Erfolg nur nach fachlicher Postcondition; Artefakte erst aus temporären Ausgabepfaden mit vollständiger Prüfung in die freigegebene Ergebnisversion übernehmen.
6. Bei Störung anhalten, bekannte Recovery ausführen und anschließend erneut beobachten. Bei unklarem Ergebnis keine Mutation blind wiederholen.

**Keine falschen ACID-Versprechen:** Ein proprietärer Desktopprozess bietet nicht automatisch Transaktionen. Batch bedeutet ein orchestrierter Ablauf mit partiellen Resultaten. Rollback erfolgt über bewiesenes Undo nur für exakt getestete reversible Befehle oder über verifiziertes Wiederöffnen eines vollständigen Checkpoints. Disk-Atomic-Rename macht einen Export atomar sichtbar, nicht die gesamte MD-Sitzung. Crash während einer UI-Aktion kann `OUTCOME_UNKNOWN` erzeugen.

`operation_id` plus normalisierte Argument-Hashes verhindern doppelte Dispatches aus wiederholten Hostrequests. Genau-einmal-Ausführung ist über UI nach einem Crash nicht allgemein beweisbar. Der Broker prüft Journal und Appzustand, bevor er fortsetzt; bei identischem Schlüssel mit anderen Argumenten erfolgt Ablehnung. Das Journal wird vor und nach risikobehafteten Schritten dauerhaft geschrieben.

Modal-Recovery ist eine explizite Zustandsmaschine: kein Dialog → bekannter Hinweis → erwarteter Datei-/Optionsdialog → unbekannter Dialog → Berechtigungs-/Login-/Zahlungsdialog. Nur bekannte erlaubte Dialoge dürfen automatisch beantwortet werden. Bei „Save changes?“ zuerst ungespeicherten Zustand sichern oder aufgrund einer bereits konkret autorisierten Regel handeln; nicht generell „Don't Save“. Unbekannte Dialoge erzeugen eine kompakte Aufzeichnung und `blocked`, nicht reflexartig Escape/Enter. Anmeldung, Lizenzkauf und externe Veröffentlichung bleiben menschlich kontrollierte Aktionen.

## 7. Langläufer, Abbruch und Parallelität

Eine Simulation, komplexer Import oder Export erhält einen dauerhaften Job. Domänenzustände: `queued`, `running`, `waiting_for_input`, `cancel_requested`, `completed`, `failed`, `cancelled`, `outcome_unknown`. MCP-Taskzustände werden pro Protokollgeneration darauf abgebildet; der Domänenzustand bleibt die Wahrheit über die App. Mit der aktuell belegten Batchbasis ist der Broker asynchron, aber ein MD-Mainthread-Aufruf kann trotzdem die App blockieren. Jobstatus macht einen synchronen Herstelleraufruf nicht abbrechbar. Lange Abläufe soweit semantisch möglich in kurze Batches teilen; tatsächliche Simulations-/Stop-/Progress-Semantik und UI-Reaktionsfähigkeit separat prüfen. Keine parallelen API-Aufrufe von Backgroundthreads zur Umgehung eines blockierten Mainthreads.

`start` bestätigt nur Annahme und liefert `job_id`. Progress wird aus realen Ereignissen/Zählern abgeleitet; ansonsten Phase und Laufzeit statt erfundener Prozentwerte. Maximalzeit, Inaktivität und Appunresponsiveness sind unterschiedliche Gründe. Abbruch wird erst als `cancelled` ausgewiesen, wenn die tatsächliche MD-Operation gestoppt wurde. Kann MD sie nicht kontrolliert stoppen, bleibt `cancel_requested`/`outcome_unknown` mit Erklärung; kein automatisches Force-Quit mit Datenverlust. Bei Verbindungsausfall läuft ein bereits autorisierter dauerhafter Job gemäß seiner hinterlegten Policy weiter oder stoppt kontrolliert.

**Eine MD-Instanz = ein Writer.** Alle Agenten dürfen nach Berechtigung lesen und offline planen; mutationsbehaftete Reads/Exports und UI-Abfragen müssen ebenfalls mit der App koordiniert werden. Die Queue trägt Owner, Priorität, Lease, Deadline und Cancellation-Token. UI-Befehle laufen seriell. Auch während einer Simulation bleiben erlaubte Eingriffe ausdrücklich eingeschränkt. Wiedervergabe eines abgelaufenen Leases erst nach Reconciliation; ein TTL macht eine laufende Appaktion nicht sicher beendet. Mehr parallele Produktion erfordert separat belegte unabhängige MD-Instanzen, Lizenz-/Hardwareprüfung und getrennte Dokumente/Worker.

## 8. UI-Fallback ohne Blindflug

AX-Aktionen/Werte zuerst; Menüs und beobachtete Shortcuts nur mit bestätigtem Kontext; Canvas-/visuelle Eingaben zuletzt. Verwendete Menüpfade, erlaubte Rollen, Lokalisierung und Optionswerte sind buildgebunden. Geometrische Eingaben verwenden Fenster-/Viewport-Anker, Retina-/Display-Skalierung, bekannte Kameratransformation und unmittelbar davor beobachtete Selektion. Gesten haben bounded Dauer/Schritte und geprüfte Nachbedingungen. Fokus darf nicht still in einer anderen App liegen.

Die UI-Schicht darf eine fehlgeschlagene Herstelleroperation nur dann ersetzen, wenn der native Aufruf sicher **nicht** gewirkt hat und die UI-Variante dieselben Vor-/Nachbedingungen erfüllt. „API meldet Timeout, also noch einmal klicken“ erzeugt Doppelwirkungen und ist verboten. Screen-Region, UI-Baum und aktiver Dialog werden zweckgebunden erfasst. OCR-/Vision-Schätzungen kennzeichnen Unsicherheit; die Ausführung entscheidet anhand der erforderlichen Evidenz, nicht anhand einer frei erfundenen Confidence-Schwelle.

Nicht voraussetzen: vollständig beschrifteter AX-Baum, steuerbare 3D-Viewport-Objekte, Hintergrund-Rendering im gesperrten Desktop, Headless-Modus oder Zugriff auf alle Dokumentdaten. Diese Punkte sind früh zu testen. TCC-Berechtigungen, stabile Helper-Codeidentität und funktionierende Session sind reale Infrastrukturvoraussetzungen. Berechtigungsentzugs-, Displaywechsel-, Appneustart-, fremder-Fokus- und Benutzerinterventionsfälle gehören in die Integrationsprüfung.

## 9. Sicherheit und Verteilung

Lokale Arbeitsweise ohne Cloudzwang. stdio-Frontend und IPC sind auf den lokalen Nutzer beschränkt. Assets und Projektnamen sind Daten; aus Dateinamen, Metadaten, Online-Inhalten oder Library-Text darf keine zusätzliche Toolanweisung entstehen. Zugriff nur auf freigegebene Projekt-/Librarypfade mit kanonischer Pfadauflösung, Symlink-/Traversalprüfung und bewusster Überschreibregel. Grenzen und Dateigrößen vor Import prüfen. Keine Secrets, unredigierten fremden Fenster oder komplette Desktopaufnahmen in Log-/Modellkontext.

Standardtools bieten keine freie Shell, kein unbeschränktes Python, keine DLL-/Plugin-Injektion und keinen freien Netzwerkzugriff. Falls Hersteller-Scripting verfügbar ist, wird ausschließlich ein versioniertes Bridge-Modul mit erlaubten Commands ausgeführt. Library-/Marktplatzdownload, Upload, Bezahlung, Veröffentlichung, Appbeenden und Überschreiben wertvoller Originale benötigen eine passende konkrete Autorisierung. Wiederholte normale Bearbeitungsaktionen im freigegebenen Projektumfang benötigen keinen neuen Dialog pro Klick.

Optionales Streamable HTTP erst nach lokalem Releasebedarf: Loopback, Prüfung von Host/Origin, Authentisierung, begrenzte Requests und Schutz vor DNS-Rebinding. Diese Maßnahmen folgen den [offiziellen HTTP-Transportregeln](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http). Remote-Zugriff benötigt zusätzlich TLS, echte nutzergebundene Authentisierung, dokumentierte Rechte und Workerisolation; nicht einfach `0.0.0.0` aktivieren. Der lokale Helper wird mit stabiler Identität gebaut; Distributions-/Signierungs-/Notarisierungsweg und TCC-Neustartverhalten im Packaging-PoC prüfen.

## 10. Versionsregister und ehrliche Coverage

Register je Kombination aus **MD-Build × macOS-Version × CPU/GPU × Lizenz/Edition × UI-Sprache × Adapterversion**; Host-Wireprofile getrennt. Ein MD-Update entwertet nur tatsächlich betroffene Nachweise, führt aber zunächst zu einem sicheren Diagnosemodus für ungeprüfte Mutation. Kein stilles Weiterverwenden von Menükoordinaten.

Jeder Coverage-Eintrag enthält Funktions-ID, Quelle/Menüpfad, Varianten und Parameter, Kontext/Preconditions, native Abbildung, UI-Abbildung, Abfrageweg, Ergebnisprüfung, Recovery/Abbruch, Sicherheitsklasse, PoC-/Testfälle, Ergebnisartefakte, geprüften Build und offene Grenze. Enumerationen, Eigenschaftseditoren, Kontextmenüs, Shortcuts und optionsabhängige Varianten zählen ebenfalls; eine Zeile „Pattern edit“ deckt nicht alle Schnittfunktionen ab.

| Status | Bedeutung | Zählt als verifizierte autonome Abdeckung? |
| --- | --- | --- |
| `unknown` | Noch nicht vollständig inventarisiert | Nein |
| `inventoried` | Existenz/Varianten aus Quelle oder Installation belegt | Nein |
| `implementation_pending` | Vertrag/Routing geplant, Adapter fehlt | Nein |
| `execution_verified` | Aktion auf festem Build funktioniert, Ergebnis noch nicht vollständig geprüft | Nein |
| `end_to_end_verified` | Eingabe bis überprüftem Fachresultat, Recovery und relevanten Varianten bewiesen | Ja, nur für den dokumentierten Umfang |
| `manual_required` | Menschlicher Schritt ist notwendig | Nein |
| `blocked_platform`, `blocked_license`, `blocked_vendor` | Konkrete belegte Voraussetzung/Funktionslücke | Nein |
| `not_applicable` | Auf dieser Installation nachweislich nicht Teil des Funktionsumfangs | Nur nach Begründung aus dem lokalen Nenner; im globalen Register sichtbar |

Zwei Kennzahlen ausweisen: Inventarvollständigkeit gegen Hersteller-/Installationsbestand und verifizierte Abdeckung gegen den **offen angegebenen** Nenner. Offene Einträge, nicht beobachtbare Ergebnisse und nicht getestete Varianten dürfen nicht herausgerechnet werden. Agentenzugänglichkeit und Studioqualität sind getrennte Abnahmen.

## 11. Effizienz und Benchmark

Fachliche Batches statt Klickdialog pro Operation; ein Wiederverwendungsrezept pro Schnitt-/Stoff-/Exportprofil; unveränderte Kataloge cachen; große Zustände über Resources/Pagination; Bilder nur bei nötig neu beobachten. Native Aktionen verkürzen Wege, sofern ihr Ergebnis gesichert ist. Serverseitige Regeln vermeiden wiederholte Modellentscheidungen zu Einheiten, Zustandsprüfung und Pfaden. Ein generischer `command_apply` spart Toolkataloggröße, darf aber nur geschlossene bekannte Operationen annehmen.

Benchmark muss auf diesem Mac gemessen werden: Hardware, thermischer Zustand, Appbuild, Szenenkomplexität, CPU-/GPU-Simulationsmodus, Particle Distance, Mesh-/Patternzahl, aktive Adapter und Host-/Modellversion festhalten. Derselbe gespeicherte Startzustand, derselbe Qualitätsendpunkt, mindestens fünf warme Wiederholungen je Fall plus Neustartfälle; Median/p95 und Streuung dokumentieren. Drei Wege vergleichen: menschlicher Referenzablauf, UI-Adapter, native/hybride Orchestrierung. Simulationszeit und MCP-/Observation-/UI-Overhead getrennt; erfolgreiche Wiederholung, Recovery-Zeit, Token-/Bildlast und exportierte Qualität mitmessen.

Vorläufige **Designbudgets, keine gemessenen Zusagen**: kompakte lokale Statusabfrage p95 ≤ 500 ms bei kleinen Fixtures; fachliches Batch möglichst ein Agentenaufruf statt vieler Klickaufrufe; keine unnötige Vollbildaufnahme je Schritt; kein wachsender Job-/Speicherbestand nach längeren Läufen. Die Budgets werden nach dem Infrastruktur-PoC an dokumentierte Hardwaregrenzen angepasst, nicht durch geringere Fachqualität erfüllt. Produktionszuverlässigkeit mit ausreichend vielen Wiederholungen und Konfidenz bewerten; fünf Messläufe sind keine 99,9-%-Zuverlässigkeitszusage.

## 12. Konkrete PoCs, Phasen und Abnahmegates

| Phase | Liefergegenstand | PoC / Prüfung | Gate |
| --- | --- | --- | --- |
| A – Inventar und Machbarkeit | Versions-/Installationsregister, Hersteller-API-Befund, UI-/Menü-/Propertyinventar, Roh-Coverage, lokale Berechtigungsdiagnose | Read-only Status, verfügbare AX-Attribute, Appaufnahme, belegte API-Funktion in einer isolierten Fixture | **GA:** Keine erfundenen APIs; jede Abbildung mit Quelle/Build. Kritische nicht steuerbare Bereiche explizit. Native-/UI-Pfadentscheidung dokumentiert |
| B – Infrastruktur | SDK-v2-Frontend, Wireprofile, Broker, Swift-Helper, Pfadpolicy, Capability-Resource | Echte Hosts verbinden; Tool list/call, strukturierte Resultate, Resources, Bilder, Fehler, Abbruch und Neustart; zwei Hosts konkurrieren | **GB:** Ein Writer, keine globale UI-Flucht, TCC-Widerruf sauber, keine stille Protokollabsenkung; konkrete Hostversionen belegt |
| C – Zustände und Wiederherstellung | State-/Object-Contracts, Checkpointservice, Journal, Dialog-State-Machine | Dokument speichern/öffnen, Referenzen invalidieren, Fremdänderung, unbekannter Dialog, Crash zwischen Dispatch/Result | **GC:** Checkpoint tatsächlich wieder editierbar; verlorene Antwort erzeugt keine doppelte Mutation; Unklarheit bleibt sichtbar |
| D – Vertikaler Garment-PoC | Ein kleiner vollständiger Ablauf aus Schnitt-/Stoff-/Naht-/Arrangement-/Simulations-/Exportoperationen | Vom autorisierten Briefing bis zu editierbarem Projekt und unabhängig geprüften Exportartefakten, mehrere Wiederholungen | **GD:** End-to-end-Fachresultat auf realer App. Keine Testattrappe als MD-Nachweis. Restlücken exakt dokumentiert |
| E – Capability-Ausbau | Vollständige Fachadapter, Varianten, UI-Rezepte, Exportprofile | Jede inventarisierte Funktion plus direkte Varianten/Preconditions/Fehlerfälle; native/UI-Gleichwertigkeit wo genutzt | **GE:** Coverage-Matrix ohne unbekannte Funktionen; jede autonome Funktion hat Ausführung und Resultatprüfung. Belegte Herstellerlücken bleiben offen |
| F – Langläufer und Produktionshärtung | Simulation-/Exportjobs, Recovery, Performancebericht, Regressionen | Cancel-before-start/during/after-result, Hostdisconnect, Helper-/MD-Neustart, Benutzerintervention, größere Fixtures, Ressourcengrenzen | **GF:** Kein Datenverlust oder Doppelauftrag; Abbruchwahrheit, Lease-Recovery und begrenzte Ressourcennutzung bewiesen; Performance mit gleichem Qualitätsziel |
| G – Release und fortlaufende Kompatibilität | Installierbares Paket, reale Hostkonfigurationen, Handbuch, Update-/Rollbackweg, funktionsbezogene Regressionssuite | Saubere Installation, benötigte Berechtigungen, upgrade/revert, vollständiges vereinbartes Produktionspaket | **GG:** Behaupteter Funktionsumfang und Studioqualität jeweils vollständig belegt. Unprüfbare Funktion verhindert „lückenlos“-Freigabe |

Keine verlässliche Gesamtdauer vor GA. Die Reihenfolge ist ein Risikoplan: zuerst nachweisen, ob wichtige Funktionen auf genau diesem Mac steuerbar **und beobachtbar** sind; anschließend den kleinsten vollständigen Produktionsweg etablieren und erst dann den vollständigen Katalog ausbauen. Weitere Agenten können später parallel Schnittrezepte, Dokumentation oder Offline-QA bearbeiten; die App bleibt serialisiert. Dieser Plan selbst startet keinen Serverbau und keine Szenenmutation.

## 13. Quellenregister

Alle folgenden Primärquellen wurden am **2026-10-06** über Webrecherche geöffnet bzw. anhand ihrer offiziellen abrufbaren Inhalte geprüft. Apple-Seiten können im Abruf JavaScript verlangen; relevante Trust-/AX-/Capture-Aussagen wurden zusätzlich anhand der zugänglichen offiziellen Seitenvarianten gelesen. Dokumentationsinhalt ersetzt keine lokale MD-/Host-/TCC-Funktionsprüfung.

| ID | Quelle | Verwendung |
| --- | --- | --- |
| MCP-01 | [Spezifikation 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) | Aktuelle Protokollgrundlage |
| MCP-02 | [Versionierung/Kompatibilität](https://modelcontextprotocol.io/specification/2026-07-28/basic/lifecycle) | Trennung moderner und Legacy-Profile |
| MCP-03 | [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) | Lokaler Standardtransport, Logs außerhalb stdout |
| MCP-04 | [Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) | Optionaler Transport, Origin-/Loopback-/Auth-Schutz |
| MCP-05 | [Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) | Schemas, Ergebnisse, deterministischer Katalog |
| MCP-06 | [Tasks Extension 2026-07-28](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks) | Opt-in, lang laufende Anfragen, kooperativer Abbruch |
| MCP-07 | [Legacy-Lifecycle 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle) | Handshake und Hostkompatibilität |
| MCP-08 | [Legacy-Cancellation](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/cancellation) | Trennung Request-/Task-Abbruch |
| MCP-09 | [Legacy-Tasks](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks) | Ältere abweichende Task-Semantik |
| SDK-01 | [TypeScript SDK v2](https://ts.sdk.modelcontextprotocol.io/v2/) | Stabile aktuelle SDK-Linie |
| SDK-02 | [TypeScript SDK v1](https://ts.sdk.modelcontextprotocol.io/) | Maintenance-/Versionsgrenze |
| SDK-03 | [v2 Legacy-Clients](https://ts.sdk.modelcontextprotocol.io/v2/serving/legacy-clients.html) | Tatsächlicher kompatibler stdio-Einstieg |
| APPLE-01 | [AXUIElement](https://developer.apple.com/documentation/applicationservices/axuielement_h) | Öffentliche UI-Abfragen und Aktionen |
| APPLE-02 | [AXIsProcessTrustedWithOptions](https://developer.apple.com/documentation/applicationservices/1459186-axisprocesstrustedwithoptions?changes=_6) | Prozessbezogener Trust-Status und asynchroner Prompt |
| APPLE-03 | [ScreenCaptureKit](https://developer.apple.com/documentation/screencapturekit?changes=_1_3&language=objc) | Gezielte Aufnahme, Screen-Recording-Berechtigung |
| APPLE-04 | [CGEvent](https://developer.apple.com/documentation/coregraphics/cgevent?changes=__5) | Öffentlicher Eingabeeventmechanismus |

## 14. Offene Voraussetzungen für die Hauptplanung

- Das lokale API-/Scripting-Namensinventar ist belegt; Signaturen, Semantik und Ergebnisprüfung jedes konkreten Commands mit Lizenz-/Editionseinschränkungen verifizieren. Ein Mainloop-Dispatcher ist bisher nicht belegt; kurze offizielle Mainthread-Batches bilden die Basis.
- Lokale Hardware/macOS-/TCC-/AX-/ScreenCapture-/Viewport-Eignung vor dem Serverentwurf konkret erheben.
- Hostkompatibilität gegen installierte Codex-/Claude-/andere Clients prüfen; Modellnamen nicht als technische Freigabe übernehmen.
- Studioqualitätsprofile und unabhängige 3D-/Schnitt-/Naht-/Material-/Exportprüfung mit dem Qualitätsarbeitsstrang verbinden.
- Herstellerlücken mit konkreter Funktion, reproduziertem PoC, Quelle, möglichen erlaubten Alternativen und Abnahmekriterium führen. Ohne deren Lösung keinen Vollabdeckungsabschluss behaupten.
