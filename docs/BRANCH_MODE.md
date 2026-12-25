# Branch mode: Location or Cost Center

Each site says what a "branch" is in **BNS Branch Accounting Settings > Branch > Branch Dimension**:

- **Location** (default): today's behaviour. Nothing changes for sites that never switch.
- **Cost Center**: a branch is an enabled leaf Cost Center. Location is still filled on every
  document as the branch's mirror, so reports and integrations that read `location`,
  `billing_location` or `lbs_location_code` keep working. Keep the *Location* Accounting
  Dimension enabled: disabled, ERPNext stops writing Location on new and reposted ledger rows.

Nothing switches or migrates on its own. No patch or migrate step changes `cost_center` values.

## What a branch Cost Center carries

Shown on Cost Center only in Cost Center mode:

| Field | Meaning |
| --- | --- |
| Branch Code | Same as the mirror Location's Location Code, so document numbers continue the same series. |
| Mirror Location | The Location this branch stands for (one per Location). |
| Linked Address / Linked Warehouse | As on the Location: company address, GSTIN, default warehouse. |
| GSTIN Primary | The branch used for GSTIN-level entries (e.g. GST reversal contra rows). |

`Warehouse.cost_center` gives a warehouse its branch. Child warehouses inherit their parent's.

## Switching a site

Do this on a copy of the site first. Everything happens in **BNS Branch Accounting Settings >
Branch > Branch Migration** (System Manager only), under the **Branch Migration** button group.
Save the form before pressing a button: each run reads the saved settings, runs in the
background (one at a time) and writes its report to *Last Migration Report*.

1. **Update and migrate** the apps (BNS, Location Based Series and any of ecom_import_tool,
   webshop, excom, accounts_intelligence, pazy_integration in use). Migrate only adds fields.

2. **Create the branch cost centres.** Attach a CSV with one row per branch Location as
   *Branch Map (CSV)*:

   ```csv
   location,company,cost_center_name,parent_cost_center,is_gstin_primary
   Branch One,Example Co,Branch One,,1
   ```

   Only `location` and `company` are required. Branch code, address and warehouse default to the
   Location's. Press *Create Branch Cost Centers*, read the plan, then press *Commit* in the
   report.

3. **Set Warehouse > Cost Center** wherever a warehouse is linked to more than one branch. The
   migration lists such warehouses and does not guess.

4. **Check the from-date.** Rows dated before *Migrate From Date* are never changed. Left blank,
   it is, for each company, the later of the Accounting Rewrite Cutoff and the day after that
   company's last closed period (submitted Period Closing Voucher or closed Accounting Period);
   with neither, every row is migrated. The effective date and its reason show under the field and at the top of every
   report. A date inside a closed period is refused: a Period Closing Voucher closes Profit and
   Loss per cost centre, so moving a closed year's rows would leave it not netting to zero per
   cost centre. Setup records with no date of their own (assets, POS profiles, templates and
   the like) say where things belong now, so they move whatever the from-date and are listed
   as setup records. Asset repairs and value adjustments follow the from-date by their own date.

5. **Dry run.** Press *Migrate: Dry Run* and read what it would change and what it would leave
   without a branch.

6. **Commit.** Press *Migrate: Commit* when nobody is posting. It waits until no Repost Item
   Valuation or Repost Payment Ledger is queued. It backs up every value it changes, never touches
   `modified`, never posts, cancels or reposts. It checks row counts; that each branch's ledger
   totals equal its Location's totals before the run plus only rows that had no branch; that no
   ledger row keeps a Location without its branch; and the trial balance, party balances and
   stock balances. Only when every check passes
   does it stamp *Branch Migration Verified On*. If someone posted while it ran, a check fails
   and the site stays unverified: run it again in a quiet moment (it only moves what is left).

7. **Switch.** Set Branch Dimension to *Cost Center*. The switch is refused until every coded
   Location has exactly one mirror branch with the same code and the migration is verified. Then
   set where each app finds its branch, where you use it:
   - Webshop Settings > Branch (Cost Center)
   - Ads Settings > Bill Branch Cost Center
   - Ecommerce Mapping: Cost Center per warehouse row and Default Company Cost Center
   - BNS Branch Accounting Settings > Asset in Transit Cost Center (for asset transfers)
   - Optionally *Block Manual Journal Entries Without a Branch*

8. **Watch** the *Unallocated Branch Entries* report: Profit and Loss rows on a blank or
   company-default cost centre, by month, account and voucher type.

## Going back

Set Branch Dimension back to *Location* (allowed at any time). To restore the old cost centres as
well, press *Undo Last Migration*: it shows what the last run would restore, then *Undo (Commit)*
restores it and clears *Branch Migration Verified On*. Press it again for an earlier run. Undo is
refused while Branch Dimension is *Cost Center*. *Migrate: Commit* may run again after the switch:
it only fills what is still unallocated, such as setup records added or missed later.

Undo restores each backed-up value that still holds the migrated value. It keeps any value
changed by hand since, and reports how many. Rows dated inside a period closed after the
migration (Period Closing Voucher or closed Accounting Period of their company) stay as they
are and are listed.

## Rows the migration cannot place

Rows without a Location get a branch only when it is certain:
- item, tax and other child rows of a document that has a Location, when the row's cost centre
  is blank or the company default: the document's branch and its mirror Location, as new
  documents get them. ERPNext rebuilds the ledger from these rows on a repost, so a row left on
  the default cost centre would move its ledger lines back;
- Stock Entry rows, from their warehouse;
- Stock Reconciliation and Payment Entry, when everything is in one branch.

Everything else is listed by voucher type. Internal sales take `billing_branch` from
`billing_location`, else from `custom_destination`, only when that is exactly a Location's name.
The rest are listed and left alone.

## Point of sale

POS Awesome invoices take their branch from the POS Profile's Cost Center. In Location mode,
nothing fills the Location of a POS Awesome invoice; on a site running Location Based Series it
is refused with "Select Location before Saving".
