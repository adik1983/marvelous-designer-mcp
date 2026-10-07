# Deep-Audit: Abdeckung, Tempo, Release-Stabilität – MD 2026.1.219 (2026-10-07, abends)

Auftrag: erneuter Deep-Dive – nutzt das MCP alles, was Marvelous Designer 2026.1.219 per API bietet? Geht es
schneller und effizienter, ohne Qualität und Stabilität zu verlieren? Muss bei Release solide laufen.
Methode: zwei Subagenten auf Nutzerauftrag (A: offizielle Doku, Online-Quellen, Binärabgleich, MCP-Spezifikation;
B: Code-Audit Tempo/Stabilität, nur lesend, Messungen in einer Kopie), Live-Prüfung und Umsetzung durch den
Hauptagenten. Host: MD Personal 2026.1.219 (r58919), macOS arm64. Während der Messungen liefen auf dem Mac
parallel eine VM, ein Android-Emulator und der iOS-Simulator (Load 6–7).

## 1. Ergebnis

- **Abdeckung:** Alle 509 offiziell dokumentierten MD-Funktionen sind in der Runtime vorhanden und entschieden;
  der Binärabgleich (`[Python] …`-Logstrings in `libCloScene.dylib`) findet keine zusätzlichen gebundenen Namen.
  Echte Lücken sind nur noch **Optionen** vorhandener Funktionen (Export-/Importoptionen, siehe §5) und zwei
  zu eng ausgeschlossene Funktionen. glTF/DXF-Export, Retopologie, Fit-Maps, Colorways u. a. haben in MD 2026.1.219
  keine Python-Bindung (CLO-only bzw. nur GUI) – belegt, nicht nachrüstbar.
- **Tempo:** MD-Lesebefehle Ende-zu-Ende ~5× schneller, Mutationen ~1,7×, Serverstart 3×,
  `md_capabilities_query` 12× kleiner (Tabelle §2).
- **Stabilität:** sieben echte Defekte behoben, darunter ein **Totalausfall aller Clients nach einem
  Katalog-Update** (S1) und mehrere Wege, auf denen nicht ausgeführte Aufträge als `unknown` den Writer bis zum
  manuellen Resolve sperrten (S2–S4, S6). Laufende Simulationen sind jetzt abbrechbar.
- **Live-Regression:** T-Shirt 44/44 und Jacke 110/110 erfolgreich, Nachprüfungen bestanden (§4).

## 2. Messungen (live, gleiche Szene/Methode vorher–nachher)

Messskript: eigener SDK-v2-stdio-Client gegen frischen `dist/server.js`; Zeiten Ende-zu-Ende im Client, Aufteilung
aus den Jobfeldern (`created_at` → `dispatched_at` → Python-`completed_at` → `updated_at`).

| Messgröße | vorher | nachher |
| --- | --- | --- |
| Serverstart (spawn + initialize) | 459 ms | 146–158 ms |
| Toolliste (119 Tools) | 302 KB | 289 KB |
| `md_system_info`, Median (n=5/6) | 101 ms | 21 ms |
| `md_state_get`, Median (n=5/8) | 103 ms | 20 ms |
| davon Broker vor Übergabe | 41–50 ms | 1–6 ms |
| davon nach Abschluss bis Broker | 13–58 ms (bimodal) | 1–12 ms |
| Mutation `md_pattern_set`, typisch | 100–160 ms | 56–82 ms (Übergabe 16–20 ms) |
| dieselben Lesebefehle auf der Jackenszene (10 Teile) bei Rechnerlast 15 | – | 36–42 ms, davon 22–30 ms in MD |
| `md_capabilities_query` (Standardaufruf) | ~815 KB über die Leitung | 65 KB |
| `marvelous://capabilities` (Resource) | 2,9 MB | Zusammenfassung (< 16 KB) |
| T-Shirt-Rezept (44 Schritte) | 42,1 s | 35,1–36,1 s |
| Jacken-Rezept (110 Schritte) | 257,6 s | 232,5 s |

Vorher und nachher wurden auf vergleichbaren Szenen gemessen (4 Teile, 6 bzw. 10 Nähte). Nach den Änderungen ist
der Broker-Anteil klein; die verbleibende Zeit liegt überwiegend in MD (Zustandslesen wächst mit der Szene).
Die Simulationszeit steckt zu ~94 % im nativen `Simulate` (Konvergenzsonden 0,5 von 9 s); sie hängt an der
Rechnerlast, nicht am MCP. Rohdaten: [Messungen](deep-audit-2026-10-07-measurements.json).

