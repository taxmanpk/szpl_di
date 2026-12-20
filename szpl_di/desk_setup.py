"""Standard desk pages and reports for every business site that installs this app.

Runs after install and after every migrate (bench migrate / ./add_szpl_di.sh).
Creates what is missing and never overwrites what a site already has, so each
business can rename or rearrange its own pages. Shortcuts whose target (DocType,
report or page) is not installed on that site are skipped, e.g. HR on a site
without Frappe HR. To rebuild one page from this file, delete it on the site and
run: bench --site <site> execute szpl_di.desk_setup.run
"""

import json

import frappe

# Selling price list from Selling Settings (no company-specific name in the SQL).
PRICE_LIST = (
	"(SELECT value FROM `tabSingles` WHERE doctype='Selling Settings' "
	"AND field='selling_price_list')"
)
ST_RATE_JOIN = """LEFT JOIN (
  SELECT iw.item_row, MAX(iw.rate) AS rate
  FROM `tabItem Wise Tax Detail` iw
  JOIN `tabSales Taxes and Charges` t ON t.name = iw.tax_row
  WHERE t.di_tax_type = 'Sales Tax'
  GROUP BY iw.item_row
) st ON st.item_row = sii.name"""
SALE_TYPE = "COALESCE(NULLIF(sii.di_sale_type,''), i.sale_type)"
TAX_BASE = (
	f"CASE WHEN {SALE_TYPE} = '3rd Schedule Goods' THEN sii.base_price_list_rate * sii.qty "
	"ELSE sii.base_net_amount END"
)
DATE_FILTERS = [
	dict(fieldname="from_date", label="From Date", fieldtype="Date", mandatory=1),
	dict(fieldname="to_date", label="To Date", fieldtype="Date", mandatory=1),
]
DISCOUNT_TEXT = (
	"MAX(CASE WHEN pr.rate_or_discount='Discount Percentage' THEN "
	"CONCAT(TRIM(TRAILING '.' FROM TRIM(TRAILING '0' FROM FORMAT(pr.discount_percentage,2))),'%%') "
	"ELSE CONCAT('Rs ', FORMAT(pr.discount_amount,0)) END)"
)
RULE_OK = (
	"pr.selling = 1 AND pr.disable = 0 AND (pr.valid_upto IS NULL OR pr.valid_upto >= CURDATE())"
)

