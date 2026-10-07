# T-Shirt (Praxistest, 2026-10-06)

Vollständig per MCP gebautes T-Shirt auf dem FV2.1-Mannequin (MD 2026.1.149, macOS arm64), reproduzierbar mit

```sh
bin/node-runtime acceptance/run-flow.mjs acceptance/tshirt-recipe.json tshirt-run
```

(MD muss laufen; die Bridge startet der Broker selbst, Ersatz **Plugins → Plug-in → Marvelous MCP Bridge**; `${WORKSPACE}` wird
automatisch ersetzt, `${RUN}` durch das Präfix, sodass jeder Lauf eigene Dateien unter `artifacts/<Präfix>/` bekommt; Stoff/Avatar aus `artifacts/private-fixtures/`.)

| Schritt | Ergebnis (live) |
| --- | --- |
| Schnitt | Vorderteil (Halsausschnitt 90 mm tief), Rückenteil (20 mm), 2 Ärmel; Spline-Kurven für Hals, Armausschnitt, Armkugel |
| Längenabgleich | Schultern 102/102 mm, Seiten 430/430 mm, Ärmelnaht 201/201 mm, Armkugel 478,6 mm zu Armausschnitt 467,6 mm (2,3 % Mehrweite) |
| Nähte | 10 Nahtgruppen, Richtung (true, false) für gegen den Uhrzeigersinn angelegte Teile; keine Verdrehung |
| Platzierung | Body_Front/Back_Center_2, Arm_Outside_1_L/R, Curved |
| Simulation | 20 mm: 800 Schritte (6 s); 10 mm: 1.500 Schritte (17,6 s) |
| Details | Steppnähte an allen 4 Säumen, Brust-Print 120 × 120 mm, Stofffarbe/Rauheit |
| UV/Export | UV-Reset + Packing (0,004–0,996), ZPRJ-Master, OBJ (127.345 Dreiecke), FBX 7700, USD; kein Baking |
| QA | `md_quality_check` bestanden (keine nicht-mannigfaltigen Kanten, keine fehlenden UVs) |

**Nachprüfung MD 2026.1.219 (2026-10-06, Lauf `tshirt-219b`):** alle 44 Schritte erfolgreich, identisches Ergebnis
(OBJ 71.882 Vertices / 127.345 Dreiecke, UV 0,004–0,996, `md_quality_check` bestanden), Simulation 6,8 s / 17,5 s.

Grenzen: Knöpfe nur per Hand (API in diesem Build ohne Wirkung); Restbewegung ~5 mm nach 1.500 Schritten
(feinere Konvergenz bei Bedarf mit weiteren `md_simulation_run`-Läufen).

Weiterführend: [Härtetest Jacke](jacket.md) mit Kragen, Bündchen, Saumbund und per Teilnaht aufgesetzten Taschen.
