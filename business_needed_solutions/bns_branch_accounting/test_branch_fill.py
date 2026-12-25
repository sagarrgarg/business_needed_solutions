"""Cost Center branch mode: fill hooks, Journal Entry block, asset transfer
cost centres and the Unallocated Branch Entries report. Made-up data only.

    bench --site <site> run-tests --app business_needed_solutions \
        --module business_needed_solutions.bns_branch_accounting.test_branch_fill
"""

from unittest.mock import patch

import frappe

from business_needed_solutions.bns_branch_accounting import branch, branch_assets, branch_fill
from business_needed_solutions.bns_branch_accounting.report.unallocated_branch_entries import (
	unallocated_branch_entries as ube,
)
from business_needed_solutions.bns_branch_accounting.test_branch_dimension import (
	ABBR,
	COMPANY,
	LOC_A,
	LOC_B,
	WH_A,
	WH_B,
	WH_PARENT,
	BranchTestBase,
	set_mode,
)

ITEM = "_Test Trading Goods 1"
CASH = f"Cash - {ABBR}"
EXPENSE = f"Freight and Forwarding Charges - {ABBR}"
WH_NONE = f"Work In Progress - {ABBR}"


def _raw_insert(doc):
	"""Insert a document row and its child rows without validation (fixture only)."""
	doc.flags.ignore_validate = True
	doc.flags.ignore_links = True
	doc.flags.ignore_mandatory = True
	doc.name = frappe.generate_hash(length=10)
	doc.db_insert()
	for table in doc.meta.get_table_fields():
		for row in doc.get(table.fieldname) or []:
			row.parent = doc.name
			row.parenttype = doc.doctype
			row.parentfield = table.fieldname
			row.name = frappe.generate_hash(length=10)
			row.db_insert()
	return doc


class FillBase(BranchTestBase):
	def setUp(self):
		set_mode("Cost Center")
		frappe.db.set_value("Warehouse", WH_PARENT, "cost_center", None)
		frappe.db.set_value("Warehouse", WH_A, "cost_center", self.cc_a)
		frappe.db.set_value("Warehouse", WH_B, "cost_center", self.cc_b)
		frappe.db.set_value("Warehouse", WH_NONE, "cost_center", None)


class TestStockEntry(FillBase):
	def _se(self, purpose, rows):
		return frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": purpose,
				"company": COMPANY,
				"items": [
					{"item_code": ITEM, "qty": 1, "basic_rate": 10, "conversion_factor": 1, **r} for r in rows
				],
			}
		)

	def test_row_takes_branch_of_its_warehouse(self):
		se = self._se("Material Receipt", [{"t_warehouse": WH_B, "cost_center": self.default_cc}])
		branch_fill.fill_stock_entry(se)
		self.assertEqual(se.items[0].cost_center, self.cc_b)
		self.assertEqual(se.items[0].location, LOC_B)

	def test_transfer_across_branches_refused(self):
		se = self._se("Material Transfer", [{"s_warehouse": WH_A, "t_warehouse": WH_B}])
		with self.assertRaisesRegex(frappe.ValidationError, "internal Delivery Note"):
			branch_fill.fill_stock_entry(se)

	def test_transfer_within_branch_allowed(self):
		frappe.db.set_value("Warehouse", WH_NONE, "cost_center", self.cc_a)
		se = self._se("Material Transfer", [{"s_warehouse": WH_A, "t_warehouse": WH_NONE}])
		branch_fill.fill_stock_entry(se)
		self.assertEqual(se.items[0].cost_center, self.cc_a)

	def test_warehouse_without_branch_not_blocked(self):
		se = self._se("Material Transfer", [{"s_warehouse": WH_NONE, "t_warehouse": WH_A}])
		branch_fill.fill_stock_entry(se)
		self.assertEqual(se.items[0].cost_center, self.cc_a)

	def test_submitted_receipt_ledger_rows_carry_branch(self):
		se = self._se("Material Receipt", [{"t_warehouse": WH_B}])
		se.posting_date = "2026-12-10"
		se.set_posting_time = 1
		se.insert(ignore_permissions=True)
		self.assertEqual(se.items[0].cost_center, self.cc_b)
		se.submit()
		rows = frappe.get_all(
			"GL Entry",
			filters={"voucher_type": "Stock Entry", "voucher_no": se.name, "is_cancelled": 0},
			fields=["cost_center"],
		)
		self.assertTrue(rows)
		self.assertEqual({r.cost_center for r in rows}, {self.cc_b}, rows)

	def test_location_mode_untouched(self):
		set_mode("Location")
		se = self._se("Material Transfer", [{"s_warehouse": WH_A, "t_warehouse": WH_B}])
		branch_fill.fill_stock_entry(se)  # no error, no change
		self.assertFalse(se.items[0].get("cost_center"))


