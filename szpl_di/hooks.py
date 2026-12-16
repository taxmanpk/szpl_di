app_name = "szpl_di"
app_title = "SZPL DI"
app_publisher = "ARCO"
app_description = "SZPL add-on for kodlyft DI: ERPNext 16 tax details, 3rd Schedule retail price, HS UoM"
app_email = "arcocmas@gmail.com"
app_license = "mit"

required_apps = ["erpnext", "di"]

# Replace two functions of di.integrations.di_api in every web request and
# background job (idempotent; see szpl_di/fbr_lines.py).
before_request = ["szpl_di.fbr_lines.apply_patch"]
before_job = ["szpl_di.fbr_lines.apply_patch"]

doc_events = {
	"Sales Invoice": {
		"before_validate": "szpl_di.fbr_lines.third_schedule_sales_tax",
		"validate": "szpl_di.fbr_lines.fill_di_item_fields",
	},
}
