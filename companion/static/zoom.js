// Zoom und Verschieben im Crop-Editor. Vergroessert wird der Bildrahmen selbst, nicht per CSS-Transform:
// Rahmen, Kandidaten und Linien liegen in Prozent darauf, die Griffe behalten ihre Groesse und das Ziehen
// rechnet ueber die Rahmenbreite (bei 4x bewegt ein Pixel Maus ein Viertel so viel).
//
//     Buehne (#ed-stage, schneidet ab)
//     ┌───────────────┐
//   ┌─┼───────────────┼───┐  Rahmen (#ed-frame) = eingepasste Groesse * zoom,
//   │ │       x (u,v) │   │  (u,v) = Bildpunkt in der Buehnenmitte, 0..1
//   └─┼───────────────┼───┘
//     └───────────────┘
import { thumbUrl } from './api.js';
import { T, S, esc } from './i18n.js';

const MIN_ZOOM = 1;
const MAX_ZOOM = 8;
const KEY_STEP = 1.25;                // je Taste oder Knopf (wie KanteShapeCanvas)
const WHEEL_STEP = 1.0015;            // je Pixel Radweg (wie KanteShapeCanvas)
const PINCH_STEP = 1.01;              // Trackpad-Pinch kommt als Strg+Rad mit kleinen Werten
const LINE_PX = 33;                   // Firefox meldet das Rad in Zeilen
const ROUNDING = 1.0001;
const BUTTON_MIDDLE = 1;

let stage = null;
let source = null;                    // () => {id, longEdge, base} des gezeigten Bildes
let relayout = null;
let zoom = MIN_ZOOM;
let center = { u: 0.5, v: 0.5 };
let box = null;                       // {left, top, w, h} des Rahmens in der Buehne
let pan = null;                       // laufendes Verschieben {x, y, left, top}
let spaceHeld = false;
let held = false;                     // Maustaste auf der Buehne gedrueckt: Ziehen rechnet mit dieser Rahmengroesse
let sharp = { url: null, ready: false };   // hochaufgeloeste Fassung: angefordert, geladen

export function zoomControls() {
  const btn = (act, key, text) => `<button type="button" data-zoom="${act}" aria-label="${esc(S(key))}" title="${esc(S(key))}">${text}</button>`;
  return `<div class="seg" role="group" id="ed-zoom">${btn('out', 'zoom_out', '−')}${btn('fit', 'zoom_fit_h', '')}${btn('in', 'zoom_in', '+')}</div>`;
}

export function initZoom(stageEl, opts) {
  stage = stageEl;
  ({ source, relayout } = opts);
  resetZoom();
  stage.addEventListener('wheel', onWheel, { passive: false });
  stage.addEventListener('pointerdown', () => { held = true; }, true);
  stage.addEventListener('pointermove', onPanMove);
  stage.addEventListener('pointerup', endPan);
  stage.addEventListener('pointercancel', endPan);
  stage.addEventListener('mousedown', (e) => { if (e.button === BUTTON_MIDDLE) e.preventDefault(); });   // kein Autoscroll
  document.getElementById('ed-zoom').addEventListener('click', onButton);
  document.addEventListener('keydown', onKeyDown, true);
  document.addEventListener('keyup', onKeyUp, true);
  window.addEventListener('blur', releaseSpace);
  window.addEventListener('pointerup', releasePointer, true);
  window.addEventListener('pointercancel', releasePointer, true);
}

export function disposeZoom() {
  document.removeEventListener('keydown', onKeyDown, true);
  document.removeEventListener('keyup', onKeyUp, true);
  window.removeEventListener('blur', releaseSpace);
  window.removeEventListener('pointerup', releasePointer, true);
  window.removeEventListener('pointercancel', releasePointer, true);
  releaseSpace();
  releasePointer();
  stage = null;
}

// Neues Bild: wieder ganz zeigen.
export function resetZoom() {
  zoom = MIN_ZOOM;
  center = { u: 0.5, v: 0.5 };
  pan = null;
  sharp = { url: null, ready: false };
}

// Pfeiltasten: bei Zoom feinere Schritte, aber nie unter ein Bildpixel.
export const zoomStep = (px) => Math.max(1, px / zoom);

// Die Buehnenmitte bleibt auf dem Bild, so geht es nie verloren. Beim Zoomen um einen Bildpunkt greift das nicht.
const onImage = (c) => Math.min(1, Math.max(0, c));

// Setzt den Rahmen; fw/fh ist die eingepasste Groesse.
export function placeFrame(frame, fw, fh) {
  const w = fw * zoom, h = fh * zoom;
  const sw = stage.clientWidth, sh = stage.clientHeight;
  center = { u: onImage(center.u), v: onImage(center.v) };
  const left = sw / 2 - center.u * w, top = sh / 2 - center.v * h;
  box = { left, top, w, h };
  Object.assign(frame.style, { left: `${left}px`, top: `${top}px`, width: `${w}px`, height: `${h}px` });
  updateUi();
}

