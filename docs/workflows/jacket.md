# Jacke (Härtetest, 2026-10-06)

[![Schnitt der Jacke mit zehn Teilen und sechs Knopfpaaren](jacket-pattern.svg)](../../acceptance/jacket-recipe.json)

Das aktuelle [Rezept](../../acceptance/jacket-recipe.json) baut die ungefütterte Hemdjacke aus **Version 3** auf dem FV2.1-Mannequin. Die Tabelle weiter unten zeigt zunächst den ersten Versuch. Speichere dein Projekt und [bereite die lokalen Eingabedateien vor](tshirt.md), bevor du das Rezept startest.

```sh
bin/node-runtime acceptance/recipe-run.mjs acceptance/jacket-recipe.json jacket-run
```

(Das Rezept nutzt `${STEP:…}`-Platzhalter des serverseitigen Rezept-Runners; Version 1/2 liefen noch mit
`acceptance/run-flow.mjs`.)

Das Rezept erzeugt `scripts/make_jacket_recipe.py` auf Basis des T-Shirt-Schnitts (Armausschnitt, Armkugel und
Rückenausschnitt unverändert, daher sind die nativen Kurvenlängen schon belegt). Der Runner führt die MD-Befehle aus. Die separate Prüfung mit `md_quality_check` überspringt er.

| Schritt | Ergebnis (live, Lauf `jacket-219a`, 91/91 Schritte) |
| --- | --- |
| Schnitt | 11 Teile: Vorderteile L/R (CF geteilt, +80 mm, 15 mm Seitenausstellung), Rücken, lange Ärmel, Stehkragen, 2 Bündchen, Saumbund, 2 aufgesetzte Taschen |
| Kurvenlängen | MD-Splines = natürliche kubische Splines (Abweichung ≤ 0,003 %); vorhergesagter halber Halsausschnitt 140,32 mm, gemessen 140,322 mm |
| Nähte | 29 Nahtgruppen: Körper, Ärmel, Kragen auf 3 Ausschnittlinien, Bündchen und Saumbund als Ring, CF geschlossen |
| **Teilnähte** | **erstmals live:** je Tasche 3 Kanten an eine geschlossene Innenform des Vorderteils (`md_sewing_create_segment`, 7-Argument-Variante), Richtung (true, true), kein MD-Dialog, nicht verdreht |
| Innenformen | erste Innenform eines Teils hat native Kindnummer **2** (bestätigt) |
| Gerade Kanten mit Zwischenecken | Kragen- und Bundkante mit kollinearen Ecken: von MD angenommen, Längen exakt |
| Lagen | Taschen auf Lage 1 für die erste Simulation, danach Lage 0 |
| Simulation | 20 mm: 1.200 Schritte (12,6 s); 10 mm: 1.800 Schritte (30,8 s) |
| Details | Verstärkung Kragen/Bündchen/Bund, Steppnähte Bund + Taschenöffnungen, Farbe Oliv |
| UV/Export | UV-Reset + Packing (0,004–0,996), ZPRJ-Master, OBJ (66.074 Vertices / 119.235 Dreiecke), FBX, USD |
| QA | `md_quality_check` bestanden; 98 nicht-mannigfaltige Kanten = die genähten Taschenkanten (T-Verbindung Tasche/Vorderteil, je 49), keine fehlenden UVs |

## Version 2 (Lauf `jacket-v2a`, Rezept-Runner, 90/90 Schritte in 173 s)

Diagnose der diagonalen Rückenfalte aus v1: zu flache Schultern (T-Shirt-Block ≈ 11°) und zu hoch
startende Teile (Arrangement-Ebene 2). Lange, schwere Ärmel machten das sichtbar; Steppnaht/Verstärkung waren
nicht die Ursache (A/B-Test), die Nahtrichtungen stimmen (Punkt für Punkt geprüft).

| Änderung | Wert |
| --- | --- |
| Schulterneigung | 20° (Schulterpunkt 36 mm tiefer), Armlochpunkte proportional nachgeführt |
| Ärmelkugel | Höhe numerisch gelöst (natürlicher kubischer Spline = MD-Längenmodell): 84,5 mm, Mehrweite vorn 1,2 % / hinten 4,8 % |
| Arrangement | `Body_Front_3_L/R`, `Body_Back_Center_3` (Ebene 3 wie CLOs eigene Block-Zuordnung) |
| Endsimulation | bis Konvergenz: 4.660 Schritte, Restbewegung 0,1 mm |

