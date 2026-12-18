"""Create draft Sales Invoices for FBR Digital Invoicing from ONE Excel sheet.

Used by the "DI Excel" buttons on the Sales Invoice list:
  * Download DI Upload Template  -> download_template()
  * Upload DI Invoices (Excel)   -> import_invoices(file_url)

One sheet ("Invoices"), one row per item line. Rows with the same Invoice Ref make
one invoice (date and customer from its first row). Columns:

  Invoice Ref, Invoice Date,
  Customer, NTN/CNIC, Registration, Tax Category, Province, Address,
  Item Code, Item Name, HS Code, Sale Type, SRO Schedule No, SRO Item Serial No,
  Qty, Price (excl. ST), Discount %, Discount (Rs.), Tax Template, Remarks

* Customer not in ERPNext -> created from the customer columns (NTN/CNIC and
  Tax Category required). Existing customers are found by name or NTN/CNIC and
  are never changed.
* Item not in ERPNext -> created from the item columns (Item Name, HS Code,
  Sale Type, Price required; SRO details for reduced-rate/exempt goods) and its
  price added to the selling price list. Existing items are never changed.
* Value Excl. ST = line value after discount (FBR "Value of Sales Excluding
  Sales Tax"); blank -> Retail Price (or price list x Qty) - Discount. Discount
  (Rs.) is optional: blank = Retail Price - Value Excl. ST; if given with both
  values it must agree with them.
* An Invoice Ref already used on a non-cancelled Sales Invoice is skipped.
* Every row is checked before anything is created (dates, amounts, NTN/CNIC,
  HS code, rates against sale type, registration, destination province).
* Each invoice is then checked with FBR validation (no posting). Only invoices
  FBR accepts are kept, as DRAFTS ("Ready"); a rejected invoice is not saved at
  all (no draft, no new customer or item, no log) - fix the sheet and upload again.
  Submitting a Ready draft posts it to FBR (Auto Post on Submit).
"""

import datetime
import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

# (header, key, width, help)
FIELDS = [
	("Invoice Ref", "ref", 12, "Your invoice number (e.g. QuickBooks ST-938). Same ref on several rows = one invoice. A ref already in ERPNext is skipped (never reported twice)."),
	("Invoice Date", "date", 12, "Invoice date (dd-mm-yyyy)."),
	("Destination Province", "province", 16, "Destination of supply (FBR buyer province), e.g. PUNJAB, SINDH. Blank = the customer's province in ERPNext. Also used as the province of a NEW customer."),
	("NTN/CNIC", "ntn", 15, "KEY for the customer: NTN (7 characters, check digit allowed e.g. 2217519-9) or 13-digit CNIC. ERPNext finds the customer by this number; if none has it, a new customer is created."),
	("Customer", "customer", 32, "Customer name. Used for a NEW customer, or to find a customer that has no NTN/CNIC in ERPNext (small spelling differences are accepted)."),
	("Registration", "reg", 13, "Registered / Unregistered (sales tax). Required for a NEW customer and for a customer that has none in ERPNext (it is then saved on the customer). If given, it must agree with ERPNext. A new customer gets a starting tax category (Registered -> Corporate, Unregistered -> Unregistered); finalise it in ERPNext (group 'To Confirm')."),
	("Address", "address", 26, "New customer only; optional, a short address is fine."),
	("Item Name", "item_name", 34, "KEY for the item: ERPNext finds the item by its name (pick from the list). A name not in ERPNext creates a NEW item (code given automatically) - then fill HS Code, Sale Type and Price."),
	("HS Code", "hs", 11, "New item only: FBR HS code in the format 0000.0000 - four digits, a dot, four digits (e.g. 8507.1010 lead-acid batteries, 8504.4090 inverters, 8541.4300 solar panels)."),
	("Sale Type", "sale_type", 24, "New item only: 3rd Schedule Goods / Goods at standard rate (default) / Goods at Reduced Rate / Exempt goods."),
	("Qty", "qty", 7, "Quantity."),
	("Value Excl. ST", "value", 13, "Value of sales excluding sales tax for the WHOLE line, AFTER discount (FBR 'Value of Sales Excluding Sales Tax'), e.g. 22,500 - 2,925 = 19,575. Blank = Retail Price (or price list x Qty), i.e. no discount."),
	("Rate (%)", "rate", 8, "Sales tax rate in percent, e.g. 18, 10, 0. Must match a tax template in ERPNext; blank = the item's own rate."),
	("Fixed / Notified Value or Retail Price", "retail", 14, "Whole line, excluding sales tax. Third Schedule goods: retail price x qty (e.g. 32,900 for 2 x 16,450); sales tax = Rate x this value, before discount. Discount = this value - Value Excl. ST (worked out automatically). Other goods: same as the value excluding sales tax (may be left blank - filled automatically)."),
	("Discount (Rs.)", "disc_rs", 12, "Discount for the WHOLE line in rupees (e.g. 2,925). Must equal Retail Price - Value Excl. ST when all three are given. Blank = worked out automatically (Retail Price - Value Excl. ST)."),
	("Sales Tax", "st_amt", 12, "Sales tax for the WHOLE line in rupees, as on your invoice. Third Schedule goods: Retail Price x Rate (before discount), e.g. 22,500 x 18% = 4,050. Other goods: Value Excl. ST x Rate. Filled in automatically from Rate (%) (green cells) - you may overtype it with the figure on your invoice: a difference of up to Re 1 is accepted (rounding) and the exact figure is reported to FBR; a bigger difference stops the row."),
	("SRO Schedule No", "sch", 20, "Only for reduced-rate or exempt goods: e.g. EIGHTH SCHEDULE Table 1 / SIXTH SCHEDULE. Blank = the item's own (ERPNext)."),
	("SRO Item Serial No", "ser", 10, "Only for reduced-rate or exempt goods: e.g. 90. Blank = the item's own (ERPNext)."),
	("Remarks", "remarks", 20, "Optional."),
]
ALIASES = {
	"invoice no": "ref",
	"date": "date",
	"price": "price",
	"price (excl. st)": "price",
	"value excl. st": "value",
	"value of sales excluding sales tax": "value",
	"value ex st": "value",
	"discount": "disc_rs",
	"registration type": "reg",
	"ntn": "ntn",
	"item": "item_code",
	"item code": "item_code",
	"discount %": "disc_pct",
	"tax category": "tax_category",
	"tax template": "template",
	"province": "province",
	"destination of supply": "province",
	"rate": "rate",
	"sales tax": "st_amt",
	"sales tax amount": "st_amt",
	"st amount": "st_amt",
	"sales tax (rs.)": "st_amt",
	"st rate": "rate",
	"st rate (%)": "rate",
	"retail price": "retail",
	"fixed / notified value or retail price": "retail",
	"quantity": "qty",
}
DEFAULT_ITEM_TAX = {
	"3rd Schedule Goods": "3rd Schedule - ST 18%, No Further Tax - {abbr}",
	"Goods at standard rate (default)": "Sales Tax 18% - {abbr}",
	"Goods at Reduced Rate": "Sales Tax 10% (Eighth Schedule) - {abbr}",
}
DEFAULT_ITEM_GROUP = {
	"3rd Schedule Goods": "Lead-Acid Batteries",
	"Goods at Reduced Rate": "Solar Panels",
}
MAX_FBR_CHECKS = 60
TEMPLATE_PASSWORD = "arco"  # protects layout/formats only - not a security password


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------
@frappe.whitelist()
def import_invoices(file_url, validate_fbr=1):
	if not frappe.has_permission("Sales Invoice", "create"):
		frappe.throw(_("Not permitted to create Sales Invoices"), frappe.PermissionError)

	company = _company()
	groups, errors = _group(_read_rows(file_url))
	do_fbr = cint(validate_fbr) and len(groups) <= MAX_FBR_CHECKS
	results, created = [], []

	for ref, lines in groups.items():
		res = {"ref": ref, "invoice": "", "customer": "", "grand_total": 0, "status": "", "message": ""}
		try:
			from szpl_di.duplicate_guard import ref_conflict

			dup = ref_conflict(ref, company, include_drafts=True)
			if dup:
				res.update(status="Skipped", message=dup)
				results.append(res)
				continue
			_check_ref_rows(ref, lines)
			warn = _precheck_lines(lines)

			new = []
			customer = _ensure_customer(lines[0], company, new)
			codes = [_ensure_item(line, company, new) for line in lines]
			_check_destination(lines[0], customer)
			si = _build_invoice(company, ref, customer, lines, codes)
			si.insert()
			msgs = list(new) + list(si.flags.get("upload_notes") or []) + warn
			note = ("; ".join(msgs) + ". ") if msgs else ""
			if do_fbr:
				ok, fbr_msg = _fbr_check(si)
				if not ok:
					# nothing is kept: no draft, no new customer/item, no log - fix the sheet and upload again
					frappe.db.rollback()
					res.update(customer=customer, status="Rejected",
						message=_("Not saved. {0} {1}").format(fbr_msg, _fix_hint(fbr_msg)).strip())
					results.append(res)
					continue
				note += fbr_msg
			frappe.db.commit()
			created.extend(new)
			res.update(invoice=si.name, customer=si.customer, grand_total=si.grand_total,
				status="Ready" if do_fbr else "Draft", message=note)
		except Exception as e:
			frappe.db.rollback()
			res.update(status="Error", message=_clean(e))
		results.append(res)

	note = ""
	if cint(validate_fbr) and not do_fbr:
		note = _("More than {0} invoices: FBR check skipped.").format(MAX_FBR_CHECKS)
	return {"results": results, "row_errors": errors, "note": note, "created": created}


