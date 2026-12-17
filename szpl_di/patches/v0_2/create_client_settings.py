"""0.2.0: create a DI Client Settings record for each existing company.

Tax logic keeps the 0.1.x (SZPL) behaviour. The Excel-upload defaults are filled
only where the item tax templates / item groups that 0.1.x used by name exist on
this site, so nothing changes for SZPL and other sites start blank."""

import frappe

OLD_ITEM_TAX = {
	"item_tax_third_schedule": "3rd Schedule - ST 18%, No Further Tax - {abbr}",
	"item_tax_standard": "Sales Tax 18% - {abbr}",
	"item_tax_reduced": "Sales Tax 10% (Eighth Schedule) - {abbr}",
}
OLD_ITEM_GROUP = {
	"item_group_third_schedule": "Lead-Acid Batteries",
	"item_group_reduced": "Solar Panels",
}


def execute():
	frappe.reload_doc("szpl_di", "doctype", "di_client_settings")
	for company, abbr in frappe.get_all("Company", fields=["name", "abbr"], as_list=True):
		if frappe.db.exists("DI Client Settings", {"company": company}):
			continue
		doc = frappe.new_doc("DI Client Settings")
		doc.company = company
		for field, pattern in OLD_ITEM_TAX.items():
			name = pattern.format(abbr=abbr)
			if frappe.db.exists("Item Tax Template", name):
				doc.set(field, name)
		for field, name in OLD_ITEM_GROUP.items():
			if frappe.db.exists("Item Group", name):
				doc.set(field, name)
		doc.insert(ignore_permissions=True)
