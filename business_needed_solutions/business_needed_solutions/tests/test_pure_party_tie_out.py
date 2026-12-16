"""Pure Accounts Receivable + Pure Accounts Payable = Pure Party Trial Balance, party-wise.

Every Pure Party Trial Balance line (one party, or a Party Link group knocked off into one) must
appear on exactly one row of exactly one of the two pure summaries, with the same net: a Dr line as
a positive receivable or a negative payable, a Cr line as a positive payable or a negative
receivable. No row may sit outside the trial balance and no line may be split or counted twice.

Each test posts one kind of balance that used to open a gap, then runs the tie-out over the whole
_Test Company. Uses ERPNext's _Test Company records; everything is rolled back after each test.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from business_needed_solutions.business_needed_solutions.report.pure_accounts_payable_summary import (
	pure_accounts_payable_summary,
)
from business_needed_solutions.business_needed_solutions.report.pure_accounts_receivable_summary import (
	pure_accounts_receivable_summary,
)
from business_needed_solutions.business_needed_solutions.report.pure_party_trial_balance import (
	pure_party_trial_balance,
)

COMPANY = "_Test Company"
FROM, TO = "2026-04-01", "2026-06-30"
BEFORE = "2026-02-10"  # inside the books, before the period
MID = "2026-05-16"  # 45 days before the To Date
SETTINGS = "BNS Branch Accounting Settings"


class TestPurePartyTieOut(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		if not frappe.db.exists("Company", COMPANY):
			raise cls.skipTest(cls, "needs ERPNext test records (_Test Company)")

	def setUp(self):
		frappe.db.savepoint("bns_pure_tie_out")

	def tearDown(self):
		frappe.db.rollback(save_point="bns_pure_tie_out")
		frappe.clear_document_cache(SETTINGS, SETTINGS)

	# ------------------------------------------------------------------ fixtures

	def _name(self, prefix):
		return f"_Test PT {prefix} {frappe.generate_hash(length=6)}"

	def _customer(self, name=None, currency="INR"):
		return frappe.get_doc({
			"doctype": "Customer", "customer_name": name or self._name("Cust"),
			"customer_group": "_Test Customer Group", "territory": "_Test Territory",
			"default_currency": currency,
		}).insert().name

	def _supplier(self, name=None):
		return frappe.get_doc({
			"doctype": "Supplier", "supplier_name": name or self._name("Supp"),
			"supplier_group": "_Test Supplier Group",
		}).insert().name

	def _link(self, primary_role, primary_party, secondary_party):
		frappe.get_doc({
			"doctype": "Party Link", "primary_role": primary_role, "primary_party": primary_party,
			"secondary_role": "Supplier" if primary_role == "Customer" else "Customer",
			"secondary_party": secondary_party,
		}).insert()

	def _je(self, date, party_type, party, debit=0, credit=0, account=None, exchange_rate=1):
		"""Post `debit`/`credit` (in the account's currency) to the party, against the bank."""
		account = account or ("Debtors - _TC" if party_type == "Customer" else "Creditors - _TC")
		base = flt((debit or credit) * exchange_rate, 2)
		je = frappe.get_doc({
			"doctype": "Journal Entry", "company": COMPANY, "posting_date": date,
			"multi_currency": 1 if exchange_rate != 1 else 0,
			"accounts": [
				{"account": account, "party_type": party_type, "party": party,
				 "cost_center": "_Test Cost Center - _TC", "exchange_rate": exchange_rate,
				 "debit_in_account_currency": debit, "credit_in_account_currency": credit},
				{"account": "_Test Bank - _TC", "cost_center": "_Test Cost Center - _TC",
				 "debit_in_account_currency": base if credit else 0,
				 "credit_in_account_currency": base if debit else 0},
			],
		})
		je.insert()
		je.submit()
		return je.name

	def _account(self, account_name, parent, account_type):
		return frappe.get_doc({
			"doctype": "Account", "account_name": account_name, "parent_account": parent,
			"company": COMPANY, "account_type": account_type, "is_group": 0,
		}).insert().name

	def _internal_accounts(self):
		"""A BNS internal branch debtor/creditor pair, set in BNS Branch Accounting Settings."""
		debtor = self._account(self._name("Internal Debtor"), "Accounts Receivable - _TC", "Receivable")
		creditor = self._account(self._name("Internal Creditor"), "Accounts Payable - _TC", "Payable")
		frappe.db.set_single_value(SETTINGS, {
			"internal_branch_debtor_account": debtor,
			"internal_branch_creditor_account": creditor,
		})
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		return debtor, creditor

	# ------------------------------------------------------------------ running the reports

	def _trial_balance(self, **filters):
		args = {"company": COMPANY, "from_date": FROM, "to_date": TO, "show_members": 1}
		args.update(filters)
		return pure_party_trial_balance.execute(frappe._dict(args))[1]

	def _summary(self, report, **filters):
		args = {"company": COMPANY, "from_date": FROM, "report_date": TO,
				"ageing_based_on": "Posting Date", "range": "30, 60, 90, 120"}
		args.update(filters)
		return report.execute(frappe._dict(args))[1]

	def _receivable(self, **filters):
		return self._summary(pure_accounts_receivable_summary, **filters)

	def _payable(self, **filters):
		return self._summary(pure_accounts_payable_summary, **filters)

	def _tie_out(self):
		"""Check the whole company ties, line by line; return (trial balance, receivable, payable)."""
		trial_balance = self._trial_balance()
		group_of, closing, lead = {}, {}, None
		for row in trial_balance[:-1]:
			key = (row["party_type"], row["party"])
			if row.get("indent"):
				group_of[key] = lead
				continue
			lead = group_of[key] = key
			closing[key] = flt(row["closing_debit"] - row["closing_credit"], 2)

		receivable, payable = self._receivable(), self._payable()
		netted, rows_per_line = {}, {}
		for name, rows, sign in (("receivable", receivable, 1), ("payable", payable, -1)):
			for row in rows:
				key = (row["party_type"], row["party"])
				self.assertIn(key, group_of, f"{name} row {key} is on no trial balance line")
				line = group_of[key]
				netted[line] = netted.get(line, 0.0) + sign * flt(row["outstanding"])
				rows_per_line[line] = rows_per_line.get(line, 0) + 1

		for line, count in rows_per_line.items():
			self.assertEqual(count, 1, f"trial balance line {line} is split over {count} rows")
		for line in set(closing) | set(netted):
			self.assertAlmostEqual(
				closing.get(line, 0.0), flt(netted.get(line, 0.0), 2), places=2,
				msg=f"{line}: trial balance {closing.get(line, 0.0)}, receivable less payable {netted.get(line)}",
			)

		totals = trial_balance[-1]
		receivable_dr = sum(flt(r["outstanding"]) for r in receivable if flt(r["outstanding"]) > 0)
		receivable_cr = -sum(flt(r["outstanding"]) for r in receivable if flt(r["outstanding"]) < 0)
		payable_cr = sum(flt(r["outstanding"]) for r in payable if flt(r["outstanding"]) > 0)
		payable_dr = -sum(flt(r["outstanding"]) for r in payable if flt(r["outstanding"]) < 0)
		self.assertAlmostEqual(flt(totals["closing_debit"], 2), flt(receivable_dr + payable_dr, 2), places=2)
		self.assertAlmostEqual(flt(totals["closing_credit"], 2), flt(payable_cr + receivable_cr, 2), places=2)
		return trial_balance, receivable, payable

	def _row(self, rows, party):
		found = [r for r in rows if r.get("party") == party]
		self.assertLessEqual(len(found), 1)
		return found[0] if found else None

	# ------------------------------------------------------------------ cases

	def test_internal_branch_balances_stay_out_of_both_summaries(self):
		debtor, creditor = self._internal_accounts()
		branch_customer, branch_supplier = self._customer(), self._supplier()
		self._je(BEFORE, "Customer", branch_customer, debit=1000, account=debtor)
		self._je(BEFORE, "Customer", branch_customer, debit=50)
		self._je(FROM, "Supplier", branch_supplier, credit=400, account=creditor)

		_tb, receivable, payable = self._tie_out()

		row = self._row(receivable, branch_customer)
		self.assertEqual(flt(row["outstanding"], 2), 50)
		self.assertEqual(flt(row["opening"], 2), 50)
		self.assertIsNone(self._row(payable, branch_supplier))

		with_gl = self._row(self._receivable(show_gl_balance=1), branch_customer)
		self.assertEqual(flt(with_gl["gl_balance"], 2), 50)
		self.assertEqual(flt(with_gl["diff"], 2), 0)

	def test_linked_pair_lands_once_on_the_side_it_nets_to(self):
		owes_us, we_owe = self._customer(), self._supplier()
		self._link("Customer", owes_us, we_owe)
		self._je(FROM, "Customer", owes_us, debit=1000)
		self._je(FROM, "Supplier", we_owe, credit=300)

		owed_less, owed_more = self._customer(), self._supplier()
		self._link("Supplier", owed_more, owed_less)
		self._je(FROM, "Customer", owed_less, debit=200)
		self._je(FROM, "Supplier", owed_more, credit=900)

		_tb, receivable, payable = self._tie_out()

		self.assertEqual(flt(self._row(receivable, owes_us)["outstanding"], 2), 700)
		self.assertIsNone(self._row(payable, we_owe))
		self.assertEqual(flt(self._row(payable, owed_more)["outstanding"], 2), 700)
		self.assertIsNone(self._row(receivable, owed_less))

	def test_unlinked_advance_stays_on_its_own_side_as_a_negative(self):
		advance_from = self._customer()
		self._je(FROM, "Customer", advance_from, credit=500)

		_tb, receivable, payable = self._tie_out()

		self.assertEqual(flt(self._row(receivable, advance_from)["outstanding"], 2), -500)
		self.assertIsNone(self._row(payable, advance_from))

	def test_same_named_customer_and_supplier_without_a_party_link_are_not_netted(self):
		"""Party Link is what makes two parties one entity — in the trial balance and in BNS's own
		common-party square-off. A shared name alone is not."""
		name = self._name("Same")
		customer, supplier = self._customer(name), self._supplier(name)
		self.assertEqual(customer, supplier)
		self._je(FROM, "Customer", customer, debit=500)
		self._je(FROM, "Supplier", supplier, credit=200)

		_tb, receivable, payable = self._tie_out()

		self.assertEqual(flt(self._row(receivable, customer)["outstanding"], 2), 500)
		self.assertEqual(flt(self._row(payable, supplier)["outstanding"], 2), 200)

	def test_linked_supplier_is_kept_when_a_supplier_shares_the_customers_name(self):
		name = self._name("Shared")
		customer, namesake = self._customer(name), self._supplier(name)
		linked = self._supplier()
		self._link("Customer", customer, linked)
		self._je(FROM, "Customer", customer, debit=1000)
		self._je(FROM, "Supplier", linked, credit=300)
		self._je(FROM, "Supplier", namesake, credit=200)

		_tb, receivable, payable = self._tie_out()

		self.assertEqual(flt(self._row(receivable, customer)["outstanding"], 2), 700)
		self.assertEqual(flt(self._row(payable, namesake)["outstanding"], 2), 200)
		self.assertIsNone(self._row(payable, linked))

	def test_employee_balance_on_a_payable_account_is_not_a_supplier_payable(self):
		employee = frappe.get_all("Employee", filters={"company": COMPANY}, pluck="name", limit=1)
		if not employee:
			self.skipTest("needs an _Test Company employee")
		self._je(FROM, "Employee", employee[0], credit=250)

		_tb, _receivable, payable = self._tie_out()

		self.assertIsNone(self._row(payable, employee[0]))

	def test_customers_linked_through_one_supplier_are_one_line(self):
		"""Two customers both linked to one supplier are one entity, even when that supplier has
		nothing outstanding today — the same line the trial balance prints."""
		first, second, hub = self._customer(), self._customer(), self._supplier()
		self._link("Customer", first, hub)
		self._link("Customer", second, hub)
		self._je(FROM, "Customer", first, debit=300)
		self._je(FROM, "Customer", second, debit=200)
		self._je(FROM, "Supplier", hub, debit=100)
		self._je(FROM, "Supplier", hub, credit=100)

		_tb, receivable, _payable = self._tie_out()

		lead = self._row(receivable, min(first, second))
		self.assertEqual(flt(lead["outstanding"], 2), 500)
		self.assertIsNone(self._row(receivable, max(first, second)))

	def test_foreign_currency_receivable_ages_in_company_currency(self):
		"""Trial balance ageing: a USD debtor's buckets are in INR, like its closing beside them."""
		customer = self._customer(currency="USD")
		self._je(FROM, "Customer", customer, debit=100, account="_Test Receivable USD - _TC", exchange_rate=80)

		trial_balance, receivable, _payable = self._tie_out()
		self.assertEqual(flt(self._row(receivable, customer)["outstanding"], 2), 8000)

		row = self._row(self._trial_balance(), customer)
		self.assertEqual(flt(row["closing_debit"], 2), 8000)
		self.assertEqual(flt(row["total_due"], 2), 8000)
		self.assertEqual(flt(row["total_due_vs_closing"], 2), 0)

	def test_running_account_ages_fifo_at_the_report_date_in_all_three(self):
		"""An advance knocks off the party's oldest dues first (FIFO), always: there is no switch for it. Dues age
		as at the report date (the summaries' Posting Date, the trial balance's To Date), not today."""
		customer, supplier = self._customer(), self._supplier()
		self._je(BEFORE, "Customer", customer, debit=1000)  # 140 days old at the To Date: 121-Above
		self._je(TO, "Customer", customer, debit=500)  # 0 days: 0-30
		self._je(MID, "Customer", customer, credit=300)  # unallocated receipt, 45 days: 31-60
		self._je(BEFORE, "Supplier", supplier, credit=1000)
		self._je(TO, "Supplier", supplier, credit=500)
		self._je(MID, "Supplier", supplier, debit=300)  # unallocated advance paid

		for filters in ({}, {"adjust_running_accounts": 0}):
			for label, rows, party in (
				("receivable", self._receivable(**filters), customer),
				("payable", self._payable(**filters), supplier),
				("trial balance", self._trial_balance(**filters), customer),
				("trial balance", self._trial_balance(**filters), supplier),
			):
				row = self._row(rows, party)
				self.assertEqual(
					[flt(row.get(f), 2) for f in ("range1", "range2", "range5", "total_due")],
					[500, 0, 700, 1200],
					(label, filters),
				)

	def test_an_advance_keeps_its_age_in_all_three(self):
		"""A party in advance keeps the advance's age: its dues knock off the oldest advances first, and what is
		left ages where it was paid. The buckets add up to the outstanding; the trial balance shows the same
		buckets on the side the line lands on."""
		paid_ahead, paid_more = self._customer(), self._customer()
		self._je(BEFORE, "Customer", paid_ahead, credit=500)  # advance alone, 140 days old: 121-Above
		self._je(BEFORE, "Customer", paid_more, debit=1000)  # due, 140 days old
		self._je(MID, "Customer", paid_more, credit=1500)  # receipt, 45 days old: 31-60

		trial_balance = self._trial_balance()
		for party, expected in ((paid_ahead, [0, 0, -500, -500]), (paid_more, [0, -500, 0, -500])):
			fields = ("range1", "range2", "range5", "total_due")
			row = self._row(self._receivable(), party)
			self.assertEqual([flt(row.get(f), 2) for f in fields], expected, party)
			self.assertEqual(flt(row["outstanding"], 2), expected[-1])
			line = self._row(trial_balance, party)
			self.assertEqual(line["ageing_side"], "Payable")
			self.assertEqual([-flt(line.get(f), 2) for f in fields], expected, party)

	def test_no_ageing_or_fifo_checkbox_in_the_three_reports(self):
		import os

		report_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "report")
		for report in (
			"pure_party_trial_balance",
			"pure_accounts_receivable_summary",
			"pure_accounts_payable_summary",
		):
			with open(os.path.join(report_dir, report, f"{report}.js")) as f:
				script = f.read()
			self.assertNotIn("adjust_running_accounts", script, report)
			self.assertNotIn("show_ageing", script, report)
