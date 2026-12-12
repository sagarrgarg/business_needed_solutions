# MSME (sigzen_msme) into BNS — plan

Owner 2026-12-12: "all features of msme sigzen in bns, keep field names same, some new features we use already in bns".
Source: apps/sigzen_msme @ a5d17be (Sigzen-Team, not changed). Target: BNS `main` @ 9057de6.

## Inventory

| sigzen_msme | What | BNS today | Decision |
|---|---|---|---|
| DocType `MSME Registration Detail` (child) | effective_from/to, msme_registered, msme_registration_no, msme_type, msme_contract_done | — | port, same names, module BNS |
| DocType `MSME Settings` (single) | yes / no (payable days with / without contract), interest %, msme_detail_source | — | port, same names; defaults 45 / 15 days |
| DocType `MSME Details` (child) | older copy of the row, used by nothing, 0 rows on erp16 / frappe.localhost | — | skip (dead) |
| Custom fields Supplier `custom_msme_details_tab`, `custom_msme_details`; Address `custom_license_details_tab`, `custom_msme_details` | where the rows live | — | port, same names |
| Report `MSME Non-Compliance` | Micro/Small bills paid late or unpaid past due; disallowed amount, interest | — | port; fixes below |
| doc_events Supplier/Address validate (`msme_validation`) | to ≥ from; no duplicate; no two types over overlapping dates | — | port |
| doctype_js supplier.js / address.js | show the tab of the configured source | BNS has bns_supplier.js / address.js | merge into BNS's |
| patches create / backfill / remove_flat / migrate_reg_detail | flat fields → rows; from_date → effective_from | — | one guarded BNS patch: backfill + column copy, never deletes |
| install / uninstall hooks | create fields / delete own fields | — | replaced by ownership rules below |
| CI workflows, README | Sigzen deploys | — | skip |
| — | Company MSME no / type (own company, on prints) | `bns_msme_no`, `bns_msme_type` | keep (BNS's) |
| — | Supplier MSME certificate | `bns_msme_certificate`, shown on removed flat field | keep name; move into the MSME tab, shown when a row is registered |

Report fixes (small, owner's "you choose"): payable days 0 / unset → statutory 45 (contract) / 15 (no contract)
(MSMED Act s.15); invoice amount = rounded total, else grand total (rounding off gave 0).

## Ownership of same-name records (both apps can be installed)

- DocTypes / Report: both apps ship the same names; the last app to sync owns the record's module. Uninstall:
  - of sigzen_msme: BNS `before_app_uninstall` moves the doctypes and report to BNS's module and makes the
    custom fields again (sigzen's own before_uninstall deletes them; a Table field has no column, rows stay).
  - of BNS while sigzen_msme stays: BNS `before_uninstall` moves them (and any of the custom fields BNS owns) to
    the Sigzen Msme module first.
  Frappe's remove_app deletes by module, so neither uninstall drops the table or a row.
- Custom fields: BNS creates one only when missing (patch, after_install, after_migrate), never updates or deletes
  one that exists — sigzen_msme's stay sigzen's. Not in BNS fixtures (fixture sync would overwrite).
- Validation hook / form scripts run in both apps when both are installed: same checks, same result.

## Data migration

`patch.msme_take_over` (post_model_sync, idempotent): makes missing fields; copies `from_date / to_date /
contract_done` into the new columns where present and empty; backfills a row per supplier from the flat fields
`custom_msme_registered / _registration_no / _type / custom_contract_done` when those columns exist and the supplier
has no row (effective_from = fiscal year start). It never drops a column or deletes a field.

## Tests (test3.localhost)

Unit (mocked): validation rules; effective row pick; due date incl. 45 / 15 fallback; report rows from mocked
invoices and payments; ownership moves (claim / release, other app ignored); fields created only when missing.
Both-apps run on test3: install sigzen_msme, migrate, add rows, uninstall sigzen_msme → doctype, fields and rows
remain (BNS's); BNS-only behaviour checked with sigzen_msme absent.
