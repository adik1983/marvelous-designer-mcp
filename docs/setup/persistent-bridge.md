# Dauerhafte MD-Bridge

## Einmalige Einrichtung

1. Starte Marvelous Designer Personal. Füge im Plug-in-Manager [`bridge/launch.py`](../../bridge/launch.py) aus diesem Checkout hinzu und nenne den Eintrag exakt **Marvelous MCP Bridge**. Der Helper sucht nach diesem Namen.
2. Für den automatischen Start lege im Projekt `config/local.json` mit dem folgenden Inhalt an. Falls die Datei schon existiert, ergänze die Einstellungen und erhalte die anderen Einträge.

   ```json
   { "helper_mode": "app", "persistent_autostart": true, "helper_dispatch": false }
   ```

3. Erteile dem Helper die [Freigabe für Bedienungshilfen](#einmalige-freigabe-macos). Der Broker startet die Bridge beim ersten MD-Befehl. Claude und Codex verwenden dieselbe Bridge.

Du kannst die Bridge auch einmal pro Sitzung manuell über **Plugins → Plug-in → Marvelous MCP Bridge** starten. Ein erneuter Klick stoppt sie.

## Funktionsweise (seit 2026-10-07: Run-Loop-Timer)

- [`bridge/persistent_bridge.py`](../../bridge/persistent_bridge.py) installiert einen wiederholenden
  CoreFoundation-Timer (`CFRunLoopTimer`, 20 ms, alle Common Modes) auf MDs Main-Run-Loop und **kehrt sofort
  zurück**. Der Plug-in-Aufruf endet also wie jeder normale Menübefehl; MD bleibt vollständig bedienbar.
  In den 2 s nach einem Auftrag feuert der Timer alle 5 ms (Folgebefehle von Agenten und Rezepten werden schneller
  abgeholt), im Leerlauf wieder alle 20 ms (seit 2026-10-07 abends).
- Anfragen laufen nur, wenn der Run-Loop im **Default-Modus** ist. Während Menü-Tracking, Fensterziehen oder
  modalen Dialogen meldet der Timer nur `paused` (mit `ui_mode`), führt aber nichts aus. Dadurch läuft nie etwas
  verschachtelt in einer Menüaktion oder einem Modaldialog.
- Protokoll unverändert: Der Broker schreibt `runtime/inbox/request.json` und danach
  `runtime/inbox/persistent-claim.json` mit derselben `operation_id`/`arguments_hash`; nur dann führt die Bridge
  `dispatcher.main()` mit allen Prüfungen aus (Allowlist, Schema, Hash, Journal, Beobachtungs-Guards).
  Konsolenausgaben des Dispatchers gehen ins Log, nie in MDs Konsole.
- Lebenszeichen: `runtime/persistent-bridge.json` (`state` = `serving` | `busy` | `paused` | `stopped`,
  `driver: runloop-timer`, Heartbeat alle 0,5 s). Der Broker übergibt nur bei frischem `serving`.
- App Nap: Solange die Bridge läuft, hält sie eine `NSProcessInfo`-Aktivität („user initiated, idle sleep
  allowed“). Sonst drosselt macOS die Timer eines verdeckten MD auf Sekunden. Beim Stoppen endet die Aktivität.
- Änderungen an `bridge/dispatcher.py` oder `bridge/ext/*.py` werden beim nächsten Request neu geladen
  (fehlerhafte Zwischenstände behalten die letzte funktionierende Version). Änderungen an
  `persistent_bridge.py` selbst wirken erst nach Stop/Start.
- Log: `runtime/persistent-bridge.log` (rotiert bei 1 MB).
- Nicht ausgeführte Aufträge bekommen sofort ein zugeordnetes Ergebnis statt eines Timeouts (seit 2026-10-07
  abends): Lädt der Dispatcher nicht (`bridge_dispatch_failed`) oder stoppt die Bridge mit einem bereits
  beanspruchten Auftrag (`bridge_stopped`), schreibt sie `failed` mit `native_execution: none` – nur solange weder
  Ergebnis noch Dispatcher-Journal existiert. Der Broker macht daraus einen wiederholbaren Job (`not_dispatched`);
  Wiederholen mit derselben `operation_id` nach der Ursache (z. B. `md_bridge_start`).
- Ergebnisdateien werden in `runtime/outbox-tmp/` geschrieben und nach `runtime/outbox/` umbenannt (der Broker
  beobachtet `outbox/`; Temp-Dateien darin verzögerten die Meldung um ~50 ms).
- `md_job_cancel` auf eine laufende `md_simulation_run`/`md_simulation_step` schreibt `runtime/cancel/<id>.json`; der
  Dispatcher prüft das nur zwischen Chunks bzw. Schritten und endet `partial` (`cancelled`) mit exaktem Fortschritt.

## Start ohne Klick (seit 2026-10-07)

- `md-helper start-persistent` sucht **Plugins → Plug-in → Marvelous MCP Bridge** im *geschlossenen* Menü (AX-Baum,
  öffnet kein Menü) und löst ihn per `AXPress` aus. Live belegt (MD 2026.1.219): MD wird nicht aktiviert, kein Menü
  öffnet sich; `serving` nach ~2–3,5 s beim ersten Python-Start einer MD-Sitzung, danach ~60 ms.
- Der Eintrag ist ein Umschalter. Deshalb schreibt der Helper vorher `runtime/persistent-autostart.json`
  (MD-PID, 15 s gültig). `persistent_bridge.py` verbraucht diese Marke und behandelt den Druck nur als **Start**: eine
  laufende Bridge wird nie gestoppt. Fremde/abgelaufene Marken werden gelöscht und ignoriert.
- Der Broker startet automatisch, wenn die Bridge in der laufenden MD-Instanz noch nicht lief (neue MD-Sitzung,
  `process_gone`, `not_started`). Hat der Nutzer sie in derselben MD-Sitzung per Plug-in-Klick oder `md_bridge_stop`
  gestoppt, startet er sie **nicht** heimlich neu; dafür gibt es `md_bridge_start`. Gleichzeitige Starts drücken nur
  einmal; nach einem Druck ohne Heartbeat wartet der Autostart 60 s (`md_bridge_start` nicht).
- Vorbedingungen, sonst `BRIDGE_NOT_RUNNING` mit `details.autostart.code`: Bedienungshilfen (`ACCESSIBILITY_REQUIRED`),
  kein offener Dialog (`MODAL_BLOCKED`), Eintrag registriert (`PLUGIN_NOT_REGISTERED`), MD fertig gestartet – MD sperrt
  seine Menüs nach dem Start, live ~14 s (`MD_STARTING`, sofort wiederholbar).
- Abschalten: `config/local.json` `"persistent_autostart": false` oder `MD_PERSISTENT_AUTOSTART=0`.

### Einmalige Freigabe (macOS)

macOS prüft Bedienungshilfen beim *verantwortlichen* Prozess. Den Broker startet der MCP-Server, also Claude Desktops
bzw. Codex' `node` – dem gibt man bewusst keine Bedienungshilfen (gälte für jedes Node-Skript). Deshalb läuft der
Helper im App-Modus (`config/local.json`: `"helper_mode": "app"`) als eigene App **Marvelous MCP Helper**
(`build/MDHelper.app`):

1. Systemeinstellungen → Datenschutz & Sicherheit → **Bedienungshilfen** → „Marvelous MCP Helper“ einschalten
   (falls nicht gelistet: mit „+“ `build/MDHelper.app` hinzufügen). Für `md_view_capture` zusätzlich
   **Bildschirmaufnahme**.
2. Fertig – gilt für Claude und Codex, kein Neustart nötig.

Die App ist ad-hoc signiert; macOS bindet die Freigabe an genau diesen Build. `native/build.sh` baut sie deshalb nur
neu, wenn sich `native/MDHelper.swift` oder das Buildscript ändern (Stempel `Contents/Resources/source-sha256`). Nach
einer solchen Änderung die Freigabe erneut erteilen.

Manueller Start bleibt möglich: **Plugins → Plug-in → Marvelous MCP Bridge** (ein erneuter Klick stoppt).

## Verhalten des Brokers ohne laufende Bridge

| Zustand | Broker-Antwort (nichts wurde ausgeführt) |
| --- | --- |
| Bridge in dieser MD-Instanz noch nicht gestartet / MD neu gestartet | Autostart (siehe oben); nur wenn er scheitert `BRIDGE_NOT_RUNNING` mit `details.autostart` |
| In dieser MD-Sitzung per Klick oder `md_bridge_stop` gestoppt | `BRIDGE_NOT_RUNNING` mit Hinweis auf `md_bridge_start` |
| Menü, Modaldialog oder Fensterziehen offen (`paused`) | wartet bis 8 s, sonst `MD_UI_BLOCKED` |
| Heartbeat veraltet bei lebendem MD (lange MD-Operation, Script im Python Editor, Hänger) | wartet bis 8 s, sonst `MD_NOT_RESPONDING` |
| Bridge führt noch einen Befehl aus | `PERSISTENT_BRIDGE_BUSY` |
| MD beendet/abgestürzt, während ein Schritt lief | binnen ~1 s: ohne Dispatcher-Journal `HOST_EXITED` (nichts lief, wiederholbar), sonst `unknown` mit `HOST_EXITED` |

Jeweils mit derselben `operation_id` wiederholen. Der Request wird bei diesen Antworten aus der Inbox entfernt,
damit ein späterer Plug-in-Klick ihn nicht nachträglich ausführt.

**Kein sichtbares Menü-Automatisieren:** Der frühere Ersatzweg per Bedienungshilfen (Menü bzw. Python Editor pro
Befehl, mit geöffneten Menüs) bleibt aus. Er hinterließ zusammen mit der alten Pump-Schleife eine gefangene
Menüleiste (ESC wirkungslos). Der neue Start öffnet kein Menü. Die Einstellungen in `config/local.json` gelten für beide Clients. Umgebungsvariablen haben Vorrang.

`helper_dispatch` (`MD_HELPER_DISPATCH=1`) ist der alte Ersatzweg pro Befehl (Standard aus), `persistent_autostart`
(`MD_PERSISTENT_AUTOSTART`, Standard an) der Start ohne Klick. `md_bridge_status` zeigt unter `broker` die wirksamen
Werte. Der Broker startet sich nach einem Adapter-Update im Leerlauf selbst neu.

## Stoppen

- Denselben Plug-in-Eintrag erneut ausführen (Umschalter), `md_bridge_stop` (beides: kein Autostart mehr in dieser
  MD-Sitzung, `md_bridge_start` startet wieder), **oder**
- `touch runtime/persistent-bridge.stop` im Projektverzeichnis, **oder**
- MD beenden (beim Interpreter-Ende entfernt ein `atexit`-Hook den Timer).

## Grenzen und Hinweise

- Ein laufender nativer Befehl (z. B. lange Simulation) blockiert MDs Oberfläche bis zu seinem Ende; Simulationen
  lassen sich per `md_job_cancel` am nächsten Chunk beenden.
- Eigene Scripte im Python Editor sind erlaubt; während sie laufen, bedient die Bridge nichts.
- Die alte Qt-Pump-Schleife (`QCoreApplication::processEvents` per `ctypes`, live belegt am 2026-10-06 mit
  [`research/poc/qt_eventloop_probe.py`](../../research/poc/qt_eventloop_probe.py)) ist ersetzt: Ihr Start
  innerhalb einer Menüaktion war die Ursache der hängenden Menüleiste.
