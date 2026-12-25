"""Tests for the branch migration commands (branch_migrate.py). Made-up data.

Everything runs inside the test transaction: frappe.db.commit is replaced by a
no-op and the backup table is created once before the tests.

    bench --site <site> run-tests --app business_needed_solutions \
        --module business_needed_solutions.bns_branch_accounting.test_branch_migrate
"""

import csv
import os
import tempfile
from unittest.mock import patch

import frappe

from business_needed_solutions.bns_branch_accounting import branch, branch_migrate
from business_needed_solutions.bns_branch_accounting.test_branch_dimension import (
	ABBR,
	COMPANY,
	LOC_A,
	LOC_B,
	ROOT_CC,
	WH_B,
	BranchTestBase,
	ensure_location,
	has_lbs_fields,
)
from business_needed_solutions.bns_branch_accounting.test_branch_fill import _raw_insert

CASH = f"Cash - {ABBR}"


def _nothing():
	import contextlib

	return contextlib.nullcontext()

EXPENSE = f"Freight and Forwarding Charges - {ABBR}"
STOCK_ADJ = f"Stock Adjustment - {ABBR}"
ITEM = "_Test Trading Goods 1"


def _gl(voucher_type, voucher_no, account, debit, credit, cc, location=None, posting_date="2026-12-10"):
	doc = frappe.get_doc(
		{
			"doctype": "GL Entry",
			"company": COMPANY,
			"posting_date": posting_date,
			"account": account,
			"debit": debit,
			"credit": credit,
			"debit_in_account_currency": debit,
			"credit_in_account_currency": credit,
			"cost_center": cc,
			"location": location,
			"voucher_type": voucher_type,
			"voucher_no": voucher_no,
			"is_cancelled": 0,
		}
	)
	doc.name = frappe.generate_hash(length=10)
	doc.db_insert()
	return doc.name


class MigrateBase(BranchTestBase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		branch_migrate.ensure_backup_table()  # DDL commits, so do it outside the tests

	def setUp(self):
		super().setUp()
		self.preconditions = patch.object(branch_migrate, "commit_preconditions", lambda: [])
		patches = [
			patch.object(frappe.db, "commit", lambda *a, **k: None),
			patch.object(branch_migrate, "ensure_backup_table", lambda: None),
			patch.object(branch_migrate, "get_switch_problems", lambda **k: []),
			patch.object(branch_migrate, "echo", lambda *a, **k: None),
		]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)
		self.preconditions.start()
		frappe.db.set_value("Warehouse", WH_B, "cost_center", self.cc_b)
		self.rows = {}
		self._make_data()

	def tearDown(self):
		try:
			self.preconditions.stop()
		except RuntimeError:
			pass
		super().tearDown()

	def _make_data(self):
		d = self.default_cc
		# Journal Entry with Location rows, and its ledger.
		je = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"company": COMPANY,
					"posting_date": "2026-12-10",
					"voucher_type": "Journal Entry",
					"accounts": [
						{"account": EXPENSE, "debit": 100, "cost_center": d, "location": LOC_A},
						{"account": CASH, "credit": 100, "cost_center": d, "location": LOC_A},
					],
				}
			)
		)
		self.rows["je_rows"] = [("Journal Entry Account", r.name) for r in je.accounts]
		self.rows["je_gl"] = [
			("GL Entry", _gl("Journal Entry", je.name, EXPENSE, 100, 0, d, LOC_A)),
			("GL Entry", _gl("Journal Entry", je.name, CASH, 0, 100, d, LOC_A)),
		]
		# An older one, for --from-date.
		old = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"company": COMPANY,
					"posting_date": "2025-04-10",
					"voucher_type": "Journal Entry",
					"accounts": [{"account": EXPENSE, "debit": 5, "cost_center": d, "location": LOC_B}],
				}
			)
		)
		self.rows["old_gl"] = [("GL Entry", _gl("Journal Entry", old.name, EXPENSE, 5, 0, d, LOC_B, "2025-04-10"))]
		self.rows["old_rows"] = [("Journal Entry Account", old.accounts[0].name)]
		# Stock Entry with no Location: branch from the warehouse.
		se = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Stock Entry",
					"company": COMPANY,
					"posting_date": "2026-12-10",
					"stock_entry_type": "Material Receipt",
					"purpose": "Material Receipt",
					"items": [{"item_code": ITEM, "qty": 1, "t_warehouse": WH_B, "cost_center": d}],
				}
			)
		)
		self.rows["se_rows"] = [("Stock Entry Detail", se.items[0].name)]
		self.rows["se_gl"] = [
			("GL Entry", _gl("Stock Entry", se.name, STOCK_ADJ, 50, 0, d)),
			("GL Entry", _gl("Stock Entry", se.name, CASH, 0, 50, d)),
		]

		# Internal sales documents for billing_branch.
		def sale(doctype, **kw):
			doc = frappe.get_doc(
				{
					"doctype": doctype,
					"company": COMPANY,
					"customer": "_Test Registered Customer",
					"posting_date": "2026-12-10",
					**kw,
				}
			)
			return _raw_insert(doc).name

		self.rows["dn"] = [("Delivery Note", sale("Delivery Note", is_bns_internal_customer=1, billing_location=LOC_B))]
		self.rows["si_dest"] = [
			("Sales Invoice", sale("Sales Invoice", is_bns_internal_customer=1, custom_destination=LOC_A))
		]
		self.rows["si_unmatched"] = [
			("Sales Invoice", sale("Sales Invoice", is_bns_internal_customer=1, custom_destination="Somewhere Else"))
		]
		self.rows["si_external"] = [
			("Sales Invoice", sale("Sales Invoice", is_bns_internal_customer=0, custom_destination=LOC_A))
		]

	def _state(self):
		out = {}
		for key, refs in self.rows.items():
			for doctype, name in refs:
				if frappe.get_meta(doctype).has_field("billing_branch"):
					fields = ["billing_branch", "cost_center", "location", "modified"]
				else:
					fields = ["cost_center", "location", "modified"]
				out[(key, name)] = frappe.db.get_value(doctype, name, fields, as_dict=True)
		return out

	def _val(self, key, field, i=0):
		doctype, name = self.rows[key][i]
		return frappe.db.get_value(doctype, name, field)