def _check_ref_rows(ref, lines):
	"""All rows of one Invoice Ref must have the same date and the same customer."""
	dates = {str(_as_date(line.get("date"))) for line in lines if line.get("date")}
	keys = {(_clean_ntn(line.get("ntn")) or str(line.get("customer") or "").strip().upper()) for line in lines}
	keys.discard("")
	provs = {str(line.get("province") or "").strip().upper() for line in lines}
	provs.discard("")
	if len(dates) > 1 or len(keys) > 1 or len(provs) > 1:
		frappe.throw(
			_("Invoice Ref {0} appears on rows {1} with different dates, customers or destination provinces - each invoice needs its own Invoice Ref").format(
				ref, ", ".join(str(line["row"]) for line in lines)
			)
		)


def _read_rows(file_url):
	from openpyxl import load_workbook

	file_doc = frappe.get_doc("File", {"file_url": file_url})
	wb = load_workbook(file_doc.get_full_path(), data_only=True, read_only=True)
	ws = wb["Invoices"] if "Invoices" in wb.sheetnames else wb.worksheets[0]
	rows = [list(r) for r in ws.iter_rows(values_only=True)]
	wb.close()
	return rows


def _group(rows):
	by_header = {h.lower(): k for h, k, _w, _t in FIELDS}
	by_header.update(ALIASES)
	header_idx, colmap = None, {}
	for i, row in enumerate(rows[:20]):
		names = [str(c or "").strip().lower() for c in row]
		if "invoice ref" in names or "invoice no" in names:
			header_idx = i
			for j, n in enumerate(names):
				k = by_header.get(n)
				if k and k not in colmap:
					colmap[k] = j
			break
	if header_idx is None:
		frappe.throw(_("Header row with 'Invoice Ref' not found."))
	for need in ("ref", "date", "qty"):
		if need not in colmap:
			frappe.throw(_("Column missing: {0}").format(need))
	if "item_code" not in colmap and "item_name" not in colmap:
		frappe.throw(_("Column missing: Item Name"))

	groups, errors = {}, []
	for i, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
		line = {}
		for k, j in colmap.items():
			v = row[j] if j < len(row) else None
			line[k] = _as_text(k, v)
		ref = str(line.get("ref") or "").strip()
		if not ref and not (line.get("item_code") or line.get("item_name")):  # empty row
			continue
		if str(line.get("remarks") or "").strip().upper().startswith("SAMPLE"):
			continue  # sample row of the template
		if not ref:
			errors.append(_("Row {0}: Invoice Ref is blank").format(i))
			continue
		line["row"] = i
		existing = next((k for k in groups if k.upper() == ref.upper()), None)
		groups.setdefault(existing or ref, []).append(line)
	return groups, errors


TEXT_KEYS = {"ref", "ntn", "hs", "ser", "sch"}


def _as_text(key, v):
	"""Text columns keep their meaning even if Excel turned them into numbers
	(e.g. pasted from another sheet): 938.0 -> "938", HS 8507.101 -> "8507.1010"."""
	if isinstance(v, str):
		return v.strip()
	if key not in TEXT_KEYS or v is None or isinstance(v, bool):
		return v
	if isinstance(v, (int, float)):
		if key == "hs":
			return f"{float(v):09.4f}"
		return str(int(v)) if float(v).is_integer() else str(v)
	return v


def _company():
	company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)
	if not company:
		company = frappe.get_all("Company", limit=1, pluck="name")[0]
	return company


def _clean_ntn(v):
	key = str(v or "").strip().replace(" ", "")
	if "-" in key and len(key.split("-")[0]) == 7:
		key = key.split("-")[0]  # NTN with check digit, e.g. 2217519-9
	return key.replace("-", "")


