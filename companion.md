# Companion: Verhalten und darktable-Befunde

Aufbau und Schichten: `ARCHITECTURE.md`.

## Ablauf einer Sitzung

`analyzing` → `reviewing` → `locked` → `applied` (oder `apply_failed`).

- **„Fertig“** ist der bewusste Übergabepunkt: `plan.json` wird atomar geschrieben, Schreibzugriffe antworten `409`.
- **„Zurück zur Prüfung“** entsperrt und erhöht die Revision. Erneutes Anwenden fasst nur geänderte Bilder an, damit
  Handarbeit in darktable an anderen Bildern bleibt.
- darktable wendet den Plan über seine eigene API an (`dt.styles`), auf Knopfdruck, ohne Polling.
- Jede Korrektur steht in `feedback.jsonl`. Sitzungen werden nach 14 Tagen aufgeräumt, gesperrte
  nicht: Ihr Plan wartet noch auf das Anwenden.

## Server

Nur Loopback (außer mit `--bind`), Token bei jeder Anfrage, kein CORS, nur Pfade der Sitzung lesbar. Er endet, wenn
darktable endet (`--watch-pid`) oder nach 30 Minuten ohne Aktivität in der Web-UI (Warnung 5 Minuten vorher); eine
laufende Analyse verhindert das.

## Oberfläche

Gruppen: Grün `--aqua` (nicht `--green`, zu nah am Gelb), Gelb, Rot; nie nur über Farbe. Die Bildbühnen bleiben in
beiden Themes dunkel, weil Farbbeurteilung auf hellem Grund täuscht.

## darktable: Crop-Koordinaten und History

Gemessen am 2026-09-20 mit darktable 5.6.1 (`darktable-cli`, eigene Config, JPEG als Ersatz für RAWs).

- Ein zweiter Crop in derselben Instanz (`multi_priority` 0) ersetzt den ersten, er stapelt nicht. Instanz 1 wird
  still ignoriert; der Code darf sie nie erzeugen.
- `darktable-cli` wendet einen Crop aus der XMP an. Für den Export wird deshalb eine XMP-Kopie mit abgeschalteten
  `crop`- und `clipping`-Einträgen übergeben; das Original bleibt unberührt.
- Crop-Anteile beziehen sich auf den **gedrehten** Rahmen (EXIF-Orientierung), also direkt auf den Export. Nicht mit
  `image.width/height` umrechnen. „Detect & Queue“ (`set_crop`) tut das noch; ob es bei Hochformat-RAWs stimmt, ist
  ungeprüft (#55).
