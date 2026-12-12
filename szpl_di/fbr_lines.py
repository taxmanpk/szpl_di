"""SZPL corrections to the invoice lines that kodlyft DI sends to FBR.

kodlyft DI v-1.4.0 builds each line from `item_wise_tax_detail`, a JSON field that
ERPNext 16 no longer fills (it keeps per-line tax in the `item_wise_tax_details`
child table). Every line then went to FBR with rate 0%. This module replaces
`di.integrations.di_api._build_invoice_items` with a version that:

* reads ERPNext 16's `item_wise_tax_details` (falls back to the old JSON field);
* takes HS code, HS UoM and sale type from the Item when the invoice line has none;
* for "3rd Schedule Goods" sends the retail price EXCLUDING sales tax (printed price
  / (1 + rate)) and sales tax = retail price x rate (STA s.3(2)(a) with s.2(27));
  FBR rejects a tax-inclusive retail price with error 0102; other sale types send 0;
* sends no discount for tax-inclusive price-list differences;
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
	if getattr(di_api, _PATCHED_FLAG, False):
		return
	di_api._szpl_original_build_invoice_items = di_api._build_invoice_items
	di_api._build_invoice_items = build_invoice_items
	di_api._szpl_original_format_rate = di_api._format_rate
	di_api._format_rate = format_rate
	setattr(di_api, _PATCHED_FLAG, True)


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

		taxes = line_taxes.get(line.name, {})
		gst = taxes.get("Sales Tax", {"percentage": 0.0, "amount": 0.0})
		further = taxes.get("Further Tax", {"percentage": 0.0, "amount": 0.0})
		extra = taxes.get("Extra Tax", {"percentage": 0.0, "amount": 0.0})
		rate_pct = D(gst["percentage"])

		qty = abs(flt(line.get("qty")))
		value_excl_st = abs(D(line.get("base_net_amount") or line.get("net_amount") or 0))

		retail_value = Decimal("0")
		if sale_type == THIRD_SCHEDULE:
			# The printed price includes sales tax. FBR's "retail price" is the price
			# excluding sales tax (STA s.2(27)); it checks salesTax = retail price x rate.
			printed_unit = abs(D(line.get("base_price_list_rate") or line.get("base_rate") or 0))
			divisor = (Decimal("100") + rate_pct) / Decimal("100")
			unit_retail = printed_unit / divisor
			retail_total = unit_retail * D(qty)
			retail_value = retail_total if RETAIL_PRICE_BASIS == "line" else unit_retail
			sales_tax = retail_total * rate_pct / Decimal("100")
		else:
			sales_tax = value_excl_st * rate_pct / Decimal("100")

		further_amt = abs(D(further["amount"]))
		extra_amt = abs(D(extra["amount"]))
		total_values = money(value_excl_st) + money(sales_tax) + money(further_amt) + money(extra_amt)

		description = di_api._safe_str(line.get("item_name", ""))
		if line.get("idx"):
			description = f"{description} (Row {line.idx})".strip()

		row = di_api.InvoiceItem(
			discount=0.0,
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
