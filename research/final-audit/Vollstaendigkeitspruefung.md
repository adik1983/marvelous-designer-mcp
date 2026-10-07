# Abschließender Quellen- und Funktionsabgleich

Stand: 2026-10-06 · MD Personal 2026.1.149/r58486 auf dem Zielmac.

## Ergebnis

Der erste Plan erfasste die wesentlichen Produktfamilien, aber einige integrierbare Detailfunktionen und zusätzliche Runtime-Kandidaten waren nicht ausdrücklich benannt. Diese sind jetzt in **Kapitel 7.4 des Hauptplans** und den verknüpften Einzelregistern enthalten. Die API-/UI-Hybridarchitektur bleibt die beste belegte Grundlage; die zusätzlichen Befunde verlangen einen breiteren Katalog, keinen Wechsel zu einer unbestätigten Universal-API.

**Nachgewiesen vollständig ist die Erfassung und Zuordnung des unten abgegrenzten Quellenbestands.** Nicht nachgewiesen sind alle versteckten UI-Kontexte, Parametersemantik und tatsächliche Bedienbarkeit jeder Funktion. Eine Quellenzeile, ein Python-Name oder eine Optionsklasse ist keine abgenommene MCP-Capability. Insbesondere wird aus gemeinsam mit CLO sichtbaren Typen keine MD-Funktion erfunden.

## Prüfbestand und Ergebniszahlen

| Bestand | Ergebnis | Grenze |
|---|---|---|
| Offizielle API-Liste | 509 eindeutige qualifizierte Namen; alle im jeweils dokumentierten lokalen Modul gefunden | API-Dokumentation ist älter als der Zielbuild |
| Sechs Runtime-Module | 656 Namen, alle im Planindex; alle besitzen einen gesicherten Docstring | Enthält Varianten/Aliase und drei Destruktoren |
| Zusätzliche Runtime-Namen | 147 außerhalb der Liste, davon drei Destruktoren; 144 weitere Kandidaten | Semantik und lokale Nutzbarkeit offen |
| ApiTypes | 65 Klassen/Enums, 67 Enum-Aliase auf Modulebene | Typpräsenz beweist keinen ausführbaren Endpunkt |
| Öffentliche Klassenmember | 549, davon 470 Property-Deskriptoren, 12 Methoden und 67 Enumwerte | Enthält auch `name`/`value`; keine 549 unabhängig einstellbaren Funktionen |
| MD Manual | 587 Artikel aus 36 Sektionen; alle sechs Ergebnisseiten erfasst | Artikel enthalten Überschneidungen, Geschichte und mehrere Unterfunktionen |
| Weitere MD-Quellen | 2 Getting Started, 56 Tutorials, 74 FAQ | Titel-/Themenprüfung; keine vollständige Videoanalyse |
| Offizielles EveryWear-Handbuch | 8 Artikel; technische Garment-/Material-/Exportinhalte gelesen | Lokale Plugin-/UI-Funktion noch ungeprüft |
| Mechanischer Abgleich | Keine ausgelassene Runtime-Zeile, keine unzugeordnete Manualquelle, keine fehlende Klassen-/Konstantenzeile | Keine Kennzahl für autonome Bedienabdeckung |

Die insgesamt 727 Artikelreferenzen sind **keine 727 Funktionen**. Die Zusatzkategorien enthalten Betriebs-, Lizenz- und Workflowwissen. Im Manual wurden alle Titel/Sektionszuordnungen inventarisiert und gezielt relevante Artikelinhalte gelesen; nicht jeder Absatz jedes Artikels wurde bereits in atomare Operationsverträge zerlegt. Das ist die ausdrücklich verbleibende M-05-Arbeit.

