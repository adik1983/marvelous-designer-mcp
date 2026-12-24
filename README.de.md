# Marvelous Designer MCP

**Mit Claude Desktop oder Codex Schnittteile entwerfen, vernähen und in Marvelous Designer prüfen.** Der lokale MCP-Server verbindet beide Programme mit derselben laufenden Instanz von Marvelous Designer. Der gemeinsame Broker führt Änderungen nacheinander aus.

[English](README.md) · [Schnellstart](#schnellstart) · [Jackenrezept](acceptance/jacket-recipe.json) · [Arbeitsablauf](docs/workflows/aaa-garment-workflow.md) · [Werkzeugkatalog](capabilities/README.md)

[![Zehn Schnittteile der Arbeitsjacke. Auf den beiden hervorgehobenen Vorderteilen sind sechs Knopfpaare und die Positionen der aufgesetzten Taschen eingezeichnet.](docs/workflows/jacket-pattern.svg)](docs/workflows/jacket.md)

Bei der [Arbeitsjacke](docs/workflows/jacket.md) setzt das Rezept sechs Knopfpaare auf die noch flachen Vorderteile. Es drapiert die Jacke zunächst offen und schließt sie dann von oben nach unten. Die Zeichnung zeigt die [Schnittdaten aus dem Rezept](acceptance/jacket-recipe.json). Für den Einstieg eignet sich auch das [T-Shirt aus vier Teilen](docs/workflows/tshirt.md).

| Aufgabe | Werkzeuge |
| --- | --- |
| T-Shirt, Oberteil, Rock oder Hose aus Körpermaßen konstruieren | `md_pattern_block` |
| Nahtrichtungen und Kantenlängen prüfen, Schnittteile nummeriert anzeigen | `md_sewing_check`, `md_pattern_diagram` |
| Stofffall simulieren und Passform am Avatar messen | `md_simulation_run`, `md_fit_map` |
| Netz, UVs und Maßstab nach dem Export prüfen | `md_quality_check`, `md_target_import_check` (Blender) |

## Schnellstart

**Geprüfte Umgebung** · [Marvelous Designer Personal 2026.1.219](config/host.json) unter macOS auf Apple Silicon, installiert in `/Applications/MarvelousDesigner.app`. Die Bridge prüft die Version. Der Swift-Helper benötigt macOS. Andere Builds liegen außerhalb des aktuellen Hostprofils.

### 1. Server bauen und prüfen

Du brauchst Node.js ab 22, pnpm 11.19.0, Python ab 3.11 und den Swift-Compiler aus Xcode oder den Command Line Tools. Wähle einen kurzen lokalen Pfad für den Socket des Brokers.

```sh
git clone https://github.com/adik1983/marvelous-designer-mcp.git
cd marvelous-designer-mcp
pnpm install --frozen-lockfile --ignore-scripts
pnpm run build
pnpm run build:native
python3 scripts/manage_installation.py doctor
```

Die Diagnose sollte `"ok": true` melden. Mit diesem Aufruf kannst du **bei geschlossenem Marvelous Designer** den MCP-Server abfragen. Die Suche im Katalog sollte `md_sewing_check` liefern.

```sh
bin/node-runtime acceptance/mcp-call.mjs md_capabilities_query '{"query":"sewing.check","limit":1}'
```

### 2. Client verbinden

`pwd` zeigt im Projektverzeichnis den absoluten Pfad an. Ersetze die Platzhalter im passenden Beispiel, übernimm den Eintrag in deine vorhandene Konfiguration und starte den Client neu.

- **[Codex](config/codex.example.toml)** nutzt `bin/marvelous-mcp` über stdio. Der Launcher prüft zuerst `MARVELOUS_NODE`, dann `PATH` und zuletzt die gebündelte Codex-Laufzeit des aktuellen Benutzers.
- **[Claude Desktop](config/claude.example.json)** startet Node direkt. `command -v node` liefert den Pfad zur ausführbaren Datei. Als Argument trägst du den absoluten Pfad zu `dist/server.js` ein.

Der [Installationsmanager](docs/setup/local-installation.md) bietet eine Vorschau, private Sicherungen und einen gezielten Rückbau.

### 3. Marvelous Designer verbinden

1. Öffne genau eine Instanz von Marvelous Designer. Registriere [`bridge/launch.py`](bridge/launch.py) im Plug-in-Manager unter dem Namen **Marvelous MCP Bridge**.
2. Starte die Bridge einmal pro Sitzung über **Plugins → Plug-in → Marvelous MCP Bridge**. Ein zweiter Klick beendet sie.
3. Für den automatischen Start hinterlegst du `"helper_mode": "app"` in [`config/local.json`](docs/setup/persistent-bridge.md). Gib `build/MDHelper.app` in macOS unter **Bedienungshilfen** frei. Prüfe die Freigabe nach einem Neubau des Helpers erneut. Nur für Fensteraufnahmen ist zusätzlich die Bildschirmaufnahme nötig.

Öffne ein Projekt und probiere diese Anfrage in deinem Client aus.

> Lies mit `md_system_info` und `md_state_get` die Version von Marvelous Designer und das aktuelle Dokument aus. Lass das Projekt unverändert.

## Vor dem Bearbeiten

- Speichere deine Arbeit. Die Rezepte für Jacke und T-Shirt öffnen ein leeres Projekt. Beide benötigen [zwei lokale Dateien](docs/workflows/tshirt.md) aus deiner Installation. Ergebnisse liegen unter `artifacts/`.
- Lies vor jeder Änderung `md_state_get`. Verwende die aktuelle `document_id` und übergib die `observation_id` als `expected_observation`. Aktualisiere beide nach Änderungen. `document.save` und `checkpoint.create` ändern den Projektpfad wie „Speichern unter“.
- Prüfe bei einem Timeout den Auftrag mit `md_job_get` und vergleiche ihn mit dem Dokument. Bei `unknown` bleiben Änderungen bis zur Klärung mit `md_job_resolve` gesperrt. Verwende dieselbe `operation_id` nur für exakt denselben Aufruf.

## Entwicklung und Prüfnachweise

```sh
pnpm test
python3 -m unittest discover -s tests -p 'test_*.py'
python3 scripts/build_manifest.py --check
python3 scripts/generate_contracts.py --check
```

Der [Prüflauf vom 7. Oktober 2026](docs/reports/release-audit-2026-10-07.md) dokumentiert Aufrufe aller **128 MCP-Werkzeuge**. Von den 109 zugrunde liegenden Befehlen haben 105 einen Live-Beleg im [Register](capabilities/registry.json). Drei Befehle sind in dieser Version wirkungslos und ausgeblendet. `zipper.style.set` setzt einen in der Oberfläche angelegten Reißverschluss voraus.

[Erweiterungen entwickeln](docs/dev/extension-guide.md) · [Grenzen der Host-API](docs/reports/md-host-api-limits-2026-10-07.md) · [Projektdateien](docs/setup/github-versioning.md) · [Prüfberichte und Wartung](docs/HANDOFF.md)
