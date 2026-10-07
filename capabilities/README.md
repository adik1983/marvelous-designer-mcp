# Capability- und Vertragsregister

`registry.json` bewahrt alle 656 beobachteten API-Namen, 132 Typ-/Aliaszeilen
(65 Klassen, 549 Member), 587 Manualquellen und 140 Zusatzquellen. Diese Mengen
sind verschiedene Register und ergeben keine Anzahl eindeutiger Bedienfunktionen.
Der aktuelle implementierte Commandbestand und seine Bindings werden aus
`bridge/commands.json` generiert; sie dürfen nicht mit Quelleninventar oder
vollständiger autonomer Coverage gleichgesetzt werden.

`contracts.json` zerlegt den beobachteten Runtimebestand quellengebunden in
668 Funktionen, 781 Signaturen, 1.367 Parameteratome inklusive Receiver
(1.345 ohne), 32 explizite Defaults und 781 Rückgabeatome. Rohe Typen/Defaults,
Provenienz und unbekannte Semantik bleiben erhalten. Alle 727 Manual-/Zusatzartikel
erscheinen einzeln mit noch offener atomarer Semantikextraktion.
`runtime_signature_inventory_complete=true` bezeichnet die vorhandene
Signaturstruktur; `atomic_semantic_inventory_complete=false` und
`full_autonomous_coverage=false` bleiben gesetzt. [Vertragsbericht](../docs/reports/atomic-contracts.md).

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