Quellen: [API List](https://developer.marvelousdesigner.com/list.html), [ApiTypes](https://developer.marvelousdesigner.com/optiontype.html), [MD Manual](https://support.marvelousdesigner.com/hc/en-us/categories/51985515993625-Manual), [EveryWear Guide](https://support-connect.clo-set.com/hc/en-us/sections/44750777970969). Die paginierten offiziellen Help-Center-Antworten und Artikel-URLs stehen in den Quellenindizes; gespeichert sind Metadaten und Inhaltshashes, keine vollständigen Handbuchkopien.

## Verbindliche Dateien

| Datei | Verwendung |
|---|---|
| [API-Kandidaten.md](API-Kandidaten.md) | Lesbarer Einzelindex aller 656 Namen und aller 65 Typen samt öffentlichen Membernamen |
| [api-plan-index.json](api-plan-index.json) | Exakter Modulname, Familie, Quelle, Rolle, Status und Umsetzungspakete je API-Name |
| [runtime-details.json](runtime-details.json) | Lokal gelesene Signaturen/Overloads, Klassen, Deskriptoren und Typmember |
| [runtime-detail-probe.py](runtime-detail-probe.py) | Reproduzierbare lesende Probe für den offiziellen Python Editor |
| [types-plan-index.json](types-plan-index.json) | Jede Klasse und jeder Enum-Alias; kein Endpunkt aus einem Typ abgeleitet |
| [manual-source-index.json](manual-source-index.json) | Alle Manualartikel und Sektionen, URLs, Aktualisierungszeit und Inhaltshash |
| [manual-plan-index.json](manual-plan-index.json) | Jede Manualquelle einer oder mehreren Planfamilien zugeordnet |
| [developer-source-index.json](developer-source-index.json) | Öffentliche API-Namen nach Modul, Quell-URL und Seitenhash |
| [supplemental-source-index.json](supplemental-source-index.json) | Getting Started, Tutorials, FAQ und EveryWear mit Folgeseitennachweisen |
| [supplemental-plan-index.json](supplemental-plan-index.json) | Rolle und Familienzuordnung jeder Zusatzquelle |
| [build-audit-index.py](build-audit-index.py) | Reproduzierbare Zuordnung und Mengengleichheitsprüfung der gespeicherten Evidenz |
| [audit-check.json](audit-check.json) | Ergebnis des mechanischen Abgleichs und ausdrücklich offene semantische Abdeckung |

Die Zuordnung im Generator ist ein Planungsrouting, kein aus Funktionsnamen erzeugter Produktionsadapter. Neue Namen führen bei fehlender Zuordnungsregel zu einem Fehler; Bestandszahlen werden bewusst als Snapshot geprüft. Ein Update benötigt Review und neue Evidenz, keine automatische Anpassung der Nenner.

## Wie jeder gefundene API-Name behandelt wird

| Geplante Rolle | Anzahl | Umsetzung |
|---|---:|---|
| Fachlicher Kandidat | 599 | Lese-/Schreibvertrag mit genauem Scope, Units und Nachbedingung entwickeln |
| Bedingter Authoring-Kandidat | 20 | 19 Grading-Namen und UnlinkGraphicStyleAllColorways: MD-Nutzbarkeit und kompletter Lifecycle zuerst belegen |
| Adapter-/Diagnosehilfe | 28 | Intern nutzen, soweit nötig; nicht jeden Helfer als eigenes Agententool veröffentlichen |
| Eingeschränkter Kontokontext | 3 | Nur notwendige Auth-/Kontodiagnose; keine Zugangsdaten an den Agenten ausgeben |
| HTTP-Integrationshilfe | 3 | Zweckgebundene ausgehende Integration; kein vorhandener MD-Steuerungsserver |
| Binding-Destruktor | 3 | Kein fachlicher Toolvertrag; ausdrücklich im Register belassen |

Diese Rollen sind keine Negativliste von Produktfunktionen. Auch bei Hilfsfunktionen wird der Nutzerzweck abgedeckt, etwa Fortschritt, Metadaten oder Plug-in-Verwaltung. Ein Feld, das nur über UI bedient werden kann, bleibt Teil des fachlichen Umfangs.

## Zusätzliche Genauigkeit für Formate und Varianten

M-05 benötigt für **jede Richtung** eine Zeile `Format × Objekttyp × Modus × Optionssatz × Zielpipeline`. Ein Exportbeleg legitimiert keinen Import. Ein Formatname ersetzt weder einen nativen Setter noch ein Roundtrip-Ergebnis.

| Cluster | Explizit aufzunehmende Varianten |
|---|---|
| Native Dateien | ZPRJ/ZPAC öffnen/hinzufügen/speichern; Teilimport von Avatar/Garment/Scene/Custom View/Display/Render; ZFAB, Styles, AVT, Pose, Motion, Trim, Accessory und gespeicherte Konfiguration |
| Geometrie und Animation | OBJ, FBX, Alembic, USD/USDZ, glTF/GLB, VRM; im Handbuch außerdem COLLADA und LXO; je nach dokumentierter Richtung und aktuellem Macnachweis |
| Austauschdaten | Pattern JSON/CPX samt Konvertierung; Measurement/SMP; APF; ZCMR; Materiallisten; Metadaten; Oberflächentexturen |
| Bilder und Videos | 2D/3D-/Custom-View-Snapshots, Thumbnail, Turntable-Bildserie/-Video, Animationsvideo, Transparenz und tatsächlich unterstützte Codecs |
| Optionen | Units/Achsen/Invertierung/Translation, Auswahl/Hidden Objects, Thin/Thick/Weld, UV/Bake/Channels, eingebettete Ressourcen/ZIP, Kamera/Light, Joint-/Cache-/Blend-Shape-Animation, Simulations-/Stranddaten |
| API-Varianten | Jeder vorhandene Overload, temporärer Standardpfad gegen expliziten Dateipfad, Unicode-/W-Namen, Partial-Import, Rückgabetyp und leere/partielle Resultate |
| Bedingte oder historische Wege | DXF-/Techpack-Optionsklassen, Sansar, GoZ, LiveSync, Omniverse und CLO-SET getrennt prüfen; weder positive Nutzbarkeit noch Veraltung pauschal unterstellen |

In den sechs Runtime-Modulen wurden **keine eigenständigen ExportDXF-/ImportDXF-/ExportTechpack-Namen** gefunden. Die vorhandenen Optionstypen bleiben Kandidaten; ein anderer generischer oder UI-Pfad muss gesondert belegt werden. Die Quelle [Compatible File Format](https://support.marvelousdesigner.com/hc/en-us/articles/47358199862553-Compatible-File-Format) wird zusammen mit neueren Release-Deltas und den tatsächlichen Dialogen ausgewertet.

## EveryWear: zusätzlich konkretisierte Abnahme

Das getrennte Herstellerhandbuch erweitert F24/F25/F28. Im Garment-Paket sind Polygonoptimierung, Masken mit Brush/Box/Lasso und Seitenwahl, Auto Seal mit Disc-/3D-Pen-Guides, Transfer Weights für alle/ausgewählte Patterns, Target Joints, Influence-Limit, Bind Pose, Template-Joints und Skinning zu prüfen. Weight-Werkzeuge benötigen Add/Subtract, Single-/Multiple-Joint-Smoothing, Full Smooth, Joint Lock, Hammering und Symmetry Copy; Sculpt benötigt Grab/Smooth/Fix Intersection. Brushparameter und Rigverlust bei erneuter Simulation gehören in die Fixtures. [Garment Tab](https://support-connect.clo-set.com/hc/en-us/articles/45304301912857-Garment-Tab)

Das Material-Paket benötigt UV-Packing mit Tile-/Skalen-/Rotationsvarianten, Normal-/AO-Bake samt Samples und Preview sowie Materialanlage, Kopie, Zuordnung und Löschgrenzen. [Material Tab](https://support-connect.clo-set.com/hc/en-us/articles/45304302920217-Material-Tab)

Export wird mit General-/inZOI-Profil, Thin/Thick, Avatarwahl, Texturkanälen einschließlich ARM/ARMO, OpenGL-/DirectX-Normals, Embedded Media und ZIP geprüft. Vorbedingungen und Rückkehr/Abbruch werden separat getestet; der editierbare Zustand muss im ZPRJ gesichert werden. [Export](https://support-connect.clo-set.com/hc/en-us/articles/51922118774425-Export), [Exportvoraussetzungen](https://support-connect.clo-set.com/hc/en-us/articles/45304279620121-Cautionary-Notes-for-Export)

## Was den späteren Vollständigkeitsnachweis schließt

1. Jede Quellenzeile wird in erforderliche atomare Aktionen/Parameter zerlegt oder mit konkretem Beleg als Duplikat, Hilfsfunktion, historische bzw. außerhalb des Builds liegende Funktion zugeordnet. Eine Familienzuordnung genügt dafür nicht.
2. Jede API-Signatur und jedes relevante Optionsfeld bekommt eine genaue fachliche Bedeutung. Getter, Setter, Erzeugen, Zuordnen, Kopieren, Entfernen, Reset und Persistenz werden getrennt betrachtet. Fehlende Teile erhalten einen geprüften UI-Pfad oder bleiben Lücke.
3. Zustandsfixtures ergänzen das leere Projekt: Einzel-/Mehrfachselektion, Front/Back/Side, 2D/3D/UV, Linked/Symmetric, Sewing-/Detailobjekte, Rig/Timeline, App-Busy, Modals und gültige/ungültige Eingaben. Rechtsklicks, alternative Toolbarwerkzeuge und Gesten werden so erfasst.
4. Versteckte Felder, Callbacks, undokumentierte Rückgaben oder neu entdeckte UI-Kommandos werden als neue Einträge aufgenommen. Keine automatische Vollständigkeitserklärung allein aus „0 unzugeordnet“ im jetzigen Quellenindex.
5. M-06 weist reale Bedienbarkeit bis zum gespeicherten/exportierten Ergebnis nach. Grenzen bleiben sichtbar; Herstellerklärung wird für nicht dokumentierbare Semantik als konkreter Recherchepfad vorgesehen.

Die jetzige Probe hat keine Kleidungsoperation, Simulation, API-Netzwerkanfrage, Optionskonstruktoren oder fremde Plug-in-Installation ausgeführt. Der zuvor leere Editor wurde nach der Diagnose wieder geleert und geschlossen. Der gesamte Schritt bleibt eine Erweiterung des Umsetzungsplans.