def _ensure_customer(line, company, new):
	"""Key = NTN/CNIC. With a number: the customer holding it (name differences
	ignored), else an existing customer of (nearly) the same name that has no
	NTN/CNIC, else a new customer. Without a number: (nearly) the same name."""
	name = str(line.get("customer") or "").strip()
	ntn = _clean_ntn(line.get("ntn"))
	if ntn:
		found = frappe.get_all("Customer", filters={"ntn_cnic": ntn, "disabled": 0}, pluck="name", limit=2)
		if len(found) > 1:
			frappe.throw(_("Row {0}: NTN/CNIC {1} is on more than one customer ({2}) - fix in ERPNext").format(line["row"], ntn, ", ".join(found)))
		if found:
			return _sync_registration(found[0], line, new)
		if not name:
			frappe.throw(_("Row {0}: no customer has NTN/CNIC {1} - give the Customer name to create it").format(line["row"], ntn))
		match = _match_customer_name(name)
		if match:
			other = frappe.db.get_value("Customer", match, "ntn_cnic")
			if not other:
				return _sync_registration(match, line, new)  # existing customer without NTN/CNIC
			frappe.throw(
				_("Row {0}: customer {1} exists with NTN/CNIC {2}, not {3} - check the number").format(
					line["row"], match, other, ntn
				)
			)
	else:
		if not name:
			frappe.throw(_("Row {0}: NTN/CNIC (or Customer name) required").format(line["row"]))
		match = _match_customer_name(name)
		if match:
			return _sync_registration(match, line, new)
		frappe.throw(_("Row {0}: customer {1} not found - give the NTN/CNIC to create it").format(line["row"], name))

	# create
	if not (len(ntn) == 7 or (len(ntn) == 13 and ntn.isdigit())):
		frappe.throw(_("Row {0}: NTN must be 7 characters or CNIC 13 digits: {1}").format(line["row"], line.get("ntn")))
	reg = str(line.get("reg") or "").strip().title() or None
	if reg not in ("Registered", "Unregistered"):
		frappe.throw(_("Row {0}: new customer {1} - Registration (Registered / Unregistered) required").format(line["row"], name))
	tax_cat = line.get("tax_category") or {"Registered": "Corporate", "Unregistered": "Unregistered"}.get(reg)
	if tax_cat and not frappe.db.exists("Tax Category", tax_cat):
		tax_cat = None
	province = str(line.get("province") or "").upper() or frappe.db.get_value(
		"DI Settings", {"company": company}, "province"
	)
	if province and not frappe.db.exists("Province", province):
		frappe.throw(_("Row {0}: Province not found: {1}").format(line["row"], province))
	group = "To Confirm" if frappe.db.exists("Customer Group", "To Confirm") else _customer_group(tax_cat)
	c = frappe.get_doc(
		{
			"doctype": "Customer",
			"customer_name": name,
			"customer_type": "Company" if len(ntn) == 7 else "Individual",
			"customer_group": group,
			"territory": frappe.db.get_single_value("Selling Settings", "territory") or "All Territories",
			"tax_category": tax_cat,
			"ntn_cnic": ntn,
			"registration_type": reg,
			"province": province,
			"di_address": line.get("address") or None,
			"enable_digital_invoicing": 1,
		}
	)
	c.insert()
	new.append(_("new customer {0} (tax category {1} - confirm in ERPNext)").format(c.name, tax_cat or "-"))
	return c.name


def _sync_registration(customer, line, new):
	"""FBR needs the buyer's registration type. ERPNext's value is used; if ERPNext has
	none, the sheet's Registration fills it in; if both are given they must agree."""
	have = frappe.db.get_value("Customer", customer, "registration_type") or ""
	reg = str(line.get("reg") or "").strip().title()
	if have and reg and reg != have:
		frappe.throw(
			_("Row {0}: customer {1} is {2} in ERPNext but {3} in the sheet - correct one of them").format(
				line["row"], customer, have, reg
			)
		)
	if not have:
		if not reg:
			frappe.throw(
				_("Row {0}: customer {1} has no Registration in ERPNext - fill Registered / Unregistered in the sheet").format(
					line["row"], customer
				)
			)
		frappe.db.set_value("Customer", customer, "registration_type", reg)
		new.append(_("customer {0} set to {1}").format(customer, reg))
	return customer


def _norm_name(v):
	import re

	return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


def _match_customer_name(name):
	"""Exact name, else the one customer whose name is nearly the same
	(small spelling differences, spaces, punctuation)."""
	if frappe.db.exists("Customer", name):
		return name
	found = frappe.db.get_value("Customer", {"customer_name": name, "disabled": 0}, "name")
	if found:
		return found
	from difflib import SequenceMatcher

	key = _norm_name(name)
	if len(key) < 6:
		return None
	scored = []
	for c in frappe.get_all("Customer", filters={"disabled": 0}, fields=["name", "customer_name"]):
		r = SequenceMatcher(None, key, _norm_name(c.customer_name or c.name)).ratio()
		if r >= 0.88:
			scored.append((r, c.name))
	scored.sort(reverse=True)
	if scored and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 0.04):
		return scored[0][1]
	return None


def _customer_group(tax_cat):
	tc = (tax_cat or "").lower()
	for key, grp in (("dealer", "Dealers (Retailers)"), ("corporate", "Corporate"), ("walk", "Walk-in")):
		if key in tc and frappe.db.exists("Customer Group", grp):
			return grp
	return frappe.db.get_single_value("Selling Settings", "customer_group") or "All Customer Groups"


