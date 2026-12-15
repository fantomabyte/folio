# Folio paycheck planning: a biweekly walkthrough

This guide is for the workflow where a paycheck funds bills, credit card payments and separate savings or sinking-fund accounts. The Planning page replaces a biweekly worksheet; it does not replace your bank or execute money movements. The example amounts below are fictional.

## 1. Translate the worksheet into Folio

| Worksheet section | Folio location | What it represents |
|---|---|---|
| Paycheck / available budget | Planning → Paycheck periods | Actual take-home pay, not total bank cash |
| To Bills | Planning → To Bills / To Other | Paycheck-funded bills and credit charges routed through the default payment account |
| To Other | Planning → To Bills / To Other | Paycheck-funded amounts going elsewhere, such as savings contributions or a different card payment account |
| Debit Budget | Planning → Debit budget | Biweekly category limits, posted debit spending, paycheck-funded card purchases and planned items |
| Individual card subtotals | Planning → Credit card reconciliation | Selected unpaid posted card purchases and refunds |
| Sinking funds / other account amounts | Planning → Funding totals; Savings goals | Cash accounts funding card purchases or receiving future contributions |
| Amount left after allocation | Remaining card at the top of Planning | Paycheck less planned items, paycheck-funded card charges and included posted debit spending |
| Transfer totals / balances | Recommended transfers and card payments; Account snapshot & projections | Proposed bank movements and estimated balances after the remaining plan |

**Two different questions:** A category describes what a purchase was for. A funding source describes which cash account ultimately pays for it. For example, a $50 fuel purchase can be categorized as Auto & Transport while being funded by a vehicle sinking fund instead of the paycheck. Do not change the category to a transfer just because a sinking fund pays for it.

## 2. First-time setup (one time)

1. Go to Overview and click **Sync Accounts**. Confirm the relevant checking, bill-payment, credit card and savings accounts have current balances. Verify any failed connections on Accounts.
2. In Planning, optionally use **ODS workbook history → Preview ODS workbook** to select your existing ODS file. Enter the year of the worksheet start dates, preview, and select only completed, reviewed past periods. Do not archive an open period or a future template. You can skip this if you already imported the history.
3. Review the imported summaries. Folio reads cached worksheet values and does not recalculate formulas or import bank transactions, balances, or historical funding assignments from the workbook.
4. Choose the first payday you want to reconcile in Folio. Use **New period**. Enter the actual paycheck date, take-home amount, the cash account that received the deposit, and the default cash account used to pay your credit cards. If the deposit and payment account are the same, select the same account for both. The default charge lookback is 28 days. It is a search window, not proof that a charge remains unpaid.
5. In **Paycheck candidates**, use **Use amount** on the actual payroll deposit if it is listed. Do not select a reimbursement or transfer as income.
6. Under **ODS workbook history**, choose **Copy archived category budgets** and select a comparable prior period. Missing category limits are added; existing limits stay intact. Use **Copy archived plan items** to select only relevant, unpaid bill or contribution rows and assign each a cash account. Review every copied amount. Do not duplicate card subtotals as bills or copy an obligation that is already paid by a selected card charge.

## 3. Every payday: build the plan

### A. Confirm To Bills and To Other

Open the correct period under Paycheck periods. In **To Bills / To Other**, click **Add bill or contribution**, or **Edit** a copied row.

- **Future bill:** an unpaid external obligation that this paycheck will fund. Enter the description, category, amount, and the cash account from which the bill will be paid.
- **Savings contribution:** money intended to move from the paycheck account to a different cash/savings account. Select the receiving account. This is not a new spending transaction.
- Mark **Amount confirmed** only after checking the amount. Copied or email-prefilled rows need review. Do not include an already posted debit purchase as a future bill.

Bills charged to a credit card belong in the credit card reconciliation when posted, not also in Future bill. For a recurring bill whose amount is not yet known, keep the estimate unconfirmed until you have the statement.

### B. Use bill evidence to populate the plan

In Payments, retrieve or import bill evidence as needed. Find a verified bill under **Bill evidence and review → Review & confirm**. Select the existing bill item or **+ Add new bill**, choose its category and cash account, verify the amount and due date, and save. The due date must be within an open 14-day period. If no period covers it, create that period in Planning first.

Email evidence is not proof of authenticity. Check the real statement. A credit card's last statement balance is not the same as its remaining payment due; use it only for comparison. Never treat it as an additional bill on top of selected credit card charges. For a mapped loan, verified scheduled payment evidence can confirm a matching bill, subject to the configured mapping and due date. No payment happens when you confirm a bill.

### C. Set the biweekly Debit Budget

Under **Debit budget**, click **Add / update category budget** or edit the imported limits. These limits are targets, not transfers. Folio tracks:

- Actual: included posted debit spending from the paycheck account during the period, plus the paycheck-funded parts of assigned card transactions.
- Planned: bill and contribution amounts assigned to that category.
- Remaining after plan: category limit less actual and planned amounts.

A card purchase funded by a different cash account is not charged to the paycheck's category actuals. The main Transactions and Reports pages still retain the purchase's ordinary spending category. The monthly Budgets page and this 14-day Debit budget are separate.

## 4. Reconcile credit cards