Ergebnis: Rücken und Schultern ohne Zwangsfalten, Ärmel hängen sauber. `md_quality_check` mit Preset
`aaa_game_asset` bestanden (UV-Überlappung 0, Texeldichte-Spreizung 1,002, Nutzung 80 %); Blender-Import der
FBX in echter Größe 1,071 × 0,800 m (`md_target_import_check`).

Offen / Befunde:

- v1: nach der Feinsimulation ~10 mm Restbewegung und diagonale Rückenfalte — in v2 behoben (siehe oben).
- **Knöpfe/Knopflöcher auf 2026.1.219 erneut geprüft:** `AddButtonToPattern` und `AddButtonHoleToPattern` liefern
  `false`, auch auf flachen Teilen mit vorhandenen Stilen. Ersatz: `md_button_pairs` (Version 3).
- Die Pocket-Offsets (`arrangement.set` offset_z 80) werden gespeichert; ob sie die 3D-Startlage verschieben, ist
  nicht separat belegt (Lage 1 hält die Taschen ohnehin außen).

## Version 3 (Lauf `jacket-v3k`, 110/110 Schritte in 264 s)

Offene Front mit echter Knopfleiste. Stehkragen offen bis zur vorderen Mitte, kein Saumbund (Hüftlänge),
sechs Knopfpaare.

| Änderung | Wert |
| --- | --- |
| Knopfleiste | beide Vorderteile 20 mm über die vordere Mitte verlängert (Knöpfe und Löcher sitzen auf der Mitte); Damenschluss: Knöpfe links, Löcher rechts |
| Knopfpaare | 6 Paare, 112 mm Abstand, unterstes 70 mm über dem Saum (`md_button_pairs place`, Teile dafür „Flat“) |
| Nähvoraussetzung | Heftpunkt statt entfernbarer Naht: je eine 6-mm-Innenlinie auf Höhe des obersten Knopfes, miteinander vernäht (`md_sewing_create_segment` innen ↔ innen) |
| Startlage | rechtes Vorderteil 25 mm weiter außen (Offset 75), danach `md_arrangement_tools redrape`; Taschen Offset 80 |
| Schließen | erst offen drapieren, dann von oben zuknöpfen: Reichweite 60 → 120 → 200 → 400 mm mit je 400 Schritten, Lochseite dabei auf Lage 1 |
| Weite | Seitenausstellung 40 mm je Naht (15 mm spannte am untersten Knopf) |
| Exporte | OBJ, FBX (Unified-UV, ohne Maps), FBX mit Stoff-UVs (Basis- und Normal-Map), USD; Farbcodierung für die Endbilder aus |

Ergebnis: Leiste geschlossen, Knöpfe sichtbar, Taschen glatt, Rücken ohne Zwangsfalten. `md_quality_check`
(`aaa_game_asset`) bestanden: UV-Überlappung 0, Texeldichte-Spreizung 1,006, Nutzung 76 %, Stoff ohne
Slivers (Knopf-Meshes 1,8 % Slivers als Warnung). Blender-Import FBX/USD in echter Größe 1,073 × 0,749 m.

Befunde auf dem Weg (alle behoben bzw. im Code abgesichert):

- Ein entfernbarer Hilfsnaht-Weg (`md_sewing_remove`, Pattern-JSON-Rundlauf) erhält zwar Knöpfe und Paare,
  aber MD legt die Knopfköpfe beim Import als Objekte an, die den Index einiger APIs verschieben (Grafiken:
  „Pattern at index 0 is not a real pattern“). `md_sewing_remove` verweigert daher Dokumente mit Knöpfen.
- Nach einem Pattern-JSON-Import listet `GetInternalShapeInformation` keine Innenformen, neue starten bei
  Kindindex 3; gezählt wird jetzt über die Kinderliste der Input-Information.
- Zuknöpfen vor dem ersten Drapieren versteckt die Knopfköpfe unter der Lochseite; alles auf einmal zu
  schließen ließ die unteren Vorderteile kreuzen.
- `fasten` liefert 0 ohne Fehler, wenn die Seiten zu weit auseinander liegen (jetzt mit Grund `TOO_FAR`).

Animation (Lauf `anim-6`, Rezept und Modelle am 2026-10-07 entfernt): dieselbe Jacke auf dem drehenden Avatar
(25°, 30 Frames), Video 960 × 960 H.264, Alembic-Cache in Metern, in Blender in echter Größe geprüft.
