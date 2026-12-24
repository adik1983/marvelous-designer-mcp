# Übergabe und Fortsetzungsstand: Marvelous Designer MCP

**Stand: 2026-10-07, Europe/Berlin · MD Personal 2026.1.219 / r58919** ([config/host.json](../config/host.json))

Berichte, neueste zuerst:

- [Release-Audit](reports/release-audit-2026-10-07.md): alle 128 Tools live geprüft, Stoffzuordnung, UV-Kachel und
  Pfade korrigiert, Palette bereinigt; offene Punkte unter „Bekannt, nicht behoben“.
- [Kleidungs-Werkzeuge](reports/garment-features-2026-10-07.md): Grundschnitte aus Maßen, Fit-Map, Abnäher/Falten,
  Stoffphysik, OBJ als Kleidungsstück, Fortschritt/Abbruch, `tools/list_changed`.
- [Deep-Audit](reports/deep-audit-2026-10-07.md): Tempo, Release-Stabilität, abbrechbare Simulationen; offene
  Erweiterungen zur Entscheidung in [§5](reports/deep-audit-2026-10-07.md#5-offen--entscheidung-oder-eigener-auftrag).
- [MCP-Erweiterungen](reports/mcp-erweiterungen-2026-10-07.md): Nahtprüfung, Schnittbild, Pattern-JSON-Edit, Dialoge.
- [Bridge-Autostart und Knöpfe](reports/bridge-autostart-buttons-2026-10-07.md),
  [Prüfung und Härtung](reports/pruefung-2026-10-07.md), [MD-Grenzen](reports/md-host-api-limits-2026-10-07.md).
- [Gesamtprüfung 2026-10-06](reports/gesamtpruefung-2026-10-06.md): bekannte Host-Grenzen und Live-Befunde (§11).

## Wiederaufnahme

1. MD starten (`open -a /Applications/MarvelousDesigner.app`). Die Bridge startet der Broker beim ersten MD-Befehl
   selbst (einmalig nötig: Bedienungshilfen für „Marvelous MCP Helper“, [Einrichtung](setup/persistent-bridge.md));
   Ersatz: **Plugins → Plug-in → Marvelous MCP Bridge**.
2. `md_bridge_status`, dann `md_system_info` und `md_state_get`. Beispiel- und Testmodelle sind nicht
   gespeichert; Rezepte bauen sie bei Bedarf neu (Jacke: `acceptance/jacket-recipe.json`).
3. Live-Abnahmen als Rezept: `bin/node-runtime acceptance/recipe-run.mjs acceptance/jacket-recipe.json <lauf>`.
   Release-Regression: `acceptance/release-sweep-recipe.json` plus die `coverage-*`-Rezepte.
4. Nach Änderungen an `bridge/ext/*.py` lädt die Bridge selbst neu; Änderungen an `bridge/persistent_bridge.py`
   brauchen `md_bridge_stop` + `md_bridge_start`. Nach Katalogänderungen (`scripts/build_manifest.py`) startet sich
   der Broker im Leerlauf neu und laufende MCP-Server melden `tools/list_changed`.

Nach Live-Tests die vorherige Szene wiederherstellen und Test-Recovery-`.zprj` löschen. Beispiel-, Probe- und
Zwischenläufe (Modelle, Exporte, Renders) gehören nicht ins Repository und werden nach der Auswertung gelöscht;
Test-Eingaben vorher nach `tests/fixtures/` übernehmen.

## Grundregeln für Mutationen

Alle produktiven Requests laufen durch den gemeinsamen Broker; niemals parallel direkt in seine Inbox schreiben.
Vor Mutationen Version und Zustand lesen, frische Dokument-/Beobachtungsguards übernehmen, nach Save-As neu lesen.
Indizes, Tokens und Job-IDs aus gespeicherten Fällen sind keine aktuellen Guards. `unknown`, Timeout oder `partial`
anhand Jobjournal und tatsächlichem Host auflösen; keine neue ID für einen blinden zweiten Mutationsauftrag
verwenden. MD zur Recovery nicht zwangsbeenden.

## Dateien

| Pfad | Aufgabe |
|---|---|
| `src/server.ts`, `src/broker.ts`, `src/bridge.ts`, `src/recipe.ts`, `src/garment.ts`, `src/dialog.ts` | MCP, gemeinsamer Writer, IPC, Rezepte, Grundschnitte, Dialoge |
| `bridge/dispatcher.py`, `bridge/ext/`, `bridge/commands.json`, `bridge/persistent_bridge.py` | Native Operationen, Extensions, Eingabeschemas, Bridge in MD |
| `native/MDHelper.swift`, `native/build.sh` | Appgebundener macOS-Helper |
| `capabilities/` | Register, atomare Verträge, Entscheidungen, Execution-Evidence |
| `evidence/live/` | Hashgebundene Live-Belege (Quelle des Executionmanifests) |
| `garments/`, `qa/` | Grundschnitt-Geometrie; unabhängige Datei-/Geometrie-/Fit-Prüfer |
| `acceptance/` | Rezepte und Runner für Live-Abnahmen |
| `tests/`, `tests/fixtures/pattern-review/` | Offline-Tests; echte MD-Exporte für die Nahtprüfung |
| `artifacts/private-fixtures/`, `acceptance/fixtures/` | Rezept-Eingaben: leeres Projekt, UV-Checker, Probe-Meshes; Avatar/Stoff/Pose als lokale Kopien aus der MD-Installation |
| `runtime/` | Lokale Brokerlaufzeit (nicht versioniert, selbst begrenzt) |

Umfang der Versionierung und lokale Ausnahmen: [Projektdateien und lokale Daten](setup/github-versioning.md).

## Betrieb und Updates

- Die Befehle `build/md-helper info` und `build/md-helper inspect` prüfen die laufende MD-Instanz. Für den App-Modus gelten die [Berechtigungen des Helpers](setup/persistent-bridge.md).
- Projekte, Exporte und Bilder liegen unter `artifacts/`, Jobs unter `runtime/`. Der Broker archiviert abgeschlossene Journale nach sieben Tagen, behält die neuesten 200 aktiv und entfernt Host-Duplikate. Abgeschlossene Rezeptläufe verfallen nach 14 Tagen.
- Vor Updates offene Jobs klären, Projekte speichern und Recoverykopien behalten. Nach einem MD-Buildwechsel Version, API und betroffene Abläufe erneut in der App prüfen.
- [Register und Verträge](../capabilities/README.md) enthalten Beispiele für Offline-Abfragen. Für exportierte Modelle siehe [Geometrieprüfung](../qa/README.md).

## Reproduktion

```sh
pnpm install --frozen-lockfile --ignore-scripts
pnpm build
sh native/build.sh
python3 scripts/update_execution_evidence.py --dry-run
python3 scripts/generate_registry.py
python3 scripts/generate_contracts.py
python3 scripts/generate_contracts.py --check
pnpm test
python3 -m unittest discover -s tests -p 'test_*.py'
```

Im Projektverzeichnis mit Python ab 3.11 arbeiten.
Ein Evidenceupdate wird nach stabilen Livequellen ausdrücklich mit `--write` übernommen und mit `--check` geprüft;
danach Registry und Contracts sequenziell regenerieren.