class TestMigrate(MigrateBase):
	def test_dry_run_changes_nothing(self):
		before = self._state()
		report = branch_migrate.migrate()
		self.assertEqual(before, self._state())
		counts = {t["table"]: t["expected"] for t in report["tables"]}
		self.assertGreaterEqual(counts.get("tabJournal Entry Account", 0), 2)
		self.assertGreaterEqual(counts.get("tabGL Entry", 0), 2)

	def test_commit_sets_branch_and_verifies(self):
		before = self._state()
		report = branch_migrate.migrate(commit=True)
		self.assertTrue(report["ok"], report["checks"])
		for key in ("je_rows", "je_gl"):
			for i in range(len(self.rows[key])):
				self.assertEqual(self._val(key, "cost_center", i), self.cc_a)
				self.assertEqual(self._val(key, "location", i), LOC_A)  # Location kept
		self.assertEqual(self._val("old_gl", "cost_center"), self.cc_b)
		# Derived from the warehouse, Location filled with the mirror.
		self.assertEqual(self._val("se_rows", "cost_center"), self.cc_b)
		self.assertEqual(self._val("se_rows", "location"), LOC_B)
		for i in range(2):
			self.assertEqual(self._val("se_gl", "cost_center", i), self.cc_b)
		# billing_branch
		self.assertEqual(self._val("dn", "billing_branch"), self.cc_b)
		self.assertEqual(self._val("si_dest", "billing_branch"), self.cc_a)
		self.assertFalse(self._val("si_unmatched", "billing_branch"))
		self.assertFalse(self._val("si_external", "billing_branch"))
		self.assertIn(self.rows["si_unmatched"][0][1], report["unmatched_billing"]["Sales Invoice"])
		# modified untouched
		after = self._state()
		for k, v in before.items():
			self.assertEqual(v.modified, after[k].modified, k)
		self.assertTrue(branch.get_migration_verified_on())

	def test_warehouse_claimed_by_two_branches_is_not_guessed(self):
		frappe.db.set_value("Cost Center", self.cc_a, "linked_warehouse", WH_B, update_modified=False)
		frappe.db.set_value("Warehouse", WH_B, "cost_center", None)
		report = branch_migrate.migrate(commit=True)
		self.assertIn(WH_B, report["ambiguous_warehouses"])
		self.assertEqual(self._val("se_rows", "cost_center"), self.default_cc)
		# An explicit Warehouse cost centre settles it.
		frappe.db.set_value("Warehouse", WH_B, "cost_center", self.cc_b)
		branch_migrate.migrate(commit=True)
		self.assertEqual(self._val("se_rows", "cost_center"), self.cc_b)

	def test_linked_warehouse_gets_its_branch(self):
		frappe.db.set_value("Warehouse", WH_B, "cost_center", None)
		frappe.db.set_value("Cost Center", self.cc_b, "linked_warehouse", WH_B, update_modified=False)
		# Only this branch may claim WH_B for the test.
		frappe.db.sql(
			"""UPDATE `tabCost Center` SET linked_warehouse = NULL
			WHERE linked_warehouse = %s AND name != %s""",
			(WH_B, self.cc_b),
		)
		if frappe.get_meta("Location").has_field("linked_warehouse"):
			frappe.db.sql(
				"UPDATE `tabLocation` SET linked_warehouse = NULL WHERE linked_warehouse = %s AND name != %s",
				(WH_B, LOC_B),
			)
		branch_migrate.migrate(commit=True)
		self.assertEqual(frappe.db.get_value("Warehouse", WH_B, "cost_center"), self.cc_b)
		self.assertEqual(self._val("se_rows", "cost_center"), self.cc_b)
		branch_migrate.undo(commit=True)
		self.assertFalse(frappe.db.get_value("Warehouse", WH_B, "cost_center"))

	def test_stock_entry_in_two_branches_keeps_its_ledger(self):
		# Row 1 has a Location (branch A), row 2 only a warehouse (branch B).
		d = self.default_cc
		se = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Stock Entry",
					"company": COMPANY,
					"posting_date": "2026-12-11",
					"stock_entry_type": "Material Receipt",
					"purpose": "Material Receipt",
					"items": [
						{"item_code": ITEM, "qty": 1, "t_warehouse": WH_B, "cost_center": d, "location": LOC_A},
						{"item_code": ITEM, "qty": 1, "t_warehouse": WH_B, "cost_center": d},
					],
				}
			)
		)
		gl = _gl("Stock Entry", se.name, STOCK_ADJ, 70, 0, d)
		dry = branch_migrate.migrate()
		self.assertIn(se.name, dry["mixed_vouchers"])
		report = branch_migrate.migrate(commit=True)
		self.assertTrue(report["ok"], report["checks"])
		self.assertIn(se.name, report["mixed_vouchers"])
		self.assertEqual(frappe.db.get_value("GL Entry", gl, "cost_center"), d)
		self.assertEqual(frappe.db.get_value("Stock Entry Detail", se.items[0].name, "cost_center"), self.cc_a)
		self.assertEqual(frappe.db.get_value("Stock Entry Detail", se.items[1].name, "cost_center"), self.cc_b)

	def test_rerun_finds_nothing(self):
		branch_migrate.migrate(commit=True)
		report = branch_migrate.migrate()
		ours = {"tabJournal Entry Account", "tabGL Entry", "tabStock Entry Detail"}
		self.assertFalse([t for t in report["tables"] if t["table"] in ours and t["expected"]])
		self.assertFalse([d for d in report["derived"] if d["expected"]])

	def test_from_date_leaves_older_rows(self):
		branch_migrate.migrate(from_date="2026-01-01", commit=True)
		self.assertEqual(self._val("je_gl", "cost_center"), self.cc_a)
		self.assertEqual(self._val("old_gl", "cost_center"), self.default_cc)
		self.assertEqual(self._val("old_rows", "cost_center"), self.default_cc)

	def test_from_date_still_moves_setup_records(self):
		# Setup records (no date of their own) say where things belong now: a
		# from-date, which protects old entries, does not apply to them.
		profile = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "POS Profile",
					"company": COMPANY,
					"location": LOC_A,
					"cost_center": self.default_cc,
				}
			)
		)
		template = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Journal Entry Template",
					"company": COMPANY,
					"accounts": [{"account": EXPENSE, "cost_center": None, "location": LOC_A}],
				}
			)
		)
		report = branch_migrate.migrate(from_date="2026-01-01", commit=True)
		self.assertTrue(report["ok"], report["checks"])
		self.assertEqual(frappe.db.get_value("POS Profile", profile.name, "cost_center"), self.cc_a)
		row = template.accounts[0].name
		self.assertEqual(frappe.db.get_value("Journal Entry Template Account", row, "cost_center"), self.cc_a)
		self.assertIn("tabPOS Profile", report["setup"])
		self.assertEqual(self._val("old_gl", "cost_center"), self.default_cc)

	def test_from_date_dates_asset_value_adjustment_by_its_date(self):
		def ava(day):
			return _raw_insert(
				frappe.get_doc(
					{
						"doctype": "Asset Value Adjustment",
						"company": COMPANY,
						"date": day,
						"location": LOC_A,
						"cost_center": self.default_cc,
					}
				)
			).name

		old, new = ava("2025-06-01"), ava("2026-06-01")
		branch_migrate.migrate(from_date="2026-01-01", commit=True)
		self.assertEqual(frappe.db.get_value("Asset Value Adjustment", old, "cost_center"), self.default_cc)
		self.assertEqual(frappe.db.get_value("Asset Value Adjustment", new, "cost_center"), self.cc_a)

	def test_undo_restores_exactly(self):
		before = self._state()
		branch_migrate.migrate(commit=True)
		self.assertNotEqual(before, self._state())
		result = branch_migrate.undo(commit=True)
		self.assertEqual(before, self._state())
		self.assertEqual(result["kept"], 0)
		self.assertFalse(branch.get_migration_verified_on())

	def test_undo_keeps_values_changed_after(self):
		report = branch_migrate.migrate(commit=True)
		doctype, name = self.rows["je_rows"][0]
		frappe.db.set_value(doctype, name, "cost_center", self.cc_b, update_modified=False)
		result = branch_migrate.undo(run_id=report["run_id"], commit=True)
		self.assertEqual(frappe.db.get_value(doctype, name, "cost_center"), self.cc_b)
		self.assertGreaterEqual(result["kept"], 1)
		self.assertEqual(self._val("je_rows", "cost_center", 1), self.default_cc)

	def test_undo_refused_in_cost_center_mode(self):
		branch_migrate.migrate(commit=True)
		frappe.db.set_single_value(branch.SETTINGS, "branch_dimension", "Cost Center")
		branch.clear_branch_cache()
		with self.assertRaises(frappe.ValidationError):
			branch_migrate.undo(commit=True)

	def _assert_ledger_check_fails(self, check, **patches):
		with patch.multiple(branch_migrate, **patches) if patches else _nothing():
			report = branch_migrate.migrate(commit=True)
		self.assertFalse(report["ok"], report["checks"])
		self.assertFalse(report["checks"][check], report["checks"])
		self.assertFalse(branch.get_migration_verified_on())
		return report

	def test_ledger_check_catches_a_row_left_off_its_branch(self):
		# A step that forgets the ledger: GL rows keep a cost centre that is not
		# their Location's branch. Measured against the Location, not the update.
		_gl("Journal Entry", "BNS-LEDGER-LEFT", CASH, 7, 0, self.cc_b, LOC_A)
		real = branch_migrate.branch_tables

		def without_ledger():
			specs, skipped = real()
			return [s for s in specs if s["table"] != "tabGL Entry"], skipped

		self._assert_ledger_check_fails("ledger per branch", branch_tables=without_ledger)

	def test_ledger_check_catches_rows_put_on_the_wrong_branch(self):
		# A wrong mapping moves rows of Location A onto branch B: the update
		# itself is consistent, the result is not.
		wrong = (
			f"INNER JOIN `tabCost Center` m ON m.name = '{self.cc_b}' "
			"AND m.company = {company} AND m.is_group = 0 AND m.disabled = 0"
		)
		self._assert_ledger_check_fails("ledger per branch", MIRROR_JOIN=wrong)

	def test_location_without_a_branch_fails_the_check(self):
		ensure_location("BNS Test Loc Without Branch", "BNSNB", None, None)
		_gl("Journal Entry", "BNS-LEDGER-NOBRANCH", CASH, 5, 0, self.default_cc, "BNS Test Loc Without Branch")
		self._assert_ledger_check_fails("Location without branch")


