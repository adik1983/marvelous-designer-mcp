# MD-Grenzen geprüft – Marvelous Designer Personal 2026.1.219 (2026-10-07)

Prüfung der Aussage „Was MD selbst nicht kann“ mit statischer Binäranalyse (nur lesen, nichts gepatcht),
offizieller CLO/MD-Dokumentation und Live-Belegen. Quellen und Methode:
[Recherchenotiz](../../research/md-2026.1.219-api-limits-research.md),
[Slot-Tabelle](../../research/binary-slots-2026.1.219/README.md).

## Kernbefund

33 Python-Funktionen sind in MD 2026.1.219 **konstante Platzhalter**: Ihr nativer Slot gibt unabhängig von den
Argumenten `false`, `-1`, `[]` oder nichts zurück. Sie stehen in [`config/host.json`](../../config/host.json)
(`stubbed_api`). Der Dispatcher ruft sie nicht mehr auf, sondern meldet `host_api_stub` mit Alternative; die
Befehle `button.add`, `buttonhole.add` und `grading` werden nicht mehr als Tools angeboten und vom Broker mit
`HOST_API_UNAVAILABLE` abgelehnt (`unavailable_commands`). Nach jedem MD-Update neu prüfen.

## Die fünf Aussagen

| Aussage | Ergebnis | Begründung | Professioneller Weg |
| --- | --- | --- | --- |
| Einzelne Knöpfe nicht setzbar | **bestätigt** (nur die Einzel-API) | `AddButtonToPattern`/`AddButtonHoleToPattern` sind Platzhalter (immer `false`) | `md_button_pairs` (place/distribute, live belegt). Einzelner Kopf/einzelnes Loch über `ButtonHeadList`/`ButtonHoleList` im Pattern-JSON-Rundlauf **vor** Grafiken und Drapierung – Nachtrag: live belegt, siehe [Bericht](bridge-autostart-buttons-2026-10-07.md) |
| Grading auf Personal nicht verfügbar | **bestätigt, sogar weiter** | MD hat in keiner Edition Grading (keine UI, Bindungen sind Platzhalter); Grading gibt es nur in CLO | In CLO/CAD gradieren, je Größe ein MD-Projekt; Größen-Avatare per `avatar.manage import_avatar_measurement` |
| Reißverschlüsse nur per UI | **bestätigt** | `GenerateZippersFromObj` erzeugt nur Reißverschluss-*Teile* (`.zsl/.zpu/.zss/.zth/.zst`) aus OBJ; `SetZipper*` ändert nur vorhandene Stile; Pattern-JSON kennt keine Zipperliste | Vorlage mit in der UI angelegtem Reißverschluss (`.zpac`/`.zprj`) per `project.manage import_*` laden, dann per `md_zipper_style_set`/`md_zipper_part_register` anpassen |
| Soft Body beim FV2.1 per API nicht einschaltbar | **widerlegt** | `SetAvatarProperties` ignoriert `SoftBodySimulation`; der eigentliche Schalter ist `SetAvatarSoftBodyStiffness(i, v)` (v ≠ 0 an, 0 aus) – er verweigert still, solange „Divide Mesh“ aktiv ist. Im früheren Live-Test war Divide Mesh durch einen vorherigen Smooth-Test an | `avatar.manage soft_body_stiffness` schaltet jetzt korrekt; bei aktivem Divide Mesh klare Fehlermeldung bzw. mit `disable_divide_mesh: true` vorher `SetAvatarSmooth(i, 0)` – **live belegt** |
| API-Hilfslinien nicht nachzeichenbar | **Ursache widerlegt** | `TraceBaselineAsInternalShape` und `GetPatternBaselinePoints` sind Platzhalter – auch GUI-Hilfslinien lassen sich per API nicht nachzeichnen | Innenlinie direkt erzeugen: `md_internal_line_create` (Punkte/Versatz) oder `pattern.edit to_internal_line` auf die per API angelegte Hilfslinie |

### Live-Nachweise (2026-10-07, FV2.1-Mannequin, Szene `artifacts/live-2026-10-07/`, am 2026-10-07 entfernt)

