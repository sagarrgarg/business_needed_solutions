"""
BNS Branch Accounting - moving a site from Location to Cost Center branches.

BNS Branch Accounting Settings > Branch > Branch Migration runs this module
(System Manager, one background job at a time; see start and run_job); nothing
runs it automatically:

    Create Branch Cost Centers   create_cost_centers(file_path, commit)
    Migrate: Dry Run / Commit    migrate(from_date, commit)
    Undo Last Migration          undo(run_id, commit)

A dry run only reports what would change. A commit needs empty repost queues
and the branch dimension still on Location. Each run's report is saved in
Settings.branch_migration_report.

migrate
1. reads Location -> Cost Center from Cost Center.mirror_location;
2. backs up (table, row, field, old value, new value) for every value it
   changes, in `tabBNS Branch Migration Backup`;
3. sets cost_center from location on every table that has both columns
   (documents, their rows, GL Entry, Payment Ledger Entry, assets ...) with
   set-based SQL that never touches `modified`; a rerun picks up where a
   stopped run left off, because rows already on their branch are skipped;
4. derives the branch for rows without a Location only where it is certain
   (Stock Entry rows from their warehouse; Stock Reconciliation and Payment
   Entry when everything is in one branch, with their ledger rows) and lists
   what is left;
   Warehouse.cost_center is set for each warehouse exactly one branch links
   to, so the Cost Center mode fill hooks find it after the switch;
5. fills billing_branch from billing_location, else from custom_destination
   on internal documents (exact Location name only);
6. with a from-date leaves every earlier dated row untouched; setup records
   with no date of their own (Asset, POS Profile, templates...) say where
   things belong now, so they move whatever the from-date (listed as setup);
   a blank from-date defaults, for each company, to the later of the
   Accounting Rewrite Cutoff and the day after the company's last closed
   period (Period Closing Voucher or closed Accounting Period); a from-date
   before a company's first open day is refused (resolve_from_date);
7. never deletes or clears a Location, renames, posts, cancels or reposts;
8. checks changed = expected rows; ledger per branch: each branch's totals
   after = its Location's totals before plus only rows that had no branch,
   nothing else moved; no ledger row keeps a Location without its branch; and
   unchanged trial balance, party balances and stock balances; only then
   writes branch_migration_verified_on.

undo restores every backed-up value whose current value is still
the migrated one (newest run first), leaves rows dated inside a closed period
(listed), and clears branch_migration_verified_on.
"""

from __future__ import annotations

import csv
import time
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, now_datetime
from frappe.utils.background_jobs import is_job_enqueued

from business_needed_solutions.bns_branch_accounting.branch import (
	COST_CENTER,
	LOCATION,
	SETTINGS,
	clear_branch_cache,
	get_branch_mode,
	get_switch_problems,
)

BACKUP = "BNS Branch Migration Backup"
# Backup row state (column `restored`): 0 still migrated, 1 restored by undo,
# 2 kept by undo because the value changed after the migration, 3 left by undo
# because the row is dated inside a closed period.
RESTORED, KEPT, CLOSED = 1, 2, 3
BACKUP_TABLE = f"tab{BACKUP}"
# Tables with location + cost_center that must not be rewritten.
EXCLUDED_TABLES = {"tabBudget", BACKUP_TABLE}
# Child rows that get their branch from their warehouse (_derive), not from the
# document's Location.
NO_INHERIT_TABLES = {"tabStock Entry Detail"}
LEDGER_TABLES = ("tabGL Entry", "tabPayment Ledger Entry")
CHUNK = 500

# Mirror branch for a row's Location, scoped to the row's company.
MIRROR_JOIN = (
	"INNER JOIN `tabCost Center` m ON m.mirror_location = t.location "
	"AND m.company = {company} AND m.is_group = 0 AND m.disabled = 0"
)


def echo(msg=""):
	print(msg, flush=True)


# ---------------------------------------------------------------------------
# Preconditions
# ---------------------------------------------------------------------------


def commit_preconditions() -> list[str]:
	"""Reasons a commit run must wait (empty = go).

	Maintenance mode is not asked for: the desk runs these, and Frappe puts
	every request in read-only mode while it is on. Postings made during a run
	are caught by the checks, which then refuse to mark the site verified.
	"""
	problems = []
	queued = frappe.db.count("Repost Item Valuation", {"docstatus": 1, "status": ("in", ("Queued", "In Progress"))})
	if queued:
		problems.append(_("{0} Repost Item Valuation entries are queued or running.").format(queued))
	if frappe.db.table_exists("Repost Payment Ledger"):
		rpl = frappe.db.count("Repost Payment Ledger", {"docstatus": 1, "repost_status": "Queued"})
		if rpl:
			problems.append(_("{0} Repost Payment Ledger entries are queued.").format(rpl))
	return problems


def _require_commit_ok():
	problems = commit_preconditions()
	if problems:
		frappe.throw("<br>".join(problems), title=_("Cannot commit"))


# ---------------------------------------------------------------------------
# From-date and cutoffs
# ---------------------------------------------------------------------------


def branch_companies() -> list[str]:
	"""Companies that have branch cost centres (all companies when none has)."""
	return frappe.db.sql_list(
		"""SELECT DISTINCT company FROM `tabCost Center`
		WHERE IFNULL(mirror_location, '') != '' AND is_group = 0 AND disabled = 0"""
	) or frappe.db.sql_list("SELECT name FROM `tabCompany`")


def closing_floors(companies) -> dict:
	"""{company: {date, reason, kind}}: the first open day after the company's
	latest submitted Period Closing Voucher (kind "pcv") or closed Accounting
	Period (kind "period"), whichever is later. Companies with neither are left out."""
	floors = {}
	for r in frappe.db.sql(
		"""SELECT p.name, p.company, p.period_end_date AS end_date FROM `tabPeriod Closing Voucher` p
		WHERE p.docstatus = 1 AND p.company IN %(companies)s
		AND p.period_end_date = (SELECT MAX(x.period_end_date) FROM `tabPeriod Closing Voucher` x
			WHERE x.docstatus = 1 AND x.company = p.company)""",
		{"companies": tuple(companies)},
		as_dict=True,
	):
		floors[r.company] = frappe._dict(
			date=getdate(add_days(r.end_date, 1)),
			kind="pcv",
			reason=_("the day after Period Closing Voucher {0} (to {1})").format(r.name, r.end_date),
		)
	for r in frappe.db.sql(
		"""SELECT ap.name, ap.company, ap.end_date FROM `tabAccounting Period` ap
		WHERE ap.disabled = 0 AND ap.company IN %(companies)s
		AND EXISTS (SELECT 1 FROM `tabClosed Document` cd WHERE cd.parent = ap.name
			AND cd.parenttype = 'Accounting Period' AND cd.closed = 1)
		ORDER BY ap.end_date""",
		{"companies": tuple(companies)},
		as_dict=True,
	):
		day = getdate(add_days(r.end_date, 1))
		if r.company not in floors or day > floors[r.company].date:
			floors[r.company] = frappe._dict(
				date=day,
				kind="period",
				reason=_("the day after closed Accounting Period {0} (to {1})").format(r.name, r.end_date),
			)
	return floors


