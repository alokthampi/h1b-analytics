# Step 1 decisions

Fill these in from the converter's reports. Each one changes the numbers, so write down the reason too.

## Grain (you decide)

| Option | Good for | Cost |
| --- | --- | --- |
| One row per application | Filing counts, case status | Pay and place come from one worksite only |
| One row per application and worksite | Pay by city, level and title | Every filing count needs a distinct count |
| Both, as two fact tables | Both kinds of question | Two tables to keep consistent |

Recommendation: both. An agent that writes SQL often double counts across a join, and two clearly named fact tables make that less likely.

Decision:

## Column mapping (you write)

| Target column | FY2019 source | FY2024 source | Rule |
| --- | --- | --- | --- |
| case_number | | | |
| case_status | | | |
| visa_class | | | |
| employer_name_raw | | | Keep as filed; matching comes in step 3 |
| job_title | | | |
| soc_code | | | |
| worksite_city, worksite_state | | | |
| wage_from, wage_unit | | | |
| prevailing_wage, prevailing_wage_unit | | | |
| wage_level | | | Keep missing as missing |
| worker_positions | | | |
| received_date, decision_date | | | |

## Business rules (you decide)

- Annual pay: how many hours, weeks or months make a year?
- Bad units: when is a wage clearly recorded in the wrong unit, and what happens to that row?
- Repeated cases: if a case is in more than one file, which one wins?
- Withdrawn cases: does "Certified - Withdrawn" count as certified?
- Visa class: keep only H-1B, or also H-1B1 and E-3?
