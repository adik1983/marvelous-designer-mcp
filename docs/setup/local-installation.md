# Lokale Diagnose und Clientinstallation

Nach dem [Build](../../README.de.md#schnellstart) prüft `scripts/manage_installation.py` das Projekt und verwaltet auf Wunsch den Eintrag `marvelous_designer` in einer ausdrücklich angegebenen Clientkonfiguration. Der Manager benötigt **Python ab 3.11** und verwendet ausschließlich die Standardbibliothek. Falls `python3` auf eine ältere Xcode-Laufzeit zeigt, trage bei `MD_PYTHON` den absoluten Pfad zu einem passenden Interpreter ein.

```sh
MD_PYTHON="$(command -v python3)"
"$MD_PYTHON" --version
"$MD_PYTHON" scripts/manage_installation.py doctor
```

Der Server verwendet für seine externen Python-Werkzeuge die gebündelte Codex-Laufzeit im eigenen Benutzerverzeichnis, falls vorhanden. Sonst sucht er `python3` im `PATH` des Clients. Die Shellvariable `MD_PYTHON` in den folgenden Beispielen gilt nur für die dort gestarteten Befehle.

## Diagnose

`doctor` liest ausschließlich Projektdateien. Er prüft ausführbare Launcher/Helper, die auflösbare direkte Node-Laufzeit, vorhandene Serverbuilds, Buildzeitstempel, den strukturellen Commandvertrag, Registry-/Contracts-Quellhashes, die Hashes konkreter Ausführungssnapshots und gespeicherte Jobs. `queued`, `running` und `unknown` gelten als unerledigt. Ein Diagnosefehler führt zu Exitcode 1; der Bericht enthält betroffene Dateien und Status, keine Commandpayloads oder Clientkonfigurationswerte. Es werden keine Prozesse gestartet, Rechte geändert, Jobs wiederholt oder Dateien gelöscht.

`doctor` berechnet Command- und Toolzahlen aus dem aktuellen Katalog und Serverquelltext, einschließlich `md_contracts_query`. Den tatsächlich geladenen Wirekatalog liefert `tools/list` eines frischen Clients; eine feste Zwischenzahl wird hier nicht dupliziert. Native Funktionen, Overloads und MCP-Tools bleiben verschiedene Bestandsgrößen. Die Diagnose bestätigt keine fachliche Vollabdeckung, keine laufende Toolregistrierung und keine macOS-Berechtigung. Der Buildaltervergleich ist ausdrücklich eine Zeitstempelheuristik; die Hashprüfung bindet Quellen und Belege, ersetzt aber keinen Compilerlauf. Die Node-Versionsprüfung wird ebenfalls nicht behauptet; benötigt wird Node.js ≥ 22.

Andere Workspaces lassen sich mit dem vorangestellten Argument `--workspace ABS` prüfen. Der Manager kennt keinen Standardpfad zu einer globalen Codex-/Claude-Konfiguration und liest diese auch bei `doctor` nicht.

## Claude: direkter Node-Start

Im beobachteten Claude-Startpfad ordnete macOS den Shelllauncher dem verantwortlichen Interpreter `com.apple.sh` zu und verweigerte dessen Zugriff auf den Workspace unter Desktop. Deshalb verwendet der Manager für Claude das Nodebinary direkt als `command` und `dist/server.js` als separates Argument. Der lokale Befund und seine Abnahme stehen in [claude-host-startup.md](../reports/claude-host-startup.md).

`--node ABS` bestimmt die direkte ausführbare Laufzeit. Ohne diesen Parameter sucht der Manager zuerst einen ausdrücklich gesetzten `MARVELOUS_NODE`, ansonsten die vorhandene gebündelte Laufzeit und danach `node` in `PATH`. Eine fehlende oder relative Laufzeit führt zur Verweigerung. Der gewählte Pfad wird im privaten Installationsreceipt festgehalten; Rollback hängt dadurch nicht von späteren PATH-Änderungen ab.

Zuerst kann die konkrete Änderung ohne Schreibvorgang geprüft werden:

```sh
"$MD_PYTHON" scripts/manage_installation.py configure \
  --host claude \
  --config-path "/absolute/path/claude_desktop_config.json" \
  --node "/absolute/path/node" \
  --dry-run
```

Nach Entfernen von `--dry-run` setzt der Manager ausschließlich diesen Eintrag:

```json
{
  "mcpServers": {
    "marvelous_designer": {
      "command": "/absolute/path/node",
      "args": ["/absolute/workspace/dist/server.js"]
    }
  }
}
```

Der MCP-Serverbuild muss vorhanden sein. Das Configure-CLI startet weder Claude noch den MCP-Server. Hostneustart, Verbindung und ein tatsächlicher lesender MD-Aufruf bleiben eigenständige Abnahmeschritte.

## Codex: Workspace-Launcher

Codex startet den Launcher im Projektverzeichnis über einen absoluten Pfad. Die [Beispieldatei](../../config/codex.example.toml) mit `mcp_servers`, `command`, `startup_timeout_sec` und `tool_timeout_sec` entspricht der [offiziellen OpenAI-Konfigurationsreferenz](https://learn.chatgpt.com/docs/config-file/config-reference) und der [OpenAI-MCP-Dokumentation](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

```sh
"$MD_PYTHON" scripts/manage_installation.py configure \
  --host codex \
  --config-path "/absolute/path/config.toml" \
  --dry-run
```

Der erzeugte eigene Abschnitt lautet:

```toml
[mcp_servers.marvelous_designer]
command = "/absolute/workspace/bin/marvelous-mcp"
startup_timeout_sec = 10
tool_timeout_sec = 130
```

`--node` gilt ausschließlich für Claude. Modelle, Profile, fremde Server, Environmentwerte und sonstige Clientfelder werden durch den Manager nicht verändert.

## Sicherung, bestehende Einträge und Paralleländerungen

Ein vorhandener abweichender `marvelous_designer`-Eintrag wird ohne `--replace` abgelehnt. Dieser Parameter autorisiert ausschließlich den Austausch genau dieses Eintrags; die ursprüngliche Fassung bleibt im privaten Backup und Receipt erhalten. Ein bereits identischer Eintrag führt zu `changed=false` und wird nicht als neu installierter eigener Eintrag übernommen.

Configure und Rollback liefern Pfade, Status sowie Vorher-/Nachher-SHA-256, keine gelesenen Konfigurationswerte. `--expected-sha256 HASH` schützt zusätzlich gegen eine seit der eigenen Prüfung veränderte Konfiguration; für eine bewusst neu anzulegende Datei lautet der Wert `missing`.

Reale Änderungen verwenden eine eigene Dateisperre, eine Tempdatei im selben Verzeichnis, `fsync`, einen erneuten Vergleich von Bytes/Hash/Dateiidentität und `os.replace`. Der Schreibvorgang wird bei einer erkannten Fremdänderung verweigert. Die eigene Sperre koordiniert Managerprozesse; fremde Programme müssen sie nicht beachten. Zwischen der letzten Prüfung und dem atomaren Replace bleibt deshalb eine kleine Race-Lücke. Wird nach dem Commit eine weitere Änderung erkannt, führt der Manager keinen gefährlichen vollständigen Rückschreibversuch aus.

Backups und Receipts liegen standardmäßig unter `runtime/installation-backups`. `--backup-dir ABS` wählt ein anderes Verzeichnis. Verzeichnisse müssen Modus `0700` besitzen, Sicherungsdateien und Receipts erhalten `0600`. Backups enthalten die ursprüngliche gesamte Konfiguration und können damit private Clientdaten enthalten; sie werden niemals ausgegeben. Vorhandene ungeschützte Backupverzeichnisse werden abgelehnt. Symlink-/Hardlinkziele, doppelte JSON-Schlüssel, ungültige Syntax und inkompatible Container werden ohne Änderung abgelehnt. Die eigene Lockdatei verbleibt als kleine Datei neben der Clientkonfiguration.

JSON-Änderungen bearbeiten ausschließlich den eigenen Valuespan beziehungsweise den erforderlichen eigenen Container. Bestehende fremde Keys, Werte und deren Schreibweise bleiben erhalten. TOML nutzt `tomllib` zur Vorher-/Nachherprüfung und behält fremde Abschnitte bytegetreu. Reguläre, auch gequotete Tabellenheader sowie verschachtelte eigene Untertabellen werden unterstützt. Ein bestehender eigener Server als Inline-Tabelle oder gedottete Wertzuweisung wird auch mit `--replace` ausdrücklich abgelehnt: Der Manager kann diese Schreibweise ohne neue Parserabhängigkeit nicht sicher lokal bearbeiten. In diesem Fall zuerst den eigenen Eintrag gezielt in die reguläre Tabellenform überführen.

## Eigener Rollback

Configure liefert `receipt_path`. Dieser private Beleg ist für den Rollback erforderlich:

```sh
"$MD_PYTHON" scripts/manage_installation.py unconfigure \
  --host claude \
  --config-path "/absolute/path/claude_desktop_config.json" \
  --receipt-path "/absolute/path/install-RECEIPT.json" \
  --dry-run
```

`rollback` ist ein Alias für `unconfigure`. Ohne `--dry-run` wird nur der nachgewiesene eigene Eintrag entfernt oder seine vor der Installation gesicherte Fassung wiederhergestellt. Spätere Änderungen fremder Felder/Server bleiben bestehen. Bei unverändertem gesamten Configinhalt und vorhandenem Original wird zusätzlich die exakte ursprüngliche Schreibweise zurückgesetzt. Eine nachträgliche Veränderung des eigenen Eintrags, ein manipuliertes Backup, ein fremder Receipt oder ein nicht nachgewiesener Commit führt zur Verweigerung.

Eine ursprünglich neu erzeugte Config bleibt nach der Entfernung als gültige leere JSON-/TOML-Datei bestehen. Wiederholter Rollback desselben Receipts ist wirkungslos. Backups, Receipts, Assets, MD-Dateien, die Laufzeit und das Projekt werden nicht gelöscht.

## Offlineprüfung

Die Installationssuite arbeitet vollständig in temporären Verzeichnissen. Sie prüft private Sicherungen, exakten und selektiven Rollback, spätere Fremdänderungen, atomare Hashguards, fehlerhafte Konfigurationen, symlink-/hardlinkbasierte Ziele, quoted/nested TOML-Tabellen, falsche Header in Multilinestrings, expliziten Node-Start, CLI-Pflichtparameter und Geheimnisfreiheit der Ausgabe.

```sh
"$MD_PYTHON" -m unittest discover -s tests -p 'test_installation.py' -v
```

Nach einem Neustart des Clients kannst du die Verbindung mit der [ersten Abfrage](../../README.de.md#schnellstart) prüfen.
