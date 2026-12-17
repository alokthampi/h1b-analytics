# Phase 2.4 data quality findings

## Pilot

The pilot verified four workbooks with 1,618,731 raw release observations. It covered the widest historical Disclosure schema, a modern quarterly Disclosure release, a high-volume Worksites release, and a small Appendix A release.

| Family and release | Observations | Elapsed | Peak worker RSS | Evidence |
| --- | ---: | ---: | ---: | ---: |
| Disclosure FY2019 annual | 664,616 | 18m 23s | 688 MiB | 110.2 MiB |
| Disclosure FY2020 Q1 | 112,017 | 4m 53s | 364 MiB | 21.7 MiB |
| Worksites FY2024 Q4 | 841,561 | 5m 53s | 410 MiB | 80.8 MiB |
| Appendix A FY2022 Q4 | 537 | 11s | 144 MiB | 40 KiB |

Four workers completed the pilot in 18m 34s. Their recorded CPU times totaled 25m 21s. The largest temporary Parquet file was 63.5 MiB. Across the four workbooks, the audit verified source hashes and report checksums, reconciled all 202,070,819 applicable cells, and found zero exact duplicate excess rows.

The FY2024 Worksites release had 224,913 repeated case numbers and 270,920 excess observations for that key. The candidate case-plus-address tuple reduced the excess to 232. The FY2022 Appendix A release had nine repeated case numbers and ten excess observations. Its candidate case-plus-education tuple was unique for all 537 observations. The FY2020 Q1 Disclosure workbook had 112,017 distinct case numbers and decision dates from October 1 to December 31, 2019. Those dates match the manifest quarter. The applicable release layout remains unverified.

## Full-run planning

Scaling pilot CPU time by compressed workbook size within each family, with the measured FY2019 cost carried directly, gave an estimated 3.38 worker CPU hours across all releases. Reusing the pilot checkpoints gives an ideal six-worker wall-time estimate of about 30 minutes. Scheduling, spill, file hashing, and shared system load can extend actual wall time. Scaling the evidence bytes by family observation counts gave roughly 1.72 GiB of retained Parquet. The six-worker planning allowance was about 4 GiB of aggregate worker working sets based on the pilot maximum, with 16 GiB of disk reserved for retained output, staging, and configured spill capacity.

## Full corpus

The full run took **41m 9s** with six workers. It scanned 41 workbooks and reused all four pilot checkpoints. Peak RSS was 688.2 MiB for the largest worker across recorded scans, including the pilot, and 73.4 MiB for the full-run coordinator. Those high-water marks describe individual processes. The largest temporary workbook stage was 65.4 MiB. Persistent Parquet used 1.731 GiB, active checkpoints used 1.753 GiB including Parquet, and the reviewed report snapshot used 8.56 MiB. Drive free space measured 116.95 GiB at full-run start and 115.14 GiB at publication.

All 45 source SHA-256 values matched the original inventory. The published scope reconciled 45 workbooks and 45 worksheets, nine normalized schemas, 3,260 observed column positions and 7,128 structurally absent release/field combinations. Each total below counts observations at the source-release grain.

| Fiscal year | Disclosure | Worksites | Appendix A |
| --- | ---: | ---: | ---: |
| 2017 | 624,650 | | |
| 2018 | 654,360 | | |
| 2019 | 664,616 | | |
| 2020 | 577,334 | 685,327 | 1,059 |
| 2021 | 826,305 | 785,881 | 628 |
| 2022 | 626,084 | 936,558 | 537 |
| 2023 | 644,607 | 803,849 | 391 |
| 2024 | 561,037 | 841,561 | 511 |
| 2025 | 596,552 | 897,289 | 546 |
| 2026 | 553,859 | 832,878 | 518 |
| **Total** | **6,329,404** | **5,783,343** | **4,190** |

### Completeness and storage types

The five mutually exclusive cell categories reconcile across 790,352,309 applicable cells. Wide historical Disclosure schemas include optional worksite groups, so the rate describes observed columns and their applicable workbook rows.

| Family | Applicable cells | Missing | Explicitly blank | Empty string | Whitespace-only | Nonblank | Mixed-type field positions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Disclosure | 663,097,813 | 190,369,508 | 17,952,066 | 29,132,820 | 18,706 | 425,624,713 (64.19%) | 537 |
| Worksites | 127,233,546 | 40,777,899 | 0 | 0 | 3,047 | 86,452,600 (67.95%) | 49 |
| Appendix A | 20,950 | 0 | 0 | 0 | 0 | 20,950 (100%) | 6 |

Disclosure contained all ten wholly blank field positions. The storage report recorded 372.69 million shared-string positions, 123.05 million ordinary numeric positions, 28.53 million date-styled numeric positions, 34.93 million formula positions, 20 Excel error cells, and ten Boolean positions. All case references were nonblank shared strings.

Disclosure visa classes consisted of 6,173,408 H-1B, 122,645 E-3 Australian, 18,239 H-1B1 Chile, and 15,112 H-1B1 Singapore observations.

