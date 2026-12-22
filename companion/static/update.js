// Neuere Version: nur ein Hinweis mit Link. Gefragt wird vom Server; laesst die Umgebung es nicht zu, fehlt der Schalter.
import { api } from './api.js';
import { T, S, esc } from './i18n.js';
import { guard } from './ui.js';

const $ = (id) => document.getElementById(id);
let state = { allowed: false, enabled: false, hint: null };

async function load(change) {
  state = await guard(() => (change ? api('POST', 'update', change) : api('GET', 'update'))) || state;
  render();
}

function render() {
  const { allowed, enabled, hint } = state;
  $('st-update-row').hidden = !allowed;
  $('st-update').setAttribute('aria-checked', String(enabled));
  $('update-hint').innerHTML = hint ? `<div class="callout has-x"><strong>${T('update_new', hint.version)}</strong>
    <a href="${esc(hint.url)}" target="_blank" rel="noopener noreferrer">${T('update_link')}</a>
    <button type="button" class="callout-x" aria-label="${esc(S('update_hide'))}">×</button></div>` : '';
}

export function initUpdate() {
  $('st-update').addEventListener('click', () => load({ enabled: !state.enabled }));
  $('update-hint').addEventListener('click', (e) => {
    if (e.target.closest('.callout-x')) load({ hide: state.hint.version });
  });
  load();
}
