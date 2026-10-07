# Marvelous Designer MCP

Privates GitHub-Repository: [adik1983/marvelous-designer-mcp](https://github.com/adik1983/marvelous-designer-mcp).
[Umfang der Sicherung und lokale Laufzeit](docs/setup/github-versioning.md).

Lokaler MCP für Marvelous Designer Personal **2026.1.219 auf macOS arm64** (geprüfte Hostversion:
[config/host.json](config/host.json)). Ein gemeinsamer Broker serialisiert alle Appzugriffe. Ein festes
Python-Dispatcherscript führt geschlossene Befehle im eingebetteten MD-Interpreter aus; ein Swift-Helper bindet
den Einstieg an die laufende MD-Instanz und startet die Bridge. Quelleninventar, atomare Strukturverträge und
unabhängige Datei-/Geometrieprüfer ergänzen den Bedienpfad.

## Stand 2026-10-07

- **109 Befehle, 128 MCP-Tools** für jeden Client (Claude und Codex gleichermaßen); jedes Tool live aufgerufen
  (Release-Sweep, Jacke 110/110, T-Shirt, Regressionsrezepte, alle Server-Tools, Kaltstart, zwei Clients parallel).
  105/109 Befehle mit Live-Beleg in der [Registry](capabilities/registry.json); ohne Beleg: drei ausgeblendete
  No-ops und `zipper.style.set` (Reißverschluss nur per UI anlegbar).
- **API-Abdeckung:** alle dokumentierten MD-Funktionen gebunden oder begründet entschieden, 0 offen
  ([Entscheidungen](capabilities/coverage-decisions.json)). 33 Python-Funktionen sind in MD 2026.1.219 wirkungslose
  Platzhalter und werden nicht aufgerufen ([Grenzen](docs/reports/md-host-api-limits-2026-10-07.md)).
- **Kleidung:** `md_pattern_block` (Grundschnitte T-Shirt, Oberteil, Bleistift-/A-Linien-Rock, Hose aus
  Körpermaßen oder gemessenem Avatar), `md_fit_map`, Abnäher/Falten/Faltlinien, Stoffphysik über `.jfab`,
  `md_sewing_check`, `md_pattern_diagram`, `md_pattern_json_edit`, Knopfpaare, OBJ als Kleidungsstück.
  Referenzkleidungsstück ist die [Jacke v3](docs/workflows/jacket.md) (`acceptance/jacket-recipe.json` baut sie
  neu); dazu [T-Shirt](docs/workflows/tshirt.md) und das Arbeitsprotokoll [AAA-Garment-Workflow](docs/workflows/aaa-garment-workflow.md).
- **Betrieb:** Bridge startet ohne Klick beim ersten MD-Befehl; Fortschritt und Abbruch langer Befehle,
  `tools/list_changed` nach Katalogänderungen, MD-Dialoge per `md_ui_dialog_answer`, MD-Absturzerkennung,
  begrenztes `runtime/`.
- **Tests:** Node 108, Python 653, alle grün (2026-10-07); zwei Fälle mit echten Fit-Samples werden ohne lokale
  Samples übersprungen.
- `md_view_capture` braucht die macOS-Freigabe „Bildschirmaufnahme“ für den Helper.

Berichte des aktuellen Stands: [Release-Audit](docs/reports/release-audit-2026-10-07.md),
[Kleidungs-Werkzeuge](docs/reports/garment-features-2026-10-07.md),
[Deep-Audit](docs/reports/deep-audit-2026-10-07.md),
[MCP-Erweiterungen](docs/reports/mcp-erweiterungen-2026-10-07.md),
[Bridge-Autostart und Knöpfe](docs/reports/bridge-autostart-buttons-2026-10-07.md),
[Prüfung und Härtung](docs/reports/pruefung-2026-10-07.md). Übergabe und Wiederaufnahme: [HANDOFF](docs/HANDOFF.md).

## Build, Diagnose und Start

Benötigt werden die gebundene MD-Installation, Node.js ≥ 22, pnpm **11.19.0**, Python ≥ 3.11 für externe Prüfer
und Installation sowie ein Swift-Compiler. Der eingebettete MD-Dispatcher benötigt keine externe
Pythoninstallation. SDK-v2-Server/Client sind auf **2.3.1** gepinnt.
[Offizielle SDK-v2-Dokumentation](https://ts.sdk.modelcontextprotocol.io/v2/).

```sh
cd "/Users/adrian/Desktop/Marvelous API"
pnpm install --frozen-lockfile --ignore-scripts
pnpm build
sh native/build.sh
python3 scripts/generate_registry.py
python3 scripts/generate_contracts.py
python3 scripts/generate_contracts.py --check
python3 scripts/manage_installation.py doctor
```

Der lokale Xcode-`python3` kann älter sein; einen Interpreter ab 3.11 verwenden, etwa
`~/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3`
([Installationsguide](docs/setup/local-installation.md)). `doctor` liest ausschließlich lokale Projektmetadaten
(Launcher/Builds, Katalogstruktur, Quellen-/Evidenzhashes, unerledigte Jobs); er startet keine MD-/Brokerprozesse
und liest keine globalen Clientconfigs.

Helferdiagnose bei laufendem MD:

```sh
"/Users/adrian/Desktop/Marvelous API/build/md-helper" info
"/Users/adrian/Desktop/Marvelous API/build/md-helper" inspect
```

Der stdio-Launcher ist `bin/marvelous-mcp`; er löst Node aus `PATH`, ersatzweise der gebündelten Laufzeit auf
(`MARVELOUS_NODE` legt einen absoluten Nodepfad fest). Der Broker startet bei Bedarf automatisch und startet sich
nach Code-Updates im Leerlauf selbst neu.

## Clientkonfiguration

Codex:

```toml
[mcp_servers.marvelous_designer]
command = "/Users/adrian/Desktop/Marvelous API/bin/marvelous-mcp"
startup_timeout_sec = 10
tool_timeout_sec = 130
```

Claude Desktop startet den Server direkt über Node, weil der Shellstart im Schreibtischverzeichnis an der
macOS-System-Policy scheiterte ([Diagnose](docs/reports/claude-host-startup.md)):

```json
{
  "mcpServers": {
    "marvelous_designer": {
      "command": "/Users/adrian/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node",
      "args": ["/Users/adrian/Desktop/Marvelous API/dist/server.js"]
    }
  }
}
```

Auf anderen Installationen absolute Pfade anpassen. Der [Installationsmanager](docs/setup/local-installation.md)
bietet `configure`/`unconfigure` mit explizitem `--config-path`, dry-run, privaten Backups und selektivem eigenem
Rollback; fremde Configfelder bleiben erhalten.

## MD-Einstieg und Rechte

Der Helper bindet genau eine laufende App mit Bundle-ID `com.clovirtualfashion.MarvelousDesigner_PER` an
`/Applications/MarvelousDesigner.app`. Die Bridge läuft als Run-Loop-Timer in MD; Menüs, ESC und Dialoge bleiben
bedienbar. Der Broker startet sie beim ersten MD-Befehl selbst. Einmalig nötig: Bedienungshilfen für
„Marvelous MCP Helper“ (`build/MDHelper.app`, `config/local.json` `"helper_mode": "app"`), nach jedem Swift-Rebuild
erneut. Ersatz: **Plugins → Plug-in → Marvelous MCP Bridge**. Einrichtung, Stoppen und Grenzen:
[Dauerhafte Bridge](docs/setup/persistent-bridge.md).

Rechte werden nicht still geändert. Dieser Befehl kann den Systemhinweis öffnen:

```sh
"/Users/adrian/Desktop/Marvelous API/build/md-helper" request-accessibility
```

## Bedienung

Zuerst Version und frischen Dokumentzustand lesen (`md_system_info`, `md_state_get`), dann den passenden Katalog
abfragen (`md_capabilities_query`, `md_contracts_query`). Mutationen verlangen aktuelle Dokument-/Beobachtungstoken;
jede Mutation ändert die Beobachtung. Eine `operation_id` nur für die exakt gleiche Wiederholung verwenden. Alle
Requests gehen durch den gemeinsamen Broker; seine Inbox niemals direkt beschreiben. Nach Timeout oder `unknown`
Hostzustand und Jobjournal abgleichen (`md_job_get`, `md_job_resolve`), niemals blind neu mutieren.

Projekte, Exporte und Bilder liegen unter `artifacts/`, operative Jobs/Journale unter `runtime/`. Der Broker
archiviert abgeschlossene Journale nach sieben Tagen (die neuesten 200 bleiben aktiv) und entfernt dabei ihre
Host-Duplikate; abgeschlossene Rezeptläufe verfallen nach 14 Tagen. Dokumentwechsel sichern vorher eine Recovery.
`document.save` und `checkpoint.create` haben Save-As-Semantik und ändern den Projektpfad; danach frischen Zustand
lesen.

```sh
python3 capabilities/query.py Sewing --group api_symbols --limit 10
python3 capabilities/contracts_query.py --group overloads --function export_api.ExportOBJ
python3 qa/quality.py "/Users/adrian/Desktop/Marvelous API/artifacts/<lauf>/export/jacket.obj"
```

Register und Verträge: [capabilities/README.md](capabilities/README.md). Live-Abnahmen laufen als Rezepte über
`bin/node-runtime acceptance/recipe-run.mjs <rezept.json> <lauf>`; Belege werden nach `evidence/live/` übernommen.

## Tests, Update und Rückbau

```sh
pnpm test
python3 -m unittest discover -s tests -p 'test_*.py'
```

Formatdateien und native Fakes prüfen Verträge, keine Hostwirkung; Hostverhalten belegen nur Live-Läufe. Das
[Executionmanifest](capabilities/execution-evidence.json) zählt nur vollständig erfolgreiche Jobs und zulässige
Schritte mit konkretem Scope; Partial-/Failed-/Unknown-Jobs werden nicht positiv promoviert. Nach einem bewussten
Evidenceupdate (`scripts/update_execution_evidence.py --write`) Registry → Contracts sequenziell regenerieren und
Contracts `--check` ausführen.

Vor Updates Jobs auflösen, Projekte speichern und Recoverykopien behalten. Nach einem MD-Buildwechsel Version-/API-/
UI-Diagnose und betroffene Hostchecks ausführen. Configrückbau über den Manager entfernt nur den nachgewiesenen
eigenen Eintrag; Projektdateien und `artifacts/` bleiben erhalten.
