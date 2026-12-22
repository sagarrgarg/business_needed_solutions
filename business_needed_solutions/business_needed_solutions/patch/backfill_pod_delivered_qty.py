# Copyright (c) 2026, Business Needed Solutions
# License: Commercial

"""
Backfill the quantity side of Proof of Delivery on submitted Sales Invoices.

POD now carries Invoice Qty / Delivered Qty / Difference Qty and derives the
status from them. Invoices already marked in the old status-only way need a
quantity so they stay complete:

  Delivered            -> Delivered Qty = Invoice Qty
  Not Delivered        -> Delivered Qty = 0 (already the default)
  Partially Delivered  -> left at 0; the real qty is unknown, so it shows up
                          as pending until someone enters it

Invoice Qty and Difference Qty are filled for every submitted invoice.
Nothing here touches `modified`.
"""

import frappe


def execute():
	# Migrate syncs fixtures after post-model-sync patches, so the new custom
	# fields may not have their columns yet.
	if not frappe.db.has_column("Sales Invoice", "bns_pod_delivered_qty"):
		from frappe.utils.fixtures import sync_fixtures

		sync_fixtures(app="business_needed_solutions")
		frappe.clear_cache(doctype="Sales Invoice")

	if not frappe.db.has_column("Sales Invoice", "bns_pod_delivered_qty"):
		return

	frappe.db.sql(
		"""
		UPDATE `tabSales Invoice`
		SET bns_pod_delivered_qty = total_qty
		WHERE docstatus = 1
		  AND bns_pod_status = 'Delivered'
		  AND IFNULL(bns_pod_delivered_qty, 0) = 0
		"""
	)
	frappe.db.sql(
		"""
		UPDATE `tabSales Invoice`
		SET bns_pod_invoice_qty = total_qty,
		    bns_pod_difference_qty = total_qty - IFNULL(bns_pod_delivered_qty, 0)
		WHERE docstatus = 1
		"""
	)
