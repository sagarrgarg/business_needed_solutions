"""Bench commands for Business Needed Solutions.

Branch dimension migration (see bns_branch_accounting/branch_migrate.py). Each
command is a dry run unless --commit is given; nothing runs them automatically.
"""

import click
from frappe.commands import get_site, pass_context


def _run(context, fn, **kwargs):
	import frappe

	site = get_site(context)
	frappe.init(site=site)
	frappe.connect()
	try:
		fn(**kwargs)
	except frappe.ValidationError as e:
		frappe.db.rollback()
		click.secho(frappe.utils.strip_html(str(e).replace("<br>", "\n")), fg="red")
		raise SystemExit(1)
	finally:
		frappe.destroy()


@click.command("branch-create-cost-centers")
@click.option("--file", "file_path", required=True, help="CSV: location, company[, cost_center_name, parent_cost_center, branch_code, linked_address, linked_warehouse, is_gstin_primary]")
@click.option("--commit", is_flag=True, default=False, help="Write the changes (default: dry run)")
@pass_context
def branch_create_cost_centers(context, file_path, commit=False):
	"""Create one leaf branch Cost Center mirroring each Location in a CSV."""
	from business_needed_solutions.bns_branch_accounting.branch_migrate import create_cost_centers

	_run(context, create_cost_centers, file_path=file_path, commit=commit)


@click.command("branch-migrate")
@click.option("--from-date", default=None, help="Only rows dated on or after YYYY-MM-DD")
@click.option("--commit", is_flag=True, default=False, help="Write the changes (default: dry run)")
@pass_context
def branch_migrate(context, from_date=None, commit=False):
	"""Fill cost_center with the branch mirroring each row's Location."""
	from business_needed_solutions.bns_branch_accounting.branch_migrate import migrate

	_run(context, migrate, from_date=from_date, commit=commit)


@click.command("branch-migrate-undo")
@click.option("--run", "run_id", default=None, help="Undo only this run (default: every run, newest first)")
@click.option("--commit", is_flag=True, default=False, help="Write the changes (default: dry run)")
@pass_context
def branch_migrate_undo(context, run_id=None, commit=False):
	"""Restore the values branch-migrate changed, from its backup table."""
	from business_needed_solutions.bns_branch_accounting.branch_migrate import undo

	_run(context, undo, run_id=run_id, commit=commit)


commands = [branch_create_cost_centers, branch_migrate, branch_migrate_undo]
