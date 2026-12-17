"""szpl_di corrections to the invoice lines that kodlyft DI sends to FBR.

kodlyft DI v-1.4.0 builds each line from `item_wise_tax_detail`, a JSON field that
ERPNext 16 no longer fills (it keeps per-line tax in the `item_wise_tax_details`
child table). Every line then went to FBR with rate 0%. This module replaces
`di.integrations.di_api._build_invoice_items` with a version that:

* reads ERPNext 16's `item_wise_tax_details` (falls back to the old JSON field);
* takes HS code, HS UoM and sale type from the Item when the invoice line has none;
* for "3rd Schedule Goods" sends the retail price = price-list price x quantity
  (tax taken out first when the company's price lists include sales tax) and
  sales tax = retail price x rate, i.e. sales tax is charged on the retail price
  before any discount (STA s.3(2)(a)); valueSalesExcludingST is the line value
  after discount; other sale types send fixedNotifiedValueOrRetailPrice =
  valueSalesExcludingST or 0, per company setting;
* sends discount = price-list value - line value (after discount), never negative;
* sends positive values on returns (debit notes);
* formats the rate correctly: kodlyft's `_format_rate` strips trailing zeros
  from whole numbers, so 10% went out as "1%", 20% as "2%" and 100% as "1%";
* sends `extraTax` as "" (not 0) on reduced-rate lines: FBR rejects even a numeric
  zero there with error 0091 ("Extra tax provided where sale is of reduced rate goods").

Company-specific choices come from "DI Client Settings" (szpl_di.client_settings).

The kodlyft functions are replaced at runtime, so a kodlyft update that renames
them would silently send kodlyft's own (wrong) values. apply_patch() therefore
checks that every function it relies on exists; if not, submitting a Sales
Invoice is BLOCKED (nothing is posted to FBR) until szpl_di is updated.
"""

from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import flt

from szpl_di.client_settings import BASIS_LINE, OTHER_RETAIL_ZERO, get_settings

THIRD_SCHEDULE = "3rd Schedule Goods"
EXEMPT = "Exempt goods"
REDUCED_RATE = "Goods at Reduced Rate"
# Sale types where FBR wants extraTax blank ("") instead of 0 when there is none.
BLANK_EXTRA_TAX_SALE_TYPES = {REDUCED_RATE}

_PATCHED_FLAG = "_szpl_di_patched"

# kodlyft DI versions this add-on was checked against. Another version still gets
# the patch (if the functions below exist) but logs a warning once per process.
TESTED_DI_VERSIONS = {"1.4.0"}
# Everything szpl_di uses from di.integrations.di_api.
REQUIRED_DI_API = (
	"_build_invoice_items",
	"_format_rate",
	"build_di_payload",
	"InvoiceItem",
	"_as_decimal",
	"_round_currency",
	"_safe_str",
	"_get_taxes",
)

# None = kodlyft not installed; "" = patched; otherwise the reason it was not.
_patch_problem = None
_version_warned = False


def di_version():
	"""Installed kodlyft DI version, or '' if it cannot be read."""
	try:
		from importlib.metadata import version

		return version("di")
	except Exception:
		pass
	try:
		import di

		return str(getattr(di, "__version__", "") or "")
	except Exception:
		return ""


def apply_patch(*args, **kwargs):
	"""Install the szpl_di line builder into kodlyft DI (safe to call repeatedly)."""
	global _patch_problem, _version_warned
	try:
		from di.integrations import di_api
	except ImportError:
		_patch_problem = None
		return
	_relax_sro_requirement()
	_guard_di_handlers()
	if getattr(di_api, _PATCHED_FLAG, False):
		_patch_problem = ""
		return

	missing = [name for name in REQUIRED_DI_API if not hasattr(di_api, name)]
	if missing:
		_patch_problem = _(
			"kodlyft DI {0} does not have {1}; szpl_di cannot correct the FBR lines."
		).format(di_version() or "?", ", ".join(missing))
		return

	version = di_version().lstrip("v-")
	if version and version not in TESTED_DI_VERSIONS and not _version_warned:
		_version_warned = True
		try:
			frappe.log_error(
				title="szpl_di: untested kodlyft DI version",
				message=f"kodlyft DI {version} is installed; szpl_di was tested with "
				f"{', '.join(sorted(TESTED_DI_VERSIONS))}. Check a sandbox invoice before production use.",
			)
		except Exception:
			pass

	di_api._szpl_original_build_invoice_items = di_api._build_invoice_items
	di_api._build_invoice_items = build_invoice_items
	di_api._szpl_original_format_rate = di_api._format_rate
	di_api._format_rate = format_rate
	di_api._szpl_original_build_di_payload = di_api.build_di_payload
	di_api.build_di_payload = build_di_payload
	setattr(di_api, _PATCHED_FLAG, True)
	_patch_problem = ""


def patch_problem():
	"""Why the patch is not active ('' if it is, None if kodlyft is not installed)."""
	return _patch_problem


def _is_pos_invoice(doc):
	return getattr(doc, "doctype", None) == "Sales Invoice" and bool(doc.get("is_pos"))


def _skip_pos(fn):
	"""Wrap a kodlyft doc-event handler so it does nothing for POS invoices."""

	def wrapper(doc, *args, **kwargs):
		if _is_pos_invoice(doc):
			return None
		return fn(doc, *args, **kwargs)

	wrapper._szpl_skips_pos = True
	wrapper.__name__ = getattr(fn, "__name__", "wrapper")
	wrapper.__wrapped__ = fn
	return wrapper


def _di_handlers():
	"""(module_path, function_name) of every kodlyft ("di.*") Sales Invoice doc-event handler."""
	hooks = frappe.get_hooks("doc_events") or {}
	found = []
	for key in ("Sales Invoice", "*"):
		for handlers in (hooks.get(key) or {}).values():
			for path in handlers if isinstance(handlers, (list, tuple)) else [handlers]:
				if isinstance(path, str) and path.startswith("di."):
					module_name, _sep, func_name = path.rpartition(".")
					found.append((module_name, func_name))
	return found


def _guard_di_handlers():
	"""POS invoices are reported through FBR POS (fbr_pos), never through DI.

	kodlyft DI posts from its own Sales Invoice doc-event handlers. Frappe looks
	those up by dotted path at call time, so replacing the module attribute makes
	every kodlyft handler skip POS invoices (validate, before_submit, on_submit...).
	Idempotent."""
	import importlib

	for module_name, func_name in _di_handlers():
		try:
			module = importlib.import_module(module_name)
		except ImportError:
			continue
		fn = getattr(module, func_name, None)
		if callable(fn) and not getattr(fn, "_szpl_skips_pos", False):
			setattr(module, func_name, _skip_pos(fn))


def pos_guard_status():
	"""Which kodlyft handlers skip POS invoices. Run:
	bench --site SITE execute szpl_di.fbr_lines.pos_guard_status"""
	import importlib

	apply_patch()
	result = {}
	for module_name, func_name in _di_handlers():
		fn = getattr(importlib.import_module(module_name), func_name, None)
		result[f"{module_name}.{func_name}"] = bool(getattr(fn, "_szpl_skips_pos", False))
	print(result)
	return result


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
	"""Copy HS code, HS UoM, sale type and SRO details from the Item to each line.
	On submit, block the invoice if the kodlyft patch could not be applied."""
	apply_patch()
	if _patch_problem and doc.get("docstatus") == 1 and doc.get("_action") == "submit":
		frappe.throw(
			_patch_problem + " " + _("The invoice was NOT posted to FBR. Ask your adviser to update szpl_di."),
			title=_("FBR posting blocked"),
		)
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
	"""szpl_di version of di.integrations.di_api._build_invoice_items."""
	from di.integrations import di_api

	D = di_api._as_decimal
	money = di_api._round_currency
	settings = get_settings(doc.get("company"))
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

		unit_list = _unit_list_price(line, rate_pct, settings)
		list_value = unit_list * D(qty)
		discount = list_value - value_excl_st if list_value > value_excl_st else Decimal("0")

		retail_value = Decimal("0")
		if sale_type == THIRD_SCHEDULE:
			# Retail price (exclusive of sales tax) = price-list price.
			# Sales tax is charged on the retail price before discount.
			retail_total = list_value if list_value else value_excl_st
			if settings.retail_price_basis == BASIS_LINE:
				retail_value = retail_total
			else:
				retail_value = unit_list or (retail_total / D(qty) if qty else retail_total)
			sales_tax = retail_total * rate_pct / Decimal("100")
		else:
			sales_tax = value_excl_st * rate_pct / Decimal("100")
			# Goods other than Third Schedule: per company setting, the value
			# excluding sales tax (SZPL practice) or 0.
			retail_value = Decimal("0") if settings.other_goods_retail_value == OTHER_RETAIL_ZERO else value_excl_st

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


def _unit_list_price(line, rate_pct=0, settings=None):
	"""Price-list price of one unit, EXCLUSIVE of sales tax (falls back to the rate).

	When the company's price lists include sales tax the tax is taken out:
	price x 100 / (100 + rate)."""
	from di.integrations import di_api

	D = di_api._as_decimal
	price = abs(D(line.get("base_price_list_rate") or line.get("base_rate") or 0))
	if settings and settings.get("price_list_tax_inclusive") and rate_pct:
		price = price * Decimal("100") / (Decimal("100") + D(rate_pct))
	return price


def exclusive_unit_price(price, rate, settings):
	"""Float version of _unit_list_price for the books adjustment."""
	price = flt(price)
	if settings and settings.get("price_list_tax_inclusive") and flt(rate):
		price = price * 100.0 / (100.0 + flt(rate))
	return price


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
	if doc.get("is_pos"):
		return  # POS sales are reported through FBR POS (fbr_pos), not DI; leave the totals alone
	settings = get_settings(doc.get("company"))
	taxes = doc.get("taxes") or []
	keep = [t for t in taxes if (t.get("description") or "") != THIRD_SCHEDULE_ADJ_DESC]
	if len(keep) != len(taxes):
		doc.set("taxes", keep)
		for i, t in enumerate(doc.taxes, 1):
			t.idx = i

	if not settings.third_schedule_books_adjustment:
		return

	st_row = next((t for t in doc.get("taxes") or [] if (t.get("di_tax_type") or "") == "Sales Tax"), None)
	if not st_row or not any((l.get("di_sale_type") or _item_di_fields(l.item_code).get("sale_type")) == THIRD_SCHEDULE
			for l in doc.get("items") or [] if l.get("item_code")):
		return

	doc.calculate_taxes_and_totals()

	import json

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
		unit_list = exclusive_unit_price(line.get("price_list_rate") or line.get("rate"), rate, settings)
		list_value = unit_list * flt(line.qty)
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
	"""kodlyft payload + szpl_di: destination of supply per invoice (buyerProvince)."""
	from di.integrations import di_api

	payload = di_api._szpl_original_build_di_payload(doc)
	dest = doc.get("di_destination_province")
	if dest and isinstance(payload, dict):
		payload["buyerProvince"] = dest
	return payload