## 3. Behobene Befunde

| ID | Befund (Ursache) | Lösung | Test |
| --- | --- | --- | --- |
| S1 | Ein `unknown`/`queued`-Journal, dessen Befehl nicht mehr zum aktuellen Katalog passt, verhinderte den Brokerstart (`JOURNAL_CORRUPT`). Nach jedem Katalog-Update startet sich der Broker selbst neu → **alle Clients ausgefallen**. | Unfertige Journale alter Kataloge werden geladen, aber nie mehr ausgeführt: `queued` → `failed` `CATALOG_CHANGED`, `unknown` bleibt auflösbar (`cancel_requested`, keine Fortsetzung späterer Schritte). | `recovery.mjs` (alter Test schrieb das Fehlverhalten fest; ersetzt) |
| S2 | Lud der Dispatcher nicht (Syntax-/Importfehler), entstand kein Ergebnis → 45 s Timeout → `unknown` → Writer gesperrt, obwohl nichts lief. | Bridge beantwortet den beanspruchten Auftrag sofort mit `failed` `bridge_dispatch_failed`, `native_execution: none` – nur wenn weder Ergebnis noch Dispatcher-Journal existiert. | `test_persistent_bridge.py` |
| S3 | Stopp (Stoppdatei/Plug-in-Klick) zwischen Claim und Abholung ließ den Auftrag bis zum Timeout hängen → `unknown`. | `stop()` beantwortet den beanspruchten, unbedienten Auftrag mit `bridge_stopped` (nicht ausgeführt). | `test_persistent_bridge.py` |
| S4 | Host-Ablehnungen ohne native Ausführung (z. B. `expired`, S2, S3) wurden als Schrittergebnis festgeschrieben; Wiederholen mit derselben (auch abgeleiteten) Operation-ID lieferte für immer den alten Fehler. | Solche Ergebnisse (ohne Dispatcher-Journal) werden nach `outbox-refused/` verschoben, der Job ist `not_dispatched`; Wiederholung mit derselben ID führt den Schritt aus. Mit Journal bleibt der Fehler endgültig. | `broker.mjs` |
| S6 | Beendete sich MD mitten im Schritt, wartete der Broker den vollen Timeout (bis 120 s). | PID-Prüfung des übernehmenden MD-Prozesses je Sekunde: ohne Dispatcher-Journal `failed` `HOST_EXITED` (wiederholbar), sonst sofort `unknown` `HOST_EXITED`; Inbox-Übergabe wird zurückgezogen, damit ein neu gestartetes MD sie nie aufnimmt. | `broker.mjs` |
| S7 | Ein reiner Lese-Job im Status `unknown` sperrte alle Mutationen bis `md_job_resolve`. | Automatisch `resolved` (`abandoned`, Notiz), sobald sein nativer Aufruf sicher zurück ist (derselbe Zeitpunkt, ab dem Lesen wieder erlaubt ist); Beobachtungs-Guards schützen weiter. | `recovery.mjs` |
| F3 | Laufende Simulationen waren nicht abbrechbar; der Ergebnistext „cancellation: between native chunks only“ täuschte das vor. | Kooperativer Abbruch: `md_job_cancel` auf einen laufenden `simulation.run`/`simulation.step` schreibt `runtime/cancel/<id>.json`; der Dispatcher prüft nur zwischen Chunks/Schritten und endet `partial` `cancelled` mit exaktem Fortschritt. `md_recipe_cancel` reicht das an den laufenden Schritt weiter. (`animation.record` ist ein einziger nativer Aufruf – nicht abbrechbar.) | `broker.mjs`, `test_extended_commands.py`, `test_dispatcher_fixes.py`, `recipe.mjs` |
| S5 | Ein Rezept lief nach Client-Neustart im alten Serverprozess weiter, andere Server meldeten es als `interrupted` und konnten es nicht abbrechen. | `owner_pid` im Rezeptstatus; andere Server melden es als `running` und brechen per `<id>.cancel` plus `job.cancel` des laufenden Schritts ab. | `recipe.mjs` |
| P1 | Pro Ein-Befehl-Job 8 Schreibvorgänge mit doppeltem `F_FULLFSYNC` (Node `sync()` ≈ 4 ms), 6 davon vor der Übergabe. | Übergabedateien (Request, Claim, Dispatch-Evidence) und Journale broker-generierter Lese-IDs atomar ohne Laufwerks-Flush; „running“ + Schrittabsicht in einer Speicherung; Zwischenspeicherung nach dem letzten Schritt entfällt. Mutationsabsicht und Endstatus bleiben dauerhaft gesichert; ein nach Stromausfall unlesbares Lese-Journal wird in Quarantäne gelegt. | Messung §2, Gesamtsuite |
| P2 | Ergebnisse back-to-back folgender Schritte kamen ~45–55 ms verspätet an: FSEvents (libuv, 50 ms Latenz) bündelt Ereignisse kurz nach einem früheren. | Ergebnisdateien werden neben `outbox/` gestaged (`outbox-tmp/`); zusätzlich prüft der Broker in der ersten Sekunde eines Schritts alle 5 ms per `lstat`. | `test_extended_commands.py`, Messung §2 |
| P3 | Vor jedem Aufruf ein Ping (zusätzlicher Round-Trip). | Direkt anfragen; Broker nur bei `ENOENT`/`ECONNREFUSED` starten (dann wurde nichts angenommen). | Gesamtsuite |
| P4 | Abholung im 20-ms-Takt. | 2 s nach einem Auftrag tickt der Run-Loop-Timer alle 5 ms (`CFRunLoopTimerSetNextFireDate`), im Leerlauf weiter 20 ms. | `test_persistent_bridge.py` (inkl. echtem CF-Timer) |
| E1 | `md_capabilities_query` lieferte per Standard ~400 KB (alle Evidence-Listen und Input-Schemas) doppelt (Text + `structuredContent`) – und die Server-Instructions empfehlen genau diesen Aufruf. | Kompakte Einträge (Tool, Zweck, API-Symbole, Verfügbarkeit, Evidence-Anzahl + letzte ID), Suche nur über Kind/Zweck/Symbole; `detail: true` liefert Schema und alle Belege. | `schema.mjs` |
| D4 | Resource `marvelous://capabilities` = komplette Registry (2,9 MB). | Zusammenfassung mit Abschnittsgrößen und Verweis auf `md_capabilities_query`. | `schema.mjs` |
| D2 | Hinweise (Katalog geändert → Client neu starten; übersprungene Inline-Bilder) standen nur in zusätzlichen Textblöcken. Claude Code gibt bei vorhandenem `structuredContent` nur dieses an das Modell weiter – **live in dieser Sitzung bestätigt** (Server seit 03:08, Katalog 03:45 geändert, kein Hinweis sichtbar). | Hinweise zusätzlich als `notice` bzw. `inline_images` im `structuredContent`. | `schema.mjs` |
| D1 | Falsche Tool-Annotationen: Löschende/ersetzende Tools (`md_pattern_delete`, `md_sewing_remove`, `md_project_manage`, …) als nicht destruktiv, `md_command_apply`/`md_batch_apply` ebenso, vier Tools ohne Annotationen, `md_view_display` als read-only. | Destruktive Kinds explizit; generische Tools destruktiv; alle Tools annotiert; `md_view_display` nicht read-only. | `schema.mjs` |
| A1 | Optionen, deren einzige MD-Bindung ein Platzhalter ist, wurden weiter beworben (`pattern.edit` cut/merge/trace_baseline, `pattern.props` activate_all, `pattern.edge.set` shirring, `avatar.inspect` grading). | `config/host.json` `unavailable_options`: nicht beworben (Hinweis in der Toolbeschreibung), vom Broker vor der Übergabe mit `HOST_API_UNAVAILABLE` und Alternative abgelehnt, in `md_capabilities_query` sichtbar. | `broker.mjs`, `schema.mjs` |
| E2 | Toolliste 302 KB; Ajv kompilierte bei jedem Serverstart ~100 Validatoren, die der Server nie nutzt (~110 ms). | Validatoren erst bei Bedarf; Kindliste nicht dreifach; Guard-Längen nicht beworben (Broker prüft). | `schema.mjs` |
| S8 | Rotation archivierte nur Jobs älter als 7 Tage – eine Woche Rezeptbetrieb ließ Journale und Kaltstart unbegrenzt wachsen. | Zusätzliche Obergrenze 2000 abgeschlossene Journale. | `phase0.mjs` |
| S9 | Beispielkonfigurationen setzten `MD_PERSISTENT_AUTOSTART=0`/`MD_HELPER_MODE=direct`; Umgebungsvariablen überschreiben `config/local.json`. | `env`-Blöcke entfernt. | – |
| S10 | Broker-IPC nahm nur 256 KiB pro Anfrage an, ein Batch darf 16 × 128 KiB tragen. | 4 MiB. | Gesamtsuite |
| – | `md_artifacts_query` scheiterte komplett, wenn während der Auflistung eine Datei oder ein Ordner unter `artifacts/` verschwand (paralleler Export/Aufräumen; im Testlauf aufgetreten). | Verschwundene Einträge (`ENOENT`) werden übersprungen, andere Fehler bleiben Fehler. | Gesamtsuite (3× in Folge grün) |
| – | Rezeptstatus wurde nicht atomar geschrieben; seit andere Serverprozesse ihn lesen, konnten sie eine halb geschriebene Datei sehen (`RECIPE_NOT_FOUND`, im Testlauf aufgetreten). | Temp-Datei + Umbenennen. | `recipe.mjs` (5× in Folge grün) |
| – | Liegengebliebene Testverzeichnisse `rhelper-*` im Projektroot, nicht ignoriert. | Entfernt; alle Test-Scratch-Präfixe in `.gitignore`. | – |

