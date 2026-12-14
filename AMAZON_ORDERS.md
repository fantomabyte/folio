# Amazon order enrichment

This feature enriches existing Amazon retail transactions with item descriptions and a clickable order number. It does not connect to Amazon's private account API, create payments, modify bank amounts, create transactions or store Amazon passwords or session cookies.

## Import order history

1. In your own browser, sign in at Amazon and visit https://www.amazon.com/gp/privacycentral/dsar/preview.html . Select Your Orders, submit, and complete Amazon's email confirmation. When the download arrives, extract it locally.
2. Open Folio, Data & settings, Amazon order enrichment. Choose `Order History.csv` (new format) or `Retail.OrderHistory.N.csv` (older format). Import each supported CSV separately, not the ZIP. Do not upload the export to a public website or commit it to Git.
3. Preview, then confirm Import and match orders. Existing notes are preserved and descriptions appended. Category, tags, exclusions, amount and account balances remain unchanged. Order references and the minimal parsed order catalog are stored in the same private SQLite database and included in standard database backups.
4. Reimport updated exports periodically. Matching is automatic on import and on later successful Plaid syncs for previously imported orders. No live Amazon retrieval occurs.

## Matching rules

- US retail orders only, USD, completed/closed/shipped/delivered order status and shipped/delivered items. New and old CSV headers are supported. Group line totals by order ID. Product titles and quantities are retained; addresses, payment details beyond a recognized suffix, serial numbers, tracking IDs and unrelated fields are not stored.
- An automatic candidate must be a negative Amazon/AMZN retail transaction, with an exact cent amount and a posting date from one day before to seven days after order or shipment date. When both card suffixes are available they must agree. One eligible order and one unique bank record must match each other. Recognizable card payment and one shipment date/time and tracking value are required. The export is not proof of the actual card charge. Some split/rewards payments may be unmarked, and unrelated exact-price purchases can still coincide. Verify the results.
- Multiple shipment/payment indicators, refunds, canceled/foreign orders, unsupported statuses, changed exports, competing candidates and recognized non-retail merchants are excluded or deferred. Changed imported orders are not silently overwritten. No rounding tolerance or split-payment amount inference.
- Matching is idempotent; a single order is associated with at most one transaction in this increment. New bank records may match previously imported orders at sync time. A local enrichment error is rolled back independently of the bank sync. Future changes to a linked bank record are flagged in the register; notes are not overwritten.

## Link an invoice directly

In the register click Link order on an eligible Amazon debit. Enter the order number, order date, actual card charge and item descriptions. Verify payment method and exact charged amount in the Amazon invoice or Your Payments -> Transactions, especially where rewards, gift cards, taxes or multiple shipments are involved. The bank amount must match exactly. Click the saved order number to open Amazon in a separate browser tab. Remove a mistaken reference with the small unlink control; notes remain editable and automatic re-linking of that order is disabled. Existing edit-history undo can reverse the notes change but does not unlink the order reference; use the unlink control separately.

## Limitations

No automatic login, unattended live order retrieval, refund/split-shipment or multiple-order-per-charge support. The official consumer Login with Amazon scopes do not expose purchase history. A fresh export is required for orders not already in Folio. The order-link UI uses the same existing local authentication and HTTPS deployment settings. Keep order CSVs and the private database in Git-ignored storage. No external services are contacted by the importer.
