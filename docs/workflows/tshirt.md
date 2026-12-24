# T-Shirt (Praxistest, 2026-10-06)

## Vorbereitung für T-Shirt und Jacke

Speichere dein aktuelles Projekt. Beide Rezepte öffnen ein leeres Projekt und legen Ergebnisse unter `artifacts/<lauf>/` ab. Verwende für jeden Lauf einen neuen Namen.

Kopiere aus deiner eigenen Marvelous-Designer-Installation diese beiden Dateien nach [`artifacts/private-fixtures/`](../../artifacts/private-fixtures/). Die [Herkunftsliste](../../artifacts/private-fixtures/provenance.json) enthält die Quellpfade der geprüften Version.

- `FV2.1_Mannequin.avt` ist der Avatar.
- `V2_Woven_Poplin_1.zfab` ist der Stoff.

Beide Originale bleiben lokal. Das leere Projekt und das UV-Prüfbild sind bereits enthalten. Öffne Marvelous Designer und richte die [Bridge](../setup/persistent-bridge.md) ein.

## T-Shirt erstellen

```sh
bin/node-runtime acceptance/run-flow.mjs acceptance/tshirt-recipe.json tshirt-run
```

Der erste Lauf erfolgte mit MD 2026.1.149 auf macOS arm64. Der Abschnitt unter der Tabelle dokumentiert den erneuten Lauf mit 2026.1.219.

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

Nach 1.500 Schritten blieben rund 5 mm Restbewegung. Für feinere Konvergenz weitere `md_simulation_run`-Läufe ausführen.

Weiterführend: [Härtetest Jacke](jacket.md) mit Kragen, Bündchen, sechs Knopfpaaren und aufgesetzten Taschen.
