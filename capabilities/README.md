# Capability- und Vertragsregister

Das [Register](registry.json) ordnet den ausführbaren Befehlen die zugehörigen Funktionen der MD-API zu.
Der Abschnitt `summary` zählt API-Namen, Klassen, Methoden und Quellen getrennt. Der [Befehlskatalog](../bridge/commands.json)
liefert die Grundlage für die MCP-Werkzeuge. Ein Client kann den aktiven Katalog über `tools/list` abrufen.

Die [Verträge](contracts.json) erfassen Signaturen, Parameter, explizite Standardwerte und Rückgaben mit ihren Quellen.
Die Struktur ist erfasst. Die fachliche Bedeutung einzelner Parameter und die Laufzeitwirkung sind teilweise noch offen.
Details stehen im [Vertragsbericht](../docs/reports/atomic-contracts.md).

`execution-evidence.json` bindet konkrete erfolgreiche native Testfälle an
Savedjob-Dateihash, Commandart, Schrittindex und originale Beobachtungsstufe.
Die jeweils publizierten Record-/Commandzahlen stehen im Manifest; sie werden
hier nicht als feste Gesamtzahl dupliziert. `execution_verified` gilt ausschließlich für diesen
Input/Testfall. Die Simulation und andere Beobachtungsfälle behalten ausdrücklich
`observed`; Overload-/Parameter-/E2E-/Studioabnahme wird daraus nicht abgeleitet.
Originale manuelle Scopes werden bei inkrementellen Updates erhalten.

Der neue Updater prüft vollständig erfolgreiche Jobs im lokalen Liveverzeichnis;
Partial-/Failed-/Unknownjobs liefern keine positiven Records, auch nicht für
einzelne erfolgreiche Substeps. Ihr Befund bleibt im separaten Ausschlussbericht.
Der Standard ist read-only; ein Schreiben benötigt das explizite `--write`.
Quelldateien und Runtime werden dabei nicht geändert. [Updatevertrag](../docs/reports/execution-evidence-update.md).

Regeneration aus dem Workspace, nach stabilen Livequellen und einem bewusst
abgeschlossenen Evidenceupdate:

```sh
python3 scripts/update_execution_evidence.py --dry-run
python3 scripts/update_execution_evidence.py --check
python3 scripts/generate_registry.py
python3 scripts/generate_contracts.py
python3 scripts/generate_contracts.py --check
```

`--check` des Evidenceupdaters meldet ausstehende zulässige Schritte mit Exit1;
das ist keine automatische Schreibfreigabe. Registry und Contracts werden
sequenziell regeneriert. Die Contractsquery verweigert veraltete Eingangshashes.

```sh
python3 capabilities/query.py Sewing --group api_symbols --limit 10
python3 capabilities/query.py --implemented --group commands
python3 capabilities/query.py --family F24 --limit 20
python3 capabilities/contracts_query.py --group overloads --function export_api.ExportOBJ
python3 capabilities/contracts_query.py --group parameters --unverified semantic_role --limit 20
```

MCP bietet `md_capabilities_query`, `md_contracts_query` und einen kompakten
Contractindex als Resource. Die Suche ist paginiert und erhält die ursprünglichen
Nenner. Ein Symbolbinding auf einen implementierten Command belegt keine
Ausführung sämtlicher nativer Overloads oder Handlerzweige. Interne Destruktoren,
Accountpfade und bedingte Lizenz-/Plattformkandidaten bleiben sichtbar und werden
nicht als frei ausführbare Tools angeboten. **G5/G6 bleiben offen.**
