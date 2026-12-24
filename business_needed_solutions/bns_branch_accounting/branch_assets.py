"""
BNS Branch Accounting - fixed asset transfers in Cost Center branch mode.

Location mode is untouched: the asset moves Location -> In Transit Location ->
receiver Location (Asset Movements), and the receiver moves its cost centre.

Cost Center mode adds the cost-centre analogue at dispatch:
- dispatch saves the sender cost centre in `bns_dispatch_cost_center` and puts
  the asset on `asset_in_transit_cost_center` (target branch kept in
  `bns_transit_target_cost_center`);
- receipt (existing code) moves it to the receiver's cost centre and keeps the
  in-transit one in `bns_pre_transfer_cost_center`;
- cancelling the receipt returns it to in transit (existing code);
- cancelling the dispatch returns it to the sender (here).
`bns_pre_transfer_cost_center` is never used for dispatch, so the sender is
never lost.
"""

from __future__ import annotations

import frappe
from frappe import _

from business_needed_solutions.bns_branch_accounting.branch import (
	SETTINGS,
	get_billing_branch,
	is_cost_center_mode,
)


def _transit_cost_center():
	return frappe.db.get_single_value(SETTINGS, "asset_in_transit_cost_center") or None


def _has_fields():
	return frappe.get_meta("Asset").has_field("bns_dispatch_cost_center")


def guard_dispatch(doc) -> None:
	"""Cost Center mode: an asset can only be dispatched with a destination
	branch and an in-transit cost centre configured."""
	if not is_cost_center_mode():
		return
	if not get_billing_branch(doc):
		frappe.throw(
			_("Billing Branch (destination branch) is required to transfer a fixed asset on this document."),
			title=_("Asset Transfer Destination Missing"),
		)
	if not _transit_cost_center():
		frappe.throw(
			_("Set Asset in Transit Cost Center in BNS Branch Accounting Settings before transferring a fixed asset."),
			title=_("Asset in Transit Cost Center Missing"),
		)


def on_dispatch(doc, asset_names) -> None:
	"""Sender submitted: asset cost centre -> in transit, sender remembered."""
	if not is_cost_center_mode() or not _has_fields():
		return
	transit = _transit_cost_center()
	if not transit:
		return
	target = get_billing_branch(doc)
	for asset_name in asset_names:
		current = frappe.db.get_value("Asset", asset_name, "cost_center")
		frappe.db.set_value(
			"Asset",
			asset_name,
			{
				"bns_dispatch_cost_center": current,
				"bns_transit_target_cost_center": target,
				"cost_center": transit,
			},
			update_modified=False,
		)


def on_dispatch_cancel(asset_name) -> None:
	"""Sender cancelled: asset back on the sender's cost centre.

	Runs in either mode: an asset dispatched in Cost Center mode is restored
	even if the site has since gone back to Location.
	"""
	if not _has_fields():
		return
	sender = frappe.db.get_value("Asset", asset_name, "bns_dispatch_cost_center")
	if not sender:
		return
	frappe.db.set_value(
		"Asset",
		asset_name,
		{"cost_center": sender, "bns_dispatch_cost_center": None, "bns_transit_target_cost_center": None},
		update_modified=False,
	)