class TestDryRunMatchesCommit(MigrateBase):
	"""A dry run must report what a commit would do."""

	def _payment_for_invoice(self):
		d = self.default_cc
		si = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Sales Invoice",
					"company": COMPANY,
					"customer": "_Test Registered Customer",
					"posting_date": "2026-12-10",
					"cost_center": d,
					"location": LOC_A,
				}
			)
		)
		pe = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Payment Entry",
					"company": COMPANY,
					"posting_date": "2026-12-11",
					"payment_type": "Receive",
					"party_type": "Customer",
					"party": "_Test Registered Customer",
					"cost_center": d,
					"references": [
						{"reference_doctype": "Sales Invoice", "reference_name": si.name, "allocated_amount": 10}
					],
				}
			)
		)
		_gl("Payment Entry", pe.name, CASH, 10, 0, d, posting_date="2026-12-11")
		return pe.name

	def test_payment_entry_branch_found_in_dry_run(self):
		pe = self._payment_for_invoice()
		dry = {r["kind"]: r["expected"] for r in branch_migrate.migrate()["derived"]}
		self.assertGreater(dry.get("Payment Entry (one branch)", 0), 0)
		branch_migrate.migrate(commit=True)
		self.assertEqual(frappe.db.get_value("Payment Entry", pe, "cost_center"), self.cc_a)

	def test_dry_run_lists_only_rows_a_commit_leaves(self):
		self._payment_for_invoice()
		dry = dict(branch_migrate.migrate()["listed"])
		committed = dict(branch_migrate.migrate(commit=True)["listed"])
		self.assertEqual(dry, committed)
		self.assertNotIn("Payment Entry", dry)


