# GitHub-Sicherung

Stand: 2026-10-07, Europe/Berlin. Das Projekt wird im privaten Repository
[adik1983/marvelous-designer-mcp](https://github.com/adik1983/marvelous-designer-mcp)
auf Branch `main` versioniert.

Versioniert wird nur, was der aktuelle Stand braucht: Quellen, Lockfile, Tests mit ihren Fixtures, Rezepte,
Register/Verträge, `evidence/live/` (Quelle des Executionmanifests), Dokumentation und die kleinen Rezept-Eingaben
(leeres Projekt, UV-Checker, Probe-Meshes). Beispiel- und Testmodelle werden nicht gespeichert; die Rezepte bauen
sie bei Bedarf neu. `.gitattributes` verhindert Zeilenendekonvertierung der hashgebundenen Dateien.

Lokal bleiben:

- `runtime/` (Brokerlaufzeit; der Broker archiviert und begrenzt sie selbst),
- Abhängigkeiten, kompilierte Builds, Compiler-/Pythoncaches, `config/local.json`,
- aus der MD-Installation kopierte Originale (`.avt`, `.zfab`, `.pos`, `artifacts/md-templates/`),
- optionale Fit-Samples unter `artifacts/fit-samples-1007` (die zugehörigen Tests werden ohne sie übersprungen),
- Beispiel-, Probe-, Zwischen- und Recovery-Läufe; sie werden nach der Auswertung gelöscht.

Am 2026-10-07 wurde das Repository mit diesem Stand neu angelegt: Historie, Beispiel- und Testmodelle sowie der
Bestand aus der Entwicklung auf MD 2026.1.149 sind nicht mehr enthalten.

Ein neuer Checkout benötigt weiterhin Build, MD-Installation und lokale Clientkonfiguration gemäß
[Installation](local-installation.md).