REPORTS = {
	"FBR DI Invoice Register": dict(
		ref_doctype="Sales Invoice",
		module="Accounts",
		filters=DATE_FILTERS,
		query=f"""SELECT
 si.po_no AS `Invoice Ref:Data:100`,
 si.di_integration_id AS `FBR Invoice Number:Data:200`,
 si.posting_date AS `Invoice Date:Date:95`,
 c.ntn_cnic AS `NTN/CNIC:Data:110`,
 si.customer AS `Customer:Link/Customer:220`,
 sii.item_name AS `Item Name:Data:180`,
 COALESCE(NULLIF(sii.di_hs_code,''), i.hs_code) AS `HS Code:Data:90`,
 {SALE_TYPE} AS `Sale Type:Data:160`,
 sii.qty AS `Qty:Float:60`,
 sii.base_net_amount AS `Value Excl. ST:Currency:120`,
 IFNULL(st.rate, 0) AS `Rate (%%):Float:70`,
 {TAX_BASE} AS `Fixed / Notified Value or Retail Price:Currency:150`,
 GREATEST(sii.base_price_list_rate * sii.qty - sii.base_net_amount, 0) AS `Discount (Rs.):Currency:110`,
 ROUND({TAX_BASE} * IFNULL(st.rate, 0) / 100, 2) AS `Sales Tax:Currency:110`,
 si.name AS `ERPNext Invoice:Link/Sales Invoice:100`
FROM `tabSales Invoice` si
JOIN `tabSales Invoice Item` sii ON sii.parent = si.name AND sii.parenttype = 'Sales Invoice'
LEFT JOIN `tabCustomer` c ON c.name = si.customer
LEFT JOIN `tabItem` i ON i.name = sii.item_code
{ST_RATE_JOIN}
WHERE si.docstatus = 1
  AND si.posting_date BETWEEN %(from_date)s AND %(to_date)s
ORDER BY si.posting_date, si.name, sii.idx""",
	),
	"POS Sales Register": dict(
		ref_doctype="Sales Invoice",
		module="Accounts",
		filters=DATE_FILTERS,
		query=f"""SELECT
 si.name AS `Invoice No:Link/Sales Invoice:110`,
 si.posting_date AS `Date:Date:95`,
 si.di_integration_id AS `FBR POS No:Data:170`,
 sii.item_name AS `Item:Data:190`,
 sii.qty AS `QTY:Float:60`,
 COALESCE(NULLIF(sii.di_hs_code,''), i.hs_code) AS `HS Code:Data:95`,
 GREATEST(sii.base_price_list_rate, sii.base_rate) * sii.qty AS `Amount:Currency:110`,
 GREATEST(sii.base_price_list_rate, sii.base_rate) * sii.qty - sii.base_net_amount AS `Discount:Currency:100`,
 ROUND({TAX_BASE} * IFNULL(st.rate, 0) / 100, 2) AS `Sales Tax:Currency:100`,
 sii.base_net_amount + ROUND({TAX_BASE} * IFNULL(st.rate, 0) / 100, 2) AS `Total:Currency:110`
FROM `tabSales Invoice` si
JOIN `tabSales Invoice Item` sii ON sii.parent = si.name AND sii.parenttype = 'Sales Invoice'
LEFT JOIN `tabItem` i ON i.name = sii.item_code
{ST_RATE_JOIN}
WHERE si.docstatus = 1 AND si.is_pos = 1
  AND si.posting_date BETWEEN %(from_date)s AND %(to_date)s
ORDER BY si.posting_date, si.name, sii.idx""",
	),
	"Item Master": dict(
		ref_doctype="Item",
		module="Stock",
		query=f"""SELECT
 i.name AS `Item Code:Link/Item:90`,
 i.item_name AS `Item Name:Data:200`,
 i.item_group AS `Group:Link/Item Group:140`,
 i.brand AS `Brand:Link/Brand:90`,
 ip.price_list_rate AS `Price (excl. ST):Currency:110`,
 COALESCE(di.d, dg.d, '') AS `Discount:Data:90`,
 i.hs_code AS `HS Code:Data:90`,
 i.hs_uom AS `HS UoM:Data:90`,
 i.sale_type AS `Sale Type:Data:170`,
 (SELECT it.item_tax_template FROM `tabItem Tax` it WHERE it.parent = i.name AND it.parenttype='Item' ORDER BY it.idx LIMIT 1) AS `Tax Template:Data:230`,
 i.disabled AS `Disabled:Check:70`
FROM `tabItem` i
LEFT JOIN `tabItem Price` ip ON ip.item_code = i.name AND ip.price_list = {PRICE_LIST}
LEFT JOIN (SELECT pc.item_code AS k, {DISCOUNT_TEXT} AS d
 FROM `tabPricing Rule` pr JOIN `tabPricing Rule Item Code` pc ON pc.parent = pr.name
 WHERE {RULE_OK} AND pr.apply_on = 'Item Code' GROUP BY pc.item_code) di ON di.k = i.name
LEFT JOIN (SELECT pg.item_group AS k, {DISCOUNT_TEXT} AS d
 FROM `tabPricing Rule` pr JOIN `tabPricing Rule Item Group` pg ON pg.parent = pr.name
 WHERE {RULE_OK} AND pr.apply_on = 'Item Group' GROUP BY pg.item_group) dg ON dg.k = i.item_group
WHERE i.is_sales_item = 1
ORDER BY i.item_group, i.item_name""",
	),
	"Items – To Fix": dict(
		ref_doctype="Item",
		module="Stock",
		query=f"""SELECT i.name AS `Item Code:Link/Item:100`, i.item_name AS `Item Name:Data:220`, i.item_group AS `Group:Link/Item Group:140`,
 TRIM(BOTH ', ' FROM CONCAT_WS(', ',
  IF(ip.name IS NULL OR IFNULL(ip.price_list_rate,0)=0, 'No retail price', NULL),
  IF(IFNULL(i.hs_code,'')='', 'No HS code', IF(i.hs_code NOT REGEXP '^[0-9]{{4}}\\\\.[0-9]{{4}}$', 'HS code format', NULL)),
  IF(IFNULL(i.sale_type,'')='', 'No sale type', NULL),
  IF(NOT EXISTS(SELECT 1 FROM `tabItem Tax` t WHERE t.parent=i.name AND t.parenttype='Item'), 'No tax template', NULL),
  IF(IFNULL(i.brand,'')='', 'No brand', NULL))) AS `What to fix:Data:330`
FROM `tabItem` i LEFT JOIN `tabItem Price` ip ON ip.item_code=i.name AND ip.price_list={PRICE_LIST}
WHERE i.disabled=0 AND i.is_sales_item=1
HAVING `What to fix:Data:330` <> ''
ORDER BY i.item_group, i.item_name""",
	),
	"Customers – To Fix": dict(
		ref_doctype="Customer",
		module="Selling",
		query="""SELECT c.name AS `Customer:Link/Customer:220`, c.customer_group AS `Group:Link/Customer Group:140`, c.ntn_cnic AS `NTN / CNIC:Data:110`,
 TRIM(BOTH ', ' FROM CONCAT_WS(', ',
  IF(IFNULL(c.ntn_cnic,'')='' AND IFNULL(c.mobile_no,'')='', 'No NTN/CNIC or mobile', NULL),
  IF(IFNULL(c.ntn_cnic,'')<>'' AND c.ntn_cnic NOT REGEXP '^([A-Za-z0-9]{7}|[0-9]{13})$', 'NTN/CNIC format', NULL),
  IF(IFNULL(c.registration_type,'')='', 'No registration status', NULL),
  IF(IFNULL(c.province,'')='', 'No province', NULL),
  IF(IFNULL(c.tax_category,'')='', 'No tax category', NULL))) AS `What to fix:Data:330`
FROM `tabCustomer` c WHERE c.disabled=0 AND c.name <> 'Walk-in Customer'
HAVING `What to fix:Data:330` <> '' ORDER BY c.name""",
	),
	"Items – Edit": dict(
		ref_doctype="Item",
		module="Stock",
		builder=dict(
			fields=[[f, "Item"] for f in ("name", "item_name", "item_group", "brand", "hs_code", "hs_uom", "sale_type", "disabled")],
			filters=[],
			order_by="`tabItem`.`item_name` asc",
			add_totals_row=0,
		),
	),
	"Retail Prices – Edit": dict(
		ref_doctype="Item Price",
		module="Stock",
		builder=dict(
			fields=[[f, "Item Price"] for f in ("name", "item_code", "item_name", "price_list", "price_list_rate")],
			filters=[],
			order_by="`tabItem Price`.`item_name` asc",
			add_totals_row=0,
		),
	),
}

