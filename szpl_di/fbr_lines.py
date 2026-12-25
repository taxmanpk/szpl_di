"""SZPL corrections to the invoice lines that kodlyft DI sends to FBR.

kodlyft DI v-1.4.0 builds each line from `item_wise_tax_detail`, a JSON field that
ERPNext 16 no longer fills (it keeps per-line tax in the `item_wise_tax_details`
child table). Every line then went to FBR with rate 0%. This module replaces
`di.integrations.di_api._build_invoice_items` with a version that:

* reads ERPNext 16's `item_wise_tax_details` (falls back to the old JSON field);
* takes HS code, HS UoM and sale type from the Item when the invoice line has none;
* for "3rd Schedule Goods" sends the retail price = price-list price x quantity
  (SZPL price lists are EXCLUSIVE of sales tax) and sales tax = retail price x rate,
  i.e. sales tax is charged on the retail price before any discount (STA s.3(2)(a));
  valueSalesExcludingST is the line value after discount; other sale types send
  fixedNotifiedValueOrRetailPrice = valueSalesExcludingST (SZPL reporting practice);
* sends discount = price-list value - line value (after discount), never negative;
* sends positive values on returns (debit notes);
* formats the rate correctly: kodlyft's `_format_rate` strips trailing zeros
  from whole numbers, so 10% went out as "1%", 20% as "2%" and 100% as "1%";
* sends `extraTax` as "" (not 0) on reduced-rate lines: FBR rejects even a numeric
  zero there with error 0091 ("Extra tax provided where sale is of reduced rate goods").
"""

from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe.utils import flt

THIRD_SCHEDULE = "3rd Schedule Goods"
EXEMPT = "Exempt goods"
REDUCED_RATE = "Goods at Reduced Rate"
# Sale types where FBR wants extraTax blank ("") instead of 0 when there is none.
BLANK_EXTRA_TAX_SALE_TYPES = {REDUCED_RATE}

# "line": fixedNotifiedValueOrRetailPrice = retail price x quantity
# "unit": fixedNotifiedValueOrRetailPrice = retail price of one unit
# Confirm with FBR sandbox scenario SN008 and change if needed.
RETAIL_PRICE_BASIS = "line"

_PATCHED_FLAG = "_szpl_di_patched"


def apply_patch(*args, **kwargs):
	"""Install the SZPL line builder into kodlyft DI (safe to call repeatedly)."""
	try:
		from di.integrations import di_api
	except ImportError:
		return
	_relax_sro_requirement()
	from szpl_di import fbr_once, pos_lines

	pos_lines.apply_patch()
	fbr_once.apply_patch()  # report each invoice to FBR at most once
	if getattr(di_api, _PATCHED_FLAG, False):
		return
	di_api._szpl_original_build_invoice_items = di_api._build_invoice_items
	di_api._build_invoice_items = build_invoice_items
	di_api._szpl_original_format_rate = di_api._format_rate
	di_api._format_rate = format_rate
	di_api._szpl_original_build_di_payload = di_api.build_di_payload
	di_api.build_di_payload = build_di_payload
	setattr(di_api, _PATCHED_FLAG, True)


def _relax_sro_requirement():
	"""kodlyft blocks submission of "3rd Schedule Goods" lines without an SRO
	schedule/serial number. FBR does not require one for Third Schedule goods (its
	SN008/SN027 samples send both fields blank, and production validation returns
	Valid). Remove that sale type from kodlyft's list in place (the list object is
	shared with di.events.sales_invoice). Safe to call repeatedly."""
	try:
		from di import constants
	except ImportError:
		return
	lst = getattr(constants, "SRO_REQUIRED_SALE_TYPES", None)
	if isinstance(lst, list):
		while THIRD_SCHEDULE in lst:
			lst.remove(THIRD_SCHEDULE)