def _ensure_item(line, company, new):
	"""Key = Item Name. Existing item with that name, else a new item with an
	automatic code. (An Item Code column, if an older sheet has one, is still read.)"""
	code = str(line.get("item_code") or "").strip()
	name = str(line.get("item_name") or "").strip()
	if name:
		found = frappe.get_all("Item", filters={"item_name": name, "disabled": 0}, pluck="name", limit=2)
		if len(found) > 1 and code not in found:
			frappe.throw(_("Row {0}: more than one item is named {1} ({2}) - rename or disable one in ERPNext").format(line["row"], name, ", ".join(found)))
		if found:
			return code if code in found else found[0]
	elif code:
		if frappe.db.exists("Item", code):
			return code
		frappe.throw(_("Row {0}: Item Code {1} not found - give the Item Name to create it").format(line["row"], code))
	else:
		frappe.throw(_("Row {0}: Item Name required").format(line["row"]))
	if code and frappe.db.exists("Item", code):
		frappe.throw(
			_("Row {0}: Item Code {1} already belongs to {2} - check the Item Name").format(
				line["row"], code, frappe.db.get_value("Item", code, "item_name")
			)
		)

	# create
	if not name:
		frappe.throw(_("Row {0}: new item {1} - Item Name required").format(line["row"], code))
	code = code or _next_item_code(name)
	hs = str(line.get("hs") or "").strip()
	if not hs or not frappe.db.exists("HS Code", hs):
		frappe.throw(_("Row {0}: new item {1} - HS Code missing or not in FBR list: {2}").format(line["row"], code, hs))
	_hs_uom(hs, company, line["row"])
	sale_type = line.get("sale_type")
	if not sale_type or not frappe.db.exists("Sale Type", sale_type):
		frappe.throw(_("Row {0}: new item {1} - valid Sale Type required").format(line["row"], code))
	if sale_type in ("Goods at Reduced Rate", "Exempt goods") and not (line.get("sch") and line.get("ser")):
		frappe.throw(_("Row {0}: new item {1} - SRO Schedule No and Serial No required for {2}").format(line["row"], code, sale_type))
	abbr = frappe.get_cached_value("Company", company, "abbr")
	rate = _pct(line.get("rate"))
	tax_tpl = _item_template_for_rate(None, rate, company, sale_type) if rate is not None else None
	tax_tpl = tax_tpl or (DEFAULT_ITEM_TAX.get(sale_type) or "").format(abbr=abbr)
	if not tax_tpl or not frappe.db.exists("Item Tax Template", tax_tpl):
		frappe.throw(_("Row {0}: no item tax template for sale type {1} - ask your adviser").format(line["row"], sale_type))
	if rate is not None and _template_st_rate(tax_tpl, _st_account(company)) != rate:
		frappe.throw(_("Row {0}: no tax template with sales tax {1}% - ask your adviser").format(line["row"], rate))
	q = flt(line.get("qty")) or 1
	price = flt(line.get("price")) or (
		flt(line.get("retail")) / q if flt(line.get("retail")) else (flt(line.get("value")) + flt(line.get("disc_rs"))) / q
	)
	if not price:
		frappe.throw(_("Row {0}: new item {1} - Retail Price or Value Excl. ST required").format(line["row"], code))
	group = DEFAULT_ITEM_GROUP.get(sale_type) or "Products"
	if not frappe.db.exists("Item Group", group):
		group = "Products" if frappe.db.exists("Item Group", "Products") else "All Item Groups"
	ser = line.get("ser")
	it = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": code,
			"item_name": name,
			"item_group": group,
			"stock_uom": "Nos",
			"is_stock_item": 1,
			"is_sales_item": 1,
			"hs_code": hs,
			"sale_type": sale_type,
			"sro_schedule_no": line.get("sch") or None,
			"sro_item_serial_no": str(int(ser) if isinstance(ser, float) and ser.is_integer() else ser) if ser not in (None, "") else None,
			"taxes": [{"item_tax_template": tax_tpl}],
		}
	)
	it.insert()
	price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list")
	if price_list:
		frappe.get_doc(
			{"doctype": "Item Price", "item_code": it.name, "price_list": price_list, "price_list_rate": price}
		).insert()
	new.append(_("new item {0}").format(it.name))
	return it.name


def _hs_uom(hs, company, row):
	"""FBR unit of measure for an HS code. Taken from the HS Code record; if blank,
	fetched once from FBR (reference API HS_UOM, sales annexure 3) and saved there."""
	uom = frappe.db.get_value("HS Code", hs, "uom")
	if uom:
		return uom
	try:
		from di.integrations import reference_api
		from di.constants import REF_BASE_V1

		token = reference_api._get_token(company)
		annex = frappe.db.get_value("DI Settings", {"company": company}, "annexure_id") or 3
		data = reference_api._make_get_request(f"{REF_BASE_V1}/HS_UOM?hs_code={hs}&annexureId={annex}", token, "HS Code Uoms") or []
		desc = next((d.get("description") for d in data if d.get("description")), None)
	except Exception:
		desc = None
	if desc and frappe.db.exists("HS Uom", desc):
		frappe.db.set_value("HS Code", hs, "uom", desc)
		return desc
	frappe.throw(
		_("Row {0}: FBR unit of measure for HS code {1} not available - set it on the HS Code in ERPNext (Digital Invoicing > HS Code)").format(row, hs)
	)


def _next_item_code(name):
	"""Code in the existing pattern: first 3 letters of the name + next number,
	e.g. "DAEWOO DLS-120" -> DAE-022 when DAE-021 is the highest DAE code."""
	import re

	letters = re.sub(r"[^A-Za-z]", "", name).upper()[:3] or "ITM"
	codes = frappe.get_all("Item", filters={"name": ["like", f"{letters}-%"]}, pluck="name")
	nums = [int(m.group(1)) for c in codes for m in [re.fullmatch(rf"{letters}-(\d+)", c)] if m]
	n = max(nums) + 1 if nums else 1
	code = f"{letters}-{n:03d}"
	while frappe.db.exists("Item", code):
		n += 1
		code = f"{letters}-{n:03d}"
	return code


def _pct(v):
	"""18 / '18%' / 0.18 -> 18.0 ; blank -> None"""
	if v in (None, ""):
		return None
	if isinstance(v, str):
		v = v.replace("%", "").strip()
		if not v:
			return None
	r = flt(v)
	return round(r * 100, 4) if 0 < r < 1 else r


def _st_account(company):
	"""Sales tax account = account of the 'Sales Tax' row in the company's templates."""
	return frappe.db.sql(
		"""select t.account_head from `tabSales Taxes and Charges` t
		join `tabSales Taxes and Charges Template` p on p.name = t.parent
		where t.parenttype = 'Sales Taxes and Charges Template' and p.company = %s
		and t.di_tax_type = 'Sales Tax' limit 1""",
		company,
	)[0][0]


def _template_st_rate(template, st_account):
	r = frappe.db.get_value("Item Tax Template Detail", {"parent": template, "tax_type": st_account}, "tax_rate")
	return None if r is None else flt(r)


def _item_template_for_rate(item_code, rate, company, sale_type=None):
	"""Item tax template whose sales tax rate = rate. Keeps the item's own template
	if it already has that rate; else the company's template with that rate (for
	Third Schedule goods one without further tax)."""
	st = _st_account(company)
	own = frappe.db.get_value("Item Tax", {"parent": item_code, "parenttype": "Item"}, "item_tax_template") if item_code else None
	if own and _template_st_rate(own, st) == rate:
		return own
	cands = [
		t for t in frappe.get_all("Item Tax Template", filters={"company": company, "disabled": 0}, pluck="name")
		if _template_st_rate(t, st) == rate
	]
	if not cands:
		return None
	third = [t for t in cands if "3rd schedule" in t.lower()]
	if sale_type == "3rd Schedule Goods" and third:
		return third[0]
	other = [t for t in cands if t not in third]
	return (other or cands)[0]


def _template_for(customer, company):
	cat = frappe.db.get_value("Customer", customer, "tax_category")
	if cat:
		tpl = frappe.db.get_value(
			"Sales Taxes and Charges Template",
			{"tax_category": cat, "company": company, "disabled": 0},
			"name",
		)
		if tpl:
			return tpl
	return frappe.db.get_value(
		"Sales Taxes and Charges Template", {"is_default": 1, "company": company}, "name"
	)


def _as_date(v):
	if isinstance(v, datetime.datetime):
		return v.date()
	if isinstance(v, datetime.date):
		return v
	s = str(v or "").strip()
	for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y", "%d-%b-%Y", "%d-%b-%y"):
		try:
			return datetime.datetime.strptime(s, fmt).date()
		except ValueError:
			pass
	return getdate(s)


def _build_invoice(company, ref, customer, lines, codes):
	from erpnext.controllers.accounts_controller import get_taxes_and_charges

	first = lines[0]
	posting_date = _as_date(first.get("date"))

	si = frappe.new_doc("Sales Invoice")
	si.company = company
	si.customer = customer
	si.posting_date = posting_date
	si.set_posting_time = 1
	si.due_date = posting_date
	si.po_no = ref
	si.remarks = str(first.get("remarks") or "").strip() or _("Uploaded from Excel: {0}").format(ref)
	dest = str(first.get("province") or "").strip().upper()
	if dest:
		if not frappe.db.exists("Province", dest):
			frappe.throw(_("Row {0}: Destination Province not found: {1}").format(first["row"], dest))
		si.di_destination_province = dest

	for line, code in zip(lines, codes):
		qty = flt(line.get("qty"))
		if not qty:
			frappe.throw(_("Row {0}: Qty is blank or zero").format(line["row"]))
		si.append("items", {"item_code": code, "qty": qty})

	si.set_missing_values()

	template = str(first.get("template") or "").strip() or _template_for(customer, company)
	if template:
		if not frappe.db.exists("Sales Taxes and Charges Template", template):
			frappe.throw(_("Tax Template not found: {0}").format(template))
		si.taxes_and_charges = template
		si.set("taxes", [])
		for t in get_taxes_and_charges("Sales Taxes and Charges Template", template) or []:
			si.append("taxes", t)

	notes = []
	for item, line in zip(si.items, lines):
		qty = flt(item.qty)
		sale_type = item.get("di_sale_type") or frappe.db.get_value("Item", item.item_code, "sale_type")
		retail = flt(line.get("retail"))
		other_goods_retail = 0
		if retail and sale_type != "3rd Schedule Goods":
			# non-Third Schedule: the value equals the value excluding sales tax (checked below)
			other_goods_retail, retail = retail, 0
		if sale_type == "3rd Schedule Goods" and not retail and not flt(line.get("price")) and not flt(item.price_list_rate) and not flt(line.get("value")):
			frappe.throw(_("Row {0}: Third Schedule goods - Retail Price required").format(line["row"]))

		# sales tax rate from the sheet
		rate = _pct(line.get("rate"))
		if rate is not None:
			tpl = _item_template_for_rate(item.item_code, rate, company, sale_type)
			if not tpl:
				frappe.throw(_("Row {0}: no item tax template with sales tax {1}% - ask your adviser").format(line["row"], rate))
			if sale_type == "Goods at standard rate (default)" and 0 < rate < 18:
				sale_type = "Goods at Reduced Rate"
				item.di_sale_type = sale_type
			if tpl != item.get("item_tax_template"):
				item.item_tax_template = tpl
				item.item_tax_rate = json.dumps(
					{d.tax_type: flt(d.tax_rate) for d in frappe.get_all("Item Tax Template Detail", filters={"parent": tpl}, fields=["tax_type", "tax_rate"])}
				)

		# SRO reference (reduced-rate / exempt goods): line value overrides the item's
		sch, ser = line.get("sch"), line.get("ser")
		if sch:
			item.di_schedule_no = str(sch).strip()
		if ser not in (None, ""):
			item.di_sro_serial_no = str(int(ser)) if isinstance(ser, float) and ser.is_integer() else str(ser).strip()
		if sale_type in ("Goods at Reduced Rate", "Exempt goods"):
			have_sch = item.get("di_schedule_no") or frappe.db.get_value("Item", item.item_code, "sro_schedule_no")
			have_ser = item.get("di_sro_serial_no") or frappe.db.get_value("Item", item.item_code, "sro_item_serial_no")
			if not (have_sch and have_ser):
				frappe.throw(
					_("Row {0}: {1} is {2} - SRO Schedule No and SRO Item Serial No required").format(
						line["row"], item.item_code, sale_type
					)
				)

		# list (pre-discount) total, value excl. ST (after discount), discount
		disc = flt(line.get("disc_rs"))
		pct = flt(line.get("disc_pct"))
		value_in = flt(line.get("value"))
		price_in = flt(line.get("price"))
		if retail:
			list_total = retail
		elif price_in:
			list_total = price_in * qty
		elif value_in:
			list_total = value_in + disc
		else:
			list_total = flt(item.price_list_rate) * qty
		if not list_total:
			frappe.throw(
				_("Row {0}: no value for {1} - give Value Excl. ST, Retail Price or a price-list price").format(
					line["row"], item.item_code
				)
			)
		if pct and not disc:
			disc = flt(list_total * pct / 100, 2)
		value = value_in or (list_total - disc)
		if value_in and disc and abs((list_total - disc) - value_in) > 1:
			notes.append(
				_("row {0}: Value Excl. ST {1} differs from {2} - {3} discount; {1} used").format(
					line["row"], value_in, flt(list_total, 2), flt(disc, 2)
				)
			)
		if value > list_total + 0.005:
			list_total = value  # sold above list: no discount
		if other_goods_retail and abs(other_goods_retail - value) > 1:
			notes.append(
				_("row {0}: Retail Price {1} differs from value excl. sales tax {2} - {2} used (non-Third Schedule goods)").format(
					line["row"], other_goods_retail, flt(value, 2)
				)
			)
		unit_list = list_total / qty
		unit_rate = flt(value / qty, 2)
		if abs(unit_rate * qty - value) >= 0.01:
			notes.append(
				_("row {0}: value {1} reported as {2} (unit price rounded to paisa)").format(
					line["row"], flt(value, 2), flt(unit_rate * qty, 2)
				)
			)
		# sales tax on the sheet vs. the figure that will be reported
		st_in = line.get("st_amt")
		if st_in not in (None, ""):
			tpl = item.get("item_tax_template") or frappe.db.get_value(
				"Item Tax", {"parent": item.item_code, "parenttype": "Item"}, "item_tax_template"
			)
			st_rate = rate if rate is not None else (_template_st_rate(tpl, _st_account(company)) if tpl else None)
			if st_rate is not None:
				base = flt(unit_list, 2) * qty if sale_type == "3rd Schedule Goods" else unit_rate * qty
				expected = flt(base * st_rate / 100, 2)
				diff = abs(flt(st_in) - expected)
				if diff > 1:
					frappe.throw(
						_("Row {0}: Sales Tax {1} on the sheet, but {2} x {3}% = {4} - check the Sales Tax, Rate or {5}").format(
							line["row"], flt(st_in, 2), flt(base, 2), st_rate, expected,
							_("Retail Price") if sale_type == "3rd Schedule Goods" else _("Value Excl. ST"),
						)
					)
				if diff >= 0.01:
					notes.append(
						_("row {0}: sales tax {1} on the sheet, {2} reported (rounding)").format(line["row"], flt(st_in, 2), expected)
					)
		item.price_list_rate = flt(unit_list, 2)
		item.discount_percentage = 0
		item.discount_amount = flt(unit_list - unit_rate, 2)
		item.rate = unit_rate
	si.flags.upload_notes = notes

	si.calculate_taxes_and_totals()
	return si