## 4. Live-Nachweise (MD 2026.1.219)

- **Regression:** T-Shirt 44/44 (vor den Änderungen 42,1 s; danach 36,1 s und 35,1 s), Jacke 110/110 (vorher
  257,6 s, am Endstand 232,5 s; davon jeweils ~180–190 s native Simulation). Nachprüfung beider Jackenläufe:
  `md_sewing_check` 0 Fehler, 4 bekannte Längenwarnungen (Armkugel-Mehrweite), `md_pattern_diagram` korrekt
  (10 Teile, 24 Nahtgruppen, identisches SVG), `md_quality_check` mit `aaa_game_asset` bestanden,
  `md_target_import_check` FBX und USD bestanden. Ergebnisse: `artifacts/audit-1007-final-tshirt/`,
  `artifacts/audit-1007-final-jacket/` (nicht versioniert; beim Aufräumen am 2026-10-07 vollständig entfernt).
- **Parallele Clients:** 12 Lesebefehle eines zweiten Clients während des Jackenrezepts – alle erfolgreich,
  sauber eingereiht (Wartezeit bis 13,9 s hinter einer Simulation).
- **Robustheit (vor und nach den Änderungen):** idempotente Wiederholung liefert denselben Job (1–3 ms);
  veralteter Guard → `stale_observation` ohne Wirkung; abgeleitete IDs verhindern Doppelausführung;
  `md_bridge_stop` → `BRIDGE_NOT_RUNNING` → `md_bridge_start` (200–260 ms) → Fortsetzung mit derselben ID;
  Simulation über ihre Frist → `partial` `incomplete` mit exaktem Fortschritt, kein `unknown`.