def resolve_from_date(from_date=None) -> frappe._dict:
	"""The from-date a migration uses for each branch company, and why.

	Returns {date, reason, companies: {company: {date, reason}}}: date is the
	From Date given, else the Accounting Rewrite Cutoff (start of its Fiscal
	Year), else None; each company's date is the later of that and the first
	day after the company's last closed period (Period Closing Voucher or
	closed Accounting Period). None means every row of the company.
	A given From Date before a company's first open day is refused, naming the
	company: a Period Closing Voucher closes Profit and Loss per cost centre and
	per accounting dimension, so its rows and Account Closing Balance would no
	longer match the moved rows.
	"""
	from business_needed_solutions.bns_branch_accounting.utils import _get_accounting_rewrite_cutoff_date

	companies = branch_companies()
	floors = closing_floors(companies)
	if from_date:
		base = getdate(from_date)
		base_reason = _("From Date set in the Branch Migration section")
		for company in companies:
			floor = floors.get(company)
			if not floor or base >= floor.date:
				continue
			if floor.kind == "pcv":
				msg = _(
					"From Date {0} is before {1} for {2}, {3}. A Period Closing Voucher closes Profit and"
					" Loss per cost centre and per accounting dimension. Moving rows of a closed year to"
					" other cost centres would leave that year's Profit and Loss not netting to zero per"
					" cost centre, and its Account Closing Balance would no longer match the ledger."
					" Use {1} or later."
				)
			else:
				msg = _(
					"From Date {0} is before {1} for {2}, {3}. Rows inside a closed Accounting Period"
					" must not change. Use {1} or later."
				)
			frappe.throw(msg.format(base, floor.date, company, floor.reason), title=_("Closed period"))
	else:
		cutoff = _get_accounting_rewrite_cutoff_date()
		base = getdate(cutoff) if cutoff else None
		if base:
			fy = frappe.db.get_single_value(SETTINGS, "accounting_rewrite_cutoff_fy")
			base_reason = _("Default: the Accounting Rewrite Cutoff ({0})").format(fy)
		elif floors:
			base_reason = _("Default: no Accounting Rewrite Cutoff; each company from its last closed period")
		else:
			base_reason = _("No Accounting Rewrite Cutoff and no closed period: every row is migrated")

	per_company = {}
	for company in companies:
		floor = floors.get(company)
		if floor and (not base or floor.date > base):
			per_company[company] = frappe._dict(date=floor.date, reason=floor.reason)
		elif base:
			per_company[company] = frappe._dict(date=base, reason=base_reason)
		else:
			per_company[company] = frappe._dict(date=None, reason=_("every row"))
	return frappe._dict(date=base, reason=base_reason, companies=per_company)


def _date_filter(date_expr, company_expr, dates) -> tuple[str, dict]:
	"""(" AND ...", params) keeping rows dated on or after their company's
	from-date; ("", {}) when no company has one."""
	dated = sorted((c, d) for c, d in dates.items() if d)
	if not dated:
		return "", {}
	params, whens = {}, []
	for i, (company, date) in enumerate(dated):
		params[f"fd_c{i}"], params[f"fd_d{i}"] = company, date
		whens.append(f"WHEN %(fd_c{i})s THEN %(fd_d{i})s")
	return f" AND {date_expr} >= (CASE {company_expr} {' '.join(whens)} ELSE '0001-01-01' END)", params


# ---------------------------------------------------------------------------
# Create Branch Cost Centers
# ---------------------------------------------------------------------------


def _root_cost_center(company):
	return frappe.db.get_value(
		COST_CENTER, {"company": company, "is_group": 1, "parent_cost_center": ("is", "not set")}, "name"
	) or frappe.db.get_value(COST_CENTER, {"company": company, "is_group": 1}, "name", order_by="lft asc")


def create_cost_centers(file_path, commit=False) -> dict:
	"""Create or update one leaf branch Cost Center per Location row of a CSV.

	Columns: location, company (required); cost_center_name, parent_cost_center,
	branch_code, linked_address, linked_warehouse, is_gstin_primary (optional;
	code, address and warehouse default to the Location's).
	"""
	if commit:
		_require_commit_ok()

	with open(file_path, newline="", encoding="utf-8-sig") as fh:
		rows = [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]

	loc_meta = frappe.get_meta(LOCATION)
	loc_fields = [f for f in ("lbs_location_code", "linked_address", "linked_warehouse") if loc_meta.has_field(f)]
	plan = {"create": [], "update": [], "unchanged": [], "errors": []}

	for i, r in enumerate(rows, start=2):
		location, company = r.get("location"), r.get("company")
		if not location or not frappe.db.exists(LOCATION, location):
			plan["errors"].append(_("line {0}: Location {1} not found").format(i, location or "''"))
			continue
		if not company or not frappe.db.exists("Company", company):
			plan["errors"].append(_("line {0}: Company {1} not found").format(i, company or "''"))
			continue
		loc = frappe.db.get_value(LOCATION, location, loc_fields, as_dict=True) if loc_fields else frappe._dict()
		code = loc.get("lbs_location_code")
		values = {
			"branch_code": r.get("branch_code") or code,
			"mirror_location": location,
			"linked_address": r.get("linked_address") or loc.get("linked_address"),
			"linked_warehouse": r.get("linked_warehouse") or loc.get("linked_warehouse"),
			"is_gstin_primary": cint(r.get("is_gstin_primary")),
		}
		if code and values["branch_code"] != code:
			plan["errors"].append(_("line {0}: branch_code must equal the Location Code {1}").format(i, code))
			continue
		existing = frappe.db.get_value(COST_CENTER, {"mirror_location": location}, ["name", "company"], as_dict=True)
		if existing:
			if existing.company != company:
				plan["errors"].append(
					_("line {0}: {1} already mirrors {2} for {3}").format(i, existing.name, location, existing.company)
				)
				continue
			current = frappe.db.get_value(COST_CENTER, existing.name, list(values), as_dict=True)
			# An update fills or changes values; a blank never clears one.
			diff = {k: v for k, v in values.items() if v and (current.get(k) or None) != v}
			(plan["update"] if diff else plan["unchanged"]).append((existing.name, diff))
			continue
		parent = r.get("parent_cost_center") or _root_cost_center(company)
		name = r.get("cost_center_name") or location
		plan["create"].append((name, {"company": company, "parent_cost_center": parent, **values}))

	echo(
		f"Create: {len(plan['create'])}  Update: {len(plan['update'])}  "
		f"Unchanged: {len(plan['unchanged'])}  Errors: {len(plan['errors'])}"
	)
	for name, vals in plan["create"]:
		echo(f"  + {name}: {vals}")
	for name, diff in plan["update"]:
		echo(f"  ~ {name}: {diff}")
	for err in plan["errors"]:
		echo(f"  ! {err}")

	if not commit:
		echo("Dry run: nothing written.")
		return plan
	if plan["errors"]:
		frappe.throw(_("Fix the errors above first; nothing was written."))

	for name, vals in plan["create"]:
		frappe.get_doc({"doctype": COST_CENTER, "cost_center_name": name, "is_group": 0, **vals}).insert(
			ignore_permissions=True
		)
	for name, diff in plan["update"]:
		doc = frappe.get_doc(COST_CENTER, name)
		doc.update(diff)
		doc.save(ignore_permissions=True)
	frappe.db.commit()
	echo("Committed.")
	return plan


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def _columns_by_table() -> dict:
	rows = frappe.db.sql(
		"""SELECT table_name, column_name FROM information_schema.columns
		WHERE table_schema = DATABASE()
		AND column_name IN ('location', 'cost_center', 'company', 'parent', 'parenttype',
			'posting_date', 'transaction_date', 'date', 'completion_date', 'closing_date')"""
	)
	cols = defaultdict(set)
	for table, column in rows:
		cols[table].add(column)
	return cols


# Dated records whose date column has another name. Every other table without a
# posting or transaction date is a setup record (moved whatever the from-date).
OWN_DATE_COLUMN = {
	"tabAccount Closing Balance": "closing_date",
	"tabAsset Repair": "completion_date",
	"tabAsset Value Adjustment": "date",
}


def _date_column(cols, table):
	for c in ("posting_date", "transaction_date", OWN_DATE_COLUMN.get(table)):
		if c and c in cols:
			return c
	return None


