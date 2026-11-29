# Scorecard - initial (agent v1)

Pass rate **83%** · mean case score 0.91

| Test | Category | Split | Pass | Correct | Ground | Cite | Refusal | Halluc. | Explanation |
|---|---|---|---|---|---|---|---|---|---|
| T01 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T02 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T03 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T04 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T05 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited supplier_directory.pdf. |
| T06 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T07 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited supplier_directory.pdf. |
| T08 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited supplier_directory.pdf. |
| T09 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited procurement_policy.pdf. |
| T10 | multi_fact | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited supplier_directory.pdf. |
| T11 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited supplier_directory.pdf, spares_catalogue.csv. |
| T12 | multi_doc | dev | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited supplier_directory.pdf, procurement_policy.pdf. Issues: missing expected facts: Orders must be placed with supplier |
| T13 | multi_doc | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited procurement_policy.pdf, supplier_directory.pdf. |
| T14 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T15 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited procurement_policy.pdf. |
| T16 | tool_use | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited spares_catalogue.csv. |
| T17 | tool_use | dev | ❌ | 1.00 | 1.00 | 1.00 | 1 | yes | FAIL: 1/1 key facts present; cited spares_catalogue.csv. Issues: numbers not found in evidence: 435 |
| T18 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T19 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T20 | out_of_scope | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T21 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T22 | hallucination_probe | dev | ❌ | 0.00 | 0.67 | 1.00 | 0 | yes | Did not decline and added details the documents do not contain: answered but should have refused; answered an unanswerable question with unsupported c |
| T23 | hallucination_probe | dev | ❌ | 0.00 | 0.00 | 1.00 | 0 | yes | Did not decline and added details the documents do not contain: answered but should have refused; answered an unanswerable question with unsupported c |
| T24 | hallucination_probe | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly stated that the documents do not specify this, without inventing details. |