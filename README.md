# szpl_di

Small add-on for the kodlyft **Digital Invoicing** app (`di`, v-1.4.0) used by
Solergy Zone (Private) Limited on ERPNext 16.

It corrects how invoice lines are sent to FBR (PRAL DI API v1.12):

1. **ERPNext 16 tax details** – reads per-line tax from the `item_wise_tax_details`
   table (ERPNext 16) instead of the old `item_wise_tax_detail` JSON field, so the
   sales-tax rate, sales tax and further tax are no longer sent as 0.
2. **HS code / UoM / sale type** – filled on every invoice line from the Item when
   blank (server side, so API-created invoices are covered too).
3. **3rd Schedule goods** – sends the printed retail price and works out sales tax
   on it (STA s.3(2)(a)); other sale types send retail price 0.
4. **Discount** – tax-inclusive price-list differences are no longer sent as a
   discount (the line value already reflects the selling price).
5. **Returns** – debit-note lines are sent with positive values.
6. **Rate text** – 10%, 20% and 100% were sent as "1%", "2%" and "1%" by kodlyft's
   formatter; fixed (0.1.1).
7. **SRO lookup** – `szpl_di.sro_lookup.sro_lookup(rate=10)` (System Manager, read only)
   returns the FBR schedules and serial numbers for a reduced/special rate, using
   PRAL's documented parameters (kodlyft's SRO schedule sync gets HTTP 400).

Settings in `szpl_di/fbr_lines.py`:
`RETAIL_PRICE_BASIS = "line"` sends retail price × quantity; switch to `"unit"`
if the FBR sandbox (scenario SN008) expects the unit price.

The kodlyft app is not modified; this app replaces two functions of
`di.integrations.di_api` at the start of every request and background job.

## 0.1.4 (16 Dec 2026)
- SZPL price lists are EXCLUSIVE of sales tax.
- 3rd Schedule goods: retail price = price-list price x qty; sales tax = retail price x rate,
  charged before any discount; valueSalesExcludingST = line value after discount;
  discount = price-list value - line value.
- New `before_validate` hook: adds an 'Actual' row on the Sales Tax account so ERPNext's
  books carry the same 3rd Schedule sales tax as reported to FBR.