def _fbr_check(si):
	try:
		from di.integrations.di_api import validate_invoice

		resp = validate_invoice(si) or {}
		vr = resp.get("validationResponse") or {}
		if vr.get("status") == "Valid":
			return True, "FBR check: Valid - submit to report it"
		errs = [vr.get("error") or ""]
		for s in vr.get("invoiceStatuses") or []:
			if s.get("status") != "Valid":
				errs.append(f"Item {s.get('itemSNo')}: {s.get('errorCode') or ''} {s.get('error') or ''}")
		return False, "FBR check: Invalid - " + "; ".join(e for e in errs if e.strip())
	except Exception as e:
		return False, "FBR check failed: " + _clean(e)


FIX_HINTS = [
	(("registration",), "Fix: fill the Registration column (Registered / Unregistered) for this customer."),
	(("ntn", "cnic"), "Fix: check the NTN (7 characters) or CNIC (13 digits)."),
	(("province",), "Fix: check the Destination Province."),
	(("hs code", "hscode", "uom", "unit of measure"), "Fix: check the item's HS Code (0000.0000) - wrong HS codes must be corrected on the Item in ERPNext."),
	(("sro", "schedule", "serial"), "Fix: fill SRO Schedule No and SRO Item Serial No (reduced-rate / exempt goods)."),
	(("rate",), "Fix: check Rate (%) against the Sale Type (standard 18%, exempt 0%, reduced rate with SRO)."),
	(("retail", "fixed", "notified"), "Fix: check the Retail Price (Third Schedule: retail x qty, not less than Value Excl. ST)."),
	(("date",), "Fix: check the Invoice Date."),
	(("token", "unauthor", "401", "timed out", "connection"), "FBR could not be reached or the token was refused - try again later; nothing is wrong with the sheet."),
]


def _fix_hint(msg):
	m = str(msg or "").lower()
	for keys, hint in FIX_HINTS:
		if any(k in m for k in keys):
			return hint
	return ""


def _precheck_lines(lines):
	"""Checks done before anything is created. Errors stop the invoice; returns warnings."""
	import re

	warn = []
	today = datetime.date.today()
	for line in lines:
		r = line["row"]
		d = line.get("date")
		if not d:
			frappe.throw(_("Row {0}: Invoice Date is blank").format(r))
		dt = _as_date(d)
		if dt > today:
			frappe.throw(_("Row {0}: Invoice Date {1} is in the future").format(r, dt.strftime("%d-%m-%Y")))
		first_prev = (today.replace(day=1) - datetime.timedelta(days=1)).replace(day=1)
		if dt < first_prev:
			w = _("invoice date {0} is before last month - FBR may refuse it, check with your adviser").format(dt.strftime("%d-%m-%Y"))
			if w not in warn:
				warn.append(w)
		if flt(line.get("qty")) <= 0:
			frappe.throw(_("Row {0}: Qty must be more than zero (credit notes are not uploaded here)").format(r))
		for k, label in (("value", "Value Excl. ST"), ("retail", "Retail Price"), ("disc_rs", "Discount"), ("st_amt", "Sales Tax")):
			if line.get(k) not in (None, "") and flt(line.get(k)) < 0:
				frappe.throw(_("Row {0}: {1} cannot be negative").format(r, label))
		rate = _pct(line.get("rate"))
		if rate is not None and not (0 <= rate <= 100):
			frappe.throw(_("Row {0}: Rate (%) {1} is not a percentage").format(r, line.get("rate")))
		hs = str(line.get("hs") or "").strip()
		if hs and not re.fullmatch(r"\d{4}\.\d{4}", hs):
			frappe.throw(_("Row {0}: HS Code {1} - format is 0000.0000").format(r, hs))
		reg = str(line.get("reg") or "").strip().title()
		if reg and reg not in ("Registered", "Unregistered"):
			frappe.throw(_("Row {0}: Registration must be Registered or Unregistered").format(r))
		ntn = _clean_ntn(line.get("ntn"))
		if ntn and not (len(ntn) == 7 or (len(ntn) == 13 and ntn.isdigit())):
			frappe.throw(_("Row {0}: NTN must be 7 characters or CNIC 13 digits: {1}").format(r, line.get("ntn")))
		# line-level checks against the item already in ERPNext
		name = str(line.get("item_name") or "").strip()
		item = frappe.db.get_value("Item", {"item_name": name, "disabled": 0}, ["name", "hs_code", "sale_type"], as_dict=True) if name else None
		if item:
			if not item.hs_code:
				frappe.throw(_("Row {0}: item {1} has no HS Code in ERPNext - add it on the Item first").format(r, name))
			sale_type = item.sale_type
		else:
			sale_type = line.get("sale_type")
		value, retail = flt(line.get("value")), flt(line.get("retail"))
		disc = flt(line.get("disc_rs"))
		if value and retail and line.get("disc_rs") not in (None, "") and abs(retail - disc - value) > 1:
			frappe.throw(
				_("Row {0}: Retail Price {1} - Discount {2} = {3}, but Value Excl. ST is {4} - correct one of them").format(
					r, retail, disc, flt(retail - disc, 2), value
				)
			)
		if retail and disc > retail:
			frappe.throw(_("Row {0}: Discount {1} is more than the Retail Price {2}").format(r, disc, retail))
		if sale_type == "3rd Schedule Goods" and value and retail and value > retail + 1:
			frappe.throw(_("Row {0}: Third Schedule - Value Excl. ST {1} is more than the Retail Price {2}").format(r, value, retail))
		if sale_type == "Exempt goods" and rate not in (None, 0):
			frappe.throw(_("Row {0}: exempt goods - Rate (%) must be 0").format(r))
		if sale_type in ("3rd Schedule Goods", "Goods at standard rate (default)") and rate is not None and rate > 18:
			frappe.throw(_("Row {0}: Rate (%) {1} is above 18% for {2}").format(r, rate, sale_type))
	return warn


