# Claude Desktop: Diagnose des lokalen MCP-Starts

Stand: **2026-10-06, Europe/Berlin**. **Claude Desktop 2.19675.1 verbindet sich mit dem lokalen MCP erfolgreich über den direkten Node-Start.** Initialize, Initialized sowie Tools-/Prompts-/Resources-Listen sind im echten Claude-Serverlog bestätigt; die Developer-Settings zeigen laut serieller UI-Abnahme den Server `marvelous_designer` als **„Läuft“**. Ein fachlicher MD-Toolaufruf aus einem Claude-Chat ist damit noch nicht nachgewiesen.

## Erfolgreicher realer Hoststart

Die angewendete Konfiguration verwendet das bestehende Nodebinary als `command` und `/Users/adrian/Desktop/Marvelous API/dist/server.js` als separates Argument. Das lokale App-Info.plist bestätigt sowohl `CFBundleShortVersionString` als auch `CFBundleVersion` mit **2.19675.1**.

Der begrenzte Logauszug aus `/Users/adrian/Library/Logs/Claude/mcp-server-marvelous_designer.log` enthält nur Protokollmetadaten und keine Chatinhalte. Die UTC-Zeit **00:23:14** entspricht **02:23:14 Europe/Berlin** am 2026-10-06:

```text
2026-10-06T00:23:14.093Z Message from client: method="initialize" id=0
2026-10-06T00:23:14.322Z Message from server: id=0 result
2026-10-06T00:23:14.323Z Message from client: method="notifications/initialized"
2026-10-06T00:23:14.326Z Message from client: method="tools/list" id=1
2026-10-06T00:23:14.326Z Message from client: method="prompts/list" id=2
2026-10-06T00:23:14.327Z Message from client: method="resources/list" id=3
2026-10-06T00:23:14.333Z Message from server: id=1 result
2026-10-06T00:23:14.333Z Message from server: id=2 result
2026-10-06T00:23:14.333Z Message from server: id=3 result
```

Dieser Befund bestätigt den realen Claude-MCP-Verbindungsaufbau und die Katalogabfragen. Logantworten sind in diesem Claude-Build zusammengefasst; der Auszug enthält daher keinen vollständigen Toolkatalog und keine ausgehandelte Protokollversion.

## Nachgewiesene Ursache

Claude Desktop startet den konfigurierten Befehl `/Users/adrian/Desktop/Marvelous API/bin/marvelous-mcp`, doch der Shellinterpreter kann die Datei nicht lesen. Das serverspezifische Log `/Users/adrian/Library/Logs/Claude/mcp-server-marvelous_designer.log` meldet beim erneuten Start um **02:20:03 Europe/Berlin**:

```text
/bin/sh: /Users/adrian/Desktop/Marvelous API/bin/marvelous-mcp: Operation not permitted
```

Der macOS-Kernellog bestätigt für denselben Vorgang und Prozess:

```text
2026-10-06 02:20:03.653
System Policy: bash(6263) deny(1) file-read-data
/Users/adrian/Desktop/Marvelous API/bin/marvelous-mcp
```

TCC weist die Schreibtischprüfung dieses Prozesses dem Shellinterpreter zu:

```text
service=kTCCServiceSystemPolicyDesktopFolder
responsible identifier=com.apple.sh, pid=6263
responsible_path=/bin/sh, binary_path=/bin/bash
AUTHREQ_SUBJECT: subject=/bin/sh
```

Im selben Startpfad erscheint außerdem eine fehlgeschlagene TCC-XPC-Weiterleitung für `com.apple.sh` mit `Connection invalid` und fehlendem `auth_value`. Die genaue Ursache dieser Verantwortungszuordnung innerhalb des Claude-Startpfads ist nicht festgestellt. Belegt ist die System-Policy-Ablehnung des Skriptlesens; eine Claude-Schreibtischfreigabe allein hat diesen konkreten Shellstart auch nach dem beobachteten Appneustart nicht ermöglicht.

## Geprüfte Launcherdateien

`bin/marvelous-mcp` und `bin/node-runtime` sind ausführbare POSIX-Shellskripte mit Modus `0755`. Die Skripte und ihre Verzeichnisse besitzen keine beobachtete Leseverweigerungs-ACL und kein `com.apple.quarantine`-Attribut. Das vorhandene Attribut heißt `com.apple.provenance`. Beide Skripte bestehen `/bin/sh -n`; die Pfadableitung erhält das vollständige Workspaceverzeichnis einschließlich Leerzeichen. Die Prüfung führte keine MD-Operation und keinen Produktbrokerstart aus.

Eine Änderung des Shellcodes ist aus diesem Befund nicht begründet.

## Angewendete Launchkorrektur

Claude verwendet direkt das bereits vorhandene, von der Node.js Foundation signierte arm64-Nodebinary als `command` und den MCP-Server als separates Argument. Der Shellinterpreter entfällt aus dieser Launchkonfiguration. Der tatsächlich wirksame Dateizugriff unterliegt weiterhin macOS; die zuvor beobachtete Schreibtischfreigabe für Node blieb bestehen.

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

Die entsprechende CLI-Form lautet:

```sh
"/Users/adrian/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node" \
  "/Users/adrian/Desktop/Marvelous API/dist/server.js"
```

Der Server verwendet dabei unverändert MCP über stdio und den gemeinsamen Broker. Der bestehende Shelllauncher bleibt für Codex verfügbar. Verbindungsaufbau und Listen sind erfolgreich abgenommen. Als nächster Hostnachweis bleibt mindestens ein lesender MD-Toolaufruf aus dem echten Claude-Chat offen; die Modellwahl erfolgt im Claude-Host.

Es wurden keine Rechte, Datenschutzdatenbanken oder Sicherheitsrichtlinien geändert.

## Abschließender Neustart mit eingefrorenem Katalog

Am 2026-10-06 wurde Claude nach Abschluss des Quellkatalogs regulär beendet und erneut geöffnet. Die Entwicklereinstellungen zeigen für `marvelous_designer` erneut **„Läuft“** über den direkten Node-Start. Neue Initialize-/Initialized- und Tools-/Prompts-/Resources-Anfragen besitzen erfolgreiche Responses; der neue Logabschnitt enthält keinen Schreibtischdenial oder Verbindungsfehler. Der gebundene Verbindungsbefund (`claude-final-connection.json`) liegt seit 2026-10-07 nur in der Git-Historie. Die 41 Tools/vier Resources/ein Prompt sind unabhängig durch den frischen SDK-Client gezählt; die knappen Claude-Logs enthalten selbst keine Counts. Marvelous Designer wurde dabei nicht neu gestartet. Ein fachlicher MD-Aufruf aus Claude-Chat bleibt unbewiesen.