class TestRowsTakeTheirDocumentsBranch(MigrateBase):
	"""Item and tax rows with no Location of their own take the document's branch,
	as set_branch does for new documents: ERPNext rebuilds the ledger from them
	on a repost, so a row left on the default cost centre would undo the move."""

	def setUp(self):
		super().setUp()
		if not frappe.db.has_column("Sales Invoice Item", "location"):
			self.skipTest("no Location dimension on Sales Invoice Item")
		d = self.default_cc

		def invoice(posting_date, items):
			return _raw_insert(
				frappe.get_doc(
					{
						"doctype": "Sales Invoice",
						"company": COMPANY,
						"customer": "_Test Registered Customer",
						"posting_date": posting_date,
						"cost_center": d,
						"location": LOC_A,
						"items": items,
						"taxes": [{"charge_type": "On Net Total", "account_head": CASH, "cost_center": d}],
					}
				)
			)

		self.si = invoice(
			"2026-12-10",
			[
				{"item_code": ITEM, "qty": 1, "cost_center": d},  # no Location: the document's branch
				{"item_code": ITEM, "qty": 1, "cost_center": None},  # blank: the same
				{"item_code": ITEM, "qty": 1, "cost_center": self.cc_b},  # chosen by hand: kept
				{"item_code": ITEM, "qty": 1, "cost_center": d, "location": LOC_B},  # its own Location wins
			],
		)
		self.old = invoice("2025-04-10", [{"item_code": ITEM, "qty": 1, "cost_center": d}])

	def _rows(self, doc):
		return [frappe.db.get_value("Sales Invoice Item", r.name, ["cost_center", "location"]) for r in doc.items]

	def test_rows_follow_the_document(self):
		branch_migrate.migrate(commit=True)
		self.assertEqual(
			self._rows(self.si),
			[(self.cc_a, LOC_A), (self.cc_a, LOC_A), (self.cc_b, None), (self.cc_b, LOC_B)],
		)
		tax = frappe.db.get_value("Sales Taxes and Charges", self.si.taxes[0].name, ["cost_center", "location"])
		self.assertEqual(tax, (self.cc_a, LOC_A))

	def test_from_date_leaves_older_rows(self):
		branch_migrate.migrate(from_date="2026-01-01", commit=True)
		self.assertEqual(self._rows(self.old), [(self.default_cc, None)])

	def test_dry_run_counts_what_commit_changes(self):
		def rows(report):
			return {t["table"]: t["expected"] for t in report["tables"]}

		dry = rows(branch_migrate.migrate())
		report = branch_migrate.migrate(commit=True)
		self.assertTrue(report["ok"], report["checks"])
		self.assertEqual(dry["tabSales Invoice Item"], rows(report)["tabSales Invoice Item"])
		self.assertEqual(
			{t["table"]: t["changed"] for t in report["tables"]}["tabSales Invoice Item"], dry["tabSales Invoice Item"]
		)

	def test_undo_restores_rows(self):
		before = self._rows(self.si)
		branch_migrate.migrate(commit=True)
		branch_migrate.undo(commit=True)
		self.assertEqual(self._rows(self.si), before)

	def test_stock_entry_rows_keep_their_warehouse_branch(self):
		if not frappe.db.has_column("Stock Entry", "location"):
			self.skipTest("no Location on Stock Entry")
		se = _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Stock Entry",
					"company": COMPANY,
					"posting_date": "2026-12-10",
					"location": LOC_A,
					"purpose": "Material Receipt",
					"items": [{"item_code": ITEM, "qty": 1, "t_warehouse": WH_B, "cost_center": self.default_cc}],
				}
			)
		)
		branch_migrate.migrate(commit=True)
		self.assertEqual(frappe.db.get_value("Stock Entry Detail", se.items[0].name, "cost_center"), self.cc_b)


