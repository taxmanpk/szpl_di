"""Run szpl_di's pure logic without a Frappe bench.

Minimal stand-ins for `frappe` and kodlyft's `di.integrations.di_api` are put in
sys.modules before szpl_di is imported. Run with:  python -m pytest tests
"""

import sys
import types
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class _Dict(dict):
	def __getattr__(self, key):
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


def _flt(value, precision=None):
	try:
		number = float(value or 0)
	except (TypeError, ValueError):
		number = 0.0
	return round(number, precision) if precision is not None else number


class FakeDB:
	def __init__(self):
		self.settings = {}  # company -> dict
		self.items = {}  # item_code -> dict

	def table_exists(self, name):
		return True

	def get_value(self, doctype, filters, fields, as_dict=False):
		if doctype == "DI Client Settings":
			row = self.settings.get(filters.get("company"))
			return _Dict({f: row.get(f) for f in fields}) if row else None
		return None

	def get_single_value(self, *args):
		return None


frappe = types.ModuleType("frappe")
frappe._dict = _Dict
frappe._ = lambda text: text
frappe.local = types.SimpleNamespace()
frappe.db = FakeDB()
frappe.defaults = types.SimpleNamespace(get_user_default=lambda key: None)
frappe.errors = []
frappe.get_hooks = lambda key=None: {}


class ValidationError(Exception):
	pass


def _throw(msg, *args, **kwargs):
	raise ValidationError(msg)


frappe.throw = _throw
frappe.ValidationError = ValidationError
frappe.log_error = lambda **kwargs: frappe.errors.append(kwargs)
frappe.get_cached_value = lambda doctype, name, fields, as_dict=False: _Dict(
	{f: frappe.db.items.get(name, {}).get(f) for f in fields}
)
frappe_utils = types.ModuleType("frappe.utils")
frappe_utils.flt = _flt
frappe_utils.cint = lambda v: int(_flt(v))
frappe_utils.getdate = lambda v: v
frappe.utils = frappe_utils
sys.modules["frappe"] = frappe
sys.modules["frappe.utils"] = frappe_utils


@dataclass
class InvoiceItem:
	discount: float
	fedPayable: float
	furtherTax: float
	hsCode: str
	extraTax: float
	productDescription: str
	quantity: float
	rate: str
	salesTaxApplicable: float
	salesTaxWithheldAtSource: float
	sroItemSerialNo: str
	sroScheduleNo: str
	totalValues: float
	uoM: str
	valueSalesExcludingST: float
	saleType: str
	fixedNotifiedValueOrRetailPrice: float


def make_di_api():
	api = types.ModuleType("di.integrations.di_api")
	api.InvoiceItem = InvoiceItem
	api._as_decimal = lambda v: Decimal(str(v or 0))
	api._round_currency = lambda v: float(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
	api._safe_str = lambda v: str(v or "")
	api._get_taxes = lambda taxes: {}
	api._build_invoice_items = lambda doc: "kodlyft-items"
	api._format_rate = lambda p, s: "kodlyft-rate"
	api.build_di_payload = lambda doc: {"buyerProvince": "PUNJAB"}
	return api


def install_di(api):
	di = types.ModuleType("di")
	di.__version__ = "1.4.0"
	integrations = types.ModuleType("di.integrations")
	integrations.di_api = api
	di.integrations = integrations
	constants = types.ModuleType("di.constants")
	constants.SRO_REQUIRED_SALE_TYPES = ["3rd Schedule Goods", "Goods at Reduced Rate"]
	di.constants = constants
	sys.modules.update(
		{"di": di, "di.integrations": integrations, "di.integrations.di_api": api, "di.constants": constants}
	)


@pytest.fixture(autouse=True)
def fresh_state():
	install_di(make_di_api())
	frappe.db.settings.clear()
	frappe.db.items.clear()
	frappe.errors.clear()
	frappe.local = types.SimpleNamespace()
	import szpl_di.fbr_lines as fl

	fl._patch_problem = None
	fl._version_warned = False
	yield


@pytest.fixture
def fake_frappe():
	return frappe
