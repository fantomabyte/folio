# Overview and quick labeling (v0.5.4)

Overview shows Income, Spending, Available cash and Net worth in that order.
Current Year precedes Previous Year. Select Sync Accounts to use the existing
serialized, read-only synchronization endpoint for all linked institutions.
The button is disabled while a UI-initiated sync is running or if no configured
connection exists. See SYNC.md for the existing Pi's systemd interval change.

The spending pie shows all included expense categories, with distinct slice
colors (configured label colors preferred, alternatives assigned for duplicates).
Both slices and the keyboard-accessible legend link to Transactions with exact
inclusive dates, category and included-spending filters. These filters can be
changed in the register. Split transactions match when a single effective
allocation meets the conditions; the register still shows the full original
bank amount, not a new charge or the slice subtotal. Use Edit split to see the
individual allocations. Amounts and category percentages are also presented as
text; the chart does not rely on color alone.

Click a category or tags cell (or + Tags) to open a focused editing dialog.
Only the selected field is changed, with optimistic conflict checking and the
existing audit/undo mechanism. Split transactions open the allocation editor,
including stale allocations. Archived labels remain available on transactions
where already assigned. No financial data, credentials, or private account IDs
are included in the release. No new paid API products or dependencies.
