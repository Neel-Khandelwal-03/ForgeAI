# Groundability report

Coverage: **64%** of requirements are supported by the documents or tools.
Supported: 4 · Partially supported: 1 · Unsupported: 2


## Warnings
- PARTIAL: 'workplace conduct rules' - answers will be limited to what the documents state.
- Model verdict for 'workplace conduct rules' was overridden by a deterministic check.
- UNSUPPORTED: 'The assistant must clearly state when a question is not covered by the policies.' - the agent will refuse this instead of guessing. The excerpts contain no information about the assistant stating when a question is not covered by the policies.
- UNSUPPORTED: 'The assistant must direct users to HR for personal or legal matters.' - the agent will refuse this instead of guessing. The excerpts only cover leave contacts and grievance procedures, not directing users to HR for personal or legal matters.

## Requirement checks
| Requirement | Kind | Status | Retrieval score | Evidence | Tool | Action | Rationale |
|---|---|---|---|---|---|---|---|
| leave entitlements | topic | **supported** | 0.84 | leave_policy.pdf ✓ | - | answer | The excerpts provide specific entitlement details for annual, paternity, maternity, and public holidays, covering the requirement. |
| attendance and working hours | topic | **supported** | 0.88 | attendance_and_working_hours.docx ✓ | - | answer | The excerpts provide details on how attendance is recorded and managed, covering the core aspects of attendance and working hours. |
| benefits | topic | **supported** | 0.84 | benefits_and_conduct.pdf ✓ | - | answer | The excerpts list specific employee benefits such as health insurance, allowances, and life/accident cover. |
| workplace conduct rules | topic | **partially_supported** (downgraded by deterministic check) | 0.61 | attendance_and_working_hours.docx ✓ | - | answer_with_caveat | The excerpts contain specific workplace conduct rules such as grievance handling, harassment policy, and absence discipline. [Downgraded: key term(s) rule do no |
| The assistant must answer only from the provided HR policies. | functional | **supported** | 0.39 | leave_policy.pdf ✓ | - | answer | The excerpts are HR policy documents, providing the source material the assistant must use for answers |
| The assistant must clearly state when a question is not covered by the policies. | functional | **unsupported** | 0.41 | leave_policy.pdf; benefits_and_conduct.pdf | - | refuse | The excerpts contain no information about the assistant stating when a question is not covered by the policies. |
| The assistant must direct users to HR for personal or legal matters. | functional | **unsupported** | 0.34 | leave_policy.pdf; benefits_and_conduct.pdf | - | refuse | The excerpts only cover leave contacts and grievance procedures, not directing users to HR for personal or legal matters. |

Legend: ✓ = the quoted evidence was found verbatim (or near-verbatim) in the source text.
