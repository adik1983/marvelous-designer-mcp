# Atomisches Runtime-Vertragsregister — M-05

Stand: 2026-10-06. `capabilities/contracts.json` löst den vorhandenen öffentlichen Runtime-Snapshot vollständig in einzeln abfragbare Strukturatome auf. Die fachliche Semantik und die vollständige Umsetzung bleiben offen. Der Generator importiert keine MD-Module und führt keine nativen Funktionen, Konstruktoren, Getter oder UI-Aktionen aus.

## Erhaltener Bestand

| Gegenstand | Anzahl |
| --- | ---: |
| Modul-API-Symbole | 656 |
| Typgebundene Methoden | 12 |
| Funktionen insgesamt | 668 |
| Modul-API-Overloads | 759 |
| Methodensignaturen | 12 |
| Property-Getter-Signaturen | 10 |
| Signaturatome insgesamt | 781 |
| Parameteratome einschließlich `self` | 1.367 |
| Parameteratome ohne `self` | 1.345 |
| Explizit deklarierte Docstring-Defaults | 32 |
| Rückgabeatome | 781 |
| Typklassen / Enum-Aliaszeilen | 65 / 67 |
| Öffentliche Typmember | 549 |
| Properties / Methoden / Enum-Member | 470 / 12 / 67 |
| Interne Binding-Symbole mit ausdrücklichem Ausschluss | 3 |
| Identische, getrennt erhaltene Overloadzeilen | 4 |
| Manual-/Zusatzquellen mit offener Semantikextraktion | 587 / 140 |
| Parserlücken im erfassten Signaturbestand | 0 |

Die Command- und Bindingzahlen stammen bei jedem Generatorlauf aus der aktuellen `registry.json`; sie sind keine zusätzlichen Live-Nachweise. `runtime_signature_inventory_complete=true` bezeichnet ausschließlich die vollständig geparsten vorhandenen Signaturen. `atomic_semantic_inventory_complete=false` und `full_autonomous_coverage=false` bleiben ausdrücklich gesetzt.

## Vertrag und Provenienz

Das Register verwendet `schema_version="1"`. Die Top-level-Arrays heißen `functions`, `overloads`, `parameters`, `returns`, `types`, `members`, `command_contracts` und `source_gaps`. Jede Zeile besitzt eine stabile `id` und `provenance` mit Quelldatei und RFC-6901-JSON-Pointer. Die beiden Eingangsdokumente `runtime-details.json` und `registry.json` sind mit SHA-256 in `source_hashes` gebunden. Für Signaturen, Parameter und Rückgaben wird zusätzlich die ursprüngliche Docstringzeile angegeben.

Eine Funktion verweist über `overload_ids` auf ihre Overloads. Deren `parameter_ids` und `return_id` verweisen auf die Parameter- und Rückgabeatome. IDs folgen beispielsweise dem Muster `export_api.ExportOBJ#overload-4/parameter-1`. Typen verweisen mit `member_ids` auf ihre Member. Typmethoden besitzen zusätzlich eigene Funktionszeilen. Property-Getter bleiben als Getter markiert und werden dadurch nicht als frei aufrufbare native Endpoints dargestellt.

Typausdrücke erhalten den ursprünglichen Namen und einen verschachtelten Syntaxbaum für beispielsweise `Dict[str, List[int]]`. Exakte `ApiTypes.*`-Referenzen werden auf vorhandene Typzeilen bezogen. Ähnlich benannte `Marvelous::*`-Typen erhalten ausschließlich einen Namenskandidaten; die Gleichheit der Namespaces und die native Konvertierung bleiben unverified. Nicht erfasste native Namen wie `QWidget` bleiben unaufgelöst.

Defaultwerte unterscheiden drei Fälle: kein deklarierter Default, ein deklarierter Literalwert und ein unverstandener deklarierter Ausdruck. `'None'`, `None`, `False`, `-1`, leere Strings und Listen bleiben unterscheidbar. `ast.literal_eval` verarbeitet ausschließlich Literale; native Defaultwerte werden dadurch nicht verifiziert. Fehlende Property- oder Konstruktorinformationen bleiben `null` beziehungsweise `unobserved`/`not_observed`.