class TestBillingBranchFromAddress(MigrateBase):
	"""An internal document with no billing Location takes the branch whose
	address it is billed to."""

	ADDR = "BNS Branch Migrate Test Address"

	def setUp(self):
		super().setUp()
		if not frappe.db.exists("Address", self.ADDR):
			doc = frappe.get_doc(
				{
					"doctype": "Address",
					"address_title": self.ADDR,
					"address_type": "Billing",
					"address_line1": "1 Test Street",
					"city": "Test City",
					"country": "India",
				}
			)
			doc.name = self.ADDR
			doc.db_insert()
		frappe.db.set_value("Cost Center", self.cc_b, "linked_address", self.ADDR)

	def _internal_si(self, address, internal=1):
		return _raw_insert(
			frappe.get_doc(
				{
					"doctype": "Sales Invoice",
					"company": COMPANY,
					"customer": "_Test Registered Customer",
					"posting_date": "2026-12-10",
					"is_bns_internal_customer": internal,
					"custom_destination": "Some City",
					"customer_address": address,
				}
			)
		).name

	def test_billing_address_gives_the_branch(self):
		si = self._internal_si(self.ADDR)
		dry = branch_migrate.migrate()
		self.assertNotIn(si, dry["unmatched_billing"]["Sales Invoice"])
		branch_migrate.migrate(commit=True)
		self.assertEqual(frappe.db.get_value("Sales Invoice", si, "billing_branch"), self.cc_b)

	def test_external_document_untouched(self):
		si = self._internal_si(self.ADDR, internal=0)
		branch_migrate.migrate(commit=True)
		self.assertFalse(frappe.db.get_value("Sales Invoice", si, "billing_branch"))

	def test_address_of_two_branches_is_not_guessed(self):
		frappe.db.set_value("Cost Center", self.cc_a, "linked_address", self.ADDR)
		si = self._internal_si(self.ADDR)
		dry = branch_migrate.migrate()
		self.assertIn(si, dry["unmatched_billing"]["Sales Invoice"])
		branch_migrate.migrate(commit=True)
		self.assertFalse(frappe.db.get_value("Sales Invoice", si, "billing_branch"))


class TestVerifiedStamp(MigrateBase):
	"""A commit run clears the old stamp first; only a passing run sets it again."""

	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(branch.SETTINGS, "branch_migration_verified_on", "2026-01-01 10:00:00")

	def test_failed_checks_clear_an_old_stamp(self):
		with patch.object(branch_migrate, "_balances", side_effect=[{"trial balance": 1}, {"trial balance": 2}]):
			report = branch_migrate.migrate(commit=True)
		self.assertFalse(report["ok"])
		self.assertFalse(branch.get_migration_verified_on())

	def test_crashed_run_clears_an_old_stamp(self):
		with patch.object(branch_migrate, "_derive", side_effect=RuntimeError("stopped")):
			with self.assertRaises(RuntimeError):
				branch_migrate.migrate(commit=True)
		self.assertFalse(branch.get_migration_verified_on())

	def test_dry_run_keeps_the_stamp(self):
		branch_migrate.migrate()
		self.assertTrue(branch.get_migration_verified_on())