# Shortcut codes: ("D", label, doctype, view) | ("U", label, url) | ("R", label, report) | ("P", label, page)
WORKSPACES = {
	"Business Desk": dict(
		module="Selling",
		icon="home",
		title="Business Desk – sales, masters, reports and HR",
		sections=[
			("Sales and FBR", [
				("P", "New Digital Invoice", "di-invoice"),
				("P", "Point of Sale (Till)", "point-of-sale"),
				("U", "POS Dashboard", "/desk/pos-dashboard"),
				("U", "Digital Invoicing", "/desk/di-dashboard"),
				("U", "New Sales Invoice", "/app/sales-invoice/new"),
			]),
			("Masters and reports", [
				("U", "Master Data", "/desk/master-data"),
				("U", "Master Reports", "/desk/master-reports"),
			]),
			("People", [
				("U", "HR & Payroll", "/desk/hr-&-payroll", "hrms"),
			]),
		],
	),
	"Master Data": dict(
		module="Stock",
		icon="list",
		title="Master Data – all company masters",
		sections=[
			("Company and accounts", [
				("D", "Company", "Company"), ("D", "Chart of Accounts", "Account", "Tree"),
				("D", "Cost Centers", "Cost Center", "Tree"), ("D", "Fiscal Years", "Fiscal Year"),
				("D", "Modes of Payment", "Mode of Payment"), ("D", "Bank Accounts", "Bank Account"),
				("D", "Banks", "Bank"),
			]),
			("Taxes", [
				("D", "Sales Tax Templates", "Sales Taxes and Charges Template"),
				("D", "Purchase Tax Templates", "Purchase Taxes and Charges Template"),
				("D", "Item Tax Templates", "Item Tax Template"), ("D", "Tax Categories", "Tax Category"),
			]),
			("Items", [
				("D", "Item List", "Item"), ("U", "New Item", "/app/item/new"),
				("R", "Items – Edit", "Items – Edit"), ("R", "Item Master", "Item Master"),
				("D", "Item Groups", "Item Group", "Tree"), ("D", "Brands", "Brand"),
				("D", "Units of Measure", "UOM"),
			]),
			("Prices and discounts", [
				("R", "Retail Prices – Edit", "Retail Prices – Edit"), ("D", "Price Lists", "Price List"),
				("D", "Item Price List", "Item Price"), ("D", "Pricing Rules", "Pricing Rule"),
				("U", "New Discount", "/app/pricing-rule/new"),
			]),
			("Customers", [
				("D", "Customer List", "Customer"), ("U", "New Customer", "/app/customer/new"),
				("D", "Customer Groups", "Customer Group", "Tree"), ("D", "Territories", "Territory", "Tree"),
				("D", "Sales Persons", "Sales Person", "Tree"), ("D", "Payment Terms", "Payment Terms Template"),
			]),
			("Suppliers", [
				("D", "Supplier List", "Supplier"), ("U", "New Supplier", "/app/supplier/new"),
				("D", "Supplier Groups", "Supplier Group", "Tree"),
			]),
			("Stock locations", [("D", "Warehouses", "Warehouse", "Tree")]),
			("Addresses and contacts", [("D", "Addresses", "Address"), ("D", "Contacts", "Contact")]),
			("Excel import / export", [
				("U", "Import from Excel", "/app/data-import/new"), ("U", "Export to Excel", "/app/data-export"),
			]),
			("To fix", [("R", "Items – To Fix", "Items – To Fix"), ("R", "Customers – To Fix", "Customers – To Fix")]),
		],
	),
	"Master Reports": dict(
		module="Accounts",
		icon="file",
		title="Master Reports – accounts, sales, purchases, stock and FBR",
		sections=[
			("Financial statements", [("R", r, r) for r in (
				"Balance Sheet", "Profit and Loss Statement", "Cash Flow", "Trial Balance", "General Ledger")]),
			("Receivables and payables", [("R", r, r) for r in (
				"Accounts Receivable", "Accounts Receivable Summary", "Customer Ledger Summary",
				"Accounts Payable", "Accounts Payable Summary", "Supplier Ledger Summary",
				"Bank Reconciliation Statement")]),
			("Sales", [("R", r, r) for r in (
				"Sales Register", "Item-wise Sales Register", "Sales Analytics", "Gross Profit", "Sales Order Analysis")]),
			("Purchases", [("R", r, r) for r in (
				"Purchase Register", "Item-wise Purchase Register", "Purchase Analytics", "Purchase Order Analysis")]),
			("Stock", [("R", r, r) for r in (
				"Stock Balance", "Stock Ledger", "Stock Projected Qty", "Stock Ageing", "Stock Analytics")]),
			("FBR and sales tax", [
				("R", "FBR DI Invoice Register", "FBR DI Invoice Register"),
				("R", "POS Sales Register", "POS Sales Register"),
				("R", "POS Register", "POS Register"), ("D", "DI Log", "DI Log"),
			]),
			("Data quality", [("R", r, r) for r in ("Item Master", "Items – To Fix", "Customers – To Fix")]),
		],
	),
	"POS Dashboard": dict(
		module="Selling",
		icon="sell",
		title="Point of Sale (FBR POS)",
		sections=[
			("Counter", [
				("P", "Point of Sale", "point-of-sale"), ("R", "POS Sales Register", "POS Sales Register"),
				("D", "POS Sales", "Sales Invoice"), ("D", "POS Opening Entry", "POS Opening Entry"),
				("D", "POS Closing Entry", "POS Closing Entry"), ("D", "POS Profile", "POS Profile"),
				("D", "POS Settings", "POS Settings"), ("D", "Mode of Payment", "Mode of Payment"),
				("D", "DI Log", "DI Log"), ("R", "POS Register", "POS Register"),
			]),
		],
	),
	"HR & Payroll": dict(
		module="HR",
		icon="users",
		app="hrms",
		roles=["HR Manager", "HR User", "System Manager"],
		title="HR & Payroll – restricted to HR and payroll staff",
		sections=[
			("HR masters", [
				("D", "Employees", "Employee"), ("U", "New Employee", "/app/employee/new"),
				("D", "Departments", "Department", "Tree"), ("D", "Designations", "Designation"),
				("D", "Branches", "Branch"), ("D", "Employee Grades", "Employee Grade"),
				("D", "Holiday Lists", "Holiday List"), ("D", "Leave Types", "Leave Type"),
				("D", "Shift Types", "Shift Type"),
			]),
			("Daily HR work", [
				("D", "Attendance", "Attendance"), ("D", "Employee Check-ins", "Employee Checkin"),
				("D", "Leave Applications", "Leave Application"), ("D", "Leave Allocations", "Leave Allocation"),
				("D", "Employee Advances", "Employee Advance"), ("D", "Expense Claims", "Expense Claim"),
				("D", "Job Openings", "Job Opening"),
			]),
			("Payroll", [
				("D", "Salary Components", "Salary Component"), ("D", "Salary Structures", "Salary Structure"),
				("D", "Salary Structure Assignment", "Salary Structure Assignment"),
				("D", "Payroll Entry", "Payroll Entry"), ("D", "Salary Slips", "Salary Slip"),
			]),
			("HR and payroll reports", [("R", r, r) for r in (
				"Monthly Attendance Sheet", "Employee Leave Balance", "Leave Ledger", "Salary Register",
				"Income Tax Deductions", "Bank Remittance", "Employee Analytics", "Employee Birthday")]),
		],
	),
}


