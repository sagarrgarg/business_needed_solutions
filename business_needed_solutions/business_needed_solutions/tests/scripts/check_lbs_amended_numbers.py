"""Run on a development site that has location_based_series (python <this file> <site>).

Full amend flow for the six LBS-named documents, and a December
invoice amended in January (new fiscal year code, today's date). Rolled back."""
import frappe
from frappe.tests.classes.context_managers import freeze_time

import sys
frappe.init(sys.argv[1] if len(sys.argv) > 1 else "test2.localhost"); frappe.connect()
frappe.flags.in_test = True
frappe.set_user("Administrator")
from location_based_series.tests import test_lbs_current_behaviour as lbs
from business_needed_solutions.business_needed_solutions.overrides import invoice_number_control as inc

six = ("Sales Invoice", "Purchase Invoice", "Sales Order", "Purchase Order", "Delivery Note", "Purchase Receipt")
ok = True
try:
    lbs._ensure_location(lbs.LOC_A, lbs.CODE_A, lbs.ADDR_A, lbs.WH_A)
    lbs._ensure_stock(lbs.WH_A)
    inc.sync_amended_naming(old=[], new=list(six))

    def amend(doc):
        doc = frappe.get_doc(doc.doctype, doc.name)
        doc.cancel()
        new = frappe.copy_doc(doc)
        new.amended_from = doc.name
        new.docstatus = 0
        new.insert(ignore_permissions=True)
        return new

    with freeze_time("2026-12-10 10:00:00"):
        for dt in six:
            d = lbs.make_doc(dt)
            d.submit()
            a = amend(d)
            prefix, n = lbs.series_parts(d.name)
            aprefix, an = lbs.series_parts(a.name)
            good = aprefix == prefix and an == n + 1
            ok &= good
            print(f"{dt:18} {d.name:16} -> {a.name:16} {'OK' if good else 'WRONG'}")

    # December invoice amended in January, with the void rule on.
    s = frappe.get_single("BNS Settings")
    s.update({"void_unsubmitted_invoices": 1, "void_apply_from": "2026-12-01", "void_days_after_month_end": 3})
    s.save()
    with freeze_time("2026-12-10 10:00:00"):
        si = lbs.make_doc("Sales Invoice")
        si.submit()
    with freeze_time("2027-01-05 10:00:00"):
        a = amend(si)
    good = str(a.posting_date) == "2027-01-05" and a.name.startswith(f"SI{lbs.CODE_A}27-")
    ok &= good
    print(f"Dec->Jan amend    {si.name:16} -> {a.name:16} dated {a.posting_date} {'OK' if good else 'WRONG'}")
except Exception:
    import traceback; traceback.print_exc(); ok = False
finally:
    frappe.db.rollback()
print("RESULT", "PASS" if ok else "FAIL")
