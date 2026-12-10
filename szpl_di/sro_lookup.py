"""Read-only lookup of FBR SRO schedules and serial numbers.

FBR needs `sroScheduleNo` and `sroItemSerialNo` on every line whose rate is not
the standard 18% (error 0077). The chain in the PRAL DI reference API is:

    sale type + rate  ->  SaleTypeToRate (v2)  ->  rate id
    rate id           ->  SroSchedule (v1)     ->  schedule (srO_ID, srO_DESC)
    schedule id       ->  SROItem (v2)         ->  serial numbers (srO_ITEM_DESC)

kodlyft DI's `sync_sro_schedules` sends `rateId` / `originationSupplier`, which
FBR rejects with HTTP 400; the documented names are `rate_id`, `date`
(DD-Mon-YYYY) and `origination_supplier_csv`. This module only reads from FBR
and changes nothing in ERPNext.

Use (System Manager), e.g. from the browser console:
    frappe.call("szpl_di.sro_lookup.sro_lookup", {rate: 10})
"""

import frappe
from frappe.utils import flt, getdate, nowdate


@frappe.whitelist()
def sro_lookup(rate, sale_type="Goods at Reduced Rate", province=None, date=None, company=None, search=None):
	"""Return the FBR schedules and serial numbers valid for a sale type and rate."""
	frappe.only_for("System Manager")

	from di.constants import REF_BASE_V1, REF_BASE_V2
	from di.integrations.reference_api import _get_token, _make_get_request

	company = company or frappe.defaults.get_global_default("company")
	token = _get_token(company)
	on_date = getdate(date or nowdate())
	dmy = on_date.strftime("%d-%b-%Y")

	province = province or frappe.db.get_value("DI Settings", company, "province")
	origin = frappe.db.get_value("Province", province, "province_code")
	trans_type_id = frappe.db.get_value("Sale Type", sale_type, "transaction_type_id")
	if not (origin and trans_type_id):
		frappe.throw(f"Province code or sale type id missing (province={province}, sale type={sale_type})")

	rates = _make_get_request(
		f"{REF_BASE_V2}/SaleTypeToRate",
		token,
		"sale type rates",
		params={"date": dmy, "transTypeId": trans_type_id, "originationSupplier": origin},
	) or []
	wanted = flt(rate)
	rate_ids = [r.get("ratE_ID") for r in rates if abs(flt(r.get("ratE_VALUE")) - wanted) < 0.0001]

	needle = (search or "").strip().lower()
	result = []
	for rate_id in rate_ids:
		schedules = _make_get_request(
			f"{REF_BASE_V1}/SroSchedule",
			token,
			"SRO schedules",
			params={"rate_id": rate_id, "date": dmy, "origination_supplier_csv": origin},
		) or []
		for schedule in schedules:
			sro_id = schedule.get("srO_ID")
			items = _make_get_request(
				f"{REF_BASE_V2}/SROItem",
				token,
				"SRO items",
				params={"date": on_date.isoformat(), "sro_id": sro_id},
			) or []
			serials = [i.get("srO_ITEM_DESC") for i in items]
			if needle:
				serials = [s for s in serials if needle in (s or "").lower()]
			result.append(
				{
					"rate_id": rate_id,
					"sro_id": sro_id,
					"schedule": schedule.get("srO_DESC"),
					"serials": serials,
				}
			)

	return {
		"sale_type": sale_type,
		"rate": wanted,
		"province": province,
		"date": dmy,
		"rate_ids": rate_ids,
		"schedules": result,
	}
