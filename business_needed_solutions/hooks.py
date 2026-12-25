app_name = "business_needed_solutions"
app_title = "Business Needed Solutions"
app_publisher = "Sagar Ratan Garg"
app_description = "Enterprise-grade business solutions for ERPNext including document submission controls, PAN validation, dynamic print formats, internal transfer management, and Indian compliance features. Perfect for businesses requiring advanced workflow controls and professional document management."
app_email = "sagar1ratan1garg1@gmail.com"
app_license = "Commercial"

# Apps
# ------------------

required_apps = ["erpnext"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "business_needed_solutions",
# 		"logo": "/assets/business_needed_solutions/logo.png",
# 		"title": "Business Needed Solutions",
# 		"route": "/business_needed_solutions",
# 		"has_permission": "business_needed_solutions.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/business_needed_solutions/css/business_needed_solutions.css"
app_include_js = [
                  "/assets/business_needed_solutions/js/purchase_invoice_form.js?v=219",
                  "/assets/business_needed_solutions/js/purchase_receipt_form.js?v=52",
                  "/assets/business_needed_solutions/js/delivery_note.js?v=138",
                  "/assets/business_needed_solutions/js/discount_manipulation_by_type.js?v=38",
                  "/assets/business_needed_solutions/js/direct_print.js?v=51",
                  "/assets/business_needed_solutions/js/item.js",
                  "/assets/business_needed_solutions/js/pan_gstin_mismatch_banner.js?v=1",
                  "/assets/business_needed_solutions/js/bulk_cancel.js?v=1",
                  "/assets/business_needed_solutions/js/posting_time_edit.js?v=1",
                  "/assets/business_needed_solutions/js/tds_backfill.js?v=6",
                ]

# include js, css files in header of web template
# web_include_css = "/assets/business_needed_solutions/css/business_needed_solutions.css"
# web_include_js = "/assets/business_needed_solutions/js/business_needed_solutions.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "business_needed_solutions/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
doctype_js = {
              # Address (FSSAI visibility for food companies)
              "Address": "public/js/address.js",
              # BNS internal: hide standard internal when BNS internal is on
              "Customer": "public/js/bns_customer.js",
              "Supplier": "public/js/bns_supplier.js",
              # Stock Transactions
              "Stock Entry" : "public/js/doctype_item_grid_controls.js",
              
              # Sales Documents
              "Sales Invoice" : ["public/js/doctype_item_grid_controls.js", "public/js/sales_invoice_form.js", "public/js/invoice_number_control.js"],
              "Sales Order" : ["public/js/doctype_item_grid_controls.js", "public/js/update_items_override.js"],
              "Delivery Note" : "public/js/doctype_item_grid_controls.js",
              
              # Purchase Documents
              "Purchase Invoice" : ["public/js/doctype_item_grid_controls.js", "public/js/purchase_attachment_fields.js"],
              "Purchase Order" : ["public/js/doctype_item_grid_controls.js", "public/js/update_items_override.js"],
              "Purchase Receipt" : ["public/js/doctype_item_grid_controls.js", "public/js/purchase_attachment_fields.js"],
              
              # Warehouse
              "Warehouse" : "public/js/warehouse.js",

              # Warn when posting against wrong side of linked Customer/Supplier
              # (Payment Entry = header party; Journal Entry = accounts child rows).
              "Payment Entry": "public/js/linked_party_warning.js",
              "Journal Entry": "public/js/linked_party_warning.js",

              # BNS Branch Accounting Settings
              "BNS Branch Accounting Settings": "bns_branch_accounting/doctype/bns_branch_accounting_settings/bns_branch_accounting_settings.js"
}


# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
doctype_list_js = {
    "Delivery Note" : "public/js/delivery_note_list.js",
    "Purchase Receipt" : "public/js/purchase_receipt_list.js",
    "Sales Invoice" : "public/js/sales_invoice_list.js",
    "Purchase Invoice" : "public/js/purchase_invoice_list.js",
    "Supplier" : "public/js/supplier_list.js"
}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "business_needed_solutions/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Website
# ----------

# BNS Web: blogs are published for the external brand sites only — 404 their
# web views on the ERP's own domain (guests only; staff preview still works).
page_renderer = [
    "business_needed_solutions.bns_web.web_view_guard.BlogWebViewGuard"
]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {
    "methods": [
        "business_needed_solutions.bns_branch_accounting.gst_integration.get_ewaybill_data_for_print",
        "business_needed_solutions.business_needed_solutions.print_helpers.get_einvoice_qr_code",
        "business_needed_solutions.business_needed_solutions.print_helpers.get_tally_fill_plan",
    ]
}

# Installation
# ------------

# before_install = "business_needed_solutions.install.before_install"
# MSME (ported from sigzen_msme): the Supplier / Address MSME fields that are missing
after_install = ["business_needed_solutions.business_needed_solutions.msme.ensure_custom_fields"]

# Uninstallation
# ------------

# MSME: while sigzen_msme stays installed, the MSME doctypes, report and fields go to its module first, so
# removing BNS deletes none of them nor a row (Frappe deletes an app's records by module)
before_uninstall = ["business_needed_solutions.business_needed_solutions.msme.release_to_sigzen"]
# after_uninstall = "business_needed_solutions.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "business_needed_solutions.utils.before_app_install"
# after_app_install = "business_needed_solutions.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# MSME: when sigzen_msme is removed, its MSME doctypes, report and fields are taken over first (no row lost)
before_app_uninstall = ["business_needed_solutions.business_needed_solutions.msme.claim_from_sigzen"]
# after_app_uninstall = "business_needed_solutions.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "business_needed_solutions.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

override_doctype_class = {
	"Stock Entry": "business_needed_solutions.business_needed_solutions.overrides.stock_entry_component_qty_variance.BNSStockEntry",
	"Customize Form": "business_needed_solutions.business_needed_solutions.overrides.customize_form_fix.BNSCustomizeForm",
}

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Branch mode (Location / Cost Center) for desk forms.
extend_bootinfo = "business_needed_solutions.bns_branch_accounting.branch.boot_session"

doc_events = {
    "Landed Cost Voucher": {
        "validate": "business_needed_solutions.bns_branch_accounting.branch_fill.fill_landed_cost_voucher",
    },
    "Cost Center": {
        "validate": "business_needed_solutions.bns_branch_accounting.branch.validate_cost_center_branch",
    },
    "Address": {
        "before_save": "business_needed_solutions.business_needed_solutions.overrides.address_preferred_flags.enforce_suppress_preferred_address",
        # MSME Registration Detail rows (when MSME Settings > MSME Detail Source is Address)
        "validate": ["business_needed_solutions.business_needed_solutions.msme.validate_msme_details"],
    },
    "Customer": {
        "before_validate": [
            "business_needed_solutions.business_needed_solutions.overrides.party_controls.set_default_credit_limit",
        ],
        "validate": [
            "business_needed_solutions.business_needed_solutions.overrides.pan_validation.validate_pan_uniqueness",
            "business_needed_solutions.bns_branch_accounting.overrides.internal_party.enforce_bns_over_standard_internal_customer",
            "business_needed_solutions.business_needed_solutions.overrides.party_controls.validate_sales_person_on_new",
        ]
    },
    "Supplier": {
        "validate": [
            "business_needed_solutions.business_needed_solutions.overrides.pan_validation.validate_pan_uniqueness",
            "business_needed_solutions.bns_branch_accounting.overrides.internal_party.enforce_bns_over_standard_internal_supplier",
            # MSME Registration Detail rows (when MSME Settings > MSME Detail Source is Supplier)
            "business_needed_solutions.business_needed_solutions.msme.validate_msme_details",
            "business_needed_solutions.business_needed_solutions.overrides.party_controls.validate_supplier_controls_on_new",
        ]
    },
    "Item": {
        "validate": [
            "business_needed_solutions.business_needed_solutions.overrides.item_validation.validate_expense_account_for_non_stock_items",
            "business_needed_solutions.business_needed_solutions.overrides.item_validation.validate_asset_category_locked_once_used",
        ]
    },
    "Asset": {
        "autoname": "business_needed_solutions.business_needed_solutions.overrides.asset_naming.bns_asset_autoname"
    },
    "Asset Category": {
        "validate": "business_needed_solutions.business_needed_solutions.overrides.asset_naming.validate_asset_category_abbr"
    },
    "Asset Movement": {
        "validate": "business_needed_solutions.bns_branch_accounting.utils.bns_block_direct_asset_movement"
    },
    "Batch": {
        "before_naming": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.bns_batch_before_naming",
        "autoname": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.bns_batch_autoname"
    },
    "Stock Ledger Entry": {
        "validate": [
            "business_needed_solutions.business_needed_solutions.overrides.warehouse_negative_stock.validate_sle_warehouse_negative_stock",
            "business_needed_solutions.business_needed_solutions.overrides.negative_stock_override.validate_sle_negative_stock_cutoff",
        ]
    },
    "Stock Entry": {
        "validate": "business_needed_solutions.bns_branch_accounting.branch_fill.fill_stock_entry",
        "before_save": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.set_custom_batch_nos",
        "before_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.ensure_stock_patches.before_submit",
        ],
        "on_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
            "business_needed_solutions.business_needed_solutions.overrides.stock_value_conservation.guard_stock_adjustment"
        ],
        "on_cancel": "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel"
    },
    "Delivery Note": {
        "validate": [
            "business_needed_solutions.bns_branch_accounting.overrides.billing_location.set_customer_address_from_billing_location",
            "business_needed_solutions.bns_branch_accounting.utils.validate_bns_internal_delivery_note_return"
        ],
        "before_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.ensure_stock_patches.before_submit",
            "business_needed_solutions.business_needed_solutions.overrides.same_address_validation.validate_party_company_address_differ",
            "business_needed_solutions.bns_branch_accounting.utils.validate_bns_internal_accounting_settings_for_dn_pr",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_return_credit_note_parity",
            "business_needed_solutions.bns_branch_accounting.utils.bns_guard_asset_in_transit",
        ],
        "on_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
            "business_needed_solutions.business_needed_solutions.overrides.stock_value_conservation.guard_stock_adjustment",
            "business_needed_solutions.bns_branch_accounting.gst_integration.validate_internal_dn_vehicle_no",
            "business_needed_solutions.bns_branch_accounting.utils.update_delivery_note_status_for_bns_internal",
            "business_needed_solutions.bns_branch_accounting.utils.backlink_internal_return_debit_note",
            "business_needed_solutions.bns_branch_accounting.gst_integration.maybe_generate_internal_dn_ewaybill",
            "business_needed_solutions.bns_branch_accounting.utils.bns_create_asset_transfer_movement"
        ],
        "on_cancel": [
            "business_needed_solutions.bns_branch_accounting.utils.validate_delivery_note_cancellation",
            "business_needed_solutions.bns_branch_accounting.utils.ignore_payment_ledger_cancellation_links_for_dn",
            "business_needed_solutions.bns_branch_accounting.utils.bns_cancel_asset_transfer_movement",
            "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel"
        ]
    },
    "Purchase Receipt": {
        "before_save": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.set_custom_batch_nos",
        "validate": [
            "business_needed_solutions.bns_branch_accounting.utils.sync_internal_supplier_flag_on_draft",
            "business_needed_solutions.bns_branch_accounting.utils.ensure_internal_batch_bundle_mapping",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_purchase_receipt_linkage"
        ],
        "before_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.ensure_stock_patches.before_submit",
            "business_needed_solutions.business_needed_solutions.overrides.same_address_validation.validate_party_company_address_differ",
            "business_needed_solutions.bns_branch_accounting.utils.validate_bns_internal_accounting_settings_for_dn_pr",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_purchase_receipt_linkage",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_address_parity",
            "business_needed_solutions.bns_branch_accounting.utils.bns_validate_asset_receive_parity",
            "business_needed_solutions.bns_branch_accounting.serial_batch_parity_check.enforce_internal_batch_serial_parity",
            "business_needed_solutions.business_needed_solutions.overrides.attachment_validation.validate_purchase_attachments",
            "business_needed_solutions.business_needed_solutions.overrides.ineligible_itc_submission_control.restrict_ineligible_itc_submission"
        ],
        "on_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
            "business_needed_solutions.business_needed_solutions.overrides.stock_value_conservation.guard_stock_adjustment",
            "business_needed_solutions.bns_branch_accounting.utils.update_purchase_receipt_status_for_bns_internal",
            "business_needed_solutions.bns_branch_accounting.utils.bns_apply_asset_transfer"
        ],
        "before_cancel": "business_needed_solutions.bns_branch_accounting.utils.ignore_parent_cancellation_links_for_bns_internal",
        "on_cancel": [
            "business_needed_solutions.bns_branch_accounting.utils.unlink_references_on_purchase_cancel",
            "business_needed_solutions.bns_branch_accounting.utils.bns_revert_asset_transfer",
            "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel"
        ]
    },
    "Stock Reconciliation": {
        "validate": "business_needed_solutions.bns_branch_accounting.branch_fill.fill_stock_reconciliation",
        "before_save": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.set_custom_batch_nos",
        "before_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.ensure_stock_patches.before_submit",
        ],
        "on_submit": "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission"
    },
    "Sales Invoice": {
        # Invoice number control (BNS Settings > Document Numbering): keep a
        # number in its month, void late drafts, never delete a covered invoice.
        "before_insert": "business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.before_insert",
        "onload": "business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.onload",
        "on_trash": "business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.on_trash",
        # Before ERPNext's own validation, so a discount credit note is validated
        # as the non-stock return it becomes (no stock, no serial/batch bundles).
        # The month rule also runs here, before ERPNext resets posting_date.
        "before_validate": [
            "business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.before_validate",
            "business_needed_solutions.business_needed_solutions.overrides.invoice_discount_credit_note.normalize_invoice_discount_credit_note",
        ],
        "validate": [
            "business_needed_solutions.bns_branch_accounting.overrides.billing_location.set_customer_address_from_billing_location",
            "business_needed_solutions.business_needed_solutions.overrides.stock_update_validation.validate_stock_update_or_reference",
            "business_needed_solutions.bns_branch_accounting.utils.validate_bns_internal_customer_return",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_sales_invoice_linkage",
            "business_needed_solutions.bns_counter_repack.sales_invoice.validate_invoice",
        ],
        "before_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.ensure_stock_patches.before_submit",
            "business_needed_solutions.business_needed_solutions.overrides.same_address_validation.validate_party_company_address_differ",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_stock_movement_captured",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_return_credit_note_parity",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_address_parity",
            "business_needed_solutions.bns_branch_accounting.utils.bns_guard_asset_in_transit",
            "business_needed_solutions.bns_branch_accounting.utils.prepare_internal_invoice_for_gl_rewrite",
            "business_needed_solutions.bns_counter_repack.sales_invoice.create_repacks",
            "business_needed_solutions.business_needed_solutions.overrides.pod_details.sync_pod_fields",
        ],
        # POD fields are editable after submit: keep qty, difference and status consistent
        "before_update_after_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.pod_details.sync_pod_fields",
        ],
        "on_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
            "business_needed_solutions.business_needed_solutions.overrides.stock_value_conservation.guard_stock_adjustment",
            "business_needed_solutions.bns_branch_accounting.utils.update_sales_invoice_status_for_bns_internal",
            "business_needed_solutions.bns_branch_accounting.utils.backlink_internal_return_debit_note",
            "business_needed_solutions.bns_branch_accounting.utils.bns_create_asset_transfer_movement"
        ],
        "on_cancel": [
            "business_needed_solutions.bns_branch_accounting.utils.cancel_linked_purchase_docs_for_sales_invoice",
            "business_needed_solutions.bns_branch_accounting.utils.bns_cancel_asset_transfer_movement",
            "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel",
            "business_needed_solutions.bns_counter_repack.sales_invoice.cancel_repacks"
        ]
    },
    "Subcontracting Receipt": {
        "before_save": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.set_custom_batch_nos"
    },
    "Purchase Invoice": {
        "before_save": "business_needed_solutions.business_needed_solutions.overrides.batch_naming.set_custom_batch_nos",
        "before_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.ensure_stock_patches.before_submit",
            "business_needed_solutions.business_needed_solutions.overrides.same_address_validation.validate_party_company_address_differ",
            "business_needed_solutions.business_needed_solutions.overrides.attachment_validation.validate_purchase_attachments",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_purchase_invoice_si_parity",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_address_parity",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_purchase_return_linkage",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_stock_movement_captured",
            "business_needed_solutions.bns_branch_accounting.utils.bns_validate_asset_receive_parity",
            "business_needed_solutions.bns_branch_accounting.serial_batch_parity_check.enforce_internal_batch_serial_parity",
            "business_needed_solutions.business_needed_solutions.overrides.ineligible_itc_submission_control.restrict_ineligible_itc_submission",
            "business_needed_solutions.bns_branch_accounting.utils.prepare_internal_invoice_for_gl_rewrite",
        ],
        "on_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
            "business_needed_solutions.business_needed_solutions.overrides.stock_value_conservation.guard_stock_adjustment",
            "business_needed_solutions.bns_branch_accounting.utils.update_purchase_invoice_status_for_bns_internal",
            "business_needed_solutions.bns_branch_accounting.utils.bns_apply_asset_transfer"
        ],
        "validate": [
            "business_needed_solutions.bns_branch_accounting.utils.sync_internal_supplier_flag_on_draft",
            "business_needed_solutions.bns_branch_accounting.utils.ensure_internal_batch_bundle_mapping",
            "business_needed_solutions.business_needed_solutions.overrides.stock_update_validation.validate_stock_update_or_reference",
            "business_needed_solutions.business_needed_solutions.overrides.gst_compliance.validate_purchase_invoice_same_gstin",
            "business_needed_solutions.bns_branch_accounting.utils.validate_internal_purchase_invoice_transfer_rate",
            "business_needed_solutions.business_needed_solutions.overrides.auto_paid_supplier.auto_mark_paid"
        ],
        "before_cancel": "business_needed_solutions.bns_branch_accounting.utils.ignore_parent_cancellation_links_for_bns_internal",
        "on_cancel": [
            "business_needed_solutions.bns_branch_accounting.utils.unlink_references_on_purchase_cancel",
            "business_needed_solutions.bns_branch_accounting.utils.bns_revert_asset_transfer",
            "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel"
        ]
    },
    "Repost Item Valuation": {
        "on_change": [
            "business_needed_solutions.bns_branch_accounting.utils.refresh_pr_transfer_rate_after_repost",
            "business_needed_solutions.bns_branch_accounting.utils.refresh_si_transfer_rate_after_repost",
            "business_needed_solutions.bns_branch_accounting.utils.refresh_bns_internal_status_after_repost",
            "business_needed_solutions.business_needed_solutions.overrides.stock_value_conservation.verify_after_repost",
        ]
    },
    "Journal Entry": {
        "validate": "business_needed_solutions.bns_branch_accounting.branch_fill.fill_journal_entry",
        "before_submit": "business_needed_solutions.bns_branch_accounting.branch_fill.block_unallocated_manual_journal_entry",
        "on_submit": [
            "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
            "business_needed_solutions.bns_branch_accounting.utils.bns_repost_asset_transfers_on_depreciation"
        ],
        "on_cancel": [
            "business_needed_solutions.bns_branch_accounting.utils.bns_repost_asset_transfers_on_depreciation",
            "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel"
        ]
    },
    "Payment Entry": {
        "validate": "business_needed_solutions.bns_branch_accounting.branch_fill.fill_payment_entry",
        "on_submit": "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission",
        "on_cancel": "business_needed_solutions.bns_branch_accounting.utils.bns_ignore_repost_ledger_links_on_cancel"
    },
    "Sales Order": {
        "validate": "business_needed_solutions.bns_branch_accounting.overrides.billing_location.set_customer_address_from_billing_location",
        "before_submit": "business_needed_solutions.business_needed_solutions.overrides.same_address_validation.validate_party_company_address_differ",
        "on_submit": "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission"
    },
    "Purchase Order": {
        "before_submit": "business_needed_solutions.business_needed_solutions.overrides.same_address_validation.validate_party_company_address_differ",
        "on_submit": "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission"
    },
    "Payment Request": {
        "on_submit": "business_needed_solutions.business_needed_solutions.overrides.submission_restriction.validate_submission_permission"
    },

    # BNS Web: keep the blog API response cache fresh, and record which sites
    # lost a post so get_changes can tell consumers what to delete.
    # The blog_compat hooks give BNS's own copy of the blog doctypes (Frappe v16
    # without the blog app) v15's save behaviour; they do nothing on v15 or when
    # the frappe/blog app provides the doctypes.
    "Blog Post": {
        "autoname": "business_needed_solutions.bns_web.blog_compat.blog_post_autoname",
        "validate": "business_needed_solutions.bns_web.blog_compat.blog_post_validate",
        "on_update": [
            "business_needed_solutions.bns_web.blog_compat.blog_post_on_update",
            "business_needed_solutions.bns_web.removal_tracker.track_blog_post_removals",
            "business_needed_solutions.bns_web.blog_api.clear_blog_api_cache",
        ],
        "on_trash": [
            "business_needed_solutions.bns_web.removal_tracker.track_blog_post_deletion",
            "business_needed_solutions.bns_web.blog_api.clear_blog_api_cache",
        ]
    },

    # Category/Blogger details are embedded in blog payloads, so stamp the
    # posts that carry them — get_changes pages on Blog Post.modified alone.
    "Blog Category": {
        "autoname": "business_needed_solutions.bns_web.blog_compat.blog_category_autoname",
        "validate": "business_needed_solutions.bns_web.blog_compat.blog_category_validate",
        "on_update": "business_needed_solutions.bns_web.propagation.propagate_category_change"
    },
    "Blogger": {
        "validate": "business_needed_solutions.bns_web.blog_compat.blogger_validate",
        "on_update": [
            "business_needed_solutions.bns_web.blog_compat.blogger_on_update",
            "business_needed_solutions.bns_web.propagation.propagate_blogger_change",
        ]
    },
    "Blog Settings": {
        "on_update": "business_needed_solutions.bns_web.blog_compat.blog_settings_on_update"
    }
}