class TestStockReconciliation(FillBase):
	def _sr(self, warehouses):
		return frappe.get_doc(
			{
				"doctype": "Stock Reconciliation",
				"company": COMPANY,
				"cost_center": self.default_cc,
				"items": [{"item_code": ITEM, "warehouse": w, "qty": 1, "valuation_rate": 10} for w in warehouses],
			}
		)

	def test_header_from_warehouses(self):
		sr = self._sr([WH_A])
		branch_fill.fill_stock_reconciliation(sr)
		self.assertEqual(sr.cost_center, self.cc_a)

	def test_several_branches_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Split it"):
			branch_fill.fill_stock_reconciliation(self._sr([WH_A, WH_B]))


class TestPaymentEntry(FillBase):
	def _invoice(self, cc):
		si = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": COMPANY,
				"customer": "_Test Registered Customer",
				"posting_date": "2026-12-10",
				"due_date": "2026-12-10",
				"cost_center": cc,
				"items": [{"item_code": ITEM, "qty": 1, "rate": 100, "cost_center": cc}],
			}
		)
		return _raw_insert(si).name

	def _pe(self, invoices):
		return frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"company": COMPANY,
				"cost_center": self.default_cc,
				"references": [{"reference_doctype": "Sales Invoice", "reference_name": n} for n in invoices],
			}
		)

	def test_one_branch_is_used(self):
		pe = self._pe([self._invoice(self.cc_a), self._invoice(self.cc_a)])
		branch_fill.fill_payment_entry(pe)
		self.assertEqual(pe.cost_center, self.cc_a)
		self.assertEqual(pe.location, LOC_A)

	def test_several_branches_warn(self):
		pe = self._pe([self._invoice(self.cc_a), self._invoice(self.cc_b)])
		frappe.clear_messages()
		branch_fill.fill_payment_entry(pe)
		self.assertEqual(pe.cost_center, self.default_cc)
		self.assertTrue(any("several branches" in str(m.get("message")) for m in frappe.get_message_log()))

	def test_no_references_left_alone(self):
		pe = self._pe([])
		branch_fill.fill_payment_entry(pe)
		self.assertEqual(pe.cost_center, self.default_cc)


class TestLandedCostVoucher(FillBase):
	def test_row_from_receipt_row(self):
		pr = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Purchase Receipt",
					"company": COMPANY,
					"supplier": "_Test Registered Supplier",
					"items": [
						{"item_code": ITEM, "qty": 1, "rate": 10, "warehouse": WH_B, "cost_center": self.cc_b}
					],
				}
			)
		)
		lcv = frappe.get_doc(
			{
				"doctype": "Landed Cost Voucher",
				"company": COMPANY,
				"items": [
					{
						"receipt_document_type": "Purchase Receipt",
						"receipt_document": pr.name,
						"purchase_receipt_item": pr.items[0].name,
						"item_code": ITEM,
						"cost_center": self.default_cc,
					}
				],
			}
		)
		branch_fill.fill_landed_cost_voucher(lcv)
		self.assertEqual(lcv.items[0].cost_center, self.cc_b)


class TestJournalEntry(FillBase):
	def _je(self, voucher_type="Journal Entry", header=None, row_cc=None):
		return frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": COMPANY,
				"voucher_type": voucher_type,
				"posting_date": "2026-12-10",
				"branch_cost_center": header,
				"accounts": [
					{"account": EXPENSE, "debit_in_account_currency": 10, "cost_center": row_cc},
					{"account": CASH, "credit_in_account_currency": 10, "cost_center": row_cc},
				],
			}
		)

	def test_header_branch_fills_rows(self):
		je = self._je(header=self.cc_b, row_cc=self.default_cc)
		branch_fill.fill_journal_entry(je)
		self.assertEqual({r.cost_center for r in je.accounts}, {self.cc_b})
		self.assertEqual({r.location for r in je.accounts}, {LOC_B})

	def test_account_default_branch(self):
		frappe.db.set_value("Account", EXPENSE, "default_branch_cost_center", self.cc_a)
		frappe.clear_cache(doctype="Account")
		je = self._je()
		branch_fill.fill_journal_entry(je)
		self.assertEqual(je.accounts[0].cost_center, self.cc_a)
		self.assertFalse(je.accounts[1].get("cost_center"))

	def test_manual_pl_without_branch_blocked(self):
		frappe.db.set_single_value(branch.SETTINGS, "block_unallocated_manual_je", 1)
		je = self._je(row_cc=self.default_cc)
		with patch.object(branch_fill, "is_manual_entry", return_value=True):
			with self.assertRaisesRegex(frappe.ValidationError, "without a branch"):
				branch_fill.block_unallocated_manual_journal_entry(je)

	def test_block_off_by_default(self):
		frappe.db.set_single_value(branch.SETTINGS, "block_unallocated_manual_je", 0)
		je = self._je(row_cc=self.default_cc)
		with patch.object(branch_fill, "is_manual_entry", return_value=True):
			branch_fill.block_unallocated_manual_journal_entry(je)

	def test_system_entries_never_manual(self):
		self.assertFalse(branch_fill.is_manual_entry(self._je(voucher_type="Depreciation Entry")))
		self.assertFalse(branch_fill.is_manual_entry(self._je(voucher_type="Exchange Rate Revaluation")))
		# No HTTP request (job, scheduler, console, test): never manual.
		self.assertFalse(branch_fill.is_manual_entry(self._je()))

	def test_desk_save_is_manual(self):
		je = self._je()
		with patch.object(frappe.local, "request", object(), create=True), patch.object(
			frappe.local, "form_dict", frappe._dict(cmd="frappe.desk.form.save.savedocs"), create=True
		):
			self.assertTrue(branch_fill.is_manual_entry(je))
		with patch.object(frappe.local, "request", object(), create=True), patch.object(
			frappe.local, "form_dict", frappe._dict(cmd="some.app.api.make_entry"), create=True
		):
			self.assertFalse(branch_fill.is_manual_entry(je))


