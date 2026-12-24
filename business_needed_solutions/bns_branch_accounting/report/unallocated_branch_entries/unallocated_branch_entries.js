// Copyright (c) 2026, BNS and contributors
// For license information, please see license.txt

frappe.query_reports["Unallocated Branch Entries"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			reqd: 1,
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.month_start(), -11),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
	],
	onload(report) {
		report.page.set_indicator(__("P&L rows with a blank or company-default cost centre"), "orange");
	},
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "account" && data && data.account && data.month) {
			const [y, m] = data.month.split("-").map(Number);
			const from = `${data.month}-01`;
			const to = frappe.datetime.obj_to_str(new Date(y, m, 0));
			const route = `/app/query-report/General%20Ledger?company=${encodeURIComponent(
				frappe.query_report.get_filter_value("company")
			)}&account=${encodeURIComponent(JSON.stringify([data.account]))}&from_date=${from}&to_date=${to}`;
			value = `<a href="${route}">${value}</a>`;
		}
		return value;
	},
};