- **Neu:** `md_job_cancel` auf eine 5000-Schritt-Simulation → nach ~1 s `partial` `cancelled`, 210 Schritte;
  `md_recipe_cancel` während einer Simulation → Rezept nach 1,0 s `cancelled`;
  `pattern.edit` `cut` → `HOST_API_UNAVAILABLE` mit Alternative (3 ms, nichts übergeben).
- **Nicht live ausgelöst (bewusst):** MD-Absturz/-Beenden (S6), Brokerstart mit Journalen eines alten Katalogs
  (S1), Dispatcher-Ladefehler (S2) und Stopp-Wettlauf (S3) – durch Offline-Tests mit echten Broker-/Bridge-Klassen
  belegt; MD wird zur Prüfung nicht beendet. Sichtbarkeit des Katalog-Hinweises in Claude Code erst nach einem
  Client-Neustart prüfbar.

## 5. Offen – Entscheidung oder eigener Auftrag

**Nachtrag (Release 2026-10-07):** Export-/Importoptionen, Bildpunkt-Abfrage, Stoffphysik, Fortschritt/Abbruch und
`tools/list_changed` sind umgesetzt und geprüft – [Bericht Kleidungs-Werkzeuge](garment-features-2026-10-07.md).
Offen bleiben Elicitation, Ausführung über mehrere Timer-Ticks, Zustandscache und S11/S12.

