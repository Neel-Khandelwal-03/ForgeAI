# Groundability report

Coverage: **80%** of requirements are supported by the documents or tools.
Supported: 10 · Partially supported: 4 · Unsupported: 1


## Warnings
- PARTIAL: 'part catalogue lookup' - answers will be limited to what the documents state.
- Model verdict for 'part catalogue lookup' was overridden by a deterministic check.
- UNSUPPORTED: 'supplier details' - the agent will refuse this instead of guessing. The excerpts only list supplier IDs without any detailed supplier information such as names or contacts.
- PARTIAL: 'order total calculation' - answers will be limited to what the documents state.
- PARTIAL: 'The assistant must calculate order totals including unit price, quantity, and any applicable surcharges for urgent delivery.' - answers will be limited to what the documents state.
- PARTIAL: 'The assistant must outline urgent requisition procedures and associated costs.' - answers will be limited to what the documents state.

## Requirement checks
| Requirement | Kind | Status | Retrieval score | Evidence | Tool | Action | Rationale |
|---|---|---|---|---|---|---|---|
| part catalogue lookup | topic | **partially_supported** (downgraded by deterministic check) | 0.50 | spares_catalogue.csv ✓ | - | answer_with_caveat | The excerpts provide detailed catalogue entries enabling part lookup. [Downgraded: key term(s) lookup do not occur in any document.] |
| supplier details | topic | **unsupported** | 0.38 | spares_catalogue.csv; spares_catalogue.csv | - | refuse | The excerpts only list supplier IDs without any detailed supplier information such as names or contacts. |
| unit price | topic | **supported** | 0.82 | spares_catalogue.csv ✓ | - | answer | The excerpts list a 'unit_price_usd' column with specific price values, directly providing the unit price information. |
| stock quantity | topic | **supported** | 0.86 | spares_catalogue.csv ✓ | - | answer | The CSV excerpt provides explicit stock quantity information for parts. |
| lead time | topic | **supported** | 0.78 | spares_catalogue.csv ✓ | - | answer | The excerpts list lead_time_days for parts, providing the required lead time information. |
| warehouse location | topic | **supported** | 0.66 | procurement_policy.pdf ✓ | - | answer | The excerpt explicitly lists the warehouse locations, fulfilling the requirement. |
| order total calculation | topic | **partially_supported** | 0.57 | procurement_policy.pdf ✓ | - | answer_with_caveat | The excerpts provide approval thresholds and unit prices, allowing total calculation, but no explicit method or formula for computing order totals. |
| approval limits | topic | **supported** | 0.89 | procurement_policy.pdf ✓ | - | answer | The excerpt directly lists the approval limits for purchase orders. |
| OEM vs non‑OEM parts | topic | **supported** | 0.92 | procurement_policy.pdf ✓ | - | answer | The excerpts define when OEM and non‑OEM parts may be used, providing the needed distinction. |
| urgent requisition rules | topic | **supported** | 0.72 | procurement_policy.pdf ✓ | - | answer | The excerpt provides the specific rules for approving urgent requisitions. |
| supplier performance review | topic | **supported** | 0.93 | supplier_directory.pdf ✓ | - | answer | The excerpt provides the needed details about how and when supplier performance is reviewed. |
| The assistant must identify the supplier from the supplier directory and provide payment and delivery terms. | functional | **supported** | 0.45 | supplier_directory.pdf ✓ | - | answer | The excerpt provides both the supplier identification and its payment and delivery terms. |
| The assistant must calculate order totals including unit price, quantity, and any applicable surcharges for urgent delivery. | functional | **partially_supported** | 0.43 | procurement_policy.pdf ✓ | - | answer_with_caveat | The excerpts mention urgent delivery surcharges but do not provide details on unit price or quantity calculations needed for total order totals. |
| The assistant must explain approval limits based on total order value. | functional | **supported** | 0.60 | procurement_policy.pdf ✓ | - | answer | The excerpt lists the approval limits for each order value range, directly fulfilling the requirement. |
| The assistant must outline urgent requisition procedures and associated costs. | functional | **partially_supported** | 0.48 | procurement_policy.pdf ✓ | - | answer_with_caveat | The excerpt describes the urgent requisition approval steps and mentions surcharges, but does not provide detailed cost amounts. |

Legend: ✓ = the quoted evidence was found verbatim (or near-verbatim) in the source text.
