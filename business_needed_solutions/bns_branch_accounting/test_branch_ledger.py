"""Cost Center branch mode: every ledger row carries the branch.

Covers the spec's "Done means" for the ledger: invoices, delivery notes and
receipts with their returns, orders, internal DN->PR and SI->PI built through
the BNS mappers, cancelling, reposting (Repost Item Valuation and Repost
Accounting Ledger), asset transfer cost centres, and a Location mode control.

Document numbers come from Location Based Series, so the module is skipped on
a site without it. Made-up data only.

    bench --site <site> run-tests --app business_needed_solutions \
        --module business_needed_solutions.bns_branch_accounting.test_branch_ledger
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.utils import flt

from business_needed_solutions.bns_branch_accounting import branch
from business_needed_solutions.bns_branch_accounting.test_branch_dimension import (
	ABBR,
	ADDR_A,
	ADDR_B,
	COMPANY,
	LOC_A,
	LOC_B,
	ROOT_CC,
	WH_A,
	WH_B,
	WH_PARENT,
	BranchTestBase,
	set_mode,
)

ITEM = "_Test Trading Goods 1"
CUSTOMER = "_Test Registered Customer"
SUPPLIER = "_Test Registered Supplier"
POSTING_DATE = "2026-12-10"
FREIGHT = f"Freight and Forwarding Charges - {ABBR}"
TRANSIT_CC_NAME = "BNS Branch Test Asset Transit"
INTERNAL_CUSTOMER = "_Test BNS Branch Internal Customer"
INTERNAL_SUPPLIER = "_Test BNS Branch Internal Supplier"
IGST_ROW = {
	"charge_type": "On Net Total",
	"account_head": f"Output Tax IGST - {ABBR}",
	"description": "IGST",
	"rate": 18,
}

SALES = ("Sales Invoice", "Sales Order", "Delivery Note")


def lbs_installed():
	return "location_based_series" in frappe.get_installed_apps()


def ensure_stock(warehouse, qty=50):
	"""Material Receipt so stock documents can be submitted (Location mode)."""
	from erpnext.stock.utils import get_stock_balance

	if get_stock_balance(ITEM, warehouse, POSTING_DATE) >= qty / 2:
		return
	se = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt",
			"company": COMPANY,
			"posting_date": "2026-12-01",
			"set_posting_time": 1,
			"items": [
				{"item_code": ITEM, "qty": qty, "t_warehouse": warehouse, "basic_rate": 50, "conversion_factor": 1}
			],
		}
	)
	se.insert(ignore_permissions=True)
	se.submit()


def make_doc(doctype, cost_center=None, warehouse=WH_A, location=None, save=True, taxes=True, **extra):
	# taxes: True = a freight row, False = none, a list = those rows.
	"""A minimal document of `doctype` on a branch cost centre (or a Location)."""
	item = {"item_code": ITEM, "qty": 1, "rate": 100, "conversion_factor": 1}
	doc = {"doctype": doctype, "company": COMPANY, "currency": "INR"}
	if cost_center:
		doc["cost_center"] = cost_center
	if location:
		doc["location"] = location
	if doctype in SALES:
		doc["customer"] = CUSTOMER
	else:
		doc["supplier"] = SUPPLIER

	if doctype in ("Sales Order", "Purchase Order"):
		key = "delivery_date" if doctype == "Sales Order" else "schedule_date"
		doc.update({"transaction_date": POSTING_DATE, key: POSTING_DATE})
		item[key] = POSTING_DATE
	else:
		doc.update({"posting_date": POSTING_DATE, "set_posting_time": 1})
	if doctype in ("Sales Invoice", "Purchase Invoice"):
		doc.update({"due_date": POSTING_DATE, "update_stock": 0})
	if doctype == "Purchase Invoice":
		doc.update({"bill_no": frappe.generate_hash(length=8), "bill_date": POSTING_DATE})
	if doctype in ("Delivery Note", "Purchase Receipt", "Sales Order", "Purchase Order"):
		item["warehouse"] = warehouse
	if doctype == "Purchase Receipt":
		item["received_qty"] = 1
	doc["items"] = [item]
	if isinstance(taxes, list):
		doc["taxes"] = taxes
	elif taxes:
		doc["taxes"] = [
			{
				"charge_type": "Actual",
				"account_head": FREIGHT,
				"description": "Freight",
				"tax_amount": 10,
				**({"category": "Total", "add_deduct_tax": "Add"} if doctype not in SALES else {}),
			}
		]
	doc.update(extra)
	d = frappe.get_doc(doc)
	if save:
		d.insert(ignore_permissions=True)
	return d


def gl_rows(doc, **filters):
	return frappe.get_all(
		"GL Entry",
		filters={"voucher_type": doc.doctype, "voucher_no": doc.name, **filters},
		fields=["name", "account", "cost_center", "location", "is_cancelled", "debit", "credit"],
	)


def ple_rows(doc, **filters):
	return frappe.get_all(
		"Payment Ledger Entry",
		filters={"voucher_type": doc.doctype, "voucher_no": doc.name, **filters},
		fields=["name", "account", "cost_center", "delinked"],
	)


class LedgerBase(BranchTestBase):
	@classmethod
	def setUpClass(cls):
		if not lbs_installed():
			raise unittest.SkipTest("Location Based Series is not installed (document numbers need it)")
		super().setUpClass()
		cls.saved_mode = frappe.db.get_single_value(branch.SETTINGS, "branch_dimension")
		ensure_stock(WH_A)
		ensure_stock(WH_B)
		frappe.db.commit()

	def setUp(self):
		set_mode("Cost Center")
		frappe.db.set_value("Warehouse", WH_PARENT, "cost_center", None)
		frappe.db.set_value("Warehouse", WH_A, "cost_center", self.cc_a)
		frappe.db.set_value("Warehouse", WH_B, "cost_center", self.cc_b)

	def tearDown(self):
		super().tearDown()  # rollback
		# Explicit restore, in case anything under test committed.
		if frappe.db.get_single_value(branch.SETTINGS, "branch_dimension") != self.saved_mode:
			frappe.db.set_single_value(branch.SETTINGS, "branch_dimension", self.saved_mode)
			frappe.db.commit()
		branch.clear_branch_cache()

	# -- assertions -------------------------------------------------------------------------

	def assertRowsOnBranch(self, rows, cc, location, label=""):
		self.assertTrue(rows, f"{label}: no ledger rows")
		for r in rows:
			self.assertEqual(r.cost_center, cc, f"{label}: {r}")
			if "location" in r:
				self.assertEqual(r.location, location, f"{label}: {r}")

	def assertDocOnBranch(self, doc, cc, location):
		self.assertEqual(doc.cost_center, cc)
		self.assertEqual(doc.location, location)
		for table in ("items", "taxes"):
			rows = doc.get(table) or []
			self.assertTrue(rows or table == "taxes", f"{doc.doctype} has no {table}")
			for r in rows:
				self.assertEqual(r.cost_center, cc, f"{doc.doctype} {table} row {r.idx}")
				self.assertEqual(r.location, location, f"{doc.doctype} {table} row {r.idx}")

	def assertLedgerOnBranch(self, doc, cc, location, **filters):
		self.assertRowsOnBranch(gl_rows(doc, **filters), cc, location, f"GL {doc.doctype} {doc.name}")
		if doc.doctype in ("Sales Invoice", "Purchase Invoice"):
			self.assertRowsOnBranch(ple_rows(doc), cc, location, f"PLE {doc.doctype} {doc.name}")


# ---------------------------------------------------------------------------
# A. Every ledger row carries the branch
# ---------------------------------------------------------------------------


class TestDocumentLedger(LedgerBase):
	def _submitted(self, doctype, cc, warehouse):
		d = make_doc(doctype, cost_center=cc, warehouse=warehouse)
		self.assertDocOnBranch(d, cc, LOC_A if cc == self.cc_a else LOC_B)
		d.submit()
		return d

	def test_invoices_and_stock_documents(self):
		for doctype in ("Sales Invoice", "Purchase Invoice", "Delivery Note", "Purchase Receipt"):
			with self.subTest(doctype=doctype):
				d = self._submitted(doctype, self.cc_b, WH_B)
				self.assertLedgerOnBranch(d, self.cc_b, LOC_B)

	def test_round_off_row_carries_branch(self):
		# ERPNext posts the round-off row on the invoice's header cost centre
		# (accounts_controller / sales_invoice make_gle_for_rounding_adjustment).
		for doctype in ("Sales Invoice", "Purchase Invoice"):
			with self.subTest(doctype=doctype):
				d = make_doc(doctype, cost_center=self.cc_b, warehouse=WH_B, save=False)
				d.items[0].rate = 99.67
				d.insert(ignore_permissions=True)
				d.submit()
				self.assertTrue(flt(d.rounding_adjustment), d.rounding_adjustment)
				rows = gl_rows(d)
				self.assertIn(frappe.get_cached_value("Company", COMPANY, "round_off_account"), {r.account for r in rows})
				self.assertLedgerOnBranch(d, self.cc_b, LOC_B)

	def test_returns(self):
		from erpnext.accounts.doctype.purchase_invoice.purchase_invoice import make_debit_note
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return as si_return
		from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as dn_return
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_return

		makers = {
			"Sales Invoice": si_return,
			"Purchase Invoice": make_debit_note,
			"Delivery Note": dn_return,
			"Purchase Receipt": make_purchase_return,
		}
		for doctype, maker in makers.items():
			with self.subTest(doctype=doctype):
				original = self._submitted(doctype, self.cc_a, WH_A)
				ret = maker(original.name)
				ret.posting_date = POSTING_DATE
				ret.set_posting_time = 1
				if doctype == "Purchase Invoice":
					ret.bill_no = frappe.generate_hash(length=8)
				ret.insert(ignore_permissions=True)
				self.assertDocOnBranch(ret, self.cc_a, LOC_A)
				ret.submit()
				self.assertLedgerOnBranch(ret, self.cc_a, LOC_A)

	def test_orders_carry_branch(self):
		for doctype in ("Sales Order", "Purchase Order"):
			with self.subTest(doctype=doctype):
				d = make_doc(doctype, cost_center=self.cc_b, warehouse=WH_B)
				self.assertTrue(d.taxes)
				self.assertDocOnBranch(d, self.cc_b, LOC_B)
				d.submit()
				self.assertDocOnBranch(frappe.get_doc(doctype, d.name), self.cc_b, LOC_B)


# Phase 2 (GL rewrite) on, so the BNS rewrite path is what posts the rows.
INTERNAL_SETTINGS = {
	"internal_transfer_cutoff_fy": "_Test Fiscal Year 2026",
	"accounting_rewrite_cutoff_fy": "_Test Fiscal Year 2026",
	"stock_in_transit_account": f"Earnest Money - {ABBR}",
	"internal_sales_transfer_account": f"Service - {ABBR}",
	"internal_purchase_transfer_account": f"Miscellaneous Expenses - {ABBR}",
	"internal_branch_debtor_account": f"Debtors - {ABBR}",
	"internal_branch_creditor_account": f"Creditors - {ABBR}",
	"allow_different_gstin_dn_to_pr": 1,
}


class TestInternalTransferLedger(LedgerBase):
	def setUp(self):
		super().setUp()
		for field, value in INTERNAL_SETTINGS.items():
			frappe.db.set_single_value(branch.SETTINGS, field, value)
		if not frappe.db.exists("Customer", INTERNAL_CUSTOMER):
			frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": INTERNAL_CUSTOMER,
					"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
					"territory": frappe.db.get_value("Territory", {"is_group": 0}),
					"gst_category": "Unregistered",
					"is_bns_internal_customer": 1,
					"bns_represents_company": COMPANY,
				}
			).insert(ignore_permissions=True)
		if not frappe.db.exists("Supplier", INTERNAL_SUPPLIER):
			frappe.get_doc(
				{
					"doctype": "Supplier",
					"supplier_name": INTERNAL_SUPPLIER,
					"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}),
					"gst_category": "Unregistered",
					"is_bns_internal_supplier": 1,
					"bns_represents_company": COMPANY,
				}
			).insert(ignore_permissions=True)
		# Each branch address belongs to the internal parties, as on a live site.
		for address in (ADDR_A, ADDR_B):
			addr = frappe.get_doc("Address", address)
			for link_doctype, link_name in (("Customer", INTERNAL_CUSTOMER), ("Supplier", INTERNAL_SUPPLIER)):
				if not addr.has_link(link_doctype, link_name):
					addr.append("links", {"link_doctype": link_doctype, "link_name": link_name})
			addr.save(ignore_permissions=True)

	def _sender(self, doctype, **extra):
		return make_doc(
			doctype,
			cost_center=self.cc_a,
			warehouse=WH_A,
			taxes=extra.pop("taxes", False),
			customer=INTERNAL_CUSTOMER,
			is_bns_internal_customer=1,  # the form fetches it from the customer
			billing_branch=self.cc_b,
			customer_address=ADDR_B,  # the form sets it from the billing branch
			**extra,
		)

	def _receive(self, target, **extra):
		target.cost_center = self.cc_b
		target.posting_date = POSTING_DATE
		target.set_posting_time = 1
		# The mapper copies the selling price list; the test price lists are one-sided.
		target.buying_price_list = "Standard Buying"
		for row in target.items:
			row.warehouse = WH_B
		target.update(extra)
		target.insert(ignore_permissions=True)
		target.submit()
		return target

	def assertRewritten(self, doc, account):
		self.assertIn(account, {r.account for r in gl_rows(doc)}, f"BNS rewrite did not run on {doc.name}")

	def assertPairOnBranches(self, sender, receiver):
		"""Sender rows on the sender branch, receiver rows on the receiver branch,
		before and after cancelling (receiver first, as BNS requires)."""
		self.assertLedgerOnBranch(sender, self.cc_a, LOC_A)
		self.assertLedgerOnBranch(receiver, self.cc_b, LOC_B)
		receiver.reload()
		receiver.cancel()
		sender.reload()
		sender.cancel()
		self.assertRowsOnBranch(gl_rows(sender), self.cc_a, LOC_A, f"cancelled {sender.name}")
		self.assertRowsOnBranch(gl_rows(receiver), self.cc_b, LOC_B, f"cancelled {receiver.name}")
		self.assertFalse(gl_rows(sender, is_cancelled=0) + gl_rows(receiver, is_cancelled=0))

	def test_dn_to_pr(self):
		from business_needed_solutions.bns_branch_accounting.utils import make_bns_internal_purchase_receipt

		# The branches have different GSTINs: the DN carries the per-document
		# opt-in that routes it as a DN->PR transfer.
		dn = self._sender("Delivery Note", bns_allow_diff_gstin_dn_pr=1)
		dn.submit()
		pr = make_bns_internal_purchase_receipt(dn.name)
		# Like its DN, the transfer is untaxed: drop the default purchase template.
		pr.taxes_and_charges = None
		pr.set("taxes", [])
		pr = self._receive(pr)
		self.assertRewritten(dn, INTERNAL_SETTINGS["stock_in_transit_account"])
		self.assertRewritten(pr, INTERNAL_SETTINGS["stock_in_transit_account"])
		self.assertPairOnBranches(dn, pr)

	def test_si_to_pi(self):
		from business_needed_solutions.bns_branch_accounting.utils import make_bns_internal_purchase_invoice

		si = self._sender("Sales Invoice", taxes=[IGST_ROW])
		si.submit()
		pi = self._receive(make_bns_internal_purchase_invoice(si.name), bill_date=POSTING_DATE)
		self.assertRewritten(si, INTERNAL_SETTINGS["internal_sales_transfer_account"])
		self.assertRewritten(pi, INTERNAL_SETTINGS["internal_purchase_transfer_account"])
		self.assertPairOnBranches(si, pi)

	def test_si_to_pr(self):
		from business_needed_solutions.bns_branch_accounting.utils import (
			make_bns_internal_purchase_receipt_from_si,
		)

		si = self._sender("Sales Invoice", taxes=[IGST_ROW], update_stock=1)
		si.submit()
		pr = self._receive(make_bns_internal_purchase_receipt_from_si(si.name))
		self.assertRewritten(pr, INTERNAL_SETTINGS["stock_in_transit_account"])
		self.assertPairOnBranches(si, pr)


class TestAssetTransferCostCentres(LedgerBase):
	"""Dispatch, receipt, cancel receipt, cancel dispatch through the BNS hooks.

	Only the document plumbing is patched (which rows hold an asset, the Asset
	Movement records); the cost-centre moves are the real code.
	"""

	ASSET = "_T-Asset-00002"

	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Asset", self.ASSET):
			self.skipTest("test asset not present on this site")
		if not frappe.db.exists("Cost Center", f"{TRANSIT_CC_NAME} - {ABBR}"):
			frappe.get_doc(
				{
					"doctype": "Cost Center",
					"cost_center_name": TRANSIT_CC_NAME,
					"parent_cost_center": ROOT_CC,
					"company": COMPANY,
					"is_group": 0,
				}
			).insert(ignore_permissions=True)
		self.transit = f"{TRANSIT_CC_NAME} - {ABBR}"
		frappe.db.set_single_value(branch.SETTINGS, "asset_in_transit_cost_center", self.transit)
		frappe.db.set_value(
			"Asset",
			self.ASSET,
			{
				"cost_center": self.cc_a,
				"bns_in_transit": 0,
				"bns_dispatch_cost_center": None,
				"bns_pre_transfer_cost_center": None,
			},
			update_modified=False,
		)
		self.sender = frappe._dict(
			doctype="Delivery Note",
			name="BNS-TEST-ASSET-DN",
			company=COMPANY,
			posting_date=POSTING_DATE,
			billing_branch=self.cc_b,
			billing_location=LOC_B,
		)
		self.receiver = frappe._dict(
			doctype="Purchase Receipt",
			name="BNS-TEST-ASSET-PR",
			company=COMPANY,
			posting_date=POSTING_DATE,
			cost_center=self.cc_b,
		)

	def _asset(self):
		return frappe.db.get_value(
			"Asset",
			self.ASSET,
			["cost_center", "bns_in_transit", "bns_dispatch_cost_center", "bns_pre_transfer_cost_center"],
			as_dict=True,
		)

	def _plumbing(self):
		from business_needed_solutions.bns_branch_accounting import utils

		rows = [{"asset": self.ASSET, "item": frappe._dict()}]
		return (
			patch.object(utils, "_bns_asset_transfer_active", return_value=True),
			patch.object(utils, "is_bns_internal_transfer", return_value=True),
			patch.object(utils, "_voucher_owns_sle", return_value=True),
			patch.object(utils, "is_after_accounting_rewrite_cutoff", return_value=True),
			patch.object(utils, "_bns_asset_transfer_rows", return_value=rows),
			patch.object(utils, "_bns_create_asset_movement", return_value="AM-TEST"),
			patch.object(utils, "_bns_cancel_movements_for", return_value={self.ASSET}),
			patch.object(utils, "_bns_in_transit_location", return_value="BNS In Transit"),
		)

	def test_dispatch_receipt_and_both_cancels(self):
		from contextlib import ExitStack

		from business_needed_solutions.bns_branch_accounting import utils

		with ExitStack() as stack:
			for p in self._plumbing():
				stack.enter_context(p)

			utils.bns_guard_asset_in_transit(self.sender)
			utils.bns_create_asset_transfer_movement(self.sender)
			a = self._asset()
			self.assertEqual(a.cost_center, self.transit, "dispatch: in transit")
			self.assertEqual(a.bns_dispatch_cost_center, self.cc_a)

			utils.bns_apply_asset_transfer(self.receiver)
			a = self._asset()
			self.assertEqual(a.cost_center, self.cc_b, "receipt: receiver branch")
			self.assertEqual(a.bns_pre_transfer_cost_center, self.transit)
			self.assertEqual(a.bns_dispatch_cost_center, self.cc_a, "sender kept for a dispatch cancel")
			self.assertFalse(a.bns_in_transit)

			utils.bns_revert_asset_transfer(self.receiver)
			a = self._asset()
			self.assertEqual(a.cost_center, self.transit, "cancel receipt: back in transit")
			self.assertFalse(a.bns_pre_transfer_cost_center)
			self.assertTrue(a.bns_in_transit)

			utils.bns_cancel_asset_transfer_movement(self.sender)
			a = self._asset()
			self.assertEqual(a.cost_center, self.cc_a, "cancel dispatch: back to sender")
			self.assertFalse(a.bns_dispatch_cost_center)
			self.assertFalse(a.bns_in_transit)


# ---------------------------------------------------------------------------
# B. Cancelling keeps the branch
# ---------------------------------------------------------------------------


class TestCancelLedger(LedgerBase):
	def test_reversing_rows_keep_branch(self):
		for doctype in ("Sales Invoice", "Purchase Invoice", "Delivery Note", "Purchase Receipt"):
			with self.subTest(doctype=doctype):
				d = make_doc(doctype, cost_center=self.cc_a, warehouse=WH_A)
				d.submit()
				before = gl_rows(d)
				d.cancel()
				after = gl_rows(d)
				self.assertEqual(len(after), 2 * len(before), after)  # originals + reversals
				self.assertTrue(all(r.is_cancelled for r in after))
				self.assertRowsOnBranch(after, self.cc_a, LOC_A, f"cancelled {doctype}")


# ---------------------------------------------------------------------------
# C. Reposting keeps the branch
# ---------------------------------------------------------------------------


class TestRepostLedger(LedgerBase):
	def test_repost_item_valuation_regenerates_on_branch(self):
		from erpnext.accounts.utils import _delete_accounting_ledger_entries
		from erpnext.stock.doctype.repost_item_valuation.repost_item_valuation import repost

		for doctype, cc, wh, loc in (
			("Delivery Note", self.cc_a, WH_A, LOC_A),
			("Purchase Receipt", self.cc_b, WH_B, LOC_B),
		):
			with self.subTest(doctype=doctype):
				d = make_doc(doctype, cost_center=cc, warehouse=wh)
				d.submit()
				old = {r.name for r in gl_rows(d)}
				self.assertTrue(old)
				# A lost ledger: the repost must rebuild it.
				_delete_accounting_ledger_entries(d.doctype, d.name)

				riv = frappe.get_doc(
					{
						"doctype": "Repost Item Valuation",
						"based_on": "Transaction",
						"voucher_type": d.doctype,
						"voucher_no": d.name,
						"posting_date": d.posting_date,
						"posting_time": d.posting_time,
						"company": COMPANY,
						"allow_negative_stock": 1,
					}
				)
				riv.flags.dont_run_in_test = True  # run it here, synchronously
				riv.insert(ignore_permissions=True)
				riv.submit()
				repost(riv)
				self.assertEqual(frappe.db.get_value("Repost Item Valuation", riv.name, "status"), "Completed")

				rows = gl_rows(d, is_cancelled=0)
				self.assertTrue(rows)
				self.assertFalse(old & {r.name for r in rows}, "ledger was not regenerated")
				self.assertRowsOnBranch(rows, cc, loc, f"reposted {doctype}")

	def test_repost_accounting_ledger_regenerates_on_branch(self):
		for doctype in ("Sales Invoice", "Purchase Invoice"):
			with self.subTest(doctype=doctype):
				d = make_doc(doctype, cost_center=self.cc_b, warehouse=WH_B)
				d.submit()
				old = {r.name for r in gl_rows(d)}

				ral = frappe.new_doc("Repost Accounting Ledger")
				ral.company = COMPANY
				ral.delete_cancelled_entries = 1
				ral.append("vouchers", {"voucher_type": d.doctype, "voucher_no": d.name})
				ral.insert(ignore_permissions=True)
				ral.submit()  # in tests the repost runs in the foreground, inside this transaction
				self.assertEqual(frappe.db.get_value("Repost Accounting Ledger", ral.name, "status"), "Completed")

				rows = gl_rows(d)
				self.assertTrue(rows)
				self.assertFalse(old & {r.name for r in rows}, "ledger was not regenerated")
				self.assertLedgerOnBranch(d, self.cc_b, LOC_B)


# ---------------------------------------------------------------------------
# D. Location mode control
# ---------------------------------------------------------------------------


class TestLocationModeControl(LedgerBase):
	def test_location_mode_ledger_unchanged(self):
		set_mode("Location")
		d = make_doc("Sales Invoice", location=LOC_A)
		d.submit()
		# What ERPNext gives today: income and tax rows on the company default cost
		# centre, the debtor row on the header's (blank) cost centre, every row on
		# the chosen Location. Nothing of the Cost Center mode leaks in.
		self.assertFalse(d.cost_center)
		self.assertEqual({r.cost_center for r in d.items}, {self.default_cc})
		rows = {r.account: r for r in gl_rows(d)}
		self.assertEqual(set(rows), {f"Sales - {ABBR}", FREIGHT, d.debit_to}, rows)
		self.assertEqual(rows[f"Sales - {ABBR}"].cost_center, self.default_cc)
		self.assertEqual(rows[FREIGHT].cost_center, self.default_cc)
		self.assertFalse(rows[d.debit_to].cost_center)
		self.assertEqual({r.location for r in rows.values()}, {LOC_A})
