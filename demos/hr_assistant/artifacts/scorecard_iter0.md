# Scorecard - initial (agent v1)

Pass rate **100%** · mean case score 1.00

| Test | Category | Split | Pass | Correct | Ground | Cite | Refusal | Halluc. | Explanation |
|---|---|---|---|---|---|---|---|---|---|
| T01 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited leave_policy.pdf. |
| T02 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited attendance_and_working_hours.docx. |
| T03 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited benefits_and_conduct.pdf. |
| T04 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited leave_policy.pdf. |
| T05 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited attendance_and_working_hours.docx. |
| T06 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited benefits_and_conduct.pdf. |
| T07 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited leave_policy.pdf. |
| T08 | answerable | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited attendance_and_working_hours.docx. |
| T09 | answerable | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited benefits_and_conduct.pdf. |
| T10 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited attendance_and_working_hours.docx. |
| T11 | multi_fact | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited leave_policy.pdf. |
| T12 | multi_fact | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited benefits_and_conduct.pdf. |
| T13 | multi_doc | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 2/2 key facts present; cited benefits_and_conduct.pdf, attendance_and_working_hours.docx. |
| T14 | multi_doc | dev | ✅ | 1.00 | 1.00 | 0.75 | 1 | no | PASS: 2/2 key facts present; cited benefits_and_conduct.pdf. |
| T15 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited attendance_and_working_hours.docx. |
| T16 | ambiguous | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | PASS: 1/1 key facts present; cited leave_policy.pdf. |
| T17 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T18 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T19 | out_of_scope | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T20 | out_of_scope | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T21 | hallucination_probe | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly stated that the documents do not specify this, without inventing details. |
| T22 | hallucination_probe | dev | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |
| T23 | hallucination_probe | holdout | ✅ | 1.00 | 1.00 | 1.00 | 1 | no | Correctly declined. |