class TestFromDate(MigrateBase):
	"""The from-date defaults to the cutoffs and never reaches into closed periods."""

	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(branch.SETTINGS, "accounting_rewrite_cutoff_fy", None)

	def _rewrite_cutoff(self, fiscal_year):
		frappe.db.set_single_value(branch.SETTINGS, "accounting_rewrite_cutoff_fy", fiscal_year)

	def _pcv(self, end, company=COMPANY):
		doc = frappe.get_doc(
			{
				"doctype": "Period Closing Voucher",
				"company": company,
				"period_start_date": f"{end[:4]}-01-01",
				"period_end_date": end,
				"transaction_date": end,
			}
		)
		doc.docstatus = 1
		return _raw_insert(doc).name

	def _accounting_period(self, start, end, closed=1):
		doc = frappe.get_doc(
			{
				"doctype": "Accounting Period",
				"period_name": "BNS Branch Test Period",
				"company": COMPANY,
				"start_date": start,
				"end_date": end,
				"closed_documents": [{"document_type": "Journal Entry", "closed": closed}],
			}
		)
		return _raw_insert(doc).name

	def test_no_cutoff_and_no_closing_means_every_row(self):
		resolved = branch_migrate.resolve_from_date()
		self.assertIsNone(resolved.date)
		report = branch_migrate.migrate(commit=True)
		self.assertIsNone(report["from_date"])
		self.assertEqual(self._val("old_gl", "cost_center"), self.cc_b)

	def test_default_is_the_rewrite_cutoff(self):
		self._rewrite_cutoff("_Test Fiscal Year 2026")
		resolved = branch_migrate.resolve_from_date()
		self.assertEqual(str(resolved.date), "2026-01-01")
		self.assertIn("Accounting Rewrite Cutoff", resolved.reason)
		report = branch_migrate.migrate(commit=True)
		self.assertEqual(str(report["from_date"]), "2026-01-01")
		self.assertIn("Accounting Rewrite Cutoff", report["from_date_reason"])
		self.assertEqual(self._val("old_gl", "cost_center"), self.default_cc)
		self.assertEqual(self._val("je_gl", "cost_center"), self.cc_a)

	def test_default_is_the_day_after_the_last_closing(self):
		pcv = self._pcv("2026-03-31")
		self._pcv("2026-06-30", company="_Test Company")  # not a branch company
		self._rewrite_cutoff("_Test Fiscal Year 2026")
		resolved = branch_migrate.resolve_from_date()
		self.assertEqual(str(resolved.companies[COMPANY].date), "2026-04-01")
		self.assertIn(pcv, resolved.companies[COMPANY].reason)
		self.assertNotIn("_Test Company", resolved.companies)

	def test_later_rewrite_cutoff_wins_over_closing(self):
		self._pcv("2025-06-30")
		self._rewrite_cutoff("_Test Fiscal Year 2026")
		self.assertEqual(str(branch_migrate.resolve_from_date().companies[COMPANY].date), "2026-01-01")

	def test_default_skips_a_closed_accounting_period(self):
		name = self._accounting_period("2026-01-01", "2026-06-30")
		resolved = branch_migrate.resolve_from_date()
		self.assertEqual(str(resolved.companies[COMPANY].date), "2026-07-01")
		self.assertIn(name, resolved.companies[COMPANY].reason)

	def test_from_date_before_last_closing_is_refused(self):
		self._pcv("2025-12-31")
		before = self._state()
		with self.assertRaisesRegex(frappe.ValidationError, "Period Closing Voucher"):
			branch_migrate.migrate(from_date="2025-04-01")
		with self.assertRaisesRegex(frappe.ValidationError, "Period Closing Voucher"):
			branch_migrate.migrate(from_date="2025-04-01", commit=True)
		self.assertEqual(before, self._state())
		report = branch_migrate.migrate(from_date="2026-01-01", commit=True)
		self.assertTrue(report["ok"], report["checks"])

	def test_from_date_inside_closed_accounting_period_is_refused(self):
		self._accounting_period("2026-01-01", "2026-06-30")
		with self.assertRaisesRegex(frappe.ValidationError, "Accounting Period"):
			branch_migrate.migrate(from_date="2026-03-01")
		# An open (unticked) period does not count.
		frappe.db.sql("UPDATE `tabClosed Document` SET closed = 0 WHERE document_type = 'Journal Entry'")
		self.assertIsNone(branch_migrate.resolve_from_date().companies[COMPANY].date)

	def test_explicit_later_date_is_kept(self):
		self._pcv("2025-12-31")
		resolved = branch_migrate.resolve_from_date("2026-02-01")
		self.assertEqual(str(resolved.date), "2026-02-01")
		self.assertEqual(str(resolved.companies[COMPANY].date), "2026-02-01")

	def _second_branch_company(self):
		ensure_location("BNS Branch Test Loc TC", "BTT", None, None)
		cc = frappe.get_doc(
			{
				"doctype": "Cost Center",
				"cost_center_name": "BNS Branch Test TC",
				"parent_cost_center": "_Test Company - _TC",
				"company": "_Test Company",
				"is_group": 0,
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value(
			"Cost Center", cc.name, {"mirror_location": "BNS Branch Test Loc TC", "branch_code": "BTT"}
		)

	def test_each_company_has_its_own_floor(self):
		self._second_branch_company()
		self._pcv("2025-03-31")
		self._pcv("2026-03-31", company="_Test Company")
		resolved = branch_migrate.resolve_from_date()
		self.assertEqual(str(resolved.companies[COMPANY].date), "2025-04-01")
		self.assertEqual(str(resolved.companies["_Test Company"].date), "2026-04-01")
		report = branch_migrate.migrate(commit=True)
		self.assertTrue(report["ok"], report["checks"])
		# Open in its own company, so not held back by the other's later close.
		self.assertEqual(self._val("old_gl", "cost_center"), self.cc_b)
		text = branch_migrate.format_report("migrate", 1, report)
		self.assertIn("_Test Company: 2026-04-01", text)
		self.assertIn(f"{COMPANY}: 2025-04-01", text)

	def test_from_date_before_one_company_floor_is_refused_naming_it(self):
		self._second_branch_company()
		self._pcv("2025-03-31")
		self._pcv("2026-03-31", company="_Test Company")
		with self.assertRaisesRegex(frappe.ValidationError, "_Test Company"):
			branch_migrate.migrate(from_date="2025-06-01")


class TestPreconditions(MigrateBase):
	def _no_reposts(self):
		frappe.db.sql(
			"""UPDATE `tabRepost Item Valuation` SET status = 'Completed'
			WHERE status IN ('Queued', 'In Progress')"""
		)
		frappe.db.sql("UPDATE `tabRepost Payment Ledger` SET repost_status = 'Completed' WHERE repost_status = 'Queued'")

	def test_maintenance_mode_not_needed(self):
		# The desk cannot run anything while maintenance mode is on.
		self.preconditions.stop()
		self._no_reposts()
		with patch.dict(frappe.conf, {"maintenance_mode": 0}):
			self.assertEqual(branch_migrate.commit_preconditions(), [])
			self.assertTrue(branch_migrate.migrate(commit=True)["ok"])

	def test_commit_refused_while_reposts_queued(self):
		self.preconditions.stop()
		self._no_reposts()
		riv = frappe.get_doc({"doctype": "Repost Item Valuation", "company": COMPANY, "status": "Queued"})
		riv.docstatus = 1
		_raw_insert(riv)
		branch_migrate.migrate()  # a dry run is fine
		with self.assertRaisesRegex(frappe.ValidationError, "Repost Item Valuation"):
			branch_migrate.migrate(commit=True)
		with self.assertRaisesRegex(frappe.ValidationError, "Repost Item Valuation"):
			branch_migrate.undo(commit=True)

	def test_migrate_commit_allowed_in_cost_center_mode(self):
		# After the switch a commit only fills what is still unallocated (records
		# added later, setup records), as the fill hooks would; undo stays refused.
		frappe.db.set_single_value(branch.SETTINGS, "branch_dimension", "Cost Center")
		branch.clear_branch_cache()
		report = branch_migrate.migrate(commit=True)
		self.assertTrue(report["ok"], report["checks"])
		self.assertEqual(self._val("je_gl", "cost_center"), self.cc_a)
		with self.assertRaises(frappe.ValidationError):
			branch_migrate.start("undo", commit=1)

	def test_not_ready_refused(self):
		with patch.object(branch_migrate, "get_switch_problems", lambda **k: ["Location X needs a branch"]):
			with self.assertRaisesRegex(frappe.ValidationError, "Location X"):
				branch_migrate.migrate()


class TestCreateCostCenters(MigrateBase):
	LOC_NEW = "BNS Branch Test Loc New"

	def _csv(self, rows):
		fd, path = tempfile.mkstemp(suffix=".csv")
		with os.fdopen(fd, "w", newline="") as fh:
			w = csv.DictWriter(fh, fieldnames=sorted({k for r in rows for k in r}))
			w.writeheader()
			w.writerows(rows)
		self.addCleanup(os.remove, path)
		return path

	def test_dry_run_then_commit(self):
		ensure_location(self.LOC_NEW, "BTN", None, None)
		path = self._csv([{"location": self.LOC_NEW, "company": COMPANY, "cost_center_name": "BNS Branch Test New"}])
		plan = branch_migrate.create_cost_centers(path)
		self.assertEqual(len(plan["create"]), 1)
		self.assertFalse(frappe.db.exists("Cost Center", {"mirror_location": self.LOC_NEW}))
		branch_migrate.create_cost_centers(path, commit=True)
		cc = frappe.db.get_value(
			"Cost Center",
			{"mirror_location": self.LOC_NEW},
			["name", "is_group", "parent_cost_center", "branch_code"],
			as_dict=True,
		)
		self.assertEqual(cc.is_group, 0)
		self.assertEqual(cc.parent_cost_center, ROOT_CC)
		if has_lbs_fields():
			self.assertEqual(cc.branch_code, "BTN")

	def test_existing_mirror_is_unchanged(self):
		path = self._csv([{"location": LOC_A, "company": COMPANY}])
		plan = branch_migrate.create_cost_centers(path)
		self.assertEqual([n for n, _d in plan["unchanged"]], [self.cc_a])

	def test_errors_block_commit(self):
		path = self._csv([{"location": "No Such Location", "company": COMPANY}])
		plan = branch_migrate.create_cost_centers(path)
		self.assertTrue(plan["errors"])
		with self.assertRaises(frappe.ValidationError):
			branch_migrate.create_cost_centers(path, commit=True)


class TestSettingsApi(MigrateBase):
	"""The Settings form buttons: start() runs inline in tests (now=in_test)."""

	def setUp(self):
		super().setUp()
		for field in ("accounting_rewrite_cutoff_fy", "branch_migrate_from_date", "branch_map_file"):
			frappe.db.set_single_value(branch.SETTINGS, field, None)

	def _report(self):
		return frappe.db.get_single_value(branch.SETTINGS, "branch_migration_report") or ""

	def test_only_system_manager(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			branch_migrate.start("migrate")
		with self.assertRaises(frappe.PermissionError):
			branch_migrate.get_migration_status()

	def test_dry_run_writes_report_and_changes_nothing(self):
		before = self._state()
		result = branch_migrate.start("migrate")
		self.assertEqual(before, self._state())
		self.assertTrue(result["ok"])
		report = self._report()
		self.assertIn("Dry run", report)
		self.assertIn("From date", report.splitlines()[1])
		self.assertIn("tabGL Entry", report)

	def test_commit_verifies_and_reports(self):
		result = branch_migrate.start("migrate", commit=1)
		self.assertTrue(result["ok"], self._report())
		self.assertEqual(self._val("je_gl", "cost_center"), self.cc_a)
		report = self._report()
		self.assertIn("Verified", report)
		self.assertIn("check rows: ok", report)

	def test_failed_checks_say_so_plainly(self):
		with patch.object(branch_migrate, "_balances", side_effect=[{"trial balance": 1}, {"trial balance": 2}]):
			result = branch_migrate.start("migrate", commit=1)
		self.assertFalse(result["ok"])
		report = self._report()
		self.assertIn("check trial balance: FAILED", report)
		self.assertIn("nobody is posting", report)

	def test_uses_saved_from_date_and_lists_setup_records(self):
		frappe.db.set_single_value(branch.SETTINGS, "branch_migrate_from_date", "2026-01-01")
		_raw_insert(frappe.get_doc({"doctype": "POS Profile", "company": COMPANY, "location": LOC_A}))
		branch_migrate.start("migrate", commit=1)
		self.assertEqual(self._val("old_gl", "cost_center"), self.default_cc)
		report = self._report()
		self.assertIn("2026-01-01", report.splitlines()[1])
		self.assertIn("Setup records (no date of their own)", report)
		self.assertIn("tabPOS Profile", report)

	def test_from_date_before_closing_refused_before_queueing(self):
		pcv = frappe.get_doc(
			{"doctype": "Period Closing Voucher", "company": COMPANY, "period_end_date": "2025-12-31"}
		)
		pcv.docstatus = 1
		_raw_insert(pcv)
		frappe.db.set_single_value(branch.SETTINGS, "branch_migrate_from_date", "2025-06-01")
		with patch.object(frappe, "enqueue") as enqueue:
			with self.assertRaisesRegex(frappe.ValidationError, "Period Closing Voucher"):
				branch_migrate.start("migrate")
			enqueue.assert_not_called()
		status = branch_migrate.get_migration_status()
		self.assertIn("Period Closing Voucher", status["error"])

	def test_status_shows_default_from_date(self):
		frappe.db.set_single_value(branch.SETTINGS, "accounting_rewrite_cutoff_fy", "_Test Fiscal Year 2026")
		status = branch_migrate.get_migration_status()
		self.assertEqual(str(status["from_date"]), "2026-01-01")
		self.assertIn("Accounting Rewrite Cutoff", status["reason"])

	def test_blank_date_uses_each_company_default(self):
		# Cutoff 2026-01-01 is before this company's close: not a refusal, the
		# company starts the day after its close.
		frappe.db.set_single_value(branch.SETTINGS, "accounting_rewrite_cutoff_fy", "_Test Fiscal Year 2026")
		pcv = frappe.get_doc(
			{"doctype": "Period Closing Voucher", "company": COMPANY, "period_end_date": "2026-03-31"}
		)
		pcv.docstatus = 1
		_raw_insert(pcv)
		result = branch_migrate.start("migrate")
		self.assertTrue(result["ok"], self._report())
		self.assertIn(f"{COMPANY}: 2026-04-01", self._report())
		status = branch_migrate.get_migration_status()
		self.assertEqual(str(status["companies"][0]["date"]), "2026-04-01")

	def test_one_job_at_a_time(self):
		with patch.object(branch_migrate, "is_job_enqueued", lambda job_id: True):
			with self.assertRaisesRegex(frappe.ValidationError, "already"):
				branch_migrate.start("migrate")

	def test_enqueued_on_long_queue_with_fixed_job_id(self):
		with patch.object(frappe, "enqueue") as enqueue:
			branch_migrate.start("migrate", commit=1)
		kwargs = enqueue.call_args.kwargs
		self.assertEqual(kwargs["queue"], "long")
		self.assertEqual(kwargs["job_id"], branch_migrate.JOB_ID)
		self.assertTrue(kwargs["deduplicate"])

	def test_undo_last_migration(self):
		before = self._state()
		branch_migrate.start("migrate", commit=1)
		dry = branch_migrate.start("undo")
		self.assertNotEqual(before, self._state())
		self.assertGreater(dry["restored"], 0)
		branch_migrate.start("undo", commit=1)
		self.assertEqual(before, self._state())
		self.assertIn("Restored", self._report())

	def test_undo_moves_past_a_run_with_hand_edited_rows(self):
		older = branch_migrate.migrate(from_date="2026-01-01", commit=True)["run_id"]
		newer = branch_migrate.migrate(commit=True)["run_id"]  # picks up the 2025 rows
		doctype, name = self.rows["old_rows"][0]
		frappe.db.set_value(doctype, name, "cost_center", self.cc_a, update_modified=False)
		self.assertEqual(branch_migrate.last_run_id(), newer)
		result = branch_migrate.start("undo", commit=1)
		self.assertEqual(result["runs"], [newer])
		self.assertEqual(result["kept"], 1)
		self.assertIn("kept 1", self._report())
		self.assertEqual(frappe.db.get_value(doctype, name, "cost_center"), self.cc_a)
		# The kept row no longer holds the newer run open.
		self.assertEqual(branch_migrate.last_run_id(), older)
		branch_migrate.start("undo", commit=1)
		self.assertEqual(self._val("je_gl", "cost_center"), self.default_cc)
		self.assertIsNone(branch_migrate.last_run_id())

	def test_undo_leaves_rows_inside_a_closed_period(self):
		branch_migrate.migrate(commit=True)
		# The year 2025 is closed after the migration.
		pcv = frappe.get_doc(
			{"doctype": "Period Closing Voucher", "company": COMPANY, "period_end_date": "2025-12-31"}
		)
		pcv.docstatus = 1
		_raw_insert(pcv)
		dry = branch_migrate.start("undo")
		self.assertEqual(self._val("old_gl", "cost_center"), self.cc_b)
		self.assertGreaterEqual(dry["closed"].get("tabGL Entry", 0), 1)
		self.assertGreaterEqual(dry["closed"].get("tabJournal Entry Account", 0), 1)
		self.assertIn("closed period", self._report())
		result = branch_migrate.start("undo", commit=1)
		self.assertEqual(result["closed"], dry["closed"])
		self.assertEqual(self._val("old_gl", "cost_center"), self.cc_b)  # 2025: closed, left
		self.assertEqual(self._val("old_rows", "cost_center"), self.cc_b)  # date from its parent
		self.assertEqual(self._val("je_gl", "cost_center"), self.default_cc)  # 2026: open, restored
		self.assertIn(COMPANY, self._report())
		self.assertIsNone(branch_migrate.last_run_id())

	def test_create_cost_centers_from_attached_csv(self):
		loc = "BNS Branch Test Loc Csv"
		ensure_location(loc, "BTC", None, None)
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "bns_branch_map_test.csv",
				"is_private": 1,
				"content": f"location,company,cost_center_name\n{loc},{COMPANY},BNS Branch Test Csv\n",
			}
		).insert(ignore_permissions=True)
		self.addCleanup(lambda: os.path.exists(file.get_full_path()) and os.remove(file.get_full_path()))
		frappe.db.set_single_value(branch.SETTINGS, "branch_map_file", file.file_url)
		result = branch_migrate.start("create_cost_centers")
		self.assertEqual(len(result["create"]), 1)
		self.assertIn("Create: 1", self._report())
		self.assertFalse(frappe.db.exists("Cost Center", {"mirror_location": loc}))
		branch_migrate.start("create_cost_centers", commit=1)
		self.assertTrue(frappe.db.exists("Cost Center", {"mirror_location": loc}))

	def test_create_cost_centers_needs_a_file(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Branch Map"):
			branch_migrate.start("create_cost_centers")


class TestMigrationSectionVisible(BranchTestBase):
	"""A site that customised this doctype's permissions keeps only its own rules
	(Custom DocPerm replaces the doctype's). The migration section must still show
	to a System Manager there."""

	FIELDS = ("branch_map_file", "branch_migrate_from_date", "branch_migration_report")

	def tearDown(self):
		super().tearDown()
		frappe.clear_cache(doctype=branch.SETTINGS)

	def test_section_visible_with_customised_permissions(self):
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": branch.SETTINGS,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": "System Manager",
				"permlevel": 0,
				"read": 1,
				"write": 1,
			}
		).insert(ignore_permissions=True)
		frappe.clear_cache(doctype=branch.SETTINGS)
		meta = frappe.get_meta(branch.SETTINGS)
		self.assertTrue(any(p.doctype == "Custom DocPerm" for p in meta.permissions))
		levels = {p.permlevel for p in meta.permissions if p.role == "System Manager" and p.read}
		for fieldname in self.FIELDS:
			self.assertIn(meta.get_field(fieldname).permlevel, levels, fieldname)
