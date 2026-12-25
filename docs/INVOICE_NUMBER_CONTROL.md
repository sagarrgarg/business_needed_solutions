# Invoice number control

GSTR-1 Table 13 ("Documents issued") reports, for each series and month, the first and last
number, the total and the cancelled count. Sales Invoice numbers therefore must not move to
another month and must not disappear. BNS keeps one rule: **a number belongs to the month in
which it was taken.**

Everything is set in **BNS Settings > Document Numbering**. System Manager can change it;
Accounts Manager can only read it. Nothing changes on a site until somebody switches it on.

## Amended Documents

*Give Amended Documents a New Number* makes an amended document take the next normal number
instead of the old number with `-1`.

- List the documents in *Documents*. *Add Major Documents* adds Sales Invoice, Purchase
  Invoice, Sales Order, Purchase Order, Delivery Note, Purchase Receipt, Quotation, Material
  Request, Journal Entry, Payment Entry and Stock Entry.
- On save, BNS writes a "Default Naming" rule for each listed document into Frappe's
  *Document Naming Settings > Amended Documents*. You never need to open that screen.
- A document removed from the list, or the switch turned off, loses only the rule BNS wrote.
  Rules somebody set in Frappe for other documents, and Frappe's own default, are never touched.
- Documents that are named by hand, by a field or by their own code (for example BOM or Salary
  Structure) are refused: they have no running number to continue.
- The table under the list shows the rule Frappe holds now and marks any document whose rule
  was changed in Frappe afterwards. Save the settings again to restore it.
- Documents already named with `-1` keep their names. Nothing is ever renamed.
- Location Based Series names work the same way: the amended document takes the next number of
  its location's series, and in a new fiscal year the new year's series.

## Unsubmitted Invoices

*Void Unsubmitted Invoices After Month End* covers Sales Invoices, including credit notes and
debit notes, dated on or after *Apply From*.

| Setting | Meaning |
|---|---|
| Apply From | First day of a month. Invoices dated earlier are never touched. |
| Days Allowed After Month End | 0 to 10 (the monthly GSTR-1 is due on the 11th). Start with 3. |
| Tell This Role | Who gets the warnings. Start with Accounts Manager. |

The **last day** for a draft is the last day of its month plus the days allowed. With 3 days, a
draft dated 18 November can be submitted, still dated November, up to and including
3 December. The dates are the site's dates, not the browser's.

- **The date stays in its month.** Saving or submitting a draft in a later month keeps its own
  date (BNS ticks *Edit Posting Date and Time*). Inside the same month ERPNext works as before.
- **A draft cannot move to another month**, forwards or backwards. Make a new invoice instead.
- **After the last day the month is closed** for that draft: saving or submitting it is refused,
  even before the nightly job has run.
- **A new invoice is dated in the current month.** A new or copied invoice dated in an earlier
  or later month is refused, even during the days allowed: those days are only for drafts that
  already exist.
- **An amended invoice** of the current month keeps its date. An amended invoice of an earlier
  month is dated today, with a message, and its due date and payment schedule are worked out
  again from today.
- **Every night** each draft of a closed month becomes **void**: it is discarded (Frappe's
  *Discard*). It keeps its number, shows as Cancelled, has no ledger entries, never goes to
  e-invoice, and cannot be edited, submitted or deleted. Its *Void Reason* says "Not submitted
  by …" and a comment is added. A night when the scheduler was down is made up the next night.
- **No deletion.** A covered invoice cannot be deleted, whether it is a draft, void or cancelled.
  To stop a draft, use *Discard*.
- **Warnings.** On the last day of a month and on its last allowed day, the chosen role gets one
  notification with the number of drafts still waiting. Nothing is sent when there are none.
- **On the form**, a draft of an earlier month says when it becomes void.
- Table 13 counts a void invoice as **cancelled**, in the month of its date, and the series
  stays one unbroken range.

> **A void invoice cannot be brought back.** If the sale still has to be billed, make a new
> invoice: it takes a new number in the current month.

Not covered: opening invoices, and invoices that carry another system's own number (for
example a marketplace's invoice number set by the e-commerce import). Those import, submit and
clean up as before, for any past month.

Other apps that delete a draft invoice ask `keeps_its_number(doctype, name)` first and discard
the draft instead while this rule covers it: POS Awesome (the delete button and the unprinted
drafts removed at shift close) and webshop (a never-invoiced parcel that comes back). Without
BNS, or with the rule off, they delete as before.

## Going live

1. Update the apps and migrate. Nothing changes yet.
2. In BNS Settings, tick *Give Amended Documents a New Number*, press *Add Major Documents* and
   save.
3. Set *Apply From* to the first day of the coming month and press *Show Older Drafts*. Clear
   every draft it lists by hand: submit it, or discard it.
4. Set *Days Allowed After Month End* to 3 and *Tell This Role*, then tick *Void Unsubmitted
   Invoices After Month End* and save.
5. After the first month end, compare GSTR-1 Table 13 with the Sales Invoice list for that month.

For developers: the code is `business_needed_solutions/overrides/invoice_number_control.py`,
the tests are `business_needed_solutions/tests/test_invoice_number_control.py`, and
`tests/scripts/check_lbs_amended_numbers.py` checks the six documents that Location Based Series
names (run it on a development site that has that app). The covered documents are listed once,
in `COVERED_DOCTYPES`, so self-invoices and job work challans can be added later.
