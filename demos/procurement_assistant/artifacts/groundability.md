# Groundability report

Coverage: **82%** of requirements are supported by the documents or tools.
Supported: 11 · Partially supported: 1 · Unsupported: 2


## Warnings
- UNSUPPORTED: 'supplier details' - the agent will refuse this instead of guessing. The excerpts only list supplier IDs without any detailed supplier information such as names or contacts.
- PARTIAL: 'order total calculation' - answers will be limited to what the documents state.
- UNSUPPORTED: 'The assistant must calculate total cost for a specified quantity, respecting minimum order quantity.' - the agent will refuse this instead of guessing. The catalogue provides unit price and minimum order quantity, enabling cost calculation while respecting MOQ. [Downgraded: no verifiable quote and only 33% of the topic's terms occur in the best passages.]
- Model verdict for 'The assistant must calculate total cost for a specified quantity, respecting minimum order quantity.' was overridden by a deterministic check.

## Requirement checks
| Requirement | Kind | Status | Retrieval score | Evidence | Tool | Action | Rationale |
|---|---|---|---|---|---|---|---|
| part catalogue lookup | topic | **supported** | 0.50 | spares_catalogue.csv ✓ | - | answer | The excerpts provide a detailed parts catalogue with part numbers and attributes, enabling lookup of parts. |
| supplier details | topic | **unsupported** | 0.38 | spares_catalogue.csv; spares_catalogue.csv | - | refuse | The excerpts only list supplier IDs without any detailed supplier information such as names or contacts. |
| unit price | topic | **supported** | 0.82 | spares_catalogue.csv ✓ | - | answer | The excerpts list unit_price_usd values for parts, providing the required unit price information. |
| stock quantity | topic | **supported** | 0.86 | spares_catalogue.csv ✓ | - | answer | The CSV excerpt provides the actual stock quantity for parts, directly answering the stock quantity requirement. |
| lead time | topic | **supported** | 0.78 | spares_catalogue.csv ✓ | - | answer | The excerpts list lead_time_days for parts, providing the required lead time information. |
| warehouse location | topic | **supported** | 0.66 | procurement_policy.pdf ✓ | - | answer | The excerpt explicitly lists warehouse locations, fulfilling the requirement. |
| order total calculation | topic | **partially_supported** | 0.57 | procurement_policy.pdf ✓ | - | answer_with_caveat | Excerpts provide unit prices and approval thresholds, indicating total value matters, but do not give a concrete method for calculating an order total. |
| approval limits | topic | **supported** | 0.89 | procurement_policy.pdf ✓ | - | answer | The excerpt directly lists the approval limits for purchase orders. |
| OEM vs non‑OEM parts | topic | **supported** | 0.92 | procurement_policy.pdf ✓ | - | answer | The excerpts define when OEM and non‑OEM parts may be used and show OEM flags in the parts catalogue. |
| urgent requisition rules | topic | **supported** | 0.72 | procurement_policy.pdf ✓ | - | answer | The excerpt provides the specific rules for approving urgent requisitions. |
| The assistant must identify the supplier from the directory and provide payment and delivery terms. | functional | **supported** | 0.45 | supplier_directory.pdf ✓ | - | answer | The excerpt lists both payment and delivery terms for a supplier, enabling the assistant to identify and provide them. |
| The assistant must calculate total cost for a specified quantity, respecting minimum order quantity. | functional | **unsupported** (downgraded by deterministic check) | 0.41 | procurement_policy.pdf; procurement_policy.pdf | - | refuse | The catalogue provides unit price and minimum order quantity, enabling cost calculation while respecting MOQ. [Downgraded: no verifiable quote and only 33% of t |
| The assistant must explain approval limits based on total value. | functional | **supported** | 0.59 | procurement_policy.pdf ✓ | - | answer | The excerpt directly lists the approval limits by total value, enabling explanation of the limits. |
| The assistant must outline urgent requisition procedures and associated surcharges. | functional | **supported** | 0.54 | procurement_policy.pdf ✓ | - | answer | The excerpt details how urgent requisitions are approved and notes that surcharges must be listed, fulfilling the requirement. |

Legend: ✓ = the quoted evidence was found verbatim (or near-verbatim) in the source text.