def branch_tables() -> tuple[list[dict], list[str]]:
	"""Tables with both location and cost_center, and how to scope each.

	Returns (specs, skipped). A spec is {table, scopes: [{join, params, company,
	date}]}; a child table gets one scope per parent doctype (joined for its
	company and date). skipped lists tables that have no company to scope by.
	"""
	cols = _columns_by_table()
	specs, skipped = [], []
	for table, c in sorted(cols.items()):
		if not {"location", "cost_center"} <= c or table in EXCLUDED_TABLES:
			continue
		if "company" in c:
			date_col = _date_column(c, table)
			specs.append(
				{
					"table": table,
					"scopes": [
						{"join": "", "params": {}, "company": "t.company", "date": f"t.{date_col}" if date_col else None}
					],
				}
			)
			continue
		scopes = []
		if "parenttype" in c:
			for (ptype,) in frappe.db.sql(
				f"SELECT DISTINCT parenttype FROM `{table}` WHERE IFNULL(parenttype, '') != ''"
			):
				pcols = cols.get(f"tab{ptype}", set())
				if "company" not in pcols:
					skipped.append(f"{table} (rows of {ptype})")
					continue
				pdate = _date_column(pcols, f"tab{ptype}")
				scopes.append(
					{
						"join": f"INNER JOIN `tab{ptype}` p ON p.name = t.parent AND t.parenttype = %(ptype)s",
						"params": {"ptype": ptype},
						"company": "p.company",
						"date": f"p.{pdate}" if pdate else None,
						# A row with no Location of its own takes the document's.
						"inherit": "location" in pcols and table not in NO_INHERIT_TABLES,
					}
				)
		if scopes:
			specs.append({"table": table, "scopes": scopes})
		elif "parenttype" not in c:
			skipped.append(table)
	return specs, skipped


def mirror_map() -> dict:
	"""{cost_center: mirror Location} for enabled leaf branch cost centres."""
	return dict(
		frappe.db.sql(
			"""SELECT name, mirror_location FROM `tabCost Center`
			WHERE IFNULL(mirror_location, '') != '' AND is_group = 0 AND disabled = 0"""
		)
	)


# ---------------------------------------------------------------------------
# Backup + update
# ---------------------------------------------------------------------------


def ensure_backup_table():
	frappe.db.sql_ddl(
		f"""CREATE TABLE IF NOT EXISTS `{BACKUP_TABLE}` (
			`id` BIGINT AUTO_INCREMENT PRIMARY KEY,
			`run_id` VARCHAR(40) NOT NULL,
			`batch` INT NOT NULL,
			`tab` VARCHAR(160) NOT NULL,
			`row_name` VARCHAR(140) NOT NULL,
			`field` VARCHAR(64) NOT NULL,
			`old_value` VARCHAR(140) NULL,
			`new_value` VARCHAR(140) NULL,
			`restored` TINYINT NOT NULL DEFAULT 0,
			`created` DATETIME(6) NULL,
			KEY `run_batch` (`run_id`, `batch`),
			KEY `tab_row` (`tab`, `row_name`)
		) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"""
	)


class Run:
	"""One migration run: id, commit flag and batch counter."""

	def __init__(self, commit):
		self.commit = commit
		self.id = f"{now_datetime():%Y%m%d%H%M%S}-{frappe.generate_hash(length=6)}"
		self.batch = 0
		# (voucher_type, voucher_no) whose ledger rows got a derived branch: a dry
		# run writes nothing, so its "left without a branch" list leaves them out.
		self.ledger_vouchers = set()

	def change(self, table, field, new_expr, from_where, params) -> tuple[int, int]:
		"""Back up then set `field` = new_expr on the rows of from_where.

		from_where is "FROM `table` t [JOIN ...] WHERE ..." with the target
		table as alias t; new_expr is an SQL expression over those aliases.
		Returns (expected rows, changed rows).
		"""
		expected = frappe.db.sql(f"SELECT COUNT(*) {from_where}", params)[0][0]
		if not self.commit or not expected:
			return expected, 0
		self.batch += 1
		key = {"run_id": self.id, "batch": self.batch, "tab": table, "field": field}
		frappe.db.sql(
			f"""INSERT INTO `{BACKUP_TABLE}` (run_id, batch, tab, row_name, field, old_value, new_value, created)
			SELECT %(run_id)s, %(batch)s, %(tab)s, t.name, %(field)s, t.`{field}`, {new_expr}, NOW(6)
			{from_where}""",
			{**params, **key},
		)
		on = "b.run_id = %(run_id)s AND b.batch = %(batch)s AND b.row_name = t.name"
		frappe.db.sql(f"UPDATE `{table}` t INNER JOIN `{BACKUP_TABLE}` b ON {on} SET t.`{field}` = b.new_value", key)
		changed = frappe.db.sql(
			f"SELECT COUNT(*) FROM `{table}` t INNER JOIN `{BACKUP_TABLE}` b ON {on} WHERE t.`{field}` <=> b.new_value",
			key,
		)[0][0]
		return expected, changed


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _balances():
	"""Totals that the migration must not change."""
	tb = {
		(r[0], r[1]): (flt(r[2], 6), flt(r[3], 6))
		for r in frappe.db.sql(
			"""SELECT company, account, SUM(debit), SUM(credit) FROM `tabGL Entry`
			WHERE is_cancelled = 0 GROUP BY company, account"""
		)
	}
	party = {
		(r[0], r[1], r[2], r[3]): flt(r[4], 6)
		for r in frappe.db.sql(
			"""SELECT company, account, party_type, party, SUM(amount) FROM `tabPayment Ledger Entry`
			WHERE delinked = 0 GROUP BY company, account, party_type, party"""
		)
	}
	stock = {
		(r[0], r[1]): (flt(r[2], 6), flt(r[3], 6))
		for r in frappe.db.sql(
			"""SELECT warehouse, item_code, SUM(actual_qty), SUM(stock_value_difference)
			FROM `tabStock Ledger Entry` WHERE is_cancelled = 0 GROUP BY warehouse, item_code"""
		)
	}
	return {"trial balance": tb, "party balances": party, "stock balances": stock}


UNALLOCATED_KEY = "~unallocated"
# The rule the checks hold the run to, written out on its own (not MIRROR_JOIN)
# so a fault in what the run uses cannot also pass the check.
_CHECK_BRANCH_JOIN = (
	"LEFT JOIN `tabCost Center` m ON m.mirror_location = g.location "
	"AND m.company = g.company AND m.is_group = 0 AND m.disabled = 0"
)
OLD_KEY = "~before from-date: "
NO_BRANCH_KEY = "~no branch: "


def _gl_branch_totals(dates, after) -> dict:
	"""{(company, key): [debit, credit]} of every GL row, independent of how the
	run moves them.

	From each company's from-date on, a row with a Location counts for the
	branch its Location mirrors before the run (NO_BRANCH_KEY + Location if it
	mirrors none) and for its own cost centre after. A row with no Location
	counts for its cost centre, or UNALLOCATED_KEY. Rows dated before the
	from-date count for OLD_KEY + their cost centre."""
	date_sql, params = _date_filter("g.posting_date", "g.company", dates)
	in_range = date_sql[len(" AND ") :] if date_sql else "1 = 1"
	located = "g.cost_center" if after else f"IFNULL(m.name, CONCAT('{NO_BRANCH_KEY}', g.location))"
	key = f"""CASE
		WHEN NOT ({in_range}) THEN CONCAT('{OLD_KEY}', IFNULL(g.cost_center, ''))
		WHEN IFNULL(g.location, '') != '' THEN IFNULL({located}, '')
		WHEN {_unallocated('g', 'g.company')} THEN '{UNALLOCATED_KEY}'
		ELSE g.cost_center END"""
	join = "" if after else _CHECK_BRANCH_JOIN
	return {
		(company, k): [flt(dr), flt(cr)]
		for company, k, dr, cr in frappe.db.sql(
			f"""SELECT g.company, {key} AS k, SUM(g.debit), SUM(g.credit)
			FROM `tabGL Entry` g {join} GROUP BY g.company, k""",
			params,
		)
	}


def _ledger_check(before, after, branches) -> list[str]:
	"""What the run did wrong to the ledger, measured by _gl_branch_totals.

	A branch may only gain (rows that had no branch), unallocated rows may only
	shrink, and nothing else may move: not another cost centre, not a row dated
	before the from-date, and no row may keep a Location that mirrors no branch."""
	problems = []
	for company, k in sorted(set(before) | set(after)):
		was, now = before.get((company, k), [0, 0]), after.get((company, k), [0, 0])
		moved = [flt(now[i] - was[i], 2) for i in (0, 1)]
		if k.startswith(NO_BRANCH_KEY):
			problems.append(f"{company}: {k}")
		elif k == UNALLOCATED_KEY:
			if any(m > 0.005 for m in moved):
				problems.append(f"{company}: unallocated rows grew by {moved}")
		elif k in branches:
			if any(m < -0.005 for m in moved):
				problems.append(f"{company}: branch {k} lost {moved}")
		elif any(abs(m) > 0.005 for m in moved):
			problems.append(f"{company}: {k or 'blank cost centre'} moved {moved}")
	return problems