def run():
	"""Create missing standard reports and desk pages (idempotent)."""
	if not frappe.db.exists("Role", "DI Poster"):
		# may submit (= report to FBR) digital invoices; see szpl_di/di_entry.py
		frappe.get_doc(dict(doctype="Role", role_name="DI Poster", desk_access=1)).insert(ignore_permissions=True)
	for name, spec in REPORTS.items():
		try:
			_make_report(name, spec)
		except Exception:
			frappe.log_error(title=f"szpl_di desk setup: report {name}")
	installed = set(frappe.get_installed_apps())
	for name, spec in WORKSPACES.items():
		if spec.get("app") and spec["app"] not in installed:
			continue
		try:
			_make_workspace(name, spec, installed)
		except Exception:
			frappe.log_error(title=f"szpl_di desk setup: page {name}")
	frappe.db.commit()


def _make_report(name, spec):
	if frappe.db.exists("Report", name) or not frappe.db.exists("DocType", spec["ref_doctype"]):
		return
	doc = frappe.new_doc("Report")
	doc.report_name = name
	doc.ref_doctype = spec["ref_doctype"]
	doc.module = spec["module"]
	doc.is_standard = "No"
	if spec.get("builder"):
		doc.report_type = "Report Builder"
		doc.json = json.dumps(spec["builder"])
	else:
		doc.report_type = "Query Report"
		doc.query = spec["query"]
		for f in spec.get("filters", []):
			doc.append("filters", f)
	doc.insert(ignore_permissions=True)


