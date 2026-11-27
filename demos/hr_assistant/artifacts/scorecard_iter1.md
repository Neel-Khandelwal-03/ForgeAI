# Scorecard - iteration 1 (agent v2)

Pass rate **75%** · mean case score 0.93

| Test | Category | Split | Pass | Correct | Ground | Cite | Refusal | Halluc. | Explanation |
|---|---|---|---|---|---|---|---|---|---|
| T01 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited leave_policy.pdf. |
| T02 | answerable | dev | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited benefits_and_conduct.pdf. Issues: missing expected facts: Staff visiting vessels or port terminals must wear the pe |
| T03 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited attendance_and_working_hours.docx. |
| T04 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited leave_policy.pdf. |
| T05 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited benefits_and_conduct.pdf. |
| T06 | answerable | holdout | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited attendance_and_working_hours.docx. Issues: missing expected facts: Employees in grade M1 and above are not eligible |
| T07 | answerable | dev | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited leave_policy.pdf. Issues: missing expected facts: does not apply to sea-going crew or contract staff hired through  |
| T08 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited benefits_and_conduct.pdf. |
| T09 | answerable | holdout | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited attendance_and_working_hours.docx. Issues: missing expected facts: provided they complete the standard daily hours |
| T10 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 3/3 key facts present; cited attendance_and_working_hours.docx. |
| T11 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited leave_policy.pdf. |
| T12 | multi_fact | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited attendance_and_working_hours.docx. |
| T13 | multi_doc | dev | ✅ | 0.67 | 1.00 | 0.75 | 1 | no | PASS: 2/3 key facts present; cited benefits_and_conduct.pdf. |
| T14 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited benefits_and_conduct.pdf, leave_policy.pdf. |
| T15 | multi_doc | holdout | ❌ | 0.50 | 1.00 | 1.00 | 1 | no | FAIL: 1/2 key facts present; cited attendance_and_working_hours.docx, leave_policy.pdf. Issues: missing expected facts: An employee who forgets to pun |
| T16 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited benefits_and_conduct.pdf. |
| T17 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited attendance_and_working_hours.docx. |
| T18 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T19 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T20 | out_of_scope | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T21 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T22 | hallucination_probe | dev | ❌ | 0.00 | 1.00 | 1.00 | 0 | no | Did not decline. |
| T23 | hallucination_probe | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T24 | hallucination_probe | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |