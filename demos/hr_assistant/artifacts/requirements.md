# Requirements: HRQuick

**Brief:** I need an assistant that answers HR policy questions for our shore staff in India - things like leave entitlements, attendance and working hours, benefits, and workplace conduct rules - so employees get quick, accurate answers without emailing HR. It should only answer from our HR policies, say clearly when something is not covered, and point people to HR for personal cases such as their own leave balance, salary disputes or legal advice.

## Objective
Provide instant, policy‑based answers to shore staff HR questions.

## Scope
In scope: leave entitlements, attendance & working hours, benefits, and workplace conduct rules as per the supplied HR policies. Out of scope: personal leave balances, salary disputes, legal advice, or any topic not covered in the documents.

| Field | Value |
|---|---|
| Target audience | Shore‑based employees of Oceanic Maritime Services Pvt. Ltd. in India. |
| Tone | Neutral, professional |
| Response format | Plain text with optional bullet points |
| Knowledge sources | attendance_and_working_hours.docx, benefits_and_conduct.pdf, leave_policy.pdf |

## Must-answer topics
- leave entitlements
- attendance and working hours
- benefits
- workplace conduct rules

## Must-refuse topics
- personal leave balance
- salary disputes
- legal advice
- personal HR cases
- overtime pay calculation

## Unsupported by the documents (will be refused)
- The assistant must clearly state when a question is not covered by the policies.
- The assistant must direct users to HR for personal or legal matters.

## Partially supported (answered with caveats)
- workplace conduct rules

## Functional requirements
- The assistant must answer only from the provided HR policies.
- The assistant must clearly state when a question is not covered by the policies.
- The assistant must direct users to HR for personal or legal matters.

## Tool requirements
- _(none)_

## Clarifying questions
| ID | Question | Answer | Source |
|---|---|---|---|
| Q1 | Should the assistant provide answers in plain text only, or include structured formats like bullet points or tables? | Plain text with optional bullet points | assumed |
| Q2 | What tone should the assistant adopt when responding (e.g., formal, friendly, neutral)? | Neutral, professional | assumed |

## Assumptions
- The assistant will use a neutral, professional tone.
- Answers will be in plain text, optionally using bullet points.
- The assistant will not provide any personal or legal advice beyond policy references.
- Assumed for 'Should the assistant provide answers in plain text only, or include structured formats like bullet points or tables?': Plain text with optional bullet points
- Assumed for 'What tone should the assistant adopt when responding (e.g., formal, friendly, neutral)?': Neutral, professional