| Auftrag | Ergebnis |
| --- | --- |
| `live-1007-softbody-on` | Divide Mesh aus → Soft Body **an**, Steifigkeit 8000 → 5000, per Rücklesen `verified` |
| `live-1007-smooth-while-soft` | Smooth bei aktivem Soft Body sauber abgelehnt (`precondition_failed`, nichts geändert) |
| `live-1007-softbody-off` | Soft Body aus |
| `live-1007-smooth-on` | Divide Mesh an (Stufe 2) |
| `live-1007-soft-blocked` | Soft Body bei aktivem Divide Mesh abgelehnt, Hinweis auf `disable_divide_mesh` |
| `live-1007-soft-with-flag` | mit `disable_divide_mesh: true`: Divide Mesh aus, Soft Body an, Steifigkeit 6000 |
| `live-1007-trace-stub2` | `TraceBaselineAsInternalShape` als Platzhalter abgelehnt, ohne Recovery-Speicherung und ohne nativen Aufruf |
| `live-1007-convert-trim-f2` / `-t` | `ConvertTrimsToButtons` auf einen importierten, nicht befestigten Trim: 0 Knöpfe bei beiden Flag-Werten – kein Einzelknopf-Weg |
| `md_button_add` | vom Broker mit `HOST_API_UNAVAILABLE` und Hinweis auf `md_button_pairs` abgelehnt |

Snapshots: `evidence/live/live-1007-*.json`, übernommen in
[`capabilities/execution-evidence.json`](../../capabilities/execution-evidence.json).

Weitere Platzhalter mit Folgen: `CutPatternAlongInternalShapes`, `MergeSewnPatterns`, `ActivateAllPatterns`,
`SetPatternPieceShirring*` (Kräuseln per API unmöglich), `Get/SetBasePath`, `Get/SetAssetShareRoot`,
`GetPatternOutlinePoints`/`GetPatternInternalShapePoints` (Ersatz: `GetPatternLineInfo`, Pattern-JSON).

## Automatischer Start der Bridge

Geprüft und verworfen, weil nicht professionell umsetzbar:

- MD führt beim Start **kein** Python aus; `pluginSettings.json` stellt nur Menüeinträge wieder her.
- Ein nativer Startup-Plug-in-Lader für `~/Documents/md/Plugins/libStartupPlugin1.0.0.dylib` existiert im Binary,
  hat aber keinen Aufrufer (toter Code); Library-/Event-Plug-ins sind in MD ausgebaut. Nicht dokumentiert.
- Headless-Modus (`-headless`) ist lizenzgebunden, beendet Python am Ende und ist keine GUI-Sitzung.

Ergebnis damals: ein Klick pro MD-Sitzung. **Nachtrag 2026-10-07 (später):** Der Broker drückt den registrierten
Eintrag jetzt selbst per `AXPress` im *geschlossenen* Menü (kein Menü öffnet sich, MD bleibt im Hintergrund), mit
Start-Marke gegen das Umschalten. Live in einer frisch gestarteten MD-Sitzung belegt; einmalig nötig ist die
Bedienungshilfen-Freigabe für „Marvelous MCP Helper“. Zusätzlich geprüft und verworfen: `.pth`/`sitecustomize` (MDs
Python startet erst beim ersten Plug-in-Aufruf, live: 0 → 4 geladene `lib-dynload`-Module erst nach dem Start).
[Einrichtung](../setup/persistent-bridge.md), [Bericht](bridge-autostart-buttons-2026-10-07.md).

## Menüblockade (ESC wirkungslos, Menüs nicht anklickbar)

Ursache: Die frühere Bridge lief als Endlosschleife **innerhalb** der Menüaktion. Startete sie, während das native
Menü noch im Tracking war (Accessibility-Klick des Helpers beim ersten Befehl einer Sitzung, teils auch beim
echten Klick), blieb die Menüleiste gefangen. Zusätzlich sperrt MD seine Menüs beim Start, bis das Hauptfenster
sichtbar ist – frühe Menü-Automation trifft dieses Fenster. Behebung:
[Dauerhafte Bridge](../setup/persistent-bridge.md) (Timer, kehrt sofort zurück, führt nur im Default-Run-Loop-Modus
aus) und kein Menüklick mehr ohne ausdrückliches Opt-in.