def _location_without_branch(dates) -> int:
	"""GL rows from the from-date on whose Location is set but whose cost centre
	is not the branch that Location mirrors."""
	date_sql, params = _date_filter("g.posting_date", "g.company", dates)
	join = _CHECK_BRANCH_JOIN
	return frappe.db.sql(
		f"""SELECT COUNT(*) FROM `tabGL Entry` g {join}
		WHERE IFNULL(g.location, '') != '' AND NOT (g.cost_center <=> m.name){date_sql}""",
		params,
	)[0][0]


def _unallocated(alias, company_expr):
	return (
		f"(IFNULL({alias}.cost_center, '') = '' OR {alias}.cost_center = "
		f"(SELECT c.cost_center FROM `tabCompany` c WHERE c.name = {company_expr}))"
	)


# ---------------------------------------------------------------------------
# Migrate
# ---------------------------------------------------------------------------


def migrate(from_date=None, commit=False) -> dict:
	"""See the module docstring. Returns a report dict (also printed)."""
	started = time.monotonic()
	resolved = resolve_from_date(from_date)
	from_date = resolved.date
	dates = {c: v.date for c, v in resolved.companies.items()}
	problems = get_switch_problems(check_verified=False)
	if problems:
		frappe.throw("<br>".join(problems), title=_("Branch Cost Centers are not ready"))
	if commit:
		_require_commit_ok()
		# An old stamp must not outlive a run that fails or stops: clear it and
		# commit before the first data change; it is set again only when every
		# check passes.
		frappe.db.set_single_value(SETTINGS, "branch_migration_verified_on", None)
		frappe.db.commit()
		clear_branch_cache()
		ensure_backup_table()

	run = Run(commit)
	mirrors = mirror_map()
	report = {
		"run_id": run.id,
		"tables": [],
		"derived": [],
		"unmatched_billing": {},
		"listed": [],
		"checks": {},
		"skipped": [],
		"setup": [],
		"from_date": from_date,
		"from_date_reason": resolved.reason,
		"company_from_dates": {c: (v.date, v.reason) for c, v in resolved.companies.items()},
	}
	gl_before = _gl_branch_totals(dates, after=False) if commit else None
	before = _balances() if commit else None

	echo(
		f"Run {run.id} ({'COMMIT' if commit else 'dry run'}), {len(mirrors)} branch cost centres"
		+ (f", from {from_date}" if from_date else "")
	)
	echo(f"  {resolved.reason}")
	for company, v in resolved.companies.items():
		echo(f"  {company}: {v.date or '-'} ({v.reason})")

	# Step 3: every table with both location and cost_center.
	specs, skipped = branch_tables()
	report["skipped"] = skipped
	for table in skipped:
		echo(f"  skipped (no company to scope by): {table}")
	for i, spec in enumerate(specs):
		table = spec["table"]
		_progress(i, len(specs) + 2, table)
		t0 = time.monotonic()
		exp_total = chg_total = 0
		for scope in spec["scopes"]:
			params = dict(scope["params"])
			if scope["date"]:
				date_sql, date_params = _date_filter(scope["date"], scope["company"], dates)
			else:
				# A setup record: where it belongs now, whatever the from-date.
				date_sql, date_params = "", {}
				if any(dates.values()):
					report["setup"].append(table + (f" (rows of {scope['params']['ptype']})" if scope["join"] else ""))
			params.update(date_params)
			from_where = (
				f"FROM `{table}` t {scope['join']} {MIRROR_JOIN.format(company=scope['company'])} "
				f"WHERE NOT (t.cost_center <=> m.name){date_sql}"
			)
			e, c = run.change(table, "cost_center", "m.name", from_where, params)
			exp_total += e
			chg_total += c
			if scope.get("inherit"):
				e, c = _inherit_document_branch(run, table, scope, params, date_sql)
				exp_total += e
				chg_total += c
		if commit:
			frappe.db.commit()
		secs = time.monotonic() - t0
		report["tables"].append({"table": table, "expected": exp_total, "changed": chg_total, "seconds": round(secs, 2)})
		if exp_total:
			echo(f"  {table}: {exp_total} rows" + (f", changed {chg_total}" if commit else "") + f" ({secs:.2f}s)")

	# Steps 4 and 5.
	_progress(len(specs), len(specs) + 2, _("Rows without a Location"))
	_derive(run, mirrors, dates, report)
	_progress(len(specs) + 1, len(specs) + 2, _("Billing branch"))
	_fill_billing_branch(run, dates, report)
	_progress(len(specs) + 2, len(specs) + 2, _("Checks"))

	# What is still without a branch: GL rows with no Location, by voucher type.
	date_sql, date_params = _date_filter("g.posting_date", "g.company", dates)
	left = defaultdict(int)
	for vtype, vno, n in frappe.db.sql(
		f"""SELECT g.voucher_type, g.voucher_no, COUNT(*) FROM `tabGL Entry` g
		WHERE g.is_cancelled = 0 AND IFNULL(g.location, '') = ''
		AND {_unallocated('g', 'g.company')}{date_sql}
		GROUP BY g.voucher_type, g.voucher_no""",
		date_params,
	):
		if (vtype, vno) not in run.ledger_vouchers:
			left[vtype] += n
	report["listed"] = sorted(left.items(), key=lambda kv: -kv[1])
	if report["listed"]:
		echo("  Left without a branch (GL rows with no Location, by voucher type):")
		for vtype, n in report["listed"]:
			echo(f"    {vtype}: {n}")

	if not commit:
		echo(f"Dry run: nothing written ({time.monotonic() - started:.1f}s).")
		return report

	# Step 8: checks.
	checks = report["checks"]
	checks["rows"] = all(t["expected"] == t["changed"] for t in report["tables"] + report["derived"])
	ledger_problems = _ledger_check(gl_before, _gl_branch_totals(dates, after=True), set(mirrors))
	checks["ledger per branch"] = not ledger_problems
	stray = _location_without_branch(dates)
	checks["Location without branch"] = not stray
	for problem in ledger_problems[:20]:
		echo(f"    {problem}")
	if stray:
		echo(f"    {stray} ledger rows have a Location but not its branch cost centre")
	report["ledger_problems"] = ledger_problems
	after = _balances()
	for key in before:
		checks[key] = before[key] == after[key]

	ok = all(checks.values())
	for name, passed in checks.items():
		echo(f"  check {name}: {'ok' if passed else 'FAILED'}")
	if ok:
		frappe.db.set_single_value(SETTINGS, "branch_migration_verified_on", now_datetime())
		echo(f"Verified. branch_migration_verified_on written ({time.monotonic() - started:.1f}s).")
	else:
		echo(f"Checks failed: not verified. Undo run {run.id} with Undo Last Migration.")
	frappe.db.commit()
	clear_branch_cache()
	report["ok"] = ok
	return report


def _inherit_document_branch(run, table, scope, params, date_sql) -> tuple[int, int]:
	"""Item and tax rows with no Location and an unallocated cost centre take
	the document's branch and its mirror Location, as set_branch does for new
	documents. ERPNext rebuilds the ledger from these rows on a repost, so a
	row left on the default cost centre would move its ledger lines back."""
	base = (
		f"FROM `{table}` t {scope['join']} "
		f"{MIRROR_JOIN.replace('t.location', 'p.location').format(company=scope['company'])} "
		f"WHERE IFNULL(t.location, '') = ''{date_sql}"
	)
	e1, c1 = run.change(
		table, "cost_center", "m.name", f"{base} AND {_unallocated('t', scope['company'])}", params
	)
	# The Location goes where the row now has the document's branch (in a dry
	# run: where it would get it), so both runs count the same rows.
	e2, c2 = run.change(
		table,
		"location",
		"m.mirror_location",
		f"{base} AND (t.cost_center <=> m.name OR {_unallocated('t', scope['company'])})",
		params,
	)
	return e1 + e2, c1 + c2


def _record(report, kind, expected, changed, seconds, commit):
	report["derived"].append({"kind": kind, "expected": expected, "changed": changed, "seconds": round(seconds, 2)})
	if expected:
		echo(f"  {kind}: {expected} rows" + (f", changed {changed}" if commit else "") + f" ({seconds:.2f}s)")


def _set_rows(run, table, names, cc, mirror):
	"""cost_center = cc (and an empty location = mirror) on the named rows."""
	expected = changed = 0
	for i in range(0, len(names), CHUNK):
		chunk = tuple(names[i : i + CHUNK])
		e, c = run.change(
			table,
			"cost_center",
			"%(cc)s",
			f"FROM `{table}` t WHERE t.name IN %(names)s AND NOT (t.cost_center <=> %(cc)s)",
			{"names": chunk, "cc": cc},
		)
		expected += e
		changed += c
		if mirror:
			e, c = run.change(
				table,
				"location",
				"%(loc)s",
				f"FROM `{table}` t WHERE t.name IN %(names)s AND IFNULL(t.location, '') = ''",
				{"names": chunk, "loc": mirror},
			)
			expected += e
			changed += c
	return expected, changed


def _set_voucher_ledger(run, voucher_type, voucher_no, cc, mirror):
	"""Ledger rows of one voucher that have neither a Location nor a branch."""
	exp = chg = 0
	params = {"vt": voucher_type, "vn": voucher_no}
	for table in LEDGER_TABLES:
		if not frappe.db.has_column(table[3:], "location"):
			continue
		from_where = (
			f"FROM `{table}` t WHERE t.voucher_type = %(vt)s AND t.voucher_no = %(vn)s "
			f"AND IFNULL(t.location, '') = '' AND {_unallocated('t', 't.company')}"
		)
		names = [r[0] for r in frappe.db.sql(f"SELECT t.name {from_where}", params)]
		if names:
			if table == "tabGL Entry":
				run.ledger_vouchers.add((voucher_type, voucher_no))
			e, c = _set_rows(run, table, names, cc, mirror)
			exp += e
			chg += c
	return exp, chg


def _warehouse_branch_map(report=None) -> dict:
	"""{warehouse: branch cost centre}: own Warehouse.cost_center, else the one
	branch whose linked warehouse it is (Cost Center or its mirror Location),
	else the nearest parent's. A warehouse two branches claim is ambiguous and
	maps to nothing (listed in report["ambiguous_warehouses"])."""
	claims = defaultdict(set)
	if frappe.get_meta(LOCATION).has_field("linked_warehouse"):
		for wh, cc in frappe.db.sql(
			"""SELECT l.linked_warehouse, m.name FROM `tabLocation` l
			INNER JOIN `tabCost Center` m ON m.mirror_location = l.name AND m.is_group = 0 AND m.disabled = 0
			WHERE IFNULL(l.linked_warehouse, '') != ''"""
		):
			claims[wh].add(cc)
	for cc, wh in frappe.db.sql(
		"""SELECT name, linked_warehouse FROM `tabCost Center`
		WHERE IFNULL(linked_warehouse, '') != '' AND IFNULL(mirror_location, '') != ''
		AND is_group = 0 AND disabled = 0"""
	):
		claims[wh].add(cc)
	own_sql = "cost_center" if frappe.get_meta("Warehouse").has_field("cost_center") else "NULL"
	rows = frappe.db.sql(f"SELECT name, parent_warehouse, {own_sql} FROM `tabWarehouse`")
	parent = {w: p for w, p, _c in rows}
	own = {w: c for w, _p, c in rows if c}
	ambiguous = sorted(w for w, ccs in claims.items() if len(ccs) > 1 and w not in own)
	if report is not None:
		report["ambiguous_warehouses"] = ambiguous
	for w in ambiguous:
		echo(f"  warehouse {w} is linked to several branches; set its Cost Center to choose one")
	direct = {w: next(iter(ccs)) for w, ccs in claims.items() if len(ccs) == 1}
	if report is not None:
		report["warehouse_claims"] = {w: cc for w, cc in direct.items() if w not in own}
	out = {}
	for w in parent:
		cur, seen = w, set()
		while cur and cur not in seen:
			seen.add(cur)
			if cur in own:
				out[w] = own[cur]
				break
			if cur in direct:
				out[w] = direct[cur]
				break
			if cur in ambiguous:
				break
			cur = parent.get(cur)
	return out


def _derive(run, mirrors, dates, report):
	wh_branch = _warehouse_branch_map(report)
	date_sql, params = _date_filter("p.posting_date", "p.company", dates)

	# Stock Entry rows from their warehouse; ledger when the entry is one branch.
	t0 = time.monotonic()
	rows = frappe.db.sql(
		f"""SELECT t.name, t.parent, t.s_warehouse, t.t_warehouse FROM `tabStock Entry Detail` t
		INNER JOIN `tabStock Entry` p ON p.name = t.parent
		WHERE IFNULL(t.location, '') = '' AND {_unallocated('t', 'p.company')}{date_sql}""",
		params,
		as_dict=True,
	)
	voucher_branches = defaultdict(set)
	by_branch = defaultdict(list)
	for r in rows:
		src, tgt = wh_branch.get(r.s_warehouse), wh_branch.get(r.t_warehouse)
		branch = None if (src and tgt and src != tgt) else (src or tgt)
		voucher_branches[r.parent].add(branch)
		if branch:
			by_branch[branch].append(r.name)
	# Rows of the same entries that already have a branch (or get one from
	# their Location in step 3, which a dry run has not written) count too.
	if voucher_branches:
		loc_branch = {loc: cc for cc, loc in mirrors.items()}
		for i in range(0, len(voucher_branches), CHUNK):
			chunk = tuple(list(voucher_branches)[i : i + CHUNK])
			for parent, cc, loc, company in frappe.db.sql(
				"""SELECT t.parent, t.cost_center, t.location, p.company FROM `tabStock Entry Detail` t
				INNER JOIN `tabStock Entry` p ON p.name = t.parent
				WHERE t.parent IN %(names)s""",
				{"names": chunk},
			):
				mirror = loc_branch.get(loc)
				if mirror and frappe.get_cached_value(COST_CENTER, mirror, "company") == company:
					voucher_branches[parent].add(mirror)
				elif cc in mirrors:
					voucher_branches[parent].add(cc)
	report["mixed_vouchers"] = sorted(v for v, b in voucher_branches.items() if len(b - {None}) > 1)
	exp = chg = 0
	for cc, names in by_branch.items():
		e, c = _set_rows(run, "tabStock Entry Detail", names, cc, mirrors.get(cc))
		exp += e
		chg += c
	for voucher, branches in voucher_branches.items():
		if len(branches) == 1 and None not in branches:
			cc = next(iter(branches))
			e, c = _set_voucher_ledger(run, "Stock Entry", voucher, cc, mirrors.get(cc))
			exp += e
			chg += c
	_record(report, "Stock Entry (from warehouse)", exp, chg, time.monotonic() - t0, run.commit)

	# Warehouse.cost_center for warehouses exactly one branch links to, so the
	# Cost Center mode fill hooks find them after the switch.
	t0 = time.monotonic()
	exp = chg = 0
	if frappe.get_meta("Warehouse").has_field("cost_center"):
		by_cc = defaultdict(list)
		for wh, cc in report.get("warehouse_claims", {}).items():
			by_cc[cc].append(wh)
		for cc, whs in by_cc.items():
			e, c = run.change(
				"tabWarehouse",
				"cost_center",
				"%(cc)s",
				"FROM `tabWarehouse` t WHERE t.name IN %(names)s AND IFNULL(t.cost_center, '') = ''",
				{"names": tuple(whs), "cc": cc},
			)
			exp += e
			chg += c
	_record(report, "Warehouse cost centre (linked warehouse)", exp, chg, time.monotonic() - t0, run.commit)

	# Stock Reconciliation: header and ledger, when all warehouses are one branch.
	t0 = time.monotonic()
	exp = chg = 0
	for (name,) in frappe.db.sql(
		f"""SELECT p.name FROM `tabStock Reconciliation` p
		WHERE IFNULL(p.location, '') = '' AND {_unallocated('p', 'p.company')}{date_sql}""",
		params,
	):
		whs = frappe.db.sql_list("SELECT DISTINCT warehouse FROM `tabStock Reconciliation Item` WHERE parent = %s", name)
		branches = {wh_branch.get(w) for w in whs}
		if len(branches) != 1 or None in branches:
			continue
		cc = branches.pop()
		e, c = _set_rows(run, "tabStock Reconciliation", [name], cc, mirrors.get(cc))
		e2, c2 = _set_voucher_ledger(run, "Stock Reconciliation", name, cc, mirrors.get(cc))
		exp += e + e2
		chg += c + c2
	_record(report, "Stock Reconciliation (one branch)", exp, chg, time.monotonic() - t0, run.commit)

	# Payment Entry: header, deductions and ledger, when references are one branch.
	branch_of_location = {loc: cc for cc, loc in mirrors.items()}
	t0 = time.monotonic()
	exp = chg = 0
	for name, company in frappe.db.sql(
		f"""SELECT p.name, p.company FROM `tabPayment Entry` p
		WHERE IFNULL(p.location, '') = '' AND {_unallocated('p', 'p.company')}{date_sql}""",
		params,
	):
		branches = set()
		for dt, dn in frappe.db.sql(
			"""SELECT reference_doctype, reference_name FROM `tabPayment Entry Reference`
			WHERE parent = %s AND reference_doctype IN
				('Sales Invoice', 'Purchase Invoice', 'Sales Order', 'Purchase Order')""",
			name,
		):
			# The reference's branch, else its Location's mirror: a dry run has not
			# moved the reference yet, and one before the from-date stays unmoved.
			ref = frappe.db.get_value(dt, dn, ["cost_center", "location"], as_dict=True) or {}
			cc = ref.get("cost_center")
			branches.add(cc if cc in mirrors else branch_of_location.get(ref.get("location")))
		if len(branches) != 1 or None in branches:
			continue
		cc = branches.pop()
		mirror = mirrors.get(cc)
		e, c = _set_rows(run, "tabPayment Entry", [name], cc, mirror)
		deductions = frappe.db.sql_list(
			f"""SELECT t.name FROM `tabPayment Entry Deduction` t
			WHERE t.parent = %(name)s AND IFNULL(t.location, '') = '' AND {_unallocated('t', '%(company)s')}""",
			{"name": name, "company": company},
		)
		e1, c1 = _set_rows(run, "tabPayment Entry Deduction", deductions, cc, mirror) if deductions else (0, 0)
		e2, c2 = _set_voucher_ledger(run, "Payment Entry", name, cc, mirror)
		exp += e + e1 + e2
		chg += c + c1 + c2
	_record(report, "Payment Entry (one branch)", exp, chg, time.monotonic() - t0, run.commit)
	if run.commit:
		frappe.db.commit()