Die Parameterrollen, Einheiten, Wertebereiche, Nebenwirkungen, Fehlerpfade, Return-Semantik sowie Plattform-/Lizenzbedingungen werden nicht aus Namen oder Docstrings erfunden. Jede passende Zeile führt diese offenen Felder unter `unverified`. `arg0` bleibt `arg0`. Die drei Destruktoren erhalten `exposure_status="unsupported_internal"`; Account- und REST-Restriktionen bleiben erhalten. Übrige ungebundene Funktionen tragen `unsupported_by_current_allowlist`.

`implementation.command_ids` erhält vorhandene Registryreferenzen. `mapping_level="registry_symbol_reference_only"`, `overload_mapping_verified=false`, `parameter_mapping_verified=false` und `execution_verified=false` verhindern die Übertragung eines Command-Livechecks auf sämtliche Overloads und Parameter. Eine Typreferenz beweist ebenso wenig die Ausführung ihrer Methoden: Methoden-/Memberzeilen erhalten gegebenenfalls `parent_type_command_ids`, ihre eigenen `command_ids` bleiben leer. `command_contracts` bewahrt die implementierten Eingabeschemata und verweist für konkrete Ausführungsevidenz auf die Registry.

Alle 727 Manual- und Zusatzartikel erscheinen einzeln in `source_gaps` mit URL, Titel, Artikel-ID, Familien, Bodyhash und offener atomischer Semantikextraktion. Titel-/Quelleninventare werden dadurch nicht als fertige Funktionsverträge gewertet.

## Reproduktion und Abfragen

Nach jeder Änderung des Runtime-Snapshots, Commandkatalogs oder der Live-Evidenz zuerst die Registry und danach die Verträge regenerieren:

```sh
python3 scripts/generate_registry.py
python3 scripts/generate_contracts.py
python3 scripts/generate_contracts.py --check
```

`--check` schreibt nichts und scheitert bei fehlendem oder abweichendem Register. Das Query-CLI prüft die Eingangshashes bei jedem Start und lehnt veraltete Vertragsdaten mit einem konkreten Regenerationshinweis ab.

```sh
python3 capabilities/contracts_query.py --group overloads --function export_api.ExportOBJ
python3 capabilities/contracts_query.py --group parameters --function export_api.ExportTurntableImages
python3 capabilities/contracts_query.py --group functions --command export.obj
python3 capabilities/contracts_query.py --group parameters --unverified semantic_role --offset 200 --limit 25
python3 capabilities/contracts_query.py --group source_gaps --family F28 --limit 10
python3 capabilities/contracts_query.py --id 'import_api.~ImportAPIInterface'
```

Die abfragbare Python-Schnittstelle lautet `checked_load(root=ROOT)` und `query(register, text="", group=None, family=None, function=None, command=None, record_id=None, unverified=None, offset=0, limit=25)`. Die Antwort enthält `summary`, `total`, `offset`, `limit`, `next_offset`, `items` und `note`. Jede Ergebniszeile führt ihren `inventory_group`. `limit` ist auf 1–200 begrenzt. `--function` filtert exakt auf die Funktion und deren Atome; `--command` filtert ausschließlich die erfassten Commandreferenzen.

## Prüfung und verbleibende Arbeit

21 neue Offlineprüfungen in `tests/test_contracts.py` bestanden. Sie behandeln verschachtelte Typen, Strings mit Kommas, Defaultunterscheidungen, unverstandene Ausdrücke, doppelte Overloads, fehlerhafte oder fehlende Signaturen, interne Namen, Receiver, ehrliche Typmethodenreferenzen, ungültige Verknüpfungen, Quellenänderungen, CLI-Checkmodus, Pagination und Querygrenzen. Alle Provenienzpointer werden gegen die tatsächlichen Quelldokumente aufgelöst; wiederholte Generatorläufe erzeugen exakt denselben Inhalt.

```sh
python3 -m unittest discover -s tests -p 'test_contracts.py' -v
```

M-05 ist damit im Bereich des vorhandenen Runtime-Strukturbestands umgesetzt. Noch offen sind die fachliche Extraktion der Quellenartikel, die bewiesene Bedeutung sämtlicher Parameter und Defaults, Konstruktor-/Propertyinformationen, präzise Handler-/Overload-/Parameterzuordnungen und konkrete native oder UI-Abnahmen. Diese Arbeit wird durch das Register jetzt systematisch sichtbar und abfragbar; sie gilt weiterhin nicht als erledigt.
