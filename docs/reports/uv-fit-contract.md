# Enger relativer UV-Fit: Quellen und Grenzen

Stand 2026-10-06. Der Hauptchat hat einen einzigen Adapter für `utility_api.FitAllUV` freigegeben. Der Subagent führt keine MD-/Brokeraufrufe aus. Der Catalogeintrag liegt separat in `native/uv-fit-command.json`; seine Integration übernimmt der Hauptchat nach Koordination mit dem Exportadapter.

## Primärbeleg

Die [Hersteller-API-Liste](https://developer.marvelousdesigner.com/list.html#utility-api) dokumentiert `FitAllUV(int x, int y, bool relative, float margin) -> None`; die lokale eingebettete Runtime bestätigt diese Argumenttypen und Reihenfolge. Die Funktion richtet Pattern-UVs an angegebenen Koordinaten aus. `true` bezeichnet relative Randwerte. Die [UV-Editor-Hilfe](https://support.marvelousdesigner.com/hc/en-us/articles/47358235084313-UV-EDITOR-MODE-Edit-UV-location) beschreibt die UI-Option als Anteil der Einheitskachel und eine Obergrenze 0,4. Eine numerisch identische Umsetzung des UI-Werts in der eingebetteten API war damit nicht belegt; der echte Befund widerspricht dieser früheren Annahme. Absolute Längen werden nicht exponiert.

Der geschlossene Vorschlag und implementierte Einzelzweig lautet:

```json
{"kind":"uv.fit_all","margin_fraction":0.01}
```

Ziel `(0,0)` und `is_relative=True` sind fest. `margin_fraction` ist endlich, **0 bis 0,4**, Standard **0,01**, ein **nativer relativer Marginwert mit unbestätigtem Verhältnis zur Einheitskachel**. Der historische Feldname bleibt zur identischen Request-/Replaykompatibilität erhalten; es gibt keinen neuen Alias. 0,01 darf nicht als nachgewiesener 1%-Rand interpretiert werden. Unbekannte Felder, freie Targets, Absolute-Modus, boolesche Zahlen und Nonfinitewerte werden vor dem nativen Aufruf verworfen. Der Command ist mutierend und verlangt die bestehenden frischen Dokument-/Observationguards.

## Erratum aus dem echten Hostbefund

`evidence/live/resume-skirt-uv-fit-001.json` belegt einen erfolgreichen Fit mit angefordertem `margin_fraction=0.01` und unverändertem beobachtetem Core. Der anschließende echte Export in `docs/reports/skirt-uv-fitted-layout-gate.json` (seit 2026-10-07 nur in der Git-Historie) zeigt UVbounds etwa **(0,00001;0,00001) bis (0,99999;0,337082)**, alle 5.560 UVs innerhalb 0..1 und unveränderte XYZ. Der beobachtete Rand **1e-5** entspricht nicht dem früher behaupteten Anteil **0,01**. Eine Multiplikation mit 0,001 wäre eine mit diesem Einzelfall vereinbare Inferenz; sie ist weder über weitere Werte kalibriert noch als allgemeiner APIvertrag belegt.

Die ursprünglichen Job-/SDKbelege bleiben unverändert einschließlich ihrer damaligen falschen Unitbeschreibung. Neuer Dispatcheroutput benennt `margin_units="native relative margin; unit-tile ratio unverified"` und `margin_unit_tile_ratio_verified=false`. Korrigiert werden Beschreibung und Wahrheit der Antwort; Feldname, Default, erlaubter Bereich, native Argumentwerte und Replayhashform bleiben gleich. Die gespeicherte alte Antwort wird bei identischem Replay nicht rückwirkend umgeschrieben.

## Nachbedingung und Wahrheit der Antwort

Vor dem Aufruf sind **1 bis 128** Patterns mit sämtlichen eindeutigen nativen UUIDs und vollständig beobachteten Texturbytes erforderlich. Der native Core wird vor/nach verglichen: Patternzahl, UUIDs/Namen, beobachtete 2D-Geometrie, Particle Distance, Fabriczuordnung, globale Fabriczahl/FunctionalInfo, Sewing-/Stitchdaten und verfügbare Arrangement-/Avatar-/Texturbyte-/Clothpositionssektionen. Eine Abweichung bleibt `partial/verification_failed`; ein nicht eindeutig zurückgekehrter nativer Aufruf bleibt `unknown` und wird nicht erneut ausgeführt.

`FitAllUV` liefert keinen UVarray-/Erfolgswert. Eine gültige Rückkehr mit erhaltenem Core wird deshalb **observed**, `uv_range_verified=false`, `uv_layout_verified=false`, `appearance_verified=false`. Die vorhandene Corebeobachtung bildet die aktuelle UVlayoutgeometrie nicht vollständig ab; unveränderte Observation-/Snapshotwerte beweisen keinen unveränderten UVeditorzustand. Ein separat hashgebundener OBJexport muss echte UVreferenzen und Grenzen bestätigen, außerdem unveränderte geordnete XYZ-/Faces gegen die Ausgangsdatei. 0..1-Bounds allein beweisen keine overlapfreie Packung oder Materialwiedergabe.

## Packing und Bake getrennt

`UVPacking(bool all, bool fixScale, bool advanced, float padding, int fidelity, list[int] rotations) -> bool` ist ebenfalls durch Herstellerliste und Runtime belegt. Die API erklärt Padding **0,001 = ein Paddingwert der Kachel**, Fidelity **1 bis 5**, Rotationsoptionen in Grad. Dieser zusätzliche Pfad ist nicht Teil des engen Fitadapters. Auswahlabhängigkeit, aktuelles Zieltile, Rescale und algorithmischer Suchumfang bräuchten einen eigenen geprüften Vertrag.

Die [Bake-Hilfe](https://support.marvelousdesigner.com/hc/en-us/articles/47358222133657--MODE-UV-EDITOR-Bake-Textures) beschreibt eigene Ausgabegröße/Maps/Kacheln und Seam-Padding in Pixeln. UV-Rand, Packing-Padding und Bake-Pixelpadding sind verschiedene Parameter. UVfit passt eine Zuordnung an; ein optisch erhaltenes texturiertes Ziel braucht einen gesonderten Bake-/Materialbeleg. Die Export-/Bakeintegration ist Eigentum des anderen Subagenten und wird hier nicht geändert.

## Contracttests

`tests/test_uv_fit.py` verwendet nur injizierte Fakes und den separaten Catalogeintrag. Neun Tests prüfen feste Argumentreihenfolge, relativen Default/Grenzen, Schemaausschluss unbekannter Modi, leere/UUID-lose Szenen, unvollständige Texturebytes, fehlende/stale Guards, Partial bei Geometrie-/Identitäts-/Texturschaden, unerwarteten Return sowie Erfolg-/Unknown-Replay ohne zweiten Fit. Fakes belegen keine native UVwirkung. Die Rootabnahme verwendet zuerst eine frische Recoverykopie und danach getrennte Export-/Bakeartefakte.