1. Open **Credit card reconciliation**. For each card, check its current balance and use **Set payment account** if it should be paid from a different cash account than the default.
2. Under **Available unassigned posted charges**, review the charges you intend to pay with this reconciliation. Search by merchant or card. Review more pages as needed. Select unpaid charges only; old charges already paid before adopting Folio are not automatically excluded. Pending charges are not included. Compare with the bank's posted transactions and payments.
3. Select multiple charges with the same funding account and click **Fund selected charges**. For a purchase that should come from a sinking fund, another savings account, or multiple sources, click **Allocate** on that charge instead.
4. Verify the funding allocation(s) exactly equal the purchase amount. Refunds are negative funding offsets. If a refund leaves a net credit in a funding group, investigate before using the plan.
5. Review **Assigned charges** and **Funding totals**. If a transaction is incorrect, use Allocate or Remove to correct the planning assignment, not the posted bank amount. Existing categories, notes and bank records remain intact. A charge can belong to only one Folio period.

### Worked example (fictional)

Assume a $3,000 paycheck is deposited into Debit Checking and a separate Bills Checking account pays your card. There are two unpaid posted charges: $150 groceries funded by Debit Checking, and $100 car maintenance funded by Vehicle Savings. You also plan a $900 external bill paid from Bills Checking, a $200 savings contribution and have $50 in included debit spending already posted.

| Item | Amount | Paycheck allocation? |
|---|---:|---|
| External bill | $900 | Yes |
| Savings contribution | $200 | Yes |
| Groceries on card | $150 | Yes |
| Car maintenance on card | $100 | No, already funded by Vehicle Savings |
| Posted debit spending | $50 | Yes, already spent |
| Total paycheck allocations | $1,300 | |
| Remaining paycheck | $1,700 | |
| Selected card payment total | $250 | |

The proposed movements are $900 from Debit Checking to Bills Checking for the external bill, $200 from Debit Checking to the destination savings account, $150 from Debit Checking to Bills Checking for the groceries, $100 from Vehicle Savings to Bills Checking for maintenance, then $250 from Bills Checking to the card. The $900 bill also has to be paid externally from Bills Checking. The $50 already-posted debit expense is not a new transfer. The card payment is $250, but the paycheck's share of that card payment is only $150. Do not add the $250 as a second plan item.

The actual proposed rows depend on which accounts you select. When source and destination are the same, Folio does not recommend a self-transfer. Always compare the selected charges against what is actually outstanding at the bank.

## 5. Review, pay and close

At the top of Planning, check **Paycheck budget**, **Paycheck allocations**, **Remaining** and **Selected card charges**. Under **Period status**, resolve every allocation issue and confirmation requirement and investigate all warnings. Inspect **Funding totals**, **Recommended transfers and card payments** and **Account snapshot & projections**. Compare the totals with your own worksheet for the first reconciliation. The projections start from existing cash balances, so the paycheck is not added to the balance twice.

1. If using the Payment center, queue the required recommended moves and confirmed external bills while the period is open. Check the actual bank balances and payment amounts. If there are warnings, the queue blocks new recommendations.
2. Carry out transfers and payments yourself in the banking portals. Fund the cash payment account before scheduling the card payment. Record **already initiated** immediately after each real action while the period is still open. Do not send an extra payment because Folio's record has not cleared.
3. **Important limitation:** recorded payments are not automatically removed from Planning projections. Capture the reviewed plan at the point of reconciliation and keep the external receipts or queue for tracking. A subsequent bank sync can make an open plan appear to double-count payments. Do not execute a fresh set of recommendations merely because the view has changed. If a payment is already made, verify in the bank before any further action.
4. Close the period only when the intended allocations have been reviewed and no more charges need to be assigned to it. The snapshot preserves the plan and balances at close. Initiation must be recorded before closing; posted matches can be verified afterward in Payments. Closing is not proof of payment and does not automatically settle a statement.
5. Select **New period** for the next actual payday and choose the prior period in **Copy budget limits, bill plans and routes (not transactions)**. If you are viewing an open period, **New next paycheck** is a shortcut for the next 14-day interval. Copied items start unconfirmed. Edit, remove or add bills to reflect what that particular paycheck needs to fund. Old assignments and reimbursements are not copied.

## 6. A repeatable biweekly checklist

- [ ] Sync accounts and verify successful syncs.
- [ ] Select the correct payday period and confirm payroll.
- [ ] Confirm unpaid future bills and savings contributions.
- [ ] Review category budget limits.
- [ ] Select only unpaid posted card charges and allocate each to the correct funding source.
- [ ] Review spouse/third-party reimbursements separately; do not count expected deposits as actual cash.
- [ ] Review To Bills, To Other, Remaining, funding totals, transfers and projected balances.
- [ ] Compare Folio's plan against actual bank balances and payments; resolve issues and warnings.
- [ ] Queue and manually execute the necessary movements, recording initiation if using Payments.
- [ ] Close the reviewed reconciliation and prepare the next payday period.

## Troubleshooting

| Symptom | Check |
|---|---|
| Bill does not appear in the confirmation dropdown | Verify an open period contains the evidence due date. Use + Add new bill or create the correct period first. |
| Card charge is missing | Verify it is posted, in the search window, not a transfer/payment, not already assigned to another period, and that all pages were reviewed. |
| Debit budget differs from a spending report | Check funding sources, exclusions, category splits, date range and the separate planned amounts. |
| Paycheck remaining is too low | Check duplicated card subtotals, already-paid bills, wrong funding account and existing debit spending. |
| Card balance differs from selected charges | Selected charges are not a bank statement balance. Check previous payments, refunds and other outstanding charges. |
| Account projection looks too low after paying | The plan still includes recommendations that may have been executed. Review bank/queue records; do not pay twice. |
| A copied bill is not confirmed | Review the current statement and mark the amount confirmed; copied rows are intentionally estimates. |

The first period is a parallel reconciliation, not an instruction to move money. Keep the old worksheet for comparison until you have checked at least one full payday cycle and its bank reconciliation.
