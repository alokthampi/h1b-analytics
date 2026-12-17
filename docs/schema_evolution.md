# Phase 2.3 schema evolution

## Disclosure

Thirty-one releases use seven schemas. The 52-column FY2017 and FY2018 schemas differ in the label for new concurrent employment. FY2019 expands to 260 columns, including ten numbered groups for worksite and wage fields. FY2020 Q1 contracts to 96 columns, adds employer and representative contact fields and uses unnumbered worksite fields. The initial FY2020 schema recurs in later years. [FY2019 record layout, pp. 2–8](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/H-1B_FY19_Record_Layout.pdf#page=2) [FY2020 record layout, p. 4](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2020.pdf#page=4)

FY2021 Q1 and Q3 use alternate spellings for two employer contact address lines and the H-1B dependency field. Q2 and Q4 return to the FY2020 normalized labels. The release-level report also records three original-spelling changes that preserve the normalized H-1B dependency label. FY2024 Q1 adds `EMPLOYER_FEIN`, increasing the width to 97. FY2025 Q2 adds `LAWFIRM_BUSINESS_FEIN`, increasing the width to 98 through FY2026 Q4. [FY2026 Q4 record layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/FY26Q4/LCA_Record_Layout_FY2026_Q4.pdf)

Within a family, the analyzer orders releases by fiscal year and quarter using the manifest. Annual releases sort at fiscal year end. A reordering changes a label's rank among shared labels. An ordinal shift moves its position while preserving that rank. Additions and removals stay visible when a potential rename is also recorded. Positions with ambiguous normalized labels are excluded from one-to-one matches.

## Worksites and Appendix A

All seven Worksites releases share a 22-column schema covering case references, site information, and wages. All seven Appendix A releases share a five-column schema covering case references and education-based exemption information. All observed fields in both families match applicable local layout labels. The scoped releases for these two families start in FY2020. [FY2020 Worksites layout, pp. 1–2](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Worksite_Record_Layout_FY2020.pdf) [FY2020 Appendix A layout, p. 1](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Appendix_A_Record_Layout_FY2020.pdf)

## Availability and equivalence

The release matrix has 7,128 absent Disclosure label/release combinations and 10 present Disclosure combinations with no nonblank value observed in data rows. The FY matrix has six partially available Disclosure labels in FY2021 and one in FY2025. The latter is `LAWFIRM_BUSINESS_FEIN`. Every scoped Worksites and Appendix A field was present and had at least one nonblank data value in each release. FY2017–FY2019 have `no_release` entries for those families. A present field can contain both populated and blank cells. Phase 2.2 supplies population flags without null counts or observed cell types. Type changes are `not_assessable` at all 3,260 positions.

There are 57 candidate rows across adjacent releases, including repeated or reversed variants in FY2021. Nineteen are high confidence, 36 medium, and two low. Every row is pending review. High confidence covers close label variants or directly corresponding concepts. Medium includes possible form-scope differences and first-site suffix changes. Low includes submitting versus receiving a case and an unsplit employer address versus address line one. Each row includes source release and position evidence and references applicable layout pages when available for either schema. A candidate can indicate a related concept whose historical definitions or row context still need validation.
