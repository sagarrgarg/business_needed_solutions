"""What "pure" means, in one place, for Pure Party Trial Balance and the Pure AR / AP summaries.

The two summaries together must print exactly the trial balance, party by party: every trial
balance line on one summary row, with the same net. That only holds if all three reports agree on
three things, so all three read them from here:

  * Accounts: every Receivable and Payable account of the company, less the BNS internal branch
    debtor/creditor pair (one arm of the company owing the other is not a party balance).
  * Parties: Customers on the receivable side, Suppliers on the payable side. An Employee or
    Shareholder balance on a payable account is not a supplier payable.
  * Entities: a Party Link is what makes a customer and a supplier one entity — the same rule BNS's
    common-party square-off books by. A shared name alone does not.
"""

import frappe

PARTY_TYPES = ("Customer", "Supplier")
SIDE_PARTY_TYPE = {"Receivable": "Customer", "Payable": "Supplier"}


def get_internal_branch_accounts() -> list:
	"""The BNS internal branch debtor/creditor accounts, if the settings Single carries them.

	Read defensively: a site that has not migrated the doctype yet must degrade to "no internal
	accounts", never raise inside a report.
	"""
	try:
		settings = frappe.get_cached_doc("BNS Branch Accounting Settings")
	except Exception:
		return []

	return [
		account
		for account in (
			settings.get("internal_branch_debtor_account"),
			settings.get("internal_branch_creditor_account"),
		)
		if account
	]


def get_pure_accounts(
	company, account_types=("Receivable", "Payable"), chosen=None, include_internal=False
) -> list:
	"""Receivable/Payable ledger accounts of the company, less the BNS internal branch pair.

	`chosen` narrows the list to the accounts a user picked; it never adds an account of another type.
	"""
	accounts = frappe.get_all(
		"Account",
		filters={"company": company, "account_type": ("in", tuple(account_types)), "is_group": 0},
		pluck="name",
		order_by="lft",
	)

	if chosen:
		chosen = set(chosen if isinstance(chosen, (list, tuple)) else [chosen])
		accounts = [account for account in accounts if account in chosen]

	if not include_internal:
		internal = set(get_internal_branch_accounts())
		accounts = [account for account in accounts if account not in internal]

	return accounts


def link_groups(party_keys, match_by_pan=False) -> dict:
	"""Map each (party_type, party) onto the root of the entity it belongs to.

	The union runs over every Party Link, not only over the parties in `party_keys`, so the grouping
	does not depend on which parties happen to carry a balance: two customers linked to one supplier
	are one entity whether or not that supplier owes anything today. With `match_by_pan`, parties
	sharing a PAN are joined too.
	"""
	parent = {key: key for key in party_keys}

	def _find(key):
		parent.setdefault(key, key)
		while parent[key] != key:
			parent[key] = parent[parent[key]]
			key = parent[key]
		return key

	def _union(a, b):
		root_a, root_b = _find(a), _find(b)
		if root_a != root_b:
			parent[max(root_a, root_b)] = min(root_a, root_b)

	for link in frappe.get_all(
		"Party Link",
		fields=["primary_role", "primary_party", "secondary_role", "secondary_party"],
	):
		if link.primary_role in PARTY_TYPES and link.secondary_role in PARTY_TYPES:
			_union((link.primary_role, link.primary_party), (link.secondary_role, link.secondary_party))

	if match_by_pan:
		by_pan = {}
		for party_type in PARTY_TYPES:
			for row in frappe.get_all(party_type, fields=["name", "pan"], filters={"pan": ("is", "set")}):
				if row.pan:
					by_pan.setdefault(row.pan.strip().upper(), []).append((party_type, row.name))
		for members in by_pan.values():
			for other in members[1:]:
				_union(members[0], other)

	return {key: _find(key) for key in list(parent)}


def lead_party(members):
	"""The party a group is shown under: its first Customer, else its first Supplier, by name."""
	return min(members, key=lambda key: (key[0] != "Customer", key[1]))
