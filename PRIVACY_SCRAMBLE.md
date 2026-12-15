# Privacy Scramble and pie chart polish (v0.5.5)

Use **Scramble: Off/On** in the sidebar to switch between real and fictional displayed dollar amounts. The mode is scoped to the current browser tab and lasts until disabled or reloaded. It stays active during in-app navigation and asynchronous updates. The banner is visible while the mode is active.

- The display substitutes stable randomized cent amounts for USD-formatted currency, including formatted currency in notes, labels, chart tooltips and accessible names. Negative signs and zero are preserved. Pie proportions, report bars and net-worth line-chart coordinates use fictional values while enabled.
- The random values are independent and deliberately do not need to add up to the original totals. Counts, dates, names, categories and order identifiers are not anonymized. Broad magnitude, signs, ordering and equality may still be inferred. Free-form text without a dollar sign is not automatically identified as money.
- The mode does not modify the database, API responses, underlying records, or the backup process. The UI blocks editing, manual sync, import and download controls and suppresses outbound links while enabled. The API client rejects write requests started while enabled. Background synchronization remains unchanged; requests already in progress are not cancelled.
- The regular print dialog enables Scramble before printing and restores the previous display afterward. If a browser prints without firing the normal before-print event, the print stylesheet hides the financial content instead. Printing closes any open editor without saving; finish editing first. Screenshot tools cannot be detected reliably, so enable Scramble manually before a capture or screen share. CSV exports contain real values and are unavailable from the UI in Scramble mode.
- This is a visual privacy aid, not an access control, encryption feature or anonymized export. Real data remains in the browser's application state and authenticated API. Do not use it for untrusted screen-sharing sessions that can inspect browser internals or for publicly distributing sensitive records. New tabs and full reloads start with Scramble off.

Pie chart pointer hover and keyboard focus draw an outlined copy of the active slice in a separate topmost SVG layer. The copy has a small radial offset, rounded joins and no pointer events, so the original slice remains the navigation hit target and neighboring edges cannot paint over the highlight.

## Verification

Run `python -m unittest discover -s tests -q` and `node --test tests/*.test.js`. The offline Chromium fixture was checked for highlighting, focus, masked labels and tooltips, chart geometry, navigation, export visibility, restoration and print lifecycle events. Actual OS print dialogs and production browser rendering still need visual verification.