fixtures = [
            # {"doctype": "Client Script", "filters": [["module" , "in" , ("Business Needed Solutions" )]]},
            # {"doctype": "Print Format", "filters": [["module" , "in" , ("Business Needed Solutions" )]],"overwrite": True},
            {"doctype": "Custom Field", "filters": [["module" , "in" , ("Business Needed Solutions", "BNS Branch Accounting", "BNS Web", "BNS Counter Repack")]],"overwrite": True},
            {"doctype":"Terms and Conditions", "filters": [["name" , "in" , ("General" )]],"overwrite": True},
            {"doctype":"Property Setter", "filters": [["module" , "in" , ("Business Needed Solutions", "BNS Branch Accounting", "BNS Web", "BNS Counter Repack")]],"overwrite": True}
        ]
# fixtures = [{"doctype": "Report", "filters": [["module" , "in" , ("Business Needed Solutions" )]]}]


# Scheduled Tasks
# ---------------

# Daily tick for the Common Party auto square-off. The function itself checks
# the BNS Settings schedule (Disabled/Weekly/Monthly/Quarterly/Yearly) and the
# last_run_on stamp, so ticking daily is cheap and lets operators change the
# cadence without restarting anything.
scheduler_events = {
    "hourly": [
        # Bin == last live Stock Ledger Entry, for pairs that moved in the last day.
        "business_needed_solutions.business_needed_solutions.bin_ledger_sync.scheduled_bin_ledger_sync_recent"
    ],
    "daily": [
        "business_needed_solutions.bns_branch_accounting.common_party_squareoff.scheduled_squareoff_run",
        "business_needed_solutions.bns_branch_accounting.utils.reassert_bns_internal_invoice_status",
        # Bin == last live Stock Ledger Entry, every pair.
        "business_needed_solutions.business_needed_solutions.bin_ledger_sync.scheduled_bin_ledger_sync_full",
        # Unsubmitted Sales Invoices: warnings, then void drafts of closed months.
        "business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.run_daily"
    ],
    "weekly": [
        "business_needed_solutions.business_needed_solutions.gl_sle_audit.scheduled_auto_fix_missing_ledgers"
    ],
    "cron": {
        "*/5 * * * *": [
            "business_needed_solutions.bns_branch_accounting.utils.bns_prioritize_repost_item_valuation"
        ]
    }
}