| Punkt | Nutzen | Aufwand |
| --- | --- | --- |
| Exportoptionen (`ImportExportOption` hat 63 Felder): Teil-Export per `patternList`/`buttonList`/…, Kamera-Export (neu in 2026.1), Colorways in einer Datei, Opacity-Map, Innenlinien, Metadaten, Translation; USD `m_bExportStrandData` | Game-Asset-Varianten ohne Szenenumbau | M, je Feld Live-A/B nötig |
| `GetPatternIndexFrom3DView/2DView` als Lesefunktion (Bildpunkt → Schnittteil) | bildgestützte Korrekturen | S |
| Importoptionen: Alembic-Morphing/Startposition, ZPRJ-Szenenoptionen, OBJ als Garment mit Original-UVs | Morphing, Retopo-Rückimport | M |
| Stoffphysik (Stretch/Bending/Buckling) über `.jfab`-JSON-Rundlauf | echte Stoffwerte | M; Export live belegt (Nachtrag): `ExportFabric` liefert JSON mit `mapPhysical` (46 Werte: Dehnung Schuss/Kette, Scherung, Biegung, Knicken, Dichte, Reibung, Dicke, Dämpfung, nichtlineare Kurven), `fWidth`, Produktionsschrumpf und vollständigem Render-Material; Re-Import per `AddFabric` noch unbelegt (Probe 2026-10-07, Rohdaten entfernt) |
| Fortschrittsmeldungen (`notifications/progress`) und Client-Abbruch → `md_job_cancel` | lange Schritte sichtbar/abbrechbar aus dem Client | M |
| Elicitation statt `confirm`-Flags | Mensch entscheidet irreversible Schritte | M, Client-Support unbelegt |
| `tools/list_changed` bei Katalogänderung | kein Client-Neustart nach Updates (Claude Code) | S–M |
| MD-Oberfläche friert während langer Schritte ein (Hauptthread) – Ausführung über mehrere Timer-Ticks | MD bleibt bedienbar, 3D-Ansicht zeigt Fortschritt | L, Risiko |
| Zustandscache im Dispatcher (P5) | weniger volle `state()`-Durchläufe bei großen Szenen | M, nicht live gemessen |
| Node/Python aus `~/.cache/codex-runtimes` (S11), Helper-Watchdog (S12) | robuster bei Codex-Updates | S |

**Entschieden:** `BakeUVTexture` (UDIM-Bake) bleibt ausgeschlossen – Bake ist nicht nötig (Nutzerbestätigung
2026-10-07; Entscheidung `user_policy_no_bake` in `capabilities/coverage-decisions.json` unverändert).

In MD 2026.1.219 ohne Python-Bindung (belegt, kein Handlungsbedarf außer Doku): glTF/GLB/DXF-Export, DXF-Import,
TechPack/BOM, Colorway-Verwaltung, Strain/Stress-Maps, Retopologie/Remesh, Rigging, Tack/Pin setzen, Press,
Fold-Arrangement, Pinching, Lacing, Piping/Binding, Reißverschluss anlegen, AI Studio; Shirring/Cut/Merge/Trace/
Grading sind Platzhalter.

## 6. Prüfungen

Offline am Endstand: `bin/node-runtime --test tests/*.mjs` **97/97** (8 neue), Python-Unittests **594/594**
(7 neue), `tsc`, `generate_contracts.py --check`, Grammatikprüfung aller Bridge-Dateien gegen Python 3.9
(MD nutzt 3.11, Tests laufen auf 3.12). Live: siehe §2 und §4.

Geänderte Dateien: `src/broker.ts`, `src/bridge.ts`, `src/catalog.ts`, `src/client.ts`, `src/config.ts`,
`src/recipe.ts`, `src/server.ts`, `bridge/dispatcher.py`, `bridge/persistent_bridge.py`, `config/host.json`,
`config/*.example.*`, `.gitignore`, Tests in `tests/`. Nach diesem Update **Claude Desktop/Codex einmal neu
starten** (Toolbeschreibungen/Annotationen); Broker und Dispatcher laden sich selbst neu, die Bridge in MD nach
`md_bridge_stop` + `md_bridge_start`.
