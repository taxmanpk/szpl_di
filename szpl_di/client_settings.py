"""Per-company settings for szpl_di (one ERPNext site per client, one or more
companies per site).

Every rule that used to be hard-coded for Solergy Zone (SZPL) is read from the
"DI Client Settings" record of the invoice's company. A company without a record
gets DEFAULTS, which reproduce the SZPL behaviour of 0.1.x exactly, so an existing
site keeps working unchanged after the upgrade.
"""

import frappe

DOCTYPE = "DI Client Settings"

# Option values of the Select fields (also used by fbr_lines / invoice_upload).
BASIS_LINE = "Line total (retail price x qty)"
BASIS_UNIT = "Unit retail price"
OTHER_RETAIL_VALUE = "Value excluding sales tax"
OTHER_RETAIL_ZERO = "Zero"

DEFAULTS = {
	# Price lists exclusive of sales tax (SZPL). Tick for tax-inclusive (MRP) price lists.
	"price_list_tax_inclusive": 0,
	"retail_price_basis": BASIS_LINE,
	# fixedNotifiedValueOrRetailPrice on lines that are NOT Third Schedule goods.
	"other_goods_retail_value": OTHER_RETAIL_VALUE,
	# Book sales tax on the 3rd Schedule retail price (before discount) in ERPNext.
	"third_schedule_books_adjustment": 1,
	# Excel upload: defaults for NEW items, by sale type. Blank = none.
	"item_tax_third_schedule": "",
	"item_tax_standard": "",
	"item_tax_reduced": "",
	"item_group_third_schedule": "",
	"item_group_standard": "",
	"item_group_reduced": "",
}

SALE_TYPE_KEYS = {
	"3rd Schedule Goods": "third_schedule",
	"Goods at standard rate (default)": "standard",
	"Goods at Reduced Rate": "reduced",
}


def get_settings(company=None):
	"""Settings for `company` as a frappe._dict (DEFAULTS where not set).

	Cached per request in frappe.local so that building a 200-line invoice reads
	the record once."""
	company = company or _default_company()
	cache = _request_cache()
	if company in cache:
		return cache[company]

	values = dict(DEFAULTS)
	row = None
	if company and _doctype_ready():
		row = frappe.db.get_value(DOCTYPE, {"company": company}, list(DEFAULTS), as_dict=True)
	if row:
		for key, value in row.items():
			if value not in (None, ""):
				values[key] = value
	settings = frappe._dict(values)
	cache[company] = settings
	return settings


def item_default(settings, kind, sale_type):
	"""Default item tax template (kind='item_tax') or item group (kind='item_group')
	for a new item of `sale_type`, or '' when the client has not set one."""
	key = SALE_TYPE_KEYS.get(sale_type)
	if not key:
		return ""
	return settings.get(f"{kind}_{key}") or ""


def clear_cache(*args, **kwargs):
	cache = getattr(frappe.local, "_szpl_di_settings", None)
	if cache is not None:
		cache.clear()


def _request_cache():
	cache = getattr(frappe.local, "_szpl_di_settings", None)
	if cache is None:
		cache = {}
		frappe.local._szpl_di_settings = cache
	return cache


def _doctype_ready():
	try:
		return bool(frappe.db.table_exists(DOCTYPE))
	except Exception:
		return False


def _default_company():
	try:
		return frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
			"Global Defaults", "default_company"
		)
	except Exception:
		return None
