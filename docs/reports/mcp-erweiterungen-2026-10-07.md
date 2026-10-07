# MCP-Erweiterungen: Ansicht, Nahtprüfung, Schnittbild, Pattern-JSON, Dialoge – MD 2026.1.219 (2026-10-07)

Auftrag: die fünf empfohlenen Erweiterungen aus [Bericht §3](bridge-autostart-buttons-2026-10-07.md#3-erweiterungsmöglichkeiten-recherche)
umsetzen, mit zwei Subagenten (A: Ansicht/Nahtprüfung/Schnittbild, B: Pattern-JSON/Dialoge). Katalog jetzt
**102 Commands / 119 MCP-Tools**; 98 von 102 Commands mit Live-Beleg (ohne Beleg weiterhin `button.add`,
`buttonhole.add`, `zipper.style.set`, `grading`, siehe [README](../../README.md)).

## Neue Tools

| Tool | Art | Zweck |
| --- | --- | --- |
| `md_view_refresh` (`view.refresh`) | lesend | `Refresh3DWindow` und/oder `UpdatePropertyWindow`, danach Szenenvergleich |
| `md_sewing_check` (`sewing.check`) | lesend | verdrehte Nähte, Längenabweichung, offene Kanten, Teile ohne Naht, doppelt belegte Kanten, Datenfehler |
| `md_pattern_diagram` (`pattern.diagram`) | lesend, schreibt SVG+PNG unter `artifacts/` | 2D-Schnittbild mit Linienindizes, Nahtgruppen `S<i>`, Richtungspfeilen und Befunden; PNG inline |
| `md_pattern_json_edit` (`pattern.json.edit`) | mutierend | einzelne Knöpfe/Knopflöcher setzen, verschieben, entfernen; Faltwinkel/-stärke einer Naht |
| `md_ui_dialog_answer` | UI | offenen MD-Dialog per Fingerprint beantworten; `md_ui_inspect` liefert dafür Texte, Buttons, Fingerprint |

Code: `bridge/ext/pattern_review.py`, `bridge/ext/pattern_json_edit.py` (+ `.commands.json`), gemeinsamer
Pattern-JSON-Rundlauf `Dispatcher.pattern_json_roundtrip` in `bridge/dispatcher.py` (jetzt auch von
`sewing.remove` genutzt), `src/dialog.ts` (Entscheidungslogik), `src/broker.ts`, `src/server.ts`,
`native/MDHelper.swift` (Helper 0.3.0).

## Entscheidungen und Befunde

**Ansicht aktualisieren.** In 219 aktualisiert keine gebundene Funktion das 2D-Fenster (statische Analyse von
`libCloScene`); `Refresh3DWindow` erreicht nur die 3D-Ansicht. Deshalb kein automatisches Auffrischen nach
Mutationen: Der Befund mit dem unsichtbaren Knopf betraf das 2D-Fenster, eine veraltete 3D-Ansicht nach Bridge-
Mutationen ist nicht beobachtet, und `view.capture3d` frischt bereits auf. Belege für Knöpfe weiter über Zähler oder
`md_view_capture3d`.

**Nahtprüfung.** Datenquelle ist ein Pattern-JSON-Export in eine Staging-Datei (MD hat keinen Getter für die Linien
einer Naht); Linienindizes und Längen kommen nativ (`GetPatternLineInfo`, `GetPatternInputInformation`) und werden
gegengeprüft. Verdreht heißt: Die Innenflächen beider Teile liegen entlang der zugeordneten Richtung auf derselben
Seite – unabhängig von der Punktreihenfolge. Gegenprobe: alle 27 Nähte aus T-Shirt- und Jackenrezept konsistent.
Die Prüfung beweist keine Drapierung oder Passform (`does_not_prove` im Ergebnis).

**Neuer MD-Befund:** Der erste Pattern-JSON-Export nach dem Laden eines Projekts schreibt alle Teil-UUIDs um
(Geometrie/Nähte bleiben). `sewing.check` meldet das als `side_effects` und liest den Zustand neu. Weitere Befunde:
`LengthParam` ist ein Bruchteil der Gesamtkontur, `Direction false` vertauscht Start/Ende, Innenlinien-Kindindizes
ändern sich nach dem Neuladen, `GetPatternLineInfo` ignoriert Kurven bei `mid`/Bounding Box.

**Schnittbild.** Eigene kleine Rasterung in reinem Python in der Bridge (Kantenglättung, Strichschrift, PNG über
`zlib`), SVG und PNG aus derselben Zeichenliste, 0,1–0,2 s. Kein `qlmanage`: externer Prozess aus MDs Hauptthread,
QuickLook-abhängig, offline nicht testbar. Grenzen: im PNG nur Großbuchstaben, sehr dichte Ecken überlappen teils.

**Pattern-JSON bearbeiten.** Prüfung vor dem Import (Teil/Naht eindeutig, mm, Position mindestens 1 mm innerhalb der
Kontur, keine zusammenfallenden Knöpfe, keine fremden Strukturen, keine gewendeten Nähte, keine Szenen mit
Grafikstilen – der Import verwirft sie live), Recovery-ZPRJ, Import, Readback per erneutem Export und
`GetButtonPairInfoAsJson`.

- **Konturverdopplung behoben (Ursache):** Der Import erzeugt die Basislinie jedes Teils immer selbst neu und übernahm
  zusätzlich die exportierte Kopie (`ShapeType 2`). Konturgleiche, nicht referenzierte Kopien werden vor dem Import
  entfernt – in `pattern.json.edit` und `sewing.remove`; bereits verdoppelte Szenen werden dabei geheilt.
  `pattern.json.import` importiert unverändert und meldet solche Kopien nur.
- **Indexverschiebung durch importierte Knopfköpfe (MD, nicht behebbar):** Köpfe belegen die ersten Indizes in MDs
  trim-inklusivem Teileindex (Kollisionsdicke an Index 0 liest den Kopf; Grafik auf Teil 1 meldet „not a real
  pattern“; Speichern/Neuöffnen ändert nichts). Löcher und nativ gesetzte Paare verschieben nichts. Das Kommando
  verlangt bei Köpfen `accept_button_index_shift: true`, stellt die Physik dann nicht wieder her und meldet
  `trim_index_shift`. Für Knopfpaare bleibt `md_button_pairs` der bessere Weg.
- **Knipse und Nahtzugaben:** bleiben beim Rundlauf erhalten und werden gezählt, sind aber **nicht editierbar** –
  kein vorliegender MD-Export enthält Einträge, aus denen sich die Struktur belegen ließe; nichts erfunden.

**Dialoge beantworten.** Fingerprint = SHA-256 über MD-PID, Dialogkopf, Texte und Button-Titel; beim Prüfen im
Broker und beim Drücken im Helper frisch berechnet. Ohne `confirm` nur Cancel und das einzige OK/Close eines reinen
Hinweisdialogs; alles andere braucht `confirm: true`, weil MD irreversible Buttons nicht kennzeichnet. Escape gilt
nur als sicher, wenn es auf Cancel oder einen Hinweis trifft (bei Ja/Nein-Fragen bedeutet Escape „Nein“). Dialoge
mit Passwortfeld werden nie beantwortet; nur die gebundene MD-App. Jeder Versuch steht in
`runtime/ui-dialog-journal.jsonl`. Grenze: Bei Dateidialogen gehören die sichtbaren Seitenleisten-/Ordnertexte zum
Fingerprint – wer nach der Inspektion navigiert, bekommt `DIALOG_CHANGED` (sichere Seite).

## Prüfungen

- Offline am Gesamtstand (Hauptagent): `python -m unittest discover -s tests -p 'test_*.py'` **587/587**,
  `bin/node-runtime --test tests/*.mjs` **89/89**, `scripts/build_manifest.py --check`, `generate_registry.py`
  (stabil), `generate_contracts.py --check` und `tsc` grün. Neue Tests: `tests/test_ext_pattern_review.py` (28),
  `tests/test_ext_pattern_json_edit.py` (16), `tests/dialog.mjs` (5). Gegenproben: umgedrehte Verdrehungsregel → 8
  Fehlschläge; ohne Basislinien-Fix → 7 Fehlschläge.
- Live (MD 2026.1.219), Evidence unter `evidence/live/a-review-*-final.json` und `evidence/live/live-1007-b-*.json`:
  - `a-review-check-final`: Testszene mit verdrehter Naht, +27,07 mm Längenabweichung, doppelt belegter Kante,
    Teil ohne Naht, Innenliniennaht – alles erkannt, `verified`.
  - `a-review-check-jacket-final`: Jacke, 0 Fehler, 4 Warnungen (Ärmelkugel-Mehrweite), Fixture-Hash unverändert.
  - Schnittbilder `a-review-diagram-final` (+ Jacke, Jackenvorderteile): `artifacts/live-2026-10-07/a-review/`
    (am 2026-10-07 entfernt; Szene- und Jacken-Export neu erzeugt unter `tests/fixtures/pattern-review/`).
  - `b1007-f-edit1`/`-edit2`/`b1007-e-holefold`: Kopf, Loch, Verschieben 45°, Entfernen, Falte 120/8 und 90/10 –
    `verified`; `b1007-e-unsew`: `sewing.remove` mit Basislinien 1/1 `verified`.
  - Dialog (Hauptagent, nach erneuter Bedienungshilfen-Freigabe): echter „Open File“-Dialog –
    veralteter Fingerprint → `DIALOG_CHANGED`, deaktiviertes „Open“ → `BUTTON_DISABLED`, „New Folder“ ohne
    `confirm` → `CONFIRMATION_REQUIRED` (nichts gedrückt, Dialog weiter offen), `escape` → Cancel gedrückt,
    `dialog_gone: true`, danach keine Dialoge, `md_state_get` erfolgreich; Journal mit fünf Einträgen.
    [Beleg](dialog-answer-live-2026-10-07.json).

## Nicht belegt / offen

- Sichtbare Wirkung von `md_view_refresh`: `md_view_capture` braucht die Bildschirmaufnahme-Freigabe
  (`SCREEN_CAPTURE_REQUIRED`); belegt ist nur fehlerfreie Rückkehr ohne Szenenänderung.
- Knipse/Nahtzugaben bearbeiten: braucht einen MD-Export mit Einträgen (in MD per GUI auf einem Testteil einen
  Knips und eine Nahtzugabe setzen, exportieren, Operationen ergänzen).
- Indexverschiebung durch importierte Knopfköpfe in Grafik-Werkzeugen und `md_pattern_physics_set`: braucht eine
  eigene Index-Zuordnung.
- Nicht geprüft: sichtbare Drehung per `fAngle`, Wirkung der Falte auf die Drapierung, Nahtgruppen mit mehreren
  Paaren (M:N), Bedeutung von `bIsTurned`, JSON in anderen Einheiten als mm, Kurvenkonturen bei der
  Positionsprüfung (konservativ über Kontrollpunkte, 2 % Toleranz).
- `artifacts/live-2026-10-07/a-review/recovery-jacket-before-*.zprj`: vier unveränderte Recovery-Kopien der Jacke
  (je ca. 6 MB), am 2026-10-07 gelöscht.

## Ablauf und Vorfälle

- **Helper neu gebaut** (`sh native/build.sh`, einmal, 03:41): Die Bedienungshilfen-Freigabe für
  „Marvelous MCP Helper“ musste neu erteilt werden; seit der Freigabe laufen Bridge-Autostart und `md_ui_inspect`
  über den App-Modus.
- **Sperrverletzung:** Subagent A führte um 03:20 durch einen Skriptfehler (fehlgeschlagenes `mkdir` ohne Abbruch)
  eine Live-Sequenz aus, während B die Live-Sperre hielt; vier `A_*`-Teile landeten in Bs Szene. B sicherte die Szene
  (`b-json-dialog/recovery-a-scene-0320.zprj`) und wiederholte alle Belege in einer frischen Szene; Ergebnisse vor
  der Bereinigung sind nicht als Evidence eingetragen. Die Sperrprüfung bricht jetzt ab.
- **Tastatur des Macs blockiert (nicht durch das MCP):** Aktive Tastatur-Event-Taps von Xcode „DeviceHub“ und
  „Codex Computer Use“ hielten Tastenereignisse bis rund eine Minute fest; der MD-Helper setzt keine Event-Taps. Nach
  Eingriff des Nutzers funktionierte die Tastatur wieder.