def _check_destination(first, customer):
	dest = str(first.get("province") or "").strip()
	if not dest and not frappe.db.get_value("Customer", customer, "province"):
		frappe.throw(_("Row {0}: Destination Province is blank and customer {1} has no province in ERPNext").format(first["row"], customer))


def _clean(e):
	msg = str(e)
	if frappe.message_log:
		try:
			last = frappe.message_log[-1]
			msg = (json.loads(last) if isinstance(last, str) else last).get("message") or msg
		except Exception:
			pass
		frappe.message_log = []
	return frappe.utils.strip_html(msg)[:300]


# ---------------------------------------------------------------------------
# Template download: ONE visible sheet; drop-down lists on a hidden sheet
# ---------------------------------------------------------------------------
def _st_formula(r, col_of):
	v, rate, retail = col_of["value"], col_of["rate"], col_of["retail"]
	return (
		f'=IF(OR({rate}{r}="",AND({v}{r}="",{retail}{r}="")),"",'
		f'ROUND(IF({retail}{r}<>"",{retail}{r},{v}{r})*{rate}{r}/100,2))'
	)


def build_template(lists, sample=None):
	"""lists: {"Customers": [...], "Items": [...], "Item Names": [...], "Registration": [...],
	"Tax Category": [...], "Province": [...], "Sale Type": [...], "Tax Template": [...]}"""
	from io import BytesIO

	from openpyxl import Workbook
	from openpyxl.comments import Comment
	from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
	from openpyxl.worksheet.datavalidation import DataValidation

	F = "Arial"
	head_cust = PatternFill("solid", fgColor="1F4E78")
	head_item = PatternFill("solid", fgColor="375623")
	head_inv = PatternFill("solid", fgColor="404040")
	inp = PatternFill("solid", fgColor="FFF2CC")
	auto = PatternFill("solid", fgColor="E2EFDA")  # light green = worked out automatically
	from openpyxl.utils import get_column_letter

	col_idx = {k: j for j, (_h, k, _w, _t) in enumerate(FIELDS, 1)}
	col_of = {k: get_column_letter(j) for k, j in col_idx.items()}
	thin = Side(style="thin", color="BFBFBF")
	box = Border(left=thin, right=thin, top=thin, bottom=thin)
	last = 1000

	wb = Workbook()
	ws = wb.active
	ws.title = "Invoices"

	# row 1: group captions; row 2: headers
	groups = [
		(1, 3, "INVOICE", head_inv),
		(4, 7, "CUSTOMER  (key = NTN/CNIC; other details only for a NEW customer)", head_cust),
		(8, 10, "ITEM  (key = Item Name; details only for a NEW item)", head_item),
		(11, 19, "LINE  (SRO columns only for reduced-rate / exempt goods)", head_inv),
	]
	fill_for = {}
	for c1, c2, cap, fill in groups:
		ws.merge_cells(start_row=1, start_column=c1, end_row=1, end_column=c2)
		c = ws.cell(row=1, column=c1, value=cap)
		c.font = Font(name=F, bold=True, color="FFFFFF")
		c.fill = fill
		c.alignment = Alignment(horizontal="center")
		for j in range(c1, c2 + 1):
			fill_for[j] = fill
			ws.cell(row=1, column=j).fill = fill
	for j, (h, _k, w, tip) in enumerate(FIELDS, 1):
		c = ws.cell(row=2, column=j, value=h)
		c.font = Font(name=F, bold=True, color="FFFFFF")
		c.fill = fill_for[j]
		c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
		c.border = box
		c.comment = Comment(tip, "ARCO")
		ws.column_dimensions[c.column_letter].width = w
	ws.row_dimensions[2].height = 30
	ws.freeze_panes = "D3"

	text_cols = {"ref", "ntn", "hs", "ser"}
	for r in range(3, last + 1):
		# whole row unlocked (also the empty columns to the right), so Excel lets the
		# user delete or insert entire rows while the sheet is protected
		ws.row_dimensions[r].protection = Protection(locked=False)
		for j, (_h, k, _w, _t) in enumerate(FIELDS, 1):
			c = ws.cell(row=r, column=j)
			c.font = Font(name=F)
			c.fill = inp
			c.border = box
			c.protection = Protection(locked=False)  # data can be typed; format is locked by sheet protection
			if k == "date":
				c.number_format = "DD-MM-YYYY"
			elif k in ("qty", "price", "value", "disc_rs", "retail", "st_amt"):
				c.number_format = "#,##0.00"
			elif k == "rate":
				c.number_format = "0.##"
			elif k in text_cols:
				c.number_format = "@"
		# Sales Tax works itself out from the Rate: Retail Price x Rate (Third Schedule,
		# before discount); for other goods Retail = Value, so Value x Rate. Can be overtyped.
		c = ws.cell(row=r, column=col_idx["st_amt"])
		c.value = _st_formula(r, col_of)
		c.fill = auto

	# sample row (grey, Remarks start with SAMPLE -> ignored on upload)
	if sample:
		grey = PatternFill("solid", fgColor="E7E6E6")
		for j, (_h, k, _w, _t) in enumerate(FIELDS, 1):
			c = ws.cell(row=3, column=j, value=_st_formula(3, col_of) if k == "st_amt" else sample.get(k))
			c.fill = grey
			c.font = Font(name=F, italic=True, color="595959")

	# hidden lists sheet (drop-down sources)
	wl = wb.create_sheet("Lists")
	letters = {}
	for j, (key, vals) in enumerate(lists.items(), 1):
		wl.cell(row=1, column=j, value=key)
		for i, v in enumerate(vals, 2):
			wl.cell(row=i, column=j, value=v)
		letters[key] = (wl.cell(row=1, column=j).column_letter, len(vals))
	wl.sheet_state = "hidden"

	col_of = {k: ws.cell(row=2, column=j).column_letter for j, (_h, k, _w, _t) in enumerate(FIELDS, 1)}
	for key, list_name in (
		("customer", "Customers"),
		("reg", "Registration"),
		("province", "Province"),
		("item_name", "Item Names"),
		("sale_type", "Sale Type"),
	):
		if list_name in letters and letters[list_name][1]:
			lc, n = letters[list_name]
			dv = DataValidation(type="list", formula1=f"Lists!${lc}$2:${lc}${n + 1}", allow_blank=True)
			# customers / items may be new (typed); registration, province and sale type must be from the list
			dv.showErrorMessage = key in ("reg", "province", "sale_type")
			dv.errorTitle = "Pick from the list"
			dv.error = "Choose a value from the drop-down list."
			ws.add_data_validation(dv)
			dv.add(f"{col_of[key]}3:{col_of[key]}{last}")

	def _rule(key, formula, title, msg):
		col = col_of[key]
		v = DataValidation(type="custom", formula1=formula.replace("X", col), allow_blank=True)
		v.errorTitle, v.error, v.showErrorMessage = title, msg, True
		ws.add_data_validation(v)
		v.add(f"{col}3:{col}{last}")

	_rule("ntn", 'OR(X3="",LEN(X3)=7,AND(LEN(X3)=9,MID(X3,8,1)="-"),AND(LEN(SUBSTITUTE(X3,"-",""))=13,ISNUMBER(--SUBSTITUTE(X3,"-",""))))',
		"NTN / CNIC", "NTN: 7 characters (check digit allowed, e.g. 2217519-9). CNIC: 13 digits (dashes allowed).")
	_rule("date", "OR(X3=\"\",AND(ISNUMBER(X3),X3<=TODAY()))", "Invoice Date", "Enter a real date (dd-mm-yyyy), not in the future.")
	_rule("qty", 'OR(X3="",AND(ISNUMBER(X3),X3>0))', "Qty", "Quantity must be a number more than zero.")
	for k in ("value", "retail", "disc_rs", "st_amt"):
		_rule(k, 'OR(X3="",AND(ISNUMBER(X3),X3>=0))', "Amount", "Enter an amount (number, not negative), without commas typed as text.")
	_rule("rate", 'OR(X3="",AND(ISNUMBER(X3),X3>=0,X3<=100))', "Rate (%)", "Sales tax rate as a number, e.g. 18, 10 or 0.")

	# HS code format check: 0000.0000
	hs_col = col_of["hs"]
	dv = DataValidation(
		type="custom",
		formula1=f'OR({hs_col}3="",AND(LEN({hs_col}3)=9,MID({hs_col}3,5,1)=".",ISNUMBER(--SUBSTITUTE({hs_col}3,".",""))))',
		allow_blank=True,
	)
	dv.error = "HS Code format is 0000.0000 (four digits, a dot, four digits), e.g. 8507.1010"
	dv.errorTitle = "HS Code format"
	dv.showErrorMessage = True
	ws.add_data_validation(dv)
	dv.add(f"{hs_col}3:{hs_col}{last}")

	# Lock formats: input cells stay editable, but cell formats (text / date / number),
	# headers, columns and drop-downs cannot be changed. Rows may be inserted/deleted.
	ws.protection.sheet = True
	ws.protection.password = TEMPLATE_PASSWORD
	ws.protection.formatCells = True  # True = NOT allowed (openpyxl: protected)
	ws.protection.formatColumns = False  # column widths may be changed
	ws.protection.formatRows = False
	ws.protection.insertRows = False
	ws.protection.deleteRows = False
	ws.protection.insertColumns = True
	ws.protection.deleteColumns = True
	ws.protection.sort = False
	ws.protection.autoFilter = False
	ws.protection.selectLockedCells = False
	ws.protection.selectUnlockedCells = False
	wb.security.workbookPassword = TEMPLATE_PASSWORD
	wb.security.lockStructure = True  # hidden Lists sheet cannot be unhidden or changed

	# print: one page wide, landscape
	ws.page_setup.orientation = "landscape"
	ws.page_setup.paperSize = ws.PAPERSIZE_A4
	ws.page_setup.fitToWidth = 1
	ws.page_setup.fitToHeight = 0
	ws.sheet_properties.pageSetUpPr.fitToPage = True
	ws.print_title_rows = "1:2"

	wb.active = 0
	out = BytesIO()
	wb.save(out)
	return out.getvalue()


