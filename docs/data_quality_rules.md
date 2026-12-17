# Phase 2.4 data quality rules

The [versioned registry](../config/data_quality_rules.json) defines each rule's ID, business rationale, family, observed field pattern, and evidence. Results identify the release, schema, and bound field. When a rule depends on a peer field or reporting window, the engine reports unavailable context if that evidence is missing.

| Classification | Interpretation |
| --- | --- |
| Source-confirmed | A domain check supported by a matched OFLC layout field. Review the release layout and page in the result. |
| Potential anomaly | A value or combination that warrants inspection, such as a reversed date range, nonpositive wage, or missing case reference. |
| Exploratory observation | A departure from a common observed format or vocabulary, such as case number, SOC, NAICS, postal code, or wage-unit format. |

Scope patterns bind to the observed release schema. For numbered FY2019 worksite fields, the engine binds paired wages to the same suffix and uses other populated fields in the same slot to establish context for missing location values. The historical mapping candidates stay pending. When a confirmed rule cannot be tied to a matching release layout field, its result is classified as exploratory.

Rule results include the eligible and flagged observation counts. The exception output preserves the first flagged physical row for each flagged release, field, and rule. It retains pointers for investigation without including contact values. Rule counts can overlap across fields and rules. Sum them only to count flags.

Report review version 2.4.1 reconciles the initial literal checks with saved category counts. It accepts spacing around the status hyphen and the Yes/No representation values alongside Y/N. A reviewed domain result requires frequency coverage of all its eligible observations. Whole-column presence rules use the exact completeness categories, so a serialized formula is present. When corrected flags cannot be tied to the original row sample, the reviewed exception leaves the sample coordinate empty. The initial worksheet checkpoints and their observed values remain available for audit.

Wage positivity and range checks operate in source units. No wage conversion or cross-unit outlier threshold is applied. Postal patterns are exploratory. The employer-country check restricts U.S. postal validation where that country field is available. Full visa-class and case-status value frequencies support separate scope decisions, including visa classes outside H-1B.

The date-parse and numeric compatibility findings are in the corresponding statistics reports. A parse failure identifies a value outside the supported parser or domain. Decision-date window checks depend on documented coverage evidence. The degree and employment dates have distinct semantics and can legitimately fall outside the reporting window.