# Testing
# -------

# before_tests = "business_needed_solutions.install.before_tests"

# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
	"frappe.desk.form.linked_with.get_submitted_linked_docs": "business_needed_solutions.bns_branch_accounting.overrides.cancel_dialog.get_submitted_linked_docs",
	"frappe.client.get_value": "business_needed_solutions.business_needed_solutions.overrides.get_value_filters_fix.get_value",
}

# Allow Delivery Note in Repost Accounting Ledger processing.
repost_allowed_doctypes = ["Delivery Note"]
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "business_needed_solutions.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["business_needed_solutions.utils.before_request"]
# after_request = ["business_needed_solutions.utils.after_request"]

# Job Events
# ----------
# before_job = ["business_needed_solutions.utils.before_job"]
# after_job = ["business_needed_solutions.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"business_needed_solutions.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Migration hooks: branch-accounting setup + BNS Web "Website API" role
# Frappe v16 dropped the blog doctypes from the framework. BNS provides them when no
# app does, before Frappe syncs BNS's custom-field fixture (one field is on Blog Post,
# and a missing doctype makes Frappe skip the whole file) and before it deletes the
# orphaned v15 definitions. See bns_web/blog_compat.
before_install = "business_needed_solutions.bns_web.blog_compat.ensure_blog_doctypes"
before_migrate = ["business_needed_solutions.bns_web.blog_compat.ensure_blog_doctypes"]