def _sample_row(company):
	"""Sample line from the latest invoice reported to FBR (else a generic one)."""
	inv = frappe.get_all(
		"Sales Invoice",
		filters={"company": company, "docstatus": 1, "is_return": 0, "di_integration_id": ["is", "set"]},
		fields=["name", "po_no", "posting_date", "customer", "di_destination_province"],
		order_by="posting_date desc, creation desc",
		limit=1,
	)
	note = "SAMPLE - shows the format; rows whose Remarks start with SAMPLE are ignored on upload."
	if not inv:
		return {"ref": "SAMPLE-0001", "date": datetime.date.today(), "qty": 1, "rate": 18, "remarks": note}
	inv = inv[0]
	cust = frappe.db.get_value("Customer", inv.customer, ["ntn_cnic", "province"], as_dict=True) or {}
	line = frappe.get_all(
		"Sales Invoice Item",
		filters={"parent": inv.name},
		fields=["item_code", "item_name", "qty", "price_list_rate", "net_amount", "di_hs_code", "di_sale_type"],
		order_by="idx asc",
		limit=1,
	)[0]
	rate = frappe.db.sql(
		"""select d.rate from `tabItem Wise Tax Detail` d join `tabSales Taxes and Charges` t on t.name = d.tax_row
		where d.parent = %s and d.item_row is not null and t.di_tax_type = 'Sales Tax' and d.rate > 0 limit 1""",
		inv.name,
	)
	price = flt(line.price_list_rate)
	retail = price * flt(line.qty)
	return {
		"ref": inv.po_no or inv.name,
		"date": inv.posting_date,
		"province": inv.di_destination_province or cust.get("province"),
		"ntn": cust.get("ntn_cnic"),
		"customer": inv.customer,
		"item_name": line.item_name,
		"hs": line.di_hs_code,
		"sale_type": line.di_sale_type,
		"qty": flt(line.qty),
		"value": flt(line.net_amount),
		"rate": flt(rate[0][0]) if rate else 18,
		"retail": retail if line.di_sale_type == "3rd Schedule Goods" else flt(line.net_amount),
		"disc_rs": (flt(retail - flt(line.net_amount), 2) or None) if line.di_sale_type == "3rd Schedule Goods" else None,
		"remarks": note,
	}


@frappe.whitelist()
def download_template():
	company = _company()
	lists = {
		"Customers": frappe.get_all("Customer", filters={"disabled": 0}, pluck="name", order_by="name asc"),
		"Item Names": frappe.get_all(
			"Item", filters={"disabled": 0, "is_sales_item": 1}, pluck="item_name", order_by="item_name asc"
		),
		"Registration": ["Registered", "Unregistered"],
		"Province": frappe.get_all("Province", pluck="name", order_by="name asc"),
		"Sale Type": [
			s
			for s in ("3rd Schedule Goods", "Goods at standard rate (default)", "Goods at Reduced Rate", "Exempt goods")
			if frappe.db.exists("Sale Type", s)
		],
	}
	frappe.response["filename"] = "DI_Invoice_Upload_Template.xlsx"
	frappe.response["filecontent"] = build_template(lists, _sample_row(company))
	frappe.response["type"] = "binary"
