# Entscheidungen und Befunde

Was gilt oder verworfen wurde, samt Grund. Messberichte: `bericht-erkennung-*.md`; Offenes: Issues auf Gitea.

## Produkt

- **Name „Kader“** (2026-09-26): Filmjargon für das Einzelbild, kurz als Befehl, passt zu den anderen eigenen
  Projekten. `kader` ist auf PyPI belegt; in Kauf genommen, solange dort nicht veröffentlicht wird.
- **darktable ist ein Ziel unter mehreren**, nicht Voraussetzung; bleibt der am besten getestete Weg.
- **Capture One** zurückgestellt: eigenes Sidecar-Format (`.cos`), kein Nutzer mit Bedarf.
- **Watch-Ordner / Dienst** zurückgestellt: hängt an Nutzungsdaten des Ordner-Szenarios. Ein erneuter Start mit
  demselben Ordner setzt die Sitzung fort.
- **Ein Ziel je Sitzung**, nicht je Bild oder Unterordner; was ein Ziel nicht schreibt, zeigt die UI vor „Fertig“.
- **Zielwechsel löscht nichts:** fremde Dateien zu löschen wäre riskanter als der Hinweis.
- **`--bind`:** der Token trägt den Zugriffsschutz; außerhalb von Loopback prüft der Server vom Host-Header nur den
  Port. Keine Host-Liste aus den Interfaces: bei `0.0.0.0` unvollständig und leicht falsch.
- **Terminalansicht:** `rich` statt `curses` (weniger Layout-Code), nur mit `--tui`, damit Skripte nicht plötzlich
  ein Vollbild bekommen.

## Erkennung: geprüft und verworfen

Gegen die Referenzsätze gemessen (September 2026, vor `frame_edges.py`). Ohne neue Daten nicht wiederholen.

- Textur innen/außen am Crop-Rand: AUC 0,32 (Filmrand mit Perforation und Korn ist selbst texturiert).
- Zweite Kantenlage aus dem Texturprofil (AUC 0,58), Zahl einiger Detektoren (0,72): schwächer als `edge_score`.
- `film_trust` und Ausreißeranteil je Rolle als Konfidenz: kein Signal (falsche Crops sind oft einig falsch).
- Logistische Regression über die vier alten Faktoren (AUC 0,93): schlechter als `0.5·size_agree + 0.5·edge_score` (0,98).
- Homogenität außen, Kantenkonsistenz, Farbschritt als Konfidenz-Merkmal: im Rauschen.
- Zweistufiges Einpassen (Größe aus eingepassten statt Rohboxen): mit Pool kein Gewinn.
- Statische Rollenmaske, Median-Ausrichtung: zeigt nur die Halterkante; die Bilder sitzen verschieden auf dem Film.
- Kontrastnormalisierung, Farbkanäle statt Grau: im Rauschen.
- Gelerntes Kantenmodell, Pixelklassifikator: nicht besser, scheitern an denselben kontrastarmen Bildern. Erneut
  sinnvoll erst mit deutlich mehr Rollen.
- Perforation als **Lageanker**: hält nicht auf allen Rollen, findet Löcher im dunklen Bildinhalt. Als **Maßstab**
  (Lochabstand 4,7625 mm) übernommen (`film_scale.py`).
- Nachbarlücke als zweite Seitenkante: schlechter. Korrekturen im Betrieb lernen: erst ab etwa 8 Bildern ein kleiner
  Gewinn.
- 3:2 für alle Rollen, globales Schrumpfen der Box, andere Pool-Statistik als der dichteste Cluster: netto schlechter.
- Nachführen der Rollengröße (`adapt`), zwei Läufe (entwickelt und unbearbeitetes RAW) kombinieren: lohnt nicht.

## Erkennung: Befunde

- darktable-Referenzcrops sind teils bewusst enger als der Rahmen, gedrehte immer (im gedrehten Bild eingepasst):
  Konvention, kein Erkennungsfehler.
- Die Rahmengröße ist zwischen Rollen nicht konstant; eine globale Konstante trifft höchstens 70–78 %.
- Die Takt-Messung ist mit 0,13 % Wiederholbarkeit genauer als ihr Fehler; mehr Bilder oder Obertöne bringen nichts.