after_migrate = [
    "business_needed_solutions.bns_web.blog_compat.ensure_blog_doctypes",
    "business_needed_solutions.bns_branch_accounting.migration.after_migrate",
    "business_needed_solutions.bns_web.setup.ensure_website_api_role",
    "business_needed_solutions.bns_web.setup.ensure_blog_not_in_sitemap",
    "business_needed_solutions.bns_web.setup.ensure_crm_country_field",
    # Rewrite every Bin that disagrees with its ledger as soon as the new code is live.
    "business_needed_solutions.business_needed_solutions.bin_ledger_sync.after_migrate_bin_ledger_sync",
    # MSME: the Supplier / Address MSME fields that are missing (never changes one that exists)
    "business_needed_solutions.business_needed_solutions.msme.ensure_custom_fields",
]

# Runtime monkey-patches that must be available on any request/job.
# Stock-specific patches are applied via doc_events (before_submit) instead.
# get_value_filters_fix is handled via override_whitelisted_methods.
_global_runtime_patches = [
	"business_needed_solutions.bns_branch_accounting.utils.apply_bns_runtime_patches",
	# Temporary: fix Purchase Register tax doubling when PI name = PR name
	# Remove when ERPNext merges upstream fix
	"business_needed_solutions.business_needed_solutions.overrides.purchase_register_fix.apply_purchase_register_fix",
	# Temporary: Stock Balance drops Stock Reconciliation quantities (erpnext ec0a515d, v15.123.0).
	# Self-retiring: applies only while the installed method still carries the bug.
	"business_needed_solutions.business_needed_solutions.overrides.stock_balance_reco_fix.apply_stock_balance_reco_fix",
]
before_request = _global_runtime_patches
before_job = _global_runtime_patches

