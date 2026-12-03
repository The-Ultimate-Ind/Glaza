Company: {{company_name}}
Fiscal year: {{fiscal_year}}

Score the measures below for this company and this fiscal year only.

<measures>
{{measure_definition}}
</measures>

<rubrics>
{{rubric}}
</rubrics>

<filing_text>
{{section_text}}
</filing_text>

Return one JSON object that follows this schema, with exactly one entry per measure listed above, in the same order:

<output_schema>
{{output_schema}}
</output_schema>
