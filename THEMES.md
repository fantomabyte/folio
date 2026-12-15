# Appearance (v0.5.3)

Choose Data & settings > Appearance to switch between Dark Mode, Light Mode,
Ocean, Forest, Sunset, High Contrast, and System Default. The preference is
stored in localStorage on the current browser, not in the financial database.
Dark Mode is the default. System Default follows the device color scheme and
updates when it changes. If browser storage is blocked, changes last until
reload. No external resources or new dependencies are needed.

All six palettes use semantic colors for surfaces, text, controls, focus,
charts, and notices. Automated tests verify at least 4.5:1 for foreground text
(including muted text, links and status text) and 3:1 for meaningful control
boundaries, focus and chart marks against the defined surfaces. Custom label
colors retain automatic black/white text. Category dropdown options use the
ordinary theme text color, and labeled chart bars use the theme accent rather
than potentially low-contrast custom label colors. Current navigation is
identified by weight, a marker and aria-current. Keyboard focus remains visible;
forced-colors mode can use system colors.

These are palette-level accessibility checks, not a certification of the full
application against WCAG 2.1 AA. Check browser rendering, keyboard operation,
200% text scaling, mobile reflow, screen reader output, and imported content as
part of application-wide accessibility review. The separate migration utility
is unchanged.

Tests: `python -m unittest discover -s tests -p 'test_themes.py' -v` and
`node --test tests/*.test.js`.

## Overview and calendar

The Overview defaults to the current month through today. Last Month, Last 3
Months and Last 6 Months are complete preceding calendar months; Last Year is
the preceding calendar year, and Current Year is year-to-date. Period filters
apply to transaction totals, spending by category, review counts, and recent
transactions. Balances and net worth are current snapshots, not historical
reconstructions. The mini-calendar starts in the last month of the selected
period and can be browsed independently.

Bills and Recurring open in calendar view, with a list-view alternative. The
calendar shows the existing bill schedules and confirmed recurring payments;
unconfirmed detection suggestions remain separate. Select a day to read its
full event details. Scheduled dates are projections, not payment history. The
original paid bill date is marked paid where known. If the same obligation was
entered separately as a bill and recurring payment, both records appear.

The Account Balances panel includes every account with a scrollable list.
Debit, Bills, Southwest, Amazon/Prime, and Blue accounts are prioritized by
account name and type; remaining accounts are ordered by signed balance,
descending. No personal account numbers are hardcoded. Property valuation is
managed under Data & settings. The register Transfers toggle now also covers
Savings Transfer and Savings Transfers (case-insensitive); credit card payments
remain separately visible. The Folio icon and touch icon are local assets.
