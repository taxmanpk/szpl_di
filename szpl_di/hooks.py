app_name = "szpl_di"
app_title = "SZPL DI"

# Point of Sale item list: Name | Price | QTY Available
app_include_css = ["/assets/szpl_di/js/szpl_pos.css"]

# Home-page (desktop) tile. Frappe 16 shows ONE tile per app (the first entry), so
# this app has a single generic "Business Desk" tile that opens a hub page with
# POS, Digital Invoicing, Master Data, Master Reports and HR & Payroll. The pages
# and reports are created on every site by szpl_di/desk_setup.py.
add_to_apps_screen = [
	{
		"name": "szpl_di",
		"logo": "/assets/szpl_di/js/business-desk-logo.svg",
		"title": "Business Desk",
		"route": "/desk/business-desk",
	},
]
app_publisher = "ARCO"
app_description = "SZPL add-on for kodlyft DI: ERPNext 16 tax details, 3rd Schedule retail price, HS UoM"
app_email = "arcocmas@gmail.com"
app_license = "mit"

required_apps = ["erpnext", "di"]

# Replace two functions of di.integrations.di_api in every web request and
# background job (idempotent; see szpl_di/fbr_lines.py).
before_request = ["szpl_di.fbr_lines.apply_patch"]
before_job = ["szpl_di.fbr_lines.apply_patch"]

doc_events = {
	"Sales Invoice": {
		"before_validate": [
			"szpl_di.pos_lines.fill_pos_item_tax",
			"szpl_di.fbr_lines.third_schedule_sales_tax",
			"szpl_di.pos_lines.pos_service_fee",
		],
		"validate": [
			"szpl_di.fbr_lines.fill_di_item_fields",
			# blocks double reporting; runs before kodlyft's before_submit posts to FBR
			"szpl_di.duplicate_guard.validate_before_submit",
		],
	},
}

# "Upload DI Invoices (Excel)" button on the Sales Invoice list
page_js = {"point-of-sale": "public/js/szpl_pos.js"}

doctype_list_js = {"Sales Invoice": "public/js/sales_invoice_list.js"}

# custom field "Destination Province (FBR)" on Sales Invoice
after_migrate = ["szpl_di.setup.after_migrate", "szpl_di.desk_setup.run"]
after_install = ["szpl_di.desk_setup.run"]
