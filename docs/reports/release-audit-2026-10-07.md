# Release-Audit (2026-10-07)

Ziel: Veröffentlichung und Inbetriebnahme heute – Zuverlässigkeit und Funktionssicherheit der gesamten Toolpalette.
MD Personal 2026.1.219 (macOS arm64), 109 Befehle, 128 Tools, 4 Resources, 2 Prompts.

## Vorgehen

- **Offline, zwei Subagenten:** Code-Review der zuletzt geänderten Teile (Server, Broker, Pattern-JSON-Rundlauf,
  Konstruktion, Fit-Map, Grundschnitte) und statisches Audit aller Tools (Handler, Annotationen, Schemas,
  Beschreibungen, Instructions, Resources).
- **Live in MD (selbst):**
  - Kaltstart nach Mac-Neustart.
  - Neues Release-Rezept `acceptance/release-sweep-recipe.json` über alle bisher nicht abgedeckten Befehle.
  - Alle bestehenden Abnahme-Rezepte als Regression.
  - Durchlauf aller 22 Server-Tools.
  - Zwei Clients parallel.
  - Nachprüfung jeder Korrektur.

## Ergebnis

- **Toolpalette live:** Jedes der 128 Tools wurde heute live aufgerufen und lieferte sein Soll-Ergebnis.
  - Release-Sweep: 49/49 Schritte in 14 s.
  - Jacke komplett: 110/110 Schritte in 208 s.
  - Regressionsrezepte: grün bis auf beabsichtigte Ablehnungsproben mit klarer Meldung.
- **Server-Tools:** Bridge-Stopp/-Start, Job-/Rezept-Lebenszyklus, Dialog-Antwort ohne Dialog (`DIALOG_CHANGED`) und
  ausgeblendete Aktionen (`HOST_API_UNAVAILABLE` bzw. Schemaablehnung) verhalten sich korrekt.
- **Kaltstart:** MD frisch gestartet, die Bridge startet beim ersten Befehl ohne Klick in rund 5 s.
- **Zwei Clients gleichzeitig:** 24/24 Lesezugriffe während einer Simulation erfolgreich. Sie warten, solange MD
  simuliert (ein Hauptthread); sonst Median 25 ms.
- **Registry:** 105 von 109 Befehlen mit Live-Beleg (vorher 98). Ohne Beleg:
  - `button.add`, `buttonhole.add`, `grading`: in MD wirkungslos, deshalb ausgeblendet;
  - `zipper.style.set`: braucht einen in der MD-Oberfläche gezeichneten Reißverschluss.
- **Tests (zweimal in Folge grün):** Node 108/108, Python 666/666; `tsc`, `build_manifest --check`, `generate_contracts --check`,
  `update_execution_evidence --check`, Registry 0 offene Symbole.

## Behobene Fehler

1. **Stoffzuordnung nach dem Pattern-JSON-Import** (Review, im Fake reproduziert):
   - Problem: Lag ein Teil auf einem Originalstoff namens „FABRIC 1“, bekam der gleichnamige, ungenutzte
     Import-Standardstoff das Original. Das Teil blieb auf der untexturierten Kopie mit Standardphysik.
   - Fix: Die Wiederherstellung ordnet jetzt über die Stoffzuweisung der Teile vor und nach dem Import zu. Ohne
     verlässliche Indizes (importierte Knöpfe) fällt sie auf Namen zurück und überspringt dabei den Standardstoff.
   - Live: Ein angepasster „FABRIC 1“ mit 420 g/m² bleibt nach einem Abnäher erhalten.
2. **`fabric.physics create` mit ungültigem `look_from_fabric_index`:**
   - Problem: Der Index wurde erst nach `AddFabric` geprüft. Der Job wurde `unknown`, der Writer blockiert, ein
     verwaister Stoff blieb liegen.
   - Fix: Prüfung jetzt vor der Mutation; live sauber `failed`, Writer frei.
3. **`uv.place` meldete fälschlich eine falsche Kachel:**
   - Ursache: MD rundet die Bounding-Box-Ecke ab (y = −0,00003 → Kachel −1).
   - Fix: An Kachelrändern entscheidet jetzt die Kachel der Bounding-Box-Mitte. `md_uv_get` zeigt sie als
     `center_tile`.
4. **Falscher UV-Hinweis:**
   - MD legt die UV-Daten eines Teils beim Speichern an, nicht beim Simulieren. Live: nach 1, 6 und 10 Schritten
     keine Daten, nach `md_checkpoint_create` vorhanden.
   - Hinweis und Beschreibung sind korrigiert.
5. **Relative Pfade** (`artifacts/…`) für `path`/`recovery_path` wurden mit „Paths must be absolute“ abgelehnt.
   Jetzt bedeuten sie den Workspace; `..` und Ziele außerhalb von `artifacts/` bleiben gesperrt.
