import sys

import pytest

from szpl_di import fbr_lines
from szpl_di.client_settings import BASIS_UNIT, OTHER_RETAIL_ZERO, get_settings

D = dict


def _line(**kw):
	from frappe import _dict

	base = dict(name="row1", idx=1, item_code="BAT", item_name="Battery", qty=2,
		base_price_list_rate=16450, base_net_amount=29975)
	base.update(kw)
	return _dict(base)


def _doc(lines, rate=18, sale_type="3rd Schedule Goods", company="SZPL"):
	from frappe import _dict

	for l in lines:
		l.setdefault("di_sale_type", sale_type)
		l.setdefault("di_hs_code", "8507.1010")
		l.setdefault("di_hs_uom", "Numbers, pieces, units")
	tax = _dict(name="tax1", di_tax_type="Sales Tax")
	details = [_dict(item_row=l.name, tax_row="tax1", rate=rate, amount=0) for l in lines]
	return _dict(company=company, items=lines, taxes=[tax], item_wise_tax_details=details, conversion_rate=1)


def test_format_rate_whole_numbers():
	assert fbr_lines.format_rate(10, "Goods at Reduced Rate") == "10%"
	assert fbr_lines.format_rate(18, "x") == "18%"
	assert fbr_lines.format_rate(12.5, "x") == "12.5%"
	assert fbr_lines.format_rate(100, "x") == "100%"
	assert fbr_lines.format_rate(0, "Exempt goods") == "Exempt"


def test_defaults_reproduce_szpl_third_schedule():
	# 2 x 16,450 list (tax exclusive), sold for 29,975 after discount
	row = fbr_lines.build_invoice_items(_doc([_line()]))[0]
	assert row["fixedNotifiedValueOrRetailPrice"] == 32900.0
	assert row["valueSalesExcludingST"] == 29975.0
	assert row["salesTaxApplicable"] == 5922.0  # 32,900 x 18%
	assert row["discount"] == 2925.0
	assert row["rate"] == "18%"


def test_tax_inclusive_price_list(fake_frappe):
	fake_frappe.db.settings["RET"] = {"price_list_tax_inclusive": 1}
	# printed retail price 1,180 incl. 18% -> 1,000 excl.; sold at list
	line = _line(qty=1, base_price_list_rate=1180, base_net_amount=1000)
	row = fbr_lines.build_invoice_items(_doc([line], company="RET"))[0]
	assert row["fixedNotifiedValueOrRetailPrice"] == 1000.0
	assert row["salesTaxApplicable"] == 180.0
	assert row["discount"] == 0.0


def test_unit_retail_basis(fake_frappe):
	fake_frappe.db.settings["U"] = {"retail_price_basis": BASIS_UNIT}
	row = fbr_lines.build_invoice_items(_doc([_line()], company="U"))[0]
	assert row["fixedNotifiedValueOrRetailPrice"] == 16450.0
	assert row["salesTaxApplicable"] == 5922.0  # tax still on the line total


def test_other_goods_retail_value_setting(fake_frappe):
	line = _line(qty=1, base_price_list_rate=1000, base_net_amount=1000)
	std = "Goods at standard rate (default)"
	assert fbr_lines.build_invoice_items(_doc([line], sale_type=std))[0]["fixedNotifiedValueOrRetailPrice"] == 1000.0
	fake_frappe.db.settings["Z"] = {"other_goods_retail_value": OTHER_RETAIL_ZERO}
	line = _line(qty=1, base_price_list_rate=1000, base_net_amount=1000)
	assert fbr_lines.build_invoice_items(_doc([line], sale_type=std, company="Z"))[0]["fixedNotifiedValueOrRetailPrice"] == 0.0


def test_returns_are_positive():
	line = _line(qty=-1, base_price_list_rate=1000, base_net_amount=-1000)
	row = fbr_lines.build_invoice_items(_doc([line], sale_type="Goods at standard rate (default)"))[0]
	assert row["quantity"] == 1
	assert row["valueSalesExcludingST"] == 1000.0
	assert row["salesTaxApplicable"] == 180.0


