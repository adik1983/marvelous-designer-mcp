# Neue Kleidungs-Werkzeuge – Umsetzung und Prüfung (2026-10-07)

Auftrag: alle im [Deep-Audit §5](deep-audit-2026-10-07.md#5-offen--entscheidung-oder-eigener-auftrag)
vorgeschlagenen Werkzeuge zum Steuern und Modellieren von Kleidung umsetzen und releasefähig testen.
MD Personal 2026.1.219 (macOS arm64). Katalog: 109 Befehle, Registry 0 offene Symbole.

## Ergebnis je Punkt

| Punkt | Werkzeug | Stand |
| --- | --- | --- |
| Stoffphysik über `.jfab` | `md_fabric_physics_get`, `md_fabric_physics` (set/create) | umgesetzt, live belegt |
| Eigene Passform-/Dehnungskarte | `md_fit_map` (+ `fit.capture`) | umgesetzt, live belegt |
| Schnittkonstruktion aus Körpermaßen | `md_pattern_block` | umgesetzt, live belegt (5 Grundschnitte) |
| Abnäher und Falten | `md_pattern_dart`, `md_pattern_pleats`, `md_internal_line_fold` | umgesetzt, live belegt |
| Bildpunkt → Schnittteil | `md_pattern_pick` | umgesetzt, live belegt |
| Importoptionen, Morphing, OBJ als Kleidungsstück | `md_project_manage`, `md_import_mesh` | umgesetzt; Morphing ohne Wirkung → nicht angeboten |
| Knipse und Nahtzugaben | – | in MD nicht vorhanden (nur CLO) |
| Render-Materialien über `.jfab` | `md_fabric_physics` (`render`) | umgesetzt, live belegt |
| Pipeline-Exportoptionen | `md_export_obj`/`md_export_fbx` | umgesetzt (Teil-Export, Kamera, Innenlinien, Metadaten, Opacity, Diffuse) |
| Fortschritt und Abbruch aus dem Client | alle blockierenden Befehlstools | umgesetzt, live belegt |
| Tool-Liste ohne Neustart | `notifications/tools/list_changed` | umgesetzt, offline belegt |

## Funktionen

**Stoffphysik und Render-Material.** `md_fabric_physics_get` liest die 46 `mapPhysical`-Werte, benannte Größen
(Gewicht, Dicke, Dehnung/Biegung Schuss/Kette, Knicken, Reibung, Dämpfung) und das Render-Material.
`md_fabric_physics` setzt sie am bestehenden Stoff oder legt einen neuen an. `ReplaceFabric` nimmt nur `.zfab` an,
daher der Weg `.jfab` → temporärer Stoff → `ExportZFab` → `ReplaceFabric` → Temporärstoff löschen. CLO-SET-Stoffe
lehnt MD beim JSON-Export mit blockierendem Dialog ab; das Werkzeug erkennt sie vorher (`protected_fabric`).
Werte, die MD beim Laden neu berechnet (z. B. `fHK`), werden als `partial` mit Soll/Ist gemeldet.

**Fit-Map.** `md_fit_map` exportiert Kleidung und Avatar (Szene unverändert) und rechnet offline
(`qa/fit_map.py`, numpy): Hauptdehnungen je Dreieck gegen die 2D-Schnittform (UV-Insel × kalibrierter Maßstab,
Abweichung der Maßstäbe 0,0009 %), vorzeichenbehafteter Körperabstand, Hotspots mit Körperregion, optionale Gates,
zwei Heatmaps inline. Jedes Teil wird aufrecht gezeichnet (Richtung, in der das drapierte Teil ansteigt, nach oben),
weil MDs UV-Packung Inseln beliebig dreht (live: Jacke aufrecht, Rock kopfüber). Standard `tight_mm` = 6, da MD den
Stoff am FV2.1 nie näher als ≈ 4,4 mm hält. Laufzeit Jacke 2,3 s (Analyse) / 3,3 s (Tool).

**Schnittkonstruktion.** `md_pattern_block` erzeugt aus Maßen T-Shirt, taillierten Oberteil-Grundschnitt,
Bleistiftrock, A-Linien-Rock oder Hose (vereinfachte Aldrich/Armstrong-Blöcke) einen geprüften Bauplan: Konturen
mit Abnähern, benannte Linien, Nähte mit Index und Richtung, Anordnungspunkte, Stoff, Grobdrapierung.
`measure_avatar` misst den Szenen-Avatar (`qa/avatar_measure.py`: 24 Maße mit Konfidenz; `across_back` bleibt
begründet leer). `start=true` startet den Plan als Rezept. `options.scene_setup=false` baut in die aktuelle Szene.

**Abnäher, Falten, Faltwinkel.** Über den Pattern-JSON-Rundlauf (MD hat dafür keine API): `pattern.dart` teilt eine
gerade, ungenähte Außenlinie und näht die Schenkel; `pattern.pleats` setzt Faltlinien (Messer-, Kellerfalte, frei);
`internal_line.fold` ändert Winkel/Stärke vorhandener Innenlinien.

**Bildpunkt → Schnittteil.** `md_pattern_pick` fragt `GetPatternIndexFrom3DView/2DView` punktweise oder als Raster
ab (Koordinaten sind die der Live-Ansicht, nicht mm).

**Importe.** `import_zprj` mit Szenenoptionen und `translation_native` (mm); `import_alembic` mit Einheit, Maßstab,
Startposition; `md_import_mesh` mit `object_type: "garment"` lädt ein OBJ als Kleidungsstück und zeichnet je
UV-Insel ein Schnittteil nach (`ImportObjectType 2` + `bTrace2DPatternsUVMap`, live ermittelt, in der CLO-Doku ohne
Werte: [Option & Type](https://developer.marvelousdesigner.com/optiontype.html)).

**Export.** `patterns` (Teil-Export, im Adapter aus dem OBJ geschnitten, da `patternList` wirkungslos ist),
`include_camera` (FBX), `include_inner_shapes`, `metadata`, `opacity_map`, `diffuse_color_combined`. Colorways in
einer Datei, Licht, Translation, Avatar-UV hatten im A/B-Export keine Wirkung und werden nicht angeboten.

**Fortschritt, Abbruch, Tool-Liste.** Blockierende Befehlstools melden `notifications/progress`, wenn der Client
ein `progressToken` sendet (Schritt n/m; bei `md_simulation_run`/`md_simulation_step` die echten
Simulationsschritte). Ein Client-Abbruch (`notifications/cancelled`) bricht den Job wie `md_job_cancel` ab, auch wenn
er vor der Annahme eintrifft. Ändert sich `bridge/commands.json`, registriert der Server die Tools neu und sendet
ein (gebündeltes) `tools/list_changed`; eine unlesbare Datei lässt die bisherigen Tools stehen.

## Live gefundene und behobene Fehler

1. **Pattern-JSON-Import ersetzt die Stoffliste.** Jeder Rundlauf (Abnäher, Falten, Knopf-/Naht-Edits) ersetzte die
   Stoffe durch „FABRIC 1“ plus untexturierte Kopien mit Standardphysik; der Originalstoff war weg (Rock weiß,
   Drapierung mit falscher Physik). Jetzt: vor dem Import jeder Stoff als `.zfab`, danach die Kopien per
   `ReplaceFabric` in place zurückersetzt, Import-Stoffe entfernt. Mit Knöpfen (Indexverschiebung) bleibt der
   ungenutzte „FABRIC 1“ stehen und wird gemeldet.
2. **Abnäher verschob alle Nähte.** MD platziert Nähte über `LengthParam` (Anteil am Gesamtumfang); der längere Umfang
   schob die Seitennähte auf Taille und Abnäherschenkel (p95-Dehnung 3 % → 21 %, auch am unveränderten Rückenteil).
   Jetzt werden alle Nahtpositionen des Teils umgerechnet und nach dem Import gegen MD zurückgelesen.
3. **Base-Line-Kopien bei Kurven nie erkannt.** MD exportiert die Kopie mit geglätteten Kurven (60 statt 5 Punkte);
   der punktgenaue Vergleich fand sie nie, jeder Rundlauf fügte eine Kontur hinzu. Jetzt Erkennung über Eckpunkte,
   vor der Bearbeitung; die Rückprüfung zählt alle geschlossenen Konturen.
4. **`translation_native` bei `import_zprj` brach ab:** der Einheiten-Getter ist in MDs Python-Bindung nicht
   konvertierbar. Jetzt gemeldet statt gelesen; Wirkung live: x 300 → +300 mm.
5. **CLO-SET-Stoff öffnete beim JSON-Export einen blockierenden Dialog**, `ExportSnapshot3D` ebenso
   („Snapshot is only available when the 3D window is displayed“): Stoffschutz wird vorher erkannt,
   Snapshot-Methode entfernt (`ExportThumbnail3D` bleibt).

## Nicht möglich oder nicht angeboten

- **Knipse und Nahtzugaben:** MD hat die 2D-CAD-Funktionen Knips/Nahtzugabe nicht (nur CLO;
  [MD-Support](https://support.marvelousdesigner.com/hc/ja/community/posts/48273020314521/comments/48273005015449)).
  Das Pattern-JSON führt `NotchList`/`OuterSeamAllowanceList` nur leer; die Werkzeuge erhalten ihre Anzahl.
- **Alembic-Morphing:** `morphingFrameCount` 0 vs. 30, mit und ohne Avatar: identische Zeitleiste 1–30 →
  in `config/host.json` als wirkungslos geführt, vom Broker mit `HOST_API_UNAVAILABLE` abgelehnt.
- **OBJ als Kleidungsstück** nur für OBJ geprüft (FBX nicht); MD liefert `False`, obwohl der Import gelingt; die Teile
  sind ungenäht und heißen `Pattern_<id>`.
- **Dialog-Fingerprints:** der Swift-Helper liest den Text von Qt-Hinweisdialogen nicht; verschiedene Hinweise haben
  daher denselben Fingerprint (Antwort per Escape/OK unverändert sicher).

## Prüfungen

- **Offline (Node dreimal, Python zweimal in Folge grün):** Node 106/106 (neu: Fortschritt, Abbruch vor/nach Annahme, `list_changed` mit Server-Kopie,
  `md_fit_map`/`md_pattern_block` gegen Mock-Broker), Python 662/662 (neu u. a. Fit-Map 14, Avatarmaße 10,
  Grundschnitte 26, Abnäher/Falten, Stoffphysik 7, OBJ-Teilexport, Garment-Import, Regressionen zu 1.–4.),
  `tsc`, `build_manifest --check`, `generate_contracts --check`, Registry 0 offen, Bridge-Dateien Python-3.9-Grammatik.
- **Broker:** startet sich nach Änderungen an `config/host.json` im Leerlauf neu (live: PID-Wechsel nach 5 s).
- **Live (MD 2026.1.219):**
  - Bleistiftrock aus gemessenen FV2.1-Maßen gebaut und drapiert in 18 s.
  - Zwei Vorderabnäher: Nähte korrekt (`md_sewing_check` ohne Fehler), Originalstoff samt Textur zurück,
    p95-Dehnung vorn 2,9 % / hinten 3,6 %.
  - A-Linien-Rock mit drei Messerfalten und geänderter Faltstärke, 1500 Schritte stabil.
  - Fit-Map auf Jacke, Rock, T-Shirt; T-Shirt-Schnittblock aus Avatarmaßen besteht alle Prüfungen.
  - Drapierter Rock als OBJ zurückimportiert: Flächen +0,7 % / +1,9 %, 3D-Form erhalten.
  - ZPRJ-Zusammenführung mit Versatz. Fortschritt: 7 Meldungen bei 600 Schritten. Client-Abbruch: Job
    `cancelled` nach 160 Schritten, Writer frei.
  - Jacke mit Knöpfen über JSON-Edit: Stoff erhalten.
  - Rohdaten der Läufe (`artifacts/live-1007/`) nach Auswertung am 2026-10-07 entfernt.
- **Nicht live:** `tools/list_changed` in Claude Code/Codex (der laufende Client nutzt noch den alten Server;
  offline mit dem offiziellen SDK-Client belegt).

## Hinweise für den Betrieb

- Nach diesem Update Claude Desktop/Codex **einmal** neu starten (neue Tools); spätere Katalogänderungen kommen per
  `list_changed`, sofern der Client es unterstützt (sonst Hinweis im Ergebnis).
- Studioqualität und visuelle Passform bleiben Nutzerabnahme; die Karten und Pläne sind geometrische Nachweise.
