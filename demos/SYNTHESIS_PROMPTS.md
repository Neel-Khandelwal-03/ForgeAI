# How the demo documents were synthesised

All demo documents are **synthetic** (fictional companies, people-free, no real data). They were
written by an LLM (Claude) during development from the prompts below, then rendered to PDF/DOCX
by `scripts/build_demo_documents.py` so the factory exercises real PDF, DOCX and CSV parsers.
The markdown sources are kept in `demos/*/sources/`.

The documents are deliberately *fact-dense* (numbers, eligibility conditions, exceptions) so
generated test cases have verifiable key facts, and deliberately *incomplete* in places (e.g. no
pension, salary-band, sabbatical or relocation rules) so the groundability guard and the
hallucination probes have real gaps to find.

---

## Demo 1 - HR policy assistant (shore staff)

### Prompt 1 - `leave_policy.pdf`
> Write a realistic HR leave policy for "Oceanic Maritime Services Pvt. Ltd.", a ship-management
> company in India, applying to permanent shore-based staff (explicitly NOT to sea-going crew or
> agency contract staff). About 700 words, numbered sections with headings. Cover: leave year and
> how to apply (portal, notice periods, approval levels); annual leave (entitlement, monthly
> accrual, probation limit, carry-forward cap, lapse, encashment on exit); sick leave (days,
> certificate rules incl. around public holidays); casual leave (days, max at a time, cannot combine
> with annual leave); maternity leave in line with Indian law (eligibility days, 26/12 weeks, pre-
> delivery weeks, adoption leave, optional WFH after); paternity leave (days, window, split);
> bereavement leave (days, definition of immediate family); leave without pay (cap, approver,
> effect on accrual); public holidays (count, calendar publication, compensatory off window);
> contacts. Use specific numbers throughout. Do not mention pensions, salaries or sabbaticals.

### Prompt 2 - `attendance_and_working_hours.docx`
> For the same company write an "Attendance and Working Hours Policy" (~500 words, numbered
> sections): standard hours and lunch break, flexi window and core hours (and which roles are
> excluded), biometric attendance and regularisation (deadline, monthly cap, consequence), late
> arrival rule (what counts as late, how many excused, deduction), hybrid work (eligibility after
> probation, days per week, excluded roles, obligations), overtime (eligible grades, threshold,
> multipliers for weekday and weekly-off work, ineligible grades), night-shift allowance for port
> operations (amount, timing), absence without notice. Specific numbers everywhere.

### Prompt 3 - `benefits_and_conduct.pdf`
> For the same company write "Employee Benefits and Code of Conduct" (~600 words, numbered
> sections): group health insurance (sum insured, who is covered, parents option with premium
> share, start date, pre-existing conditions), life and personal-accident cover as multiples of
> CTC, learning reimbursement (service requirement, annual cap, approval, retention bond and
> pro-rata recovery), employee referral bonus (amount, payout condition, exclusions), allowances
> (mobile for M1+, meal vouchers), notice period (confirmed vs probation, buy-out, F&F timeline),
> gifts and hospitality (declaration threshold and deadline, no cash), POSH internal committee
> (complaint window, inquiry duration, retaliation), grievances (acknowledgement and resolution
> SLAs, escalation), dress code. Specific numbers everywhere. Do not include salary bands.

## Demo 2 - Ship-spares procurement assistant

### Prompt 4 - `spares_catalogue.csv`
> Produce a CSV spare-parts catalogue of 40 rows for a ship-management company's technical
> purchasing team. Columns: part_no, description, category, compatible_equipment, supplier_id,
> oem (Yes/No), unit_price_usd, stock_qty, warehouse, lead_time_days, min_order_qty. Categories:
> Main Engine (MAN B&W 6S50MC-C, MAN TCA55 turbocharger), Auxiliary Engine (Wartsila 6L20),
> Purifiers (Alfa Laval MOPX 207 / M10), Pumps and valves, Deck Machinery, Electrical, Safety
> (SOLAS/LSA/FFA). Supplier ids S-01..S-06 consistent with a supplier directory you will write
> next. Warehouses: Singapore, Rotterdam, Mumbai. Include a few items with zero stock, one OEM
> part with a cheaper non-OEM equivalent, and realistic price spreads (USD 24 - 11,250).
> Part numbers use a category prefix and four digits (e.g. ME-1001).

### Prompt 5 - `supplier_directory.pdf`
> Write an "Approved Supplier Directory - Marine Spares" for "Bluewater Fleet Management"
> (~550 words). One section per supplier S-01..S-06 matching the catalogue: name, location,
> specialisation, status (Preferred/Approved), certifications and class approvals, payment terms
> (Net 30/45/60), delivery terms (Incoterms), warranty, special conditions (urgent surcharge,
> minimum order value), a fictional contact address on the .example domain. End with the
> supplier performance review rules (frequency, on-time threshold for downgrade, quality-rejection
> hold). Specific numbers everywhere.

### Prompt 6 - `procurement_policy.pdf`
> For the same company write "Spare Parts Procurement Policy" (~600 words, numbered sections):
> requisitions (who raises, required fields), approval limits in USD (four bands with approvers
> and quotation requirements, no order splitting), supplier selection (directory only, preferred
> first, exception approver), OEM vs non-OEM (list of critical equipment requiring OEM or class-
> approved parts; savings/lead-time conditions for non-OEM), urgent requisitions (definition,
> approval by phone, written follow-up deadline, surcharges shown separately), delivery and receipt
> (port agent, confirmation deadline, certificates for safety items), quality problems and returns
> (reporting window, return window, conditions), stock and reorder levels, budget codes.
> Specific numbers everywhere. Do not include anything about crew, salaries or weather.
