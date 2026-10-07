# Unabhängige Dateiprüfung

```sh
python3 qa/quality.py /ABSOLUTER/PFAD/panels.obj --output /ABSOLUTER/PFAD/obj-report.json
python3 qa/quality.py /ABSOLUTER/PFAD/panels.zprj --output /ABSOLUTER/PFAD/zprj-report.json
```

Der OBJ-Prüfer liest echte Dateien, prüft endliche Koordinaten und Indexreferenzen einschließlich negativer Indizes, ermittelt Bounds, UV-Verweise, offene/nicht-manifold Kanten, Komponenten und degenerierte Dreiecke. N-Gons werden für die Diagnose als Fächer zerlegt; die endgültige Triangulierung der Zielanwendung wird dadurch nicht abgenommen. Offene Ränder sind zulässig. Ein OBJ enthält keine verlässlich belegte Einheit; im Report stehen rohe Dateikoordinaten oder die ausdrücklich vorgegebene Profileinheit.

Der ZPRJ-Prüfer prüft einen ZIP-Container, sichere Eintragsnamen, begrenzte Größe und jede CRC durch vollständiges Lesen. Er entpackt keine Inhalte. Ein bestandener Report beweist Containerintegrität. Erst ein tatsächliches Öffnen in Marvelous Designer mit passendem Zustandsvergleich beweist die native Nutzbarkeit. Andere Projektcodierungen werden als nicht unterstützt gemeldet.

Lokale `mtllib`-Dateien werden auf Existenz, Hash, Materialnamen und endliche Standardparameter geprüft. Deklarierte Texturpfade ohne zusätzliche MTL-Optionen werden innerhalb des Artefaktordners aufgelöst. Andere Optionen und externe Pfade bleiben ausdrücklich ungeprüft. Ohne `require_material_resources` erscheinen Ressourcenprobleme als Warnungen; mit der Option als Fehler. Texturdateiinhalt, Shadersemantik und tatsächliches Rendering werden nicht abgenommen.

Ein optionales JSON-Profil kann `require_triangles`, `require_uvs`, `require_material_resources`, `require_uv_unit_square`, `require_base_color_map`, `max_vertices`, `max_triangles`, `max_degenerate_triangles`, `max_nonmanifold_edges`, `max_boundary_edges`, `expected_bounds` (`min`/`max` mit xyz), `bounds_tolerance` und `units` festlegen. Ressourcenbudgets sind `max_artifact_bytes`, `max_archive_members`, `max_uncompressed_bytes`, `max_compression_ratio`, `max_obj_records`. Unbekannte Felder führen zu einem Fehler, damit Tippfehler keine Prüfung abschalten. Die Werte sind auftragsbezogen; es gibt kein eingebautes Studio- oder Bekleidungsbudget.

`require_uv_unit_square: true` verlangt gültige UV-Referenzen an jedem Facecorner und alle UV-Koordinaten innerhalb 0..1 mit fester Toleranz `1e-6`. Der Report behält zusätzlich die strikte Anzahl außerhalb 0..1. `require_base_color_map: true` verlangt für jedes tatsächlich verwendete Material eine lokal auflösbare `map_Kd`-Datei und macht Ressourcenfehler verbindlich. Diese Prüfung erkennt den fehlenden Texturpfad; sie prüft weder den Bildinhalt noch Shaderwirkung, UV-Overlap, Padding, Texeldichte oder Erscheinungsbild.

Jeder Report nennt seine Grenzen: Materialressourcen, Stoffphysik, Sewing, Simulation, Penetrationen, UV-Overlaps, Zielimport und visuelle Abnahme benötigen eigene Nachweise. `passed` bedeutet ausschließlich bestandene Dateiprüfungen. Dateien und Reports erhalten SHA-256-Identität; ein geändertes Artefakt benötigt einen neuen Report.