def _target_ok(kind, target):
	if kind == "D":
		return frappe.db.exists("DocType", target)
	if kind == "R":
		return frappe.db.exists("Report", {"name": target, "disabled": 0})
	if kind == "P":
		return frappe.db.exists("Page", target)
	return True


def _make_workspace(name, spec, installed):
	if frappe.db.exists("Workspace", name):
		return
	shortcuts, blocks, n = [], [], 0
	blocks.append(dict(id="ws_title00", type="header", data=dict(text=f'<span class="h4">{spec["title"]}</span>', col=12)))
	for section, items in spec["sections"]:
		rows = []
		for item in items:
			kind, label, target = item[0], item[1], item[2]
			extra = item[3] if len(item) > 3 else None
			if kind == "U" and extra and extra not in installed:
				continue
			if not _target_ok(kind, target):
				continue
			sc = dict(label=label, color="Grey")
			if kind == "D":
				sc.update(type="DocType", link_to=target, doc_view=extra or "List")
			elif kind == "U":
				sc.update(type="URL", url=target)
			elif kind == "P":
				sc.update(type="Page", link_to=target)
			else:
				rtype = frappe.db.get_value("Report", target, "report_type")
				sc.update(type="Report", link_to=target, is_query_report=int(rtype != "Report Builder"))
			rows.append(sc)
		if not rows:
			continue
		n += 1
		blocks.append(dict(id=f"ws_sec{n:04d}", type="header", data=dict(text=f'<span class="h5">{section}</span>', col=12)))
		for sc in rows:
			n += 1
			shortcuts.append(sc)
			blocks.append(dict(id=f"ws_sc{n:05d}", type="shortcut", data=dict(shortcut_name=sc["label"], col=3)))
	doc = frappe.new_doc("Workspace")
	doc.update(dict(
		label=name, title=name, module=spec["module"], icon=spec.get("icon"),
		public=1, is_hidden=0, content=json.dumps(blocks),
	))
	for sc in shortcuts:
		doc.append("shortcuts", sc)
	for role in spec.get("roles", []):
		doc.append("roles", dict(role=role))
	doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True)