class TestAssetCostCentres(FillBase):
	ASSET = "_T-Asset-00002"

	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Asset", self.ASSET):
			self.skipTest("test asset not present on this site")
		# cc_b stands in for the in-transit cost centre in these tests.
		frappe.db.set_single_value(branch.SETTINGS, "asset_in_transit_cost_center", self.cc_b)
		frappe.db.set_value("Asset", self.ASSET, "cost_center", self.cc_a, update_modified=False)

	def _sender(self):
		return frappe._dict(doctype="Delivery Note", billing_branch=self.cc_b, billing_location=None)

	def test_dispatch_then_cancel_dispatch(self):
		branch_assets.on_dispatch(self._sender(), [self.ASSET])
		a = frappe.db.get_value(
			"Asset",
			self.ASSET,
			["cost_center", "bns_dispatch_cost_center", "bns_transit_target_cost_center"],
			as_dict=True,
		)
		self.assertEqual(a.cost_center, self.cc_b)  # in transit
		self.assertEqual(a.bns_dispatch_cost_center, self.cc_a)
		self.assertEqual(a.bns_transit_target_cost_center, self.cc_b)

		branch_assets.on_dispatch_cancel(self.ASSET)
		a = frappe.db.get_value("Asset", self.ASSET, ["cost_center", "bns_dispatch_cost_center"], as_dict=True)
		self.assertEqual(a.cost_center, self.cc_a)
		self.assertFalse(a.bns_dispatch_cost_center)

	def test_receipt_cancel_returns_to_transit_then_dispatch_cancel_to_sender(self):
		from business_needed_solutions.bns_branch_accounting import utils

		branch_assets.on_dispatch(self._sender(), [self.ASSET])
		# Receipt (existing code path) keeps the in-transit centre in bns_pre_transfer_cost_center.
		frappe.db.set_value(
			"Asset", self.ASSET, {"bns_pre_transfer_cost_center": self.cc_b, "cost_center": self.cc_a}
		)
		receiver = frappe._dict(doctype="Purchase Receipt", name="X")
		with patch.object(utils, "_bns_cancel_movements_for", return_value=[]), patch.object(
			utils, "_bns_asset_transfer_rows", return_value=[{"asset": self.ASSET}]
		):
			utils.bns_revert_asset_transfer(receiver)
		self.assertEqual(frappe.db.get_value("Asset", self.ASSET, "cost_center"), self.cc_b)  # in transit
		branch_assets.on_dispatch_cancel(self.ASSET)
		self.assertEqual(frappe.db.get_value("Asset", self.ASSET, "cost_center"), self.cc_a)  # sender

	def test_guard_needs_transit_cost_center(self):
		frappe.db.set_single_value(branch.SETTINGS, "asset_in_transit_cost_center", None)
		with self.assertRaisesRegex(frappe.ValidationError, "Asset in Transit Cost Center"):
			branch_assets.guard_dispatch(self._sender())

	def test_location_mode_dispatch_does_nothing(self):
		set_mode("Location")
		branch_assets.on_dispatch(self._sender(), [self.ASSET])
		self.assertEqual(frappe.db.get_value("Asset", self.ASSET, "cost_center"), self.cc_a)


class TestUnallocatedReport(FillBase):
	def test_lists_pl_rows_on_default_cost_center(self):
		gle = frappe.get_doc(
			{
				"doctype": "GL Entry",
				"company": COMPANY,
				"posting_date": "2026-12-10",
				"account": EXPENSE,
				"debit": 7,
				"debit_in_account_currency": 7,
				"cost_center": self.default_cc,
				"voucher_type": "Journal Entry",
				"voucher_no": "BNS-TEST-UBE",
				"fiscal_year": "_Test Fiscal Year 2026",
			}
		)
		gle.name = frappe.generate_hash(length=10)
		gle.db_insert()
		columns, rows = ube.execute({"company": COMPANY, "from_date": "2026-12-01", "to_date": "2026-12-31"})
		self.assertIn("account", [c["fieldname"] for c in columns])
		match = [
			r for r in rows if r.account == EXPENSE and r.voucher_type == "Journal Entry" and r.month == "2026-12"
		]
		self.assertTrue(match)
		self.assertGreaterEqual(match[0].debit, 7)

	def test_company_required(self):
		with self.assertRaises(frappe.ValidationError):
			ube.execute({})

	def test_other_company_refused_for_restricted_user(self):
		user = "bns-branch-ube@example.com"
		if not frappe.db.exists("User", user):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": user,
					"first_name": "Branch Report",
					"send_welcome_email": 0,
					"roles": [{"role": "Accounts User"}],
				}
			).insert(ignore_permissions=True)
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Company", "for_value": "_Test Company"}
		).insert(ignore_permissions=True)
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			ube.execute({"company": COMPANY})
		ube.execute({"company": "_Test Company"})  # their own company still runs