// Zeigt das Bild; gezoomt wird die volle Aufloesung nachgeladen, bis dahin bleibt die kleine.
export function showImage() {
  const { id, longEdge, base } = source();
  const img = stage.querySelector('#ed-img');
  const full = longEdge > base ? thumbUrl(id, longEdge) : null;
  const ready = full && sharp.url === full && sharp.ready;
  const want = ready ? full : thumbUrl(id, base);
  if (img.getAttribute('src') !== want) { img.src = want; }
  if (!full || zoom === MIN_ZOOM || sharp.url === full) return;

  sharp = { url: full, ready: false };
  const loader = new Image();
  loader.onload = () => {
    if (!stage || sharp.url !== full) return;
    sharp.ready = true;
    showImage();
  };
  loader.src = full;
}

// Zoomt so, dass der Bildpunkt unter (px, py) der Buehne dort bleibt.
function zoomAt(px, py, factor) {
  let next = Math.min(MAX_ZOOM, zoom * factor);
  if (next < MIN_ZOOM * ROUNDING) { next = MIN_ZOOM; }       // viele Radschritte enden sonst knapp daneben
  if (next === zoom || !box || held) return;
  const k = next / zoom;
  const left = px - (px - box.left) * k, top = py - (py - box.top) * k;
  zoom = next;
  center = next === MIN_ZOOM ? { u: 0.5, v: 0.5 }
    : { u: (stage.clientWidth / 2 - left) / (box.w * k), v: (stage.clientHeight / 2 - top) / (box.h * k) };
  relayout();
  showImage();
}

const zoomCentered = (factor) => zoomAt(stage.clientWidth / 2, stage.clientHeight / 2, factor);
const fit = () => zoomCentered(MIN_ZOOM / zoom);
const ACTIONS = { in: () => zoomCentered(KEY_STEP), out: () => zoomCentered(1 / KEY_STEP), fit };
const KEYS = { '+': 'in', '=': 'in', '-': 'out', _: 'out', 0: 'fit' };

function updateUi() {
  stage.classList.toggle('is-zoomed', zoom > MIN_ZOOM);
  const label = document.querySelector('#ed-zoom [data-zoom="fit"]');
  label.innerHTML = zoom === MIN_ZOOM ? T('zoom_fit') : `${Math.round(zoom * 100)} %`;
}

function onButton(e) {
  const btn = e.target.closest('[data-zoom]');
  if (btn) { ACTIONS[btn.dataset.zoom](); }
}

function onWheel(e) {
  e.preventDefault();
  const delta = e.deltaMode === WheelEvent.DOM_DELTA_LINE ? e.deltaY * LINE_PX : e.deltaY;
  const rect = stage.getBoundingClientRect();
  zoomAt(e.clientX - rect.left - stage.clientLeft, e.clientY - rect.top - stage.clientTop,
    (e.ctrlKey ? PINCH_STEP : WHEEL_STEP) ** -delta);
}

// Verschieben: mittlere Taste, Leertaste+Ziehen oder Ziehen auf freier Flaeche. Ganz gezeigt gibt es
// nichts zu verschieben. true = das Ereignis ist verbraucht.
export function startPan(e) {
  if (zoom === MIN_ZOOM) return false;
  const free = !e.target.closest('.handle, .cropbox');
  if (e.button !== BUTTON_MIDDLE && !(e.button === 0 && (spaceHeld || free))) return false;
  e.preventDefault();
  stage.setPointerCapture(e.pointerId);
  pan = { x: e.clientX, y: e.clientY, left: box.left, top: box.top };
  stage.classList.add('is-panning');
  return true;
}

function onPanMove(e) {
  if (!pan) return;
  center = {
    u: (stage.clientWidth / 2 - (pan.left + e.clientX - pan.x)) / box.w,
    v: (stage.clientHeight / 2 - (pan.top + e.clientY - pan.y)) / box.h,
  };
  relayout();
}

function endPan() {
  pan = null;
  stage.classList.remove('is-panning');
}

function onKeyDown(e) {
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector('#dialog-host .scrim')) return;
  if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
  // Leertaste gehoert nur ueber dem gezoomten Bild dem Verschieben, sonst z. B. dem fokussierten Knopf.
  if (e.key === ' ') {
    if (!spaceHeld && (zoom === MIN_ZOOM || !stage.matches(':hover'))) return;
    e.preventDefault();
    spaceHeld = true;
    stage.classList.add('is-grab');
    return;
  }
  const act = KEYS[e.key];
  if (!act) return;
  e.preventDefault();
  ACTIONS[act]();
}

const releasePointer = () => { held = false; };

function onKeyUp(e) {
  if (e.key !== ' ' || !spaceHeld) return;
  e.preventDefault();
  releaseSpace();
}

function releaseSpace() {
  spaceHeld = false;
  if (stage) { stage.classList.remove('is-grab'); }
}
