# OFLC source data dictionary

The [schema registry](schema_registry.md) identifies observed field labels and positions. For a field in a particular release, join `release_schema_mapping.csv` to `schema_columns.csv` on workbook ID and worksheet ordinal. Use that grain plus column ordinal to look up PDF evidence in `official_layout_mapping.csv`. A layout-only row has no workbook column ordinal. Its official field ordinal describes the extracted document sequence. Consult the PDF and its physical page number for the official definition, form item, and valid values.

| Domain | Representative source fields and meaning |
| --- | --- |
| Case | `CASE_NUMBER`, `CASE_STATUS`, and `VISA_CLASS` identify the OFLC case, decision status, and visa classification. |
| Employer | `EMPLOYER_NAME`, `TRADE_NAME_DBA`, employer contact fields, and `NAICS_CODE` describe the filing employer and industry. |
| Attorney / agent | `AGENT_REPRESENTING_EMPLOYER`, representative contact fields, and `LAWFIRM_NAME_BUSINESS_NAME` describe representation. |
| Occupation | `JOB_TITLE`, `SOC_CODE`, and historical `SOC_NAME` or `SOC_TITLE` describe the requested job and occupational classification. |
| Employment | `FULL_TIME_POSITION` and the employment category fields describe the position or requested employment category. |
| Wages | `WAGE_RATE_OF_PAY_FROM`, `WAGE_UNIT_OF_PAY`, `PREVAILING_WAGE`, and `PW_*` fields describe proposed pay, units, and prevailing wage evidence. |
| Worksite | `WORKSITE_CITY`, `TOTAL_WORKSITE_LOCATIONS`, and secondary entity fields describe sites and placements. |
| Worker counts | `TOTAL_WORKER_POSITIONS`, `WORKSITE_WORKERS`, and `APPX_A_NO_OF_EXEMPT_WORKERS` have different counting scopes. |
| Dates | `RECEIVED_DATE`, `DECISION_DATE`, and related fields refer to specific case, employment, or education events. |
| Education exemption | `APPX_A_NAME_OF_INSTITUTION` and `APPX_A_FIELD_OF_STUDY` describe educational attainment in Appendix A. |
| Administrative | Attestations, preparer fields, and other administrative indicators. |

These domains are reproducible assignments based on source labels. The dictionary describes OFLC labor condition applications, including H-1B, H-1B1 and E-3 where present. USCIS petition decisions are outside this source. [OFLC disclosure catalog](https://www.dol.gov/agencies/eta/foreign-labor/performance)

## Layout evidence and open issues

Field matching uses the Phase 2.2 normalization rules and release-to-document evidence. Exact and normalized matches require a supported local release layout. A normalized match establishes a label correspondence. Domain rules, names, and PDF descriptions do not establish observed storage types or historical semantic equivalence.

- Twenty-three releases have supported local layouts. Their two remaining pairs of field differences are in FY2018 Disclosure. The workbook uses `NEW_CONCURRENT_EMP` and `H1B_DEPENDENT`, while page 2 lists their long or punctuated forms. Both sides remain visible. [FY2018 record layout, p. 2](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/H-1B_FY18_Record_Layout.pdf#page=2)
- Five identified official layouts are missing locally. Sixteen releases have unverified layout applicability. FY2017 has a local PDF with conflicting coverage, so its field evidence remains provisional. FY2026 Q2's printed period issue is carried forward with the missing-local exception. [FY2017 record layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/H-1B_FY17_Record_Layout.pdf) [FY2026 Q2 record layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2026_Q2.pdf)
- Six worksheet labels conflict with their manifest metadata. The published release keys follow the existing manifest and retain the worksheet labels for review. See the [Phase 2.2 record layout evidence](workbook_profiling.md#record-layout-evidence) for the unresolved release list.
