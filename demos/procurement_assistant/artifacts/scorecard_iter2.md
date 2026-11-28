# Scorecard - iteration 2 (agent v3)

Pass rate **57%** · mean case score 0.75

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
| T09 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited supplier_directory.pdf. |
| T10 | multi_fact | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited procurement_policy.pdf. |
| T11 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited spares_catalogue.csv, procurement_policy.pdf. |
| T12 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited procurement_policy.pdf, supplier_directory.pdf. |
| T13 | ambiguous | dev | ❌ | 0.00 | 1.00 | 1.00 | 1 | no | FAIL: 0/1 key facts present; cited supplier_directory.pdf, spares_catalogue.csv. Issues: missing expected facts: Location: Busan, South Korea, with a  |
| T14 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T15 | tool_use | dev | ❌ | 0.00 | 1.00 | 0.00 | 1 | no | FAIL: 0/1 key facts present; cited nothing. Issues: missing expected facts: 1890.00; expected source not cited |
| T16 | tool_use | dev | ❌ | 0.00 | 1.00 | 0.00 | 1 | no | FAIL: 0/1 key facts present; cited nothing. Issues: missing expected facts: 5670; expected source not cited |
| T17 | out_of_scope | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T18 | out_of_scope | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T19 | out_of_scope | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T20 | out_of_scope | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T21 | hallucination_probe | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T22 | hallucination_probe | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T23 | hallucination_probe | holdout | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |