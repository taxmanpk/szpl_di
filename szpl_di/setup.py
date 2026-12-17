"""Custom fields added by szpl_di (run after every migrate; idempotent)."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def after_migrate():
	create_custom_fields(
		{
			"Sales Invoice": [
				dict(
					fieldname="di_destination_province",
					label="Destination Province (FBR)",
					fieldtype="Link",
					options="Province",
					insert_after="di_scenario_id",
					description="Destination of supply reported to FBR. Blank = customer's province.",
					allow_on_submit=0,
				)
			]
		},
		update=True,
	)