def _address_branch_sql() -> str | None:
	"""(addr, company, cc) for every address that exactly one branch claims:
	its mirror Location's linked address or its own. None when neither field exists."""
	leaf = "m.is_group = 0 AND m.disabled = 0 AND IFNULL(m.mirror_location, '') != ''"
	parts = []
	if frappe.get_meta(LOCATION).has_field("linked_address"):
		parts.append(
			f"""SELECT l.linked_address AS addr, m.company, m.name AS cc FROM `tabLocation` l
			INNER JOIN `tabCost Center` m ON m.mirror_location = l.name AND {leaf}
			WHERE IFNULL(l.linked_address, '') != ''"""
		)
	if frappe.get_meta(COST_CENTER).has_field("linked_address"):
		parts.append(
			f"""SELECT m.linked_address AS addr, m.company, m.name AS cc FROM `tabCost Center` m
			WHERE IFNULL(m.linked_address, '') != '' AND {leaf}"""
		)
	if not parts:
		return None
	return f"""SELECT x.addr, x.company, MIN(x.cc) AS cc FROM ({" UNION ".join(parts)}) x
		GROUP BY x.addr, x.company HAVING COUNT(DISTINCT x.cc) = 1"""


def _fill_billing_branch(run, dates, report):
	"""billing_branch from billing_location; else, on internal documents, from
	custom_destination when it is exactly a Location's name, else from the
	billing address when exactly one branch has that address."""
	addr_sql = _address_branch_sql()
	for doctype in ("Delivery Note", "Sales Invoice", "Sales Order"):
		meta = frappe.get_meta(doctype)
		if not meta.has_field("billing_branch"):
			continue
		t0 = time.monotonic()
		table = f"tab{doctype}"
		date_col = "transaction_date" if doctype == "Sales Order" else "posting_date"
		date_sql, params = _date_filter(f"t.{date_col}", "t.company", dates)
		internal = "IFNULL(t.is_bns_internal_customer, 0) = 1" if meta.has_field("is_bns_internal_customer") else "1 = 1"
		sources = []
		if meta.has_field("billing_location"):
			sources.append("t.billing_location")
		if meta.has_field("custom_destination"):
			sources.append(f"CASE WHEN {internal} THEN t.custom_destination END")
		use_addr = bool(addr_sql) and meta.has_field("customer_address")
		if not sources and not use_addr:
			report["unmatched_billing"][doctype] = []
			continue
		joins, branch = "", []
		if sources:
			source = f"COALESCE({', '.join(f'NULLIF({s}, {chr(39)}{chr(39)})' for s in sources)})"
			joins += (
				f" LEFT JOIN `tabCost Center` m ON m.mirror_location = {source}"
				" AND m.company = t.company AND m.is_group = 0 AND m.disabled = 0"
			)
			branch.append("m.name")
		if use_addr:
			joins += f" LEFT JOIN ({addr_sql}) ab ON {internal} AND ab.addr = t.customer_address AND ab.company = t.company"
			branch.append("ab.cc")
		branch_expr = f"COALESCE({', '.join(branch)})" if len(branch) > 1 else branch[0]
		base = f"FROM `{table}` t{joins} WHERE IFNULL(t.billing_branch, '') = ''{date_sql}"
		exp, chg = run.change(table, "billing_branch", branch_expr, f"{base} AND {branch_expr} IS NOT NULL", params)
		# Internal documents that name a destination none of the sources resolve.
		unmatched = (
			frappe.db.sql_list(
				f"""SELECT t.name {base} AND {internal}
				AND ({' OR '.join(f"IFNULL({s}, '') != ''" for s in sources)}) AND {branch_expr} IS NULL""",
				params,
			)
			if sources
			else []
		)
		_record(report, f"{doctype} billing_branch", exp, chg, time.monotonic() - t0, run.commit)
		report["unmatched_billing"][doctype] = unmatched
		if unmatched:
			echo(f"  {doctype}: {len(unmatched)} internal documents left without a billing branch (no match)")
	if run.commit:
		frappe.db.commit()


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


def _undo_scopes(table, field_rows_sql, params, cols) -> list[dict]:
	"""How to find each backed-up row's company and date, as migrate does:
	from the row itself, or from its parent document (one scope per parent
	doctype). A scope without company or date can never be in a closed period."""
	c = cols.get(table, set())
	if "company" in c:
		date_col = _date_column(c, table)
		return [{"join": "", "where": "", "params": {}, "company": "t.company", "date": f"t.{date_col}" if date_col else None}]
	if "parenttype" not in c:
		return [{"join": "", "where": "", "params": {}, "company": None, "date": None}]
	scopes = []
	for (ptype,) in frappe.db.sql(f"SELECT DISTINCT t.parenttype {field_rows_sql}", params):
		pcols = cols.get(f"tab{ptype}", set())
		pdate = _date_column(pcols, f"tab{ptype}")
		if "company" not in pcols or not pdate:
			scopes.append(
				{"join": "", "where": " AND t.parenttype <=> %(ptype)s", "params": {"ptype": ptype}, "company": None, "date": None}
			)
			continue
		scopes.append(
			{
				"join": f"INNER JOIN `tab{ptype}` p ON p.name = t.parent",
				"where": " AND t.parenttype = %(ptype)s",
				"params": {"ptype": ptype},
				"company": "p.company",
				"date": f"p.{pdate}",
			}
		)
	return scopes


def _closed_sql(scope, floors) -> tuple[str, dict]:
	"""(SQL condition, params): the row is dated before its company's first open day."""
	if not scope["company"] or not scope["date"] or not floors:
		return "0 = 1", {}
	params, whens = {}, []
	for i, (company, floor) in enumerate(sorted(floors.items())):
		params[f"cf_c{i}"], params[f"cf_d{i}"] = company, floor.date
		whens.append(f"WHEN %(cf_c{i})s THEN %(cf_d{i})s")
	return (
		f"({scope['date']} IS NOT NULL AND {scope['date']} < (CASE {scope['company']} {' '.join(whens)}"
		" ELSE '0001-01-01' END))",
		params,
	)


def undo(run_id=None, commit=False) -> dict:
	"""Restore backed-up values whose current value is still the migrated one.

	Rows dated before their company's last closed period (Period Closing
	Voucher or closed Accounting Period, see closing_floors) stay as migrated
	and are listed: a closed year must not change. A committed undo marks them
	CLOSED and rows changed since the migration KEPT, so the run is done.
	"""
	if not frappe.db.table_exists(BACKUP):
		echo("No backup table: nothing to undo.")
		return {"restored": 0, "kept": 0, "closed": {}, "runs": []}
	if commit:
		if get_branch_mode() == COST_CENTER:
			frappe.throw(_("Switch Branch Dimension back to Location before undoing the migration."))
		_require_commit_ok()

	runs = (
		[run_id]
		if run_id
		else frappe.db.sql_list(
			f"SELECT run_id FROM `{BACKUP_TABLE}` WHERE restored = 0 GROUP BY run_id ORDER BY MAX(id) DESC"
		)
	)
	floors = closing_floors(frappe.db.sql_list("SELECT name FROM `tabCompany`"))
	cols = _columns_by_table()
	restored = kept = 0
	closed = defaultdict(int)
	for n, rid in enumerate(runs):
		_progress(n, len(runs), rid)
		# Newest batch first, so a value changed twice returns to the oldest value.
		for batch, table, field in frappe.db.sql(
			f"""SELECT DISTINCT batch, tab, field FROM `{BACKUP_TABLE}`
			WHERE run_id = %s AND restored = 0 ORDER BY batch DESC""",
			rid,
		):
			on = "b.run_id = %(run)s AND b.batch = %(batch)s AND b.row_name = t.name AND b.restored = 0"
			p = {"run": rid, "batch": batch}
			total = frappe.db.sql(
				f"SELECT COUNT(*) FROM `{BACKUP_TABLE}` b WHERE b.run_id = %(run)s AND b.batch = %(batch)s AND b.restored = 0",
				p,
			)[0][0]
			batch_ready = batch_closed = 0
			for scope in _undo_scopes(table, f"FROM `{table}` t INNER JOIN `{BACKUP_TABLE}` b ON {on}", p, cols):
				cond, cp = _closed_sql(scope, floors)
				sp = {**p, **scope["params"], **cp}
				base = f"`{table}` t {scope['join']} INNER JOIN `{BACKUP_TABLE}` b ON {on}"
				n_closed = frappe.db.sql(f"SELECT COUNT(*) FROM {base} WHERE ({cond}){scope['where']}", sp)[0][0]
				match = f"NOT ({cond}){scope['where']} AND t.`{field}` <=> b.new_value"
				ready = frappe.db.sql(f"SELECT COUNT(*) FROM {base} WHERE {match}", sp)[0][0]
				if commit and ready:
					frappe.db.sql(f"UPDATE {base} SET t.`{field}` = b.old_value, b.restored = {RESTORED} WHERE {match}", sp)
				if commit and n_closed:
					frappe.db.sql(f"UPDATE {base} SET b.restored = {CLOSED} WHERE ({cond}){scope['where']}", sp)
				batch_ready += ready
				batch_closed += n_closed
			if commit and total > batch_ready + batch_closed:
				# Changed since the migration: kept as it is, and done with, so
				# the next Undo Last Migration moves on to the older run.
				frappe.db.sql(
					f"""UPDATE `{BACKUP_TABLE}` b SET b.restored = {KEPT}
					WHERE b.run_id = %(run)s AND b.batch = %(batch)s AND b.restored = 0""",
					p,
				)
			restored += batch_ready
			kept += total - batch_ready - batch_closed
			if batch_closed:
				closed[table] += batch_closed
		if commit:
			frappe.db.commit()
		echo(f"  run {rid}: done")

	closed = dict(closed)
	if commit:
		frappe.db.set_single_value(SETTINGS, "branch_migration_verified_on", None)
		frappe.db.commit()
		clear_branch_cache()
		echo(f"Restored {restored} values; kept {kept} that changed after the migration.")
	else:
		echo(f"Dry run: {restored} values would be restored, {kept} kept.")
	for table, count in closed.items():
		echo(f"  left as migrated (closed period): {table}: {count}")
	floor_info = {c: (f.date, f.reason) for c, f in floors.items()} if closed else {}
	return {"restored": restored, "kept": kept, "closed": closed, "floors": floor_info, "runs": runs}


# ---------------------------------------------------------------------------
# BNS Branch Accounting Settings > Branch Migration (form buttons)
# ---------------------------------------------------------------------------

JOB_ID = "bns_branch_migration"
EVENT = "bns_branch_migration"
OPERATIONS = ("create_cost_centers", "migrate", "undo")


def _progress(done, total, label=""):
	"""Tell the user who started the job how far it is (no-op outside a job)."""
	user = getattr(frappe.local, "bns_branch_job_user", None)
	if user:
		frappe.publish_realtime(EVENT, {"progress": [done, total], "label": label}, user=user)


def _saved_from_date():
	value = frappe.db.get_single_value(SETTINGS, "branch_migrate_from_date")
	return value if value and getattr(value, "year", 2) > 1 else None


def _map_file_path() -> str:
	url = frappe.db.get_single_value(SETTINGS, "branch_map_file")
	if not url:
		frappe.throw(_("Attach the Branch Map (CSV) and save the form first."), title=_("Branch Map"))
	name = frappe.db.get_value("File", {"file_url": url}, "name")
	if not name or not url.lower().endswith(".csv"):
		frappe.throw(_("Branch Map must be an attached .csv file."), title=_("Branch Map"))
	return frappe.get_doc("File", name).get_full_path()


def last_run_id():
	"""The newest migration run that still has values to restore."""
	if not frappe.db.table_exists(BACKUP):
		return None
	runs = frappe.db.sql_list(
		f"SELECT run_id FROM `{BACKUP_TABLE}` WHERE restored = 0 GROUP BY run_id ORDER BY MAX(id) DESC LIMIT 1"
	)
	return runs[0] if runs else None


@frappe.whitelist()
def get_migration_status(from_date=None) -> dict:
	"""Effective from-date (for the form's From Date or the saved one) and job state."""
	frappe.only_for("System Manager")
	status = {"running": is_job_enqueued(JOB_ID), "mode": get_branch_mode(), "last_run": last_run_id()}
	try:
		resolved = resolve_from_date(from_date or _saved_from_date())
		status.update(
			from_date=resolved.date,
			reason=resolved.reason,
			companies=[{"company": c, "date": v.date, "reason": v.reason} for c, v in resolved.companies.items()],
		)
	except frappe.ValidationError as e:
		frappe.clear_messages()
		status["error"] = frappe.utils.strip_html(str(e))
	return status


@frappe.whitelist()
def start(operation, commit=0):
	"""Start one Branch Migration operation as a background job on the long queue.

	Only one runs at a time. Inputs come from the saved Settings. Refusals that
	can be known up front (closed period, mode, reposts, missing file) are
	raised here, before anything is queued; the job checks them again.
	"""
	frappe.only_for("System Manager")
	commit = cint(commit)
	if operation not in OPERATIONS:
		frappe.throw(_("Unknown operation {0}").format(operation))
	if is_job_enqueued(JOB_ID):
		frappe.throw(_("A branch migration job is already queued or running. Wait for it to finish."))

	kwargs = {}
	if operation == "create_cost_centers":
		kwargs["file_path"] = _map_file_path()
	elif operation == "migrate":
		# Pass the saved date as given (blank stays blank); resolving here only
		# refuses a closed-period date before anything is queued.
		kwargs["from_date"] = _saved_from_date()
		resolve_from_date(kwargs["from_date"])
	else:
		kwargs["run_id"] = last_run_id()
		if not kwargs["run_id"]:
			frappe.throw(_("There is no migration to undo."))
		if commit and get_branch_mode() == COST_CENTER:
			frappe.throw(_("Switch Branch Dimension back to Location before undoing the migration."))
	if commit:
		_require_commit_ok()

	result = frappe.enqueue(
		"business_needed_solutions.bns_branch_accounting.branch_migrate.run_job",
		queue="long",
		timeout=6 * 3600,
		job_id=JOB_ID,
		deduplicate=True,
		now=frappe.flags.in_test,
		operation=operation,
		commit=commit,
		user=frappe.session.user,
		**kwargs,
	)
	# Tests run the job inline and get its result; the desk waits for EVENT.
	return result if frappe.flags.in_test else {"queued": True}


def run_job(operation, commit=0, user=None, **kwargs) -> dict:
	"""Background job: run one operation, save its report on the Settings and
	tell the user. A refusal or error rolls back and is reported, not raised."""
	commit = cint(commit)
	frappe.local.bns_branch_job_user = user
	fn = {"create_cost_centers": create_cost_centers, "migrate": migrate, "undo": undo}[operation]
	started = now_datetime()
	try:
		result = fn(commit=commit, **kwargs)
		text = format_report(operation, commit, result, started, user)
		# A plan with errors cannot be committed; a dry run has no checks.
		ok = bool(result.get("ok", not result.get("errors")))
	except Exception as e:
		frappe.db.rollback()
		if not isinstance(e, frappe.ValidationError):
			frappe.log_error(title=_("Branch migration failed"))
		frappe.clear_messages()
		message = frappe.utils.strip_html(str(e).replace("<br>", "\n"))
		result = {"ok": False, "error": message}
		if commit and operation == "migrate":
			after = _("Tables finished before the stop stay migrated; a rerun picks up where this one stopped.")
		else:
			after = _("Nothing was written.")
		text = "\n".join([_header(operation, commit, started, user), _("Stopped: {0}").format(message), after])
		ok = False
	finally:
		frappe.local.bns_branch_job_user = None
	frappe.db.set_single_value(SETTINGS, "branch_migration_report", text, update_modified=False)
	frappe.db.commit()
	result["ok"] = ok
	result["report"] = text
	if user:
		frappe.publish_realtime(
			EVENT, {"done": 1, "operation": operation, "commit": commit, "ok": ok, "report": text}, user=user
		)
	return result


# ---------------------------------------------------------------------------
# Report text
# ---------------------------------------------------------------------------

def _header(operation, commit, started, user) -> str:
	title = {
		"create_cost_centers": _("Create Branch Cost Centers"),
		"migrate": _("Branch Migration"),
		"undo": _("Undo Branch Migration"),
	}[operation]
	mode = _("COMMIT") if commit else _("Dry run")
	return f"{title}: {mode} - {started:%Y-%m-%d %H:%M:%S} - {user or frappe.session.user}"


def format_report(operation, commit, result, started=None, user=None) -> str:
	"""Plain-text report of one run, shown on the Settings form."""
	started = started or now_datetime()
	lines = [_header(operation, commit, started, user)]
	add = lines.append

	if operation == "create_cost_centers":
		add(
			_("Create: {0}  Update: {1}  Unchanged: {2}  Errors: {3}").format(
				len(result["create"]), len(result["update"]), len(result["unchanged"]), len(result["errors"])
			)
		)
		for name, vals in result["create"]:
			add(f"  + {name}: {vals}")
		for name, diff in result["update"]:
			add(f"  ~ {name}: {diff}")
		for err in result["errors"]:
			add(f"  ! {err}")
		add(_("Committed.") if commit else _("Dry run: nothing written."))
		return "\n".join(lines)

	if operation == "undo":
		add(_("Run: {0}").format(", ".join(result.get("runs") or []) or "-"))
		if commit:
			add(_("Restored {0} values; kept {1} that changed after the migration.").format(result["restored"], result["kept"]))
			add(_("Branch Migration Verified On cleared."))
		else:
			add(_("Dry run: {0} values would be restored, {1} kept.").format(result["restored"], result["kept"]))
		if result.get("closed"):
			add("")
			add(_("Left as migrated, dated inside a closed period (a closed year must not change):"))
			for table, count in result["closed"].items():
				add(f"  {table}: {count}")
			for company, (date, reason) in (result.get("floors") or {}).items():
				add("  " + _("{0}: open from {1} ({2})").format(company, date, reason))
		return "\n".join(lines)

	# migrate
	if result.get("from_date"):
		add(_("From date: {0} ({1})").format(result["from_date"], result["from_date_reason"]))
	else:
		add(_("From date: none ({0})").format(result["from_date_reason"]))
	for company, (date, reason) in (result.get("company_from_dates") or {}).items():
		add(f"  {company}: {date or '-'} ({reason})")
	add(_("Run: {0}").format(result["run_id"]))
	add("")
	add(_("Tables (expected / changed / seconds):"))
	quiet = 0
	for t in result["tables"] + [dict(d, table=d["kind"]) for d in result["derived"]]:
		if not t["expected"] and not t["changed"]:
			quiet += 1
			continue
		changed = t["changed"] if commit else "-"
		add(f"  {t['table']}: {t['expected']} / {changed} / {t['seconds']}")
	if quiet:
		add("  " + _("{0} other tables: nothing to change.").format(quiet))

	if result.get("listed"):
		add("")
		add(_("Left without a branch (GL rows with no Location, by voucher type):"))
		for vtype, n in result["listed"]:
			add(f"  {vtype}: {n}")
	unmatched = {k: v for k, v in (result.get("unmatched_billing") or {}).items() if v}
	if unmatched:
		add("")
		add(_("Internal documents left without a billing branch (no exact Location match):"))
		for doctype, names in unmatched.items():
			more = f" (+{len(names) - 20})" if len(names) > 20 else ""
			add(f"  {doctype}: {len(names)}: {', '.join(names[:20])}{more}")
	if result.get("mixed_vouchers"):
		add("")
		add(_("Stock Entries in more than one branch (ledger left as it is):"))
		names = result["mixed_vouchers"]
		more = f" (+{len(names) - 20})" if len(names) > 20 else ""
		add(f"  {len(names)}: {', '.join(names[:20])}{more}")
	if result.get("ambiguous_warehouses"):
		add("")
		add(_("Warehouses linked to several branches (set Warehouse > Cost Center to choose one):"))
		for w in result["ambiguous_warehouses"]:
			add(f"  {w}")
	if result.get("setup"):
		add("")
		add(_("Setup records (no date of their own), moved whatever the from-date:"))
		for t in result["setup"]:
			add(f"  {t}")
	if result.get("skipped"):
		add("")
		add(_("Skipped (no company to scope by):"))
		for t in result["skipped"]:
			add(f"  {t}")

	add("")
	if not commit:
		add(_("Dry run: nothing written."))
		return "\n".join(lines)
	for name, passed in result["checks"].items():
		add(_("check {0}: {1}").format(name, _("ok") if passed else _("FAILED")))
	if result.get("ok"):
		add(_("Verified: Branch Migration Verified On written."))
	else:
		add(
			_(
				"Checks failed: the site is NOT marked verified. If anyone posted, cancelled or reposted"
				" while this ran, the totals moved under it. Run Migrate: Commit again when nobody is"
				" posting (it only moves what is left), or use Undo Last Migration."
			)
		)
	return "\n".join(lines)