### Keys and duplicates

| Family and candidate key | Eligible rows | Distinct keys summed within releases | Repeated key groups | Excess observations | Rows missing a required part |
| --- | ---: | ---: | ---: | ---: | ---: |
| Disclosure case number | 6,329,404 | 6,329,404 | 0 | 0 | 0 |
| Worksites case number | 5,783,343 | 3,971,072 | 1,510,236 | 1,812,271 | 0 |
| Worksites case and locality | 5,783,339 | 5,600,422 | 158,208 | 182,917 | 4 |
| Worksites case and address | 5,783,339 | 5,781,738 | 1,566 | 1,601 | 4 |
| Appendix A case number | 4,190 | 4,094 | 83 | 96 | 0 |
| Appendix A case and education | 4,190 | 4,190 | 0 | 0 | 0 |

Every case reference met the exploratory format check. The duplicate scan found two groups of two exact serialized rows, one in FY2021 Worksites and one in FY2022 Worksites. Disclosure and Appendix A each had zero exact duplicate excess rows within releases. Worksites repeats by case number are evidence for investigating record grain.

### Rules and format findings

- The reviewed registry found zero source-confirmed violations. The initial literal checks flagged 3,808,444 representation values and 227,716 status values. Full eligible-frequency reconciliation showed that those values use Yes/No or the spaced spelling “Certified - Withdrawn.” The reviewed reports preserve the counts before accepting these variants.
- The largest potential anomaly was 1,000,375 nonpositive wage values. Disclosure upper-wage values supplied 1,000,232 of these, all zero. Their interpretation requires the applicable wage-range and placeholder context. Other potential anomalies included 124,671 employer-location flags, 56 worksite-location flags, 26 blank occupation titles, 14 nonpositive worker counts, 13 missing employer names, eight reversed employment-date ranges and two reversed wage ranges. Field and rule counts may overlap.
- Exploratory checks flagged 6,437,390 state-format values, 1,790,041 prevailing-wage-level values, and 1,195,478 postal-format values. All Worksites state values triggered the two-letter check. The Worksites frequency report includes full state names such as California, Texas and New York.
- The 10,232,802 nonblank numeric-field occurrences excluded by the scalar parser comprise 8,391,616 unparsed scalar values, 1,155,859 formula cells and 685,327 date-styled cells. The PW_OES_YEAR field accounts for 8,391,606 of the scalar exclusions. Every FY2020 Worksites prevailing-wage cell is date-styled in Excel, so scalar prevailing-wage statistics for that release are unavailable. Formula evaluation and interpretation of conflicting number formats remain open.
- The date parser read all 25,691,074 nonblank date-field occurrences. The degree-date minimums for FY2020, FY2021 and FY2022 Appendix A were 0512-12-27, 0200-05-18 and 0201-05-13 respectively. They are valid calendar parses and require review as degree dates.

### Reporting periods

Every Disclosure decision date was inside its manifest fiscal year. Three quarterly files included earlier-quarter decisions: FY2021 Q2 had 79,667, FY2021 Q3 had 211,850 and FY2023 Q2 had 98,001. FY2025 Q3 contained decisions only from April through June even though its official layout describes October through June. The reports preserve observed dates, nominal quarters, and available layout dates as separate evidence. Worksites and Appendix A carry layout window evidence at release grain because these schemas lack a decision-date field. [FY2025 Q3 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2025_Q3.pdf)

The coverage report identifies 23 locally verified layout periods, three official remote periods, 17 unverified periods, the FY2017 layout conflict, and the reversed dates printed for FY2026 Q2. Twenty-two Phase 2.3 exceptions were carried forward. The 57 historical mapping candidates are pending review. [FY2017 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/H-1B_FY17_Record_Layout.pdf) [FY2026 Q2 OFLC layout](https://www.dol.gov/sites/dolgov/files/ETA/oflc/pdfs/LCA_Record_Layout_FY2026_Q2.pdf)

### Evidence and verification

There are 45 local Parquet shards and 12 versioned shared-label projection definitions. Physical row coordinates, exact case references, row digests, dates and available status fields supply quarterly comparison evidence. The case references, candidate child-key digests, eligibility flags and multiplicity reports supply relationship evidence.

The checkpoint-only replay took 71.5 seconds, checked 45 original hashes and 45 evidence shards, and opened zero worksheets. All 17 analytical files matched byte for byte in both the base and reviewed comparisons. All 62 tests passed. They cover the earlier inventory and schema checks plus synthetic numeric and date parsing, sparse and typed cells, candidate keys, fingerprints, classification review, checkpoint recovery and invalidation, and report reproducibility. The measured run and its reviewed snapshots are under the Git-ignored data/exports/profiling/row_quality_verified directory. The full-reviewed-latest.json pointer identifies the reviewed snapshot. See the [profiling guide](data_quality_profiling.md) and [project status](project_status.md).