def test_reduced_rate_blank_extra_tax():
	line = _line(qty=1, base_price_list_rate=1000, base_net_amount=1000)
	row = fbr_lines.build_invoice_items(_doc([line], rate=10, sale_type="Goods at Reduced Rate"))[0]
	assert row["extraTax"] == ""
	assert row["rate"] == "10%"


def test_settings_are_per_company(fake_frappe):
	fake_frappe.db.settings["A"] = {"price_list_tax_inclusive": 1}
	assert get_settings("A").price_list_tax_inclusive == 1
	assert get_settings("B").price_list_tax_inclusive == 0


def test_patch_applies_and_relaxes_sro():
	fbr_lines.apply_patch()
	api = sys.modules["di.integrations.di_api"]
	assert api._build_invoice_items is fbr_lines.build_invoice_items
	assert fbr_lines.patch_problem() == ""
	assert "3rd Schedule Goods" not in sys.modules["di.constants"].SRO_REQUIRED_SALE_TYPES


def test_missing_kodlyft_function_blocks_submit(fake_frappe):
	del sys.modules["di.integrations.di_api"]._format_rate
	fbr_lines.apply_patch()
	assert "_format_rate" in fbr_lines.patch_problem()
	from frappe import _dict

	doc = _dict(docstatus=1, _action="submit", items=[])
	with pytest.raises(fake_frappe.ValidationError):
		fbr_lines.fill_di_item_fields(doc)
	# a draft save is still allowed
	fbr_lines.fill_di_item_fields(_dict(docstatus=0, items=[]))


def test_untested_version_logs_once(fake_frappe, monkeypatch):
	monkeypatch.setattr(fbr_lines, "di_version", lambda: "1.5.0")
	fbr_lines.apply_patch()
	assert fbr_lines.patch_problem() == ""
	assert len(fake_frappe.errors) == 1


def test_books_adjustment_exclusive_price_used():
	assert fbr_lines.exclusive_unit_price(1180, 18, get_settings("none")) == 1180
	from frappe import _dict

	assert round(fbr_lines.exclusive_unit_price(1180, 18, _dict(price_list_tax_inclusive=1)), 2) == 1000.0


def test_kodlyft_handlers_skip_pos_invoices(fake_frappe):
	import types

	from frappe import _dict

	calls = []
	mod = types.ModuleType("di.events.sales_invoice")
	mod.before_submit = lambda doc, method=None: calls.append(("before_submit", doc.name))
	mod.validate = lambda doc, method=None: calls.append(("validate", doc.name))
	sys.modules["di.events"] = types.ModuleType("di.events")
	sys.modules["di.events.sales_invoice"] = mod
	fake_frappe.get_hooks = lambda key: {
		"Sales Invoice": {
			"before_submit": ["di.events.sales_invoice.before_submit", "szpl_di.duplicate_guard.validate_before_submit"],
			"validate": "di.events.sales_invoice.validate",
		}
	}
	fbr_lines.apply_patch()
	fbr_lines.apply_patch()  # idempotent: wrapped once
	assert mod.before_submit.__wrapped__.__name__ == "<lambda>"
	assert not hasattr(mod.before_submit.__wrapped__, "__wrapped__")

	class Doc(_dict):
		doctype = "Sales Invoice"

	mod.before_submit(Doc(name="POS-1", is_pos=1))
	mod.validate(Doc(name="POS-1", is_pos=1))
	assert calls == []
	mod.before_submit(Doc(name="SINV-1", is_pos=0))
	mod.validate(Doc(name="SINV-1"))
	assert calls == [("before_submit", "SINV-1"), ("validate", "SINV-1")]
	assert fbr_lines.pos_guard_status() == {
		"di.events.sales_invoice.before_submit": True,
		"di.events.sales_invoice.validate": True,
	}