6. **Rezepte mit geschlossenem MD** meldeten nur `RECIPE_GUARD`. Jetzt erscheint die Ursache, z. B.
   `BRIDGE_NOT_RUNNING`.
7. **`md_pattern_block` zweimal mit demselben Präfix:** Das gestartete Rezept scheiterte an vorhandenen
   Recovery-Dateien. Jeder weitere Lauf bekommt jetzt einen eigenen Ordner (`-run2`, …).
8. **Fit-Map-Robustheit:**
   - Ein Hotspot aus flach drapierten Dreiecken (NaN-Schwerpunkt) beendete die Analyse ohne JSON.
   - Fehler bei der Avatarvermessung brachen die Karte ab; jetzt sind nur die Körperregionen nicht verfügbar.
   - Sehr lange, schmale Teile erzeugten riesige Bilder; die Höhe ist jetzt auf 4000 px begrenzt.
   - Python-Abstürze erscheinen mit stderr statt als „printed no JSON object“.
9. **Fortschritt:** Ein vor dem Start eingegangener Abbruch wird sofort weitergegeben. Tools mit mehreren Befehlen
   senden durchgehend steigenden Fortschritt.
10. **Broker:** startet nach Änderungen an `config/host.json` neu (live: neuer Prozess nach 5 s).

## Palette bereinigt

- **Annotationen:**
  - `destructiveHint` jetzt auch bei `md_pattern_dart`, `md_pattern_pleats`, `md_internal_line_fold` (Rundlauf
    ersetzt die Szene) sowie `md_fabric_physics`, `md_pattern_files`, `md_arrangement_tools`, `md_button_pairs`.
  - `openWorldHint:false` bei allen lokalen Lese-Tools; `md_fit_map` als lesend markiert.
- **Nicht mehr angeboten** (belegt wirkungslos; der Broker lehnt sie mit Begründung ab):
  - `render.settings` `set_render`/`set_image_video`;
  - `render.image` `custom_view_render`/`zcmr_render`/`turntable_video`;
  - `view.display` `crop_background` (meldete Erfolg ohne Wirkung) und `render_viewpoint`;
  - `library.manage` `rename_item`/`delete_item` (live immer `False`; Tab-Umbenennen/-Löschen funktioniert);
  - Grading-Felder von `avatar.inspect`, `other_pattern_index` von `pattern.edit`.
- **Beschreibungen:**
  - keine Hinweise mehr auf ausgeblendete Aktionen;
  - Überschreibregeln bei Exporten korrigiert;
  - eigene Texte für `md_document_save`/`md_checkpoint_create` und `md_document_open`/`md_checkpoint_restore`;
  - präzisere `md_sewing_create` und `md_quality_check`;
  - `md_command_apply` als Ausweichweg markiert.
- **Server-Instructions:** Pfade (absolut oder workspace-relativ), Millimeter, Vorrang der eigenen Tools,
  Dialog-Vorgehen, Verweis auf den Workflow-Prompt.
- **Resource und Workflow-Prompt:**
  - `marvelous://plan` (veralteter Umsetzungsplan) ersetzt durch `marvelous://workflow`.
  - Im Workflow-Prompt korrigiert: Einzelknöpfe, Kräuseln, Ausrichtungseinheit.
- **Abnahme-Rezepte:** auf den aktuellen Katalog gebracht (ausgeblendetes `grading`, Fixture mit einem Stoff,
  `.sst`-Endung; `coverage-ext-a1b` ist jetzt eigenständig).

## Bekannt, nicht behoben

- **`md_view_capture`** braucht die macOS-Freigabe „Bildschirmaufnahme“ für den Helper; auf diesem Mac fehlt sie.
  `md_view_capture3d` funktioniert ohne Freigabe.
- **Codex:** Freie Objektfelder (`profile`, `options`, Rezept-`args`) haben keinen festen Typ. Ob Codex Zahlen darin
  als Text sendet, ist ungeprüft (kein Codex-Lauf im Audit).
- **Größe der Tool-Liste:** rund 317 KB. Claude Code und Codex laden Tools verzögert. Eine Verkleinerung (Guards bei
  Lese-Tools, Pflichtfelder je Aktion als Schemaregel) ist möglich, aber kein Release-Hindernis.
- **Rest-Robustheit:** Ein Alembic-Import, der einen gleichnamigen Avatar ersetzt, wird als `partial` gemeldet,
  weil sich die Zählung nicht ändert. Weitere Kleinigkeiten aus dem Review (Staging-Ordner mit Suffix,
  Topstitch-Spannen über die Umrissnaht) sind ohne Auswirkung auf die Abnahme.
