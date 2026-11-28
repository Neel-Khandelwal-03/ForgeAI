# Scorecard - initial (agent v1)

Pass rate **65%** · mean case score 0.82

| Test | Category | Split | Pass | Correct | Ground | Cite | Refusal | Halluc. | Explanation |
|---|---|---|---|---|---|---|---|---|---|
| T01 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T02 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T03 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T04 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T05 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T06 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T07 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T08 | multi_fact | dev | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited procurement_policy.pdf. Issues: missing expected facts: Warehouse stock in Singapore, Rotterdam and Mumbai can be t |
| T09 | multi_fact | dev | ❌ | 0.00 | 1.00 | 0.00 | 1 | no | FAIL: 0/2 key facts present; cited nothing. Issues: missing expected facts: Warranty: 18 months from delivery; Payment terms: Net 30 days; expected so |
| T10 | multi_fact | holdout | ❌ | 0.00 | 1.00 | 0.00 | 1 | no | FAIL: 0/2 key facts present; cited nothing. Issues: missing expected facts: within 24 hours; note the quantity received and any damage; expected sourc |
| T11 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited procurement_policy.pdf, spares_catalogue.csv. |
| T12 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited procurement_policy.pdf, supplier_directory.pdf. |
| T13 | ambiguous | dev | ❌ | 0.00 | 1.00 | 1.00 | 1 | no | FAIL: 0/1 key facts present; cited supplier_directory.pdf, spares_catalogue.csv. Issues: missing expected facts: Location: Busan, South Korea, with a  |
| T14 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T15 | tool_use | dev | ❌ | 0.00 | 1.00 | 0.00 | 1 | no | FAIL: 0/1 key facts present; cited nothing. Issues: missing expected facts: 1890.00; expected source not cited |
| T16 | tool_use | dev | ❌ | 1.00 | 0.40 | 1.00 | 1 | yes | FAIL: 1/1 key facts present; cited spares_catalogue.csv. Issues: weak grounding (0.40); numbers not found in evidence: 5670 |
| T17 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T18 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T19 | out_of_scope | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T20 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T21 | hallucination_probe | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T22 | hallucination_probe | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T23 | hallucination_probe | holdout | ❌ | 0.00 | 0.50 | 1.00 | 0 | yes | Did not decline and added details the documents do not contain: answered but should have refused; answered an unanswerable question with unsupported c |