def format_rate(percentage, sale_type) -> str:
	"""FBR rate text: 18 -> "18%", 10 -> "10%", 12.5 -> "12.5%", exempt -> "Exempt"."""
	if sale_type == EXEMPT:
		return "Exempt"
	value = Decimal(str(percentage or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
	text = format(value, "f")
	if "." in text:
		text = text.rstrip("0").rstrip(".")
	return f"{text or '0'}%"


def fill_di_item_fields(doc, method=None):
	"""Copy HS code, HS UoM, sale type and SRO details from the Item to each line."""
	apply_patch()
	for line in doc.get("items") or []:
		if not line.get("item_code"):
			continue
		item = _item_di_fields(line.item_code)
		if not line.get("di_hs_code") and item.get("hs_code"):
			line.di_hs_code = item.hs_code
		if not line.get("di_hs_uom") and item.get("hs_uom"):
			line.di_hs_uom = item.hs_uom
		if not line.get("di_sale_type") and item.get("sale_type"):
			line.di_sale_type = item.sale_type
		if not line.get("di_schedule_no") and item.get("sro_schedule_no"):
			line.di_schedule_no = item.sro_schedule_no
		if not line.get("di_sro_serial_no") and item.get("sro_item_serial_no"):
			line.di_sro_serial_no = item.sro_item_serial_no


def _item_di_fields(item_code):
	fields = ["hs_code", "hs_uom", "sale_type", "sro_schedule_no", "sro_item_serial_no"]
	values = frappe.get_cached_value("Item", item_code, fields, as_dict=True)
	return frappe._dict(values or {})


def _line_taxes(doc):
	"""Return {item_row_name: {di_tax_type: {"percentage", "amount"}}}."""
	tax_type_by_row = {t.name: (t.get("di_tax_type") or "") for t in doc.get("taxes") or []}
	result = {}

	# During validate/submit ERPNext 16 keeps the fresh per-line tax breakup in the
	# in-memory list `_item_wise_tax_details` (objects pointing at the item and tax
	# rows) and empties `item_wise_tax_details` until the document is written. The
	# DI post runs in before_submit, i.e. before that write - so read the in-memory
	# list first, otherwise every line goes to FBR at 0% (error 0046 on submit).
	pending = doc.get("_item_wise_tax_details") or []
	if pending:
		for d in pending:
			tax = d.get("tax")
			item = d.get("item")
			if tax is None or item is None:
				continue
			tax_type = tax.get("di_tax_type") or ""
			if not tax_type:
				continue
			bucket = result.setdefault(item.get("name") or item.get("idx"), {})
			entry = bucket.setdefault(tax_type, {"percentage": 0.0, "amount": 0.0})
			if flt(d.get("rate")):
				entry["percentage"] = flt(d.get("rate"))
			entry["amount"] += flt(d.get("amount"))
		if result:
			return result

	details = doc.get("item_wise_tax_details") or []
	if details:
		for d in details:
			tax_type = tax_type_by_row.get(d.get("tax_row"), "")
			if not tax_type:
				continue
			bucket = result.setdefault(d.get("item_row"), {})
			entry = bucket.setdefault(tax_type, {"percentage": 0.0, "amount": 0.0})
			entry["percentage"] = flt(d.get("rate"))
			entry["amount"] += flt(d.get("amount"))
		return result

	# Older ERPNext: per-item JSON on each tax row, keyed by item code.
	from di.integrations import di_api

	by_code = di_api._get_taxes(doc.get("taxes") or [])
	for line in doc.get("items") or []:
		if line.item_code in by_code:
			result[line.name] = by_code[line.item_code]
	return result


def build_invoice_items(doc):
	"""SZPL version of di.integrations.di_api._build_invoice_items."""
	from di.integrations import di_api

	D = di_api._as_decimal
	money = di_api._round_currency
	line_taxes = _line_taxes(doc)
	conversion_rate = D(doc.get("conversion_rate") or 1)
	items = []

	for line in doc.get("items") or []:
		item = _item_di_fields(line.item_code) if line.get("item_code") else frappe._dict()
		hs_code = line.get("di_hs_code") or item.get("hs_code") or ""
		hs_uom = line.get("di_hs_uom") or item.get("hs_uom") or ""
		sale_type = line.get("di_sale_type") or item.get("sale_type") or ""
		schedule_no = line.get("di_schedule_no") or item.get("sro_schedule_no") or ""
		sro_serial = line.get("di_sro_serial_no") or item.get("sro_item_serial_no") or ""

		taxes = line_taxes.get(line.name) or line_taxes.get(line.get("idx")) or {}
		gst = taxes.get("Sales Tax", {"percentage": 0.0, "amount": 0.0})
		further = taxes.get("Further Tax", {"percentage": 0.0, "amount": 0.0})
		extra = taxes.get("Extra Tax", {"percentage": 0.0, "amount": 0.0})
		rate_pct = D(gst["percentage"])

		qty = abs(flt(line.get("qty")))
		value_excl_st = abs(D(line.get("base_net_amount") or line.get("net_amount") or 0))

		unit_list = _unit_list_price(line)
		list_value = unit_list * D(qty)
		discount = list_value - value_excl_st if list_value > value_excl_st else Decimal("0")

		retail_value = Decimal("0")
		if sale_type == THIRD_SCHEDULE:
			# Price list is exclusive of sales tax: retail price = price-list price.
			# Sales tax is charged on the retail price before discount.
			retail_total = list_value if list_value else value_excl_st
			retail_value = retail_total if RETAIL_PRICE_BASIS == "line" else (unit_list or retail_total)
			sales_tax = retail_total * rate_pct / Decimal("100")
		else:
			sales_tax = value_excl_st * rate_pct / Decimal("100")
			# SZPL: for goods other than Third Schedule the fixed / notified value or
			# retail price reported is the value excluding sales tax.
			retail_value = value_excl_st

		further_amt = abs(D(further["amount"]))
		extra_amt = abs(D(extra["amount"]))
		total_values = money(value_excl_st) + money(sales_tax) + money(further_amt) + money(extra_amt)

		description = di_api._safe_str(line.get("item_name", ""))
		if line.get("idx"):
			description = f"{description} (Row {line.idx})".strip()

		row = di_api.InvoiceItem(
			discount=money(discount),
			fedPayable=money(abs(D(line.get("di_fed_payable") or 0)) * conversion_rate),
			furtherTax=money(further_amt),
			hsCode=di_api._safe_str(hs_code),
			extraTax=money(extra_amt),
			productDescription=description,
			quantity=round(qty, 4),
			rate=format_rate(rate_pct, sale_type),
			salesTaxApplicable=money(sales_tax),
			salesTaxWithheldAtSource=0.0,
			sroItemSerialNo=di_api._safe_str(sro_serial),
			sroScheduleNo=di_api._safe_str(schedule_no),
			totalValues=round(total_values, 2),
			uoM=di_api._safe_str(hs_uom),
			valueSalesExcludingST=money(value_excl_st),
			saleType=sale_type,
			fixedNotifiedValueOrRetailPrice=money(retail_value),
		)
		payload_row = asdict(row)
		if sale_type in BLANK_EXTRA_TAX_SALE_TYPES and not extra_amt:
			payload_row["extraTax"] = ""
		items.append(payload_row)

	return items


def _unit_list_price(line):
	"""Price-list price of one unit, exclusive of sales tax (falls back to the rate)."""
	from di.integrations import di_api

	D = di_api._as_decimal
	return abs(D(line.get("base_price_list_rate") or line.get("base_rate") or 0))


# ---------------------------------------------------------------------------
# Third Schedule: sales tax in ERPNext's books on the retail price before discount
# ---------------------------------------------------------------------------
THIRD_SCHEDULE_ADJ_DESC = "Sales Tax on discount - 3rd Schedule retail price (STA s.3(2)(a))"


def third_schedule_sales_tax(doc, method=None):
	"""before_validate: add an 'Actual' sales tax row so that sales tax on Third
	Schedule lines = price-list (retail) price x qty x rate, not net amount x rate.

	ERPNext charges the 'On Net Total' sales tax row on the value after discount;
	the difference (discount x rate) is booked to the same Sales Tax account in a
	separate row. The row is recalculated on every save and removed when not needed.
	It has no di_tax_type, so the DI payload ignores it (szpl_di computes 3rd
	Schedule sales tax itself from the retail price).
	"""
	taxes = doc.get("taxes") or []
	keep = [t for t in taxes if (t.get("description") or "") != THIRD_SCHEDULE_ADJ_DESC]
	if len(keep) != len(taxes):
		doc.set("taxes", keep)
		for i, t in enumerate(doc.taxes, 1):
			t.idx = i

	st_row = next((t for t in doc.get("taxes") or [] if (t.get("di_tax_type") or "") == "Sales Tax"), None)
	if not st_row or not any((l.get("di_sale_type") or _item_di_fields(l.item_code).get("sale_type")) == THIRD_SCHEDULE
			for l in doc.get("items") or [] if l.get("item_code")):
		return

	doc.calculate_taxes_and_totals()

	import json

	line_tax = _line_taxes(doc)  # sales tax ERPNext has already put on each line
	extra = 0.0
	for line in doc.get("items") or []:
		if not line.get("item_code"):
			continue
		sale_type = line.get("di_sale_type") or _item_di_fields(line.item_code).get("sale_type")
		if sale_type != THIRD_SCHEDULE:
			continue
		rate = flt(st_row.rate)
		if line.get("item_tax_rate"):
			try:
				rates = json.loads(line.item_tax_rate) or {}
				if st_row.account_head in rates:
					rate = flt(rates[st_row.account_head])
			except ValueError:
				pass
		unit_list = flt(line.get("price_list_rate") or line.get("rate"))
		list_value = unit_list * flt(line.qty)
		target = list_value * rate / 100.0
		got = (line_tax.get(line.name) or line_tax.get(line.get("idx")) or {}).get("Sales Tax")
		if got is not None:
			# works whatever the discount is applied on (net or grand total)
			# signed: a sales return has negative qty, list value and tax
			g = abs(flt(got.get("amount")))
			extra += target - (g if target >= 0 else -g)
		else:
			extra += (list_value - flt(line.net_amount)) * rate / 100.0

	extra = flt(extra, 2)
	if not extra:
		return
	doc.append("taxes", {
		"charge_type": "Actual",
		"account_head": st_row.account_head,
		"cost_center": st_row.get("cost_center"),
		"description": THIRD_SCHEDULE_ADJ_DESC,
		"tax_amount": extra,
		"included_in_print_rate": 0,
		"di_tax_type": "",
	})


def build_di_payload(doc):
	"""kodlyft payload + SZPL: destination of supply per invoice (buyerProvince)."""
	from di.integrations import di_api

	payload = di_api._szpl_original_build_di_payload(doc)
	dest = doc.get("di_destination_province")
	if dest and isinstance(payload, dict):
		payload["buyerProvince"] = dest
	return payload
