# Architecture

How this repository is meant to be built. Where the code differs today is listed under
"Known deviations". Change this file in the PR that changes the structure.

## What it does

Kader crops photographed film negatives to the frame on the film. The detection finds
the frame in every picture of a roll and rates how sure it is; in a local web interface
the user checks and corrects the proposals; "done" hands the crops to a target: cropped
copies, a list, sidecars for darktable, RawTherapee or Lightroom, or darktable itself
through the Lua plug-in.

## Building blocks

| Path | Its one task |
|---|---|
| `kader.py`, `frame_edges.py`, `film_scale.py`, `film_consensus.py`, `crop_reasons.py` | The detection: finding the frame (frame edges per roll for 35 mm, the older search for other formats), skew, the vote over a whole roll, the scale from the perforation. In the target one file per step. |
| `crop_rating.py` | The rating rules: when a crop counts as a hit, the colour from the confidence. Detection, companion and tools call it. |
| The detection's command line (today in `kader.py`) | A way in of its own: runs a batch, has its RAW files converted by `companion/export.py` first and speaks the plug-in's protocol (queue file, progress and result lines). |
| `kader_wrapper.py` | Starts the detection's command line or the companion with the Python of the virtual environment; what the Lua plug-in calls. |
| `kader.lua` | The darktable plug-in: starts detection or companion for the selected pictures and writes crop and rotation into darktable. |
| `companion/session.py`, `patches.py`, `view.py` | The state of one review (pictures, crops, decisions, colours); checking and applying one change of it; what the web interface sees of it. |
| `companion/crops.py`, `files.py` | Crops as fractions and pixels; reading and safely writing the JSON files. |
| `companion/straight.py` | The arithmetic between the original and the straightened picture. |
| `companion/known_rolls.py` | Frame sizes of rolls reviewed to the end, kept beside the settings and handed to the detection for new rolls of the same camera. |
| `companion/updates.py` | Asking once a day, unless switched off, whether a newer version exists; the only access to the internet. |
| `companion/applied.py` | What each target last wrote; decides what the next "Finish" must write again. |
| `companion/upgrade.py` | Adapts a session of an older version before the server opens it. |
| `companion/skew.py` | From which angle a picture counts as skewed and is straightened by itself. |
| `companion/detect.py`, `rawdetect.py` | Running the detection for a session in the background; the density image from a RAW file the detection measures on. |
| `companion/programs.py`, `export.py`, `converters.py`, `pp3.py` | The outside programs: finding them; turning RAW files into JPEG with darktable-cli, RawTherapee or rawpy. |
| `companion/sources.py`, `thumbs.py`, `orientation.py` | What a folder contains; thumbnails and image sizes; how a file is stored rotated. |
| `companion/targets/` | One file per output (copies, list, darktable, darktable sidecar, RawTherapee, XMP, reviews). |
| `companion/messages.py`, `companion/static/messages.json` | What the server, the start window and the terminal view say: key and arguments, the texts in English and German for the browser and Python, and which language the system wants. |
| `companion/server.py`, `companion/static/` | The local HTTP API and the web interface in the browser (`api.js` is its one way to the server). `static/vendor/` is synced, never edited here. |
| `companion/__main__.py`, `launcher.py`, `window.py`, `tui.py`, `kante_tokens.py` | Start of the companion: command line, the small start window, the terminal front, their colours (generated from Kante). |
| `companion/dtplugin.py`, `dtconfig.py` | Installing the Lua plug-in into darktable; reading darktable's configuration. |
| `tests/` | Tests of detection, companion and Lua (through `lua_harness.lua`). |
| `start_review_gui.sh`, `review_data/` | The test run: the detection over the test photos, shown in the web interface; the hand crops it saves (`reviews.json`) and those from the users' feedback (`feedback_gt.json`) are the reference. |
| `tools/` | Measuring the detection against that reference (`eval.py`, `calibrate.py` and others; they need local test photos), Kante sync, the structure check (synced copy). |
| `packaging/`, `install.sh`, `scripts/`, `demo/`, `docs/` | AppImage and Windows build; installing; release notes; the demo rolls for screenshots; landing page. |

## Layers

```
 darktable ─► kader.lua                 browser: companion/static/ (through api.js)
                 │ starts                          │ HTTP
                 ▼                                 ▼
        kader_wrapper.py ─────────────► companion: __main__.py, server.py
                 │                          │              │
                 │                          ▼              ▼
                 │                    detect.py ──► session.py ──► targets/ ─► files,
                 ▼                    rawdetect.py  (state)        darktable, sidecars
         the command line ───(export)───►   │
                 │                          ├──► programs, export, converters ─► darktable-cli,
                 ▼                          ▼                                    RawTherapee
        the detection: kader.py, frame_edges.py, film_scale.py,  (pictures in, crops out)
                       film_consensus.py, crop_reasons.py
```

- The detection knows nothing of the companion, the plug-in or an output. It takes
  pictures and returns crops with their confidence. The companion uses its named
  public functions only. What the plug-in needs of a batch run (queue file,
  progress and result lines) belongs to the command line, a file of its own.
- A rule stands once, in Python: when a crop counts as a hit, the colour of a picture
  and its thresholds, from which angle it counts as skewed, the list of film
  formats, the RAW file endings. The plug-in and
  the web interface get the result; they do not compute it again.
- What must exist in Lua and in Python (how darktable stores crop and rotation) is
  held equal by a test.
- An outside program is found and run at one place, in `companion/`; the detection
  gets pictures that are already converted. The command line calls `export.py` for
  that, nothing else of the companion's work.
- `server.py` translates HTTP and decides nothing; the browser reaches it through
  `api.js` only.
- A target needs the crop arithmetic and the file helpers, not the session: these
  live in small files of their own, and nothing imports in a circle.
- The session holds state only.
- One way of working exists. A script nobody runs any more is deleted.
- `tools/` measures; the program imports nothing from it.
- The demo is in no release.

## Where new things go

| Change | Touch |
|---|---|
| A change to how the frame is found | The file of its step in the detection, a test in `tests/`; then `tools/eval.py` on the test photos |
| A new film format | The list of formats in the detection; the web interface gets it from there |
| A new output | A file in `companion/targets/`, its entry in `companion/targets/__init__.py`, a test; its texts in both languages in `companion/static/i18n.js`, those it reports in `companion/static/messages.json`, its limit in `companion/static/app.js` |
| A new way to convert RAW files | `companion/converters.py`, the program in `companion/programs.py` |
| A new call of the web interface | `companion/server.py`, `companion/static/api.js`, the page's file in `static/` |
| A new threshold or rating | Once in Python; `tools/calibrate.py` finds its value |
| Something in darktable | `kader.lua`, with a test through `tests/lua_harness.lua` |
| A design element that is missing | Kante, then `tools/sync-kante.sh` |
| A release | The steps in `RELEASE.md` |

## Known deviations

- `kader.py` holds nearly the whole detection in about 1900 lines; the companion calls its
  private helpers (`AUDIT.md`, finding 5).
- The batch run with the plug-in's protocol stands inside `kader.py`, among the
  detection; so this file and the companion import each other (not in `AUDIT.md`).
