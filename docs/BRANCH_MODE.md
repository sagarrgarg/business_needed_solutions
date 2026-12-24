# Branch mode: Location or Cost Center

Each site says what a "branch" is in **BNS Branch Accounting Settings > Branch > Branch Dimension**:

- **Location** (default): today's behaviour. Nothing changes for sites that never switch.
- **Cost Center**: a branch is an enabled leaf Cost Center. Location is still filled on every
  document as the branch's mirror, so reports and integrations that read `location`,
  `billing_location` or `lbs_location_code` keep working.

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

Do this on a copy of the site first. Every step below is a dry run unless `--commit` is given.

1. **Update and migrate** the apps (BNS, Location Based Series and any of ecom_import_tool,
   webshop, excom, accounts_intelligence, pazy_integration in use). Migrate only adds fields.

2. **Create the branch cost centres.** Write a CSV with one row per branch Location:

   ```csv
   location,company,cost_center_name,parent_cost_center,is_gstin_primary
   Branch One,Example Co,Branch One,,1
   ```

   Only `location` and `company` are required. Branch code, address and warehouse default to the
   Location's. Run it as a dry run, read the plan, then commit:

   ```bash
   bench --site SITE branch-create-cost-centers --file map.csv
   bench --site SITE branch-create-cost-centers --file map.csv --commit
   ```

3. **Set Warehouse > Cost Center** wherever a warehouse is linked to more than one branch. The
   migration lists such warehouses and does not guess.

4. **Dry-run the migration** and read what it would change and what it would leave without a
   branch:

   ```bash
   bench --site SITE branch-migrate                      # optional: --from-date YYYY-MM-DD
   ```

5. **Commit the migration** in a quiet window:

   ```bash
   bench --site SITE set-maintenance-mode on             # also: no reposts queued
   bench --site SITE branch-migrate --commit
   bench --site SITE set-maintenance-mode off
   ```

   It backs up every value it changes, never touches `modified`, never posts, cancels or reposts.
   It checks row counts, ledger totals per cost centre, the trial balance, party balances and stock
   balances. Only when every check passes does it stamp *Branch Migration Verified On*.

6. **Switch.** Set Branch Dimension to *Cost Center* (System Manager only). The switch is refused
   until every coded Location has exactly one mirror branch with the same code and the migration
   is verified. Then set where each app finds its branch, where you use it:
   - Webshop Settings > Branch (Cost Center)
   - Ads Settings > Bill Branch Cost Center
   - Ecommerce Mapping: Cost Center per warehouse row and Default Company Cost Center
   - BNS Branch Accounting Settings > Asset in Transit Cost Center (for asset transfers)
   - Optionally *Block Manual Journal Entries Without a Branch*

7. **Watch** the *Unallocated Branch Entries* report: Profit and Loss rows on a blank or
   company-default cost centre, by month, account and voucher type.

## Going back

Set Branch Dimension back to *Location* (allowed at any time). To restore the old cost centres as
well:

```bash
bench --site SITE set-maintenance-mode on
bench --site SITE branch-migrate-undo                    # dry run; --run RUN_ID for one run
bench --site SITE branch-migrate-undo --commit
bench --site SITE set-maintenance-mode off
```

Undo restores each backed-up value that still holds the migrated value. It keeps any value
changed by hand since, and reports how many.

## Rows the migration cannot place

Rows without a Location get a branch only when it is certain:
- Stock Entry rows, from their warehouse;
- Stock Reconciliation and Payment Entry, when everything is in one branch.

Everything else is listed by voucher type. Internal sales take `billing_branch` from
`billing_location`, else from `custom_destination`, only when that is exactly a Location's name.
The rest are listed and left alone.

## Point of sale

POS Awesome invoices take their branch from the POS Profile's Cost Center. In Location mode,
nothing fills the Location of a POS Awesome invoice; on a site running Location Based Series it
is refused with "Select Location before Saving".
