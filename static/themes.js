/* Browser-local appearance only. No account data or network requests. */
(function () {
  'use strict';
  const key = 'folio.theme';
  const options = Object.freeze({
    dark: 'Dark Mode', light: 'Light Mode', ocean: 'Ocean', forest: 'Forest',
    sunset: 'Sunset', contrast: 'High Contrast', system: 'System Default'
  });
  const valid = value => Object.hasOwn(options, value) ? value : 'dark';
  const resolve = (value, prefersDark) => valid(value) === 'system' ? (prefersDark ? 'dark' : 'light') : valid(value);
  if (typeof module === 'object' && module.exports) {
    module.exports = { options, valid, resolve };
    return;
  }
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  let selected = 'dark';
  try { selected = valid(window.localStorage.getItem(key)); } catch (_) { /* blocked storage */ }
  function apply() { document.documentElement.dataset.theme = resolve(selected, media.matches); }
  function set(value) {
    selected = valid(value);
    apply();
    try { window.localStorage.setItem(key, selected); } catch (_) { /* session only */ }
  }
  function markup() {
    return `<div class="theme-setting"><label for="themePreference">Theme</label><select id="themePreference">${Object.entries(options).map(([id, name]) => `<option value="${id}"${id === selected ? ' selected' : ''}>${name}</option>`).join('')}</select><p id="themeHelp" class="tiny">Changes immediately and is remembered in this browser. System Default follows your device appearance.</p><div class="theme-samples" aria-hidden="true"><span>Text</span><span class="sample-muted">Muted text</span><span class="sample-accent">Action</span><span class="sample-danger">Warning</span></div></div>`;
  }
  function attach() {
    const select = document.getElementById('themePreference');
    if (!select) return;
    select.setAttribute('aria-describedby', 'themeHelp');
    select.value = selected;
    select.onchange = () => set(select.value);
  }
  if (media.addEventListener) media.addEventListener('change', () => { if (selected === 'system') apply(); });
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) {
      selected = valid(event.newValue);
      apply();
      const select = document.getElementById('themePreference');
      if (select) select.value = selected;
    }
  });
  window.FolioThemes = Object.freeze({ markup, attach });
  apply();
})();
