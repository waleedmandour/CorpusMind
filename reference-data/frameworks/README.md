# Framework prompt templates (§11.3)

Each file in this directory is one of the twelve supported theoretical lenses
for Suite B (§9.24). They are **versioned, editable YAML files** — not
hard-coded strings — so researchers can inspect and even propose edits to the
analytic lens being applied to their data.

## Schema

```yaml
name: str              # canonical short name
full_name: str         # full citation form (e.g. "Kress & van Leeuwen (2006)")
version: str           # semantic version of THIS template
framework_family:      # one of: visual_grammar | sfl | cda | mcda | semiotics | metaphor | appraisal | argumentation | rhetoric
categories:            # the framework's analytic categories — surfaced to the model as the structure to use
  - id: str
    label: str
    description: str
output_schema:         # the strict output schema the model must conform to
  claim: str
  evidence_ids: [str]
  confidence: float    # 0–1
  framework: str       # always the template's full_name
guardrails:            # explicit instructions, never to be removed
  - str
example_output:        # one worked example, for in-prompt demonstration
  ...
```

## Status (all twelve shipped)

All twelve templates ship: `kress-van-leeuwen.yaml` from Phase 0, the
remaining eleven from Phase 4 (Suite B MVP), per the roadmap (§16).

| Template | Landed in |
| --- | --- |
| `kress-van-leeuwen.yaml` | Phase 0 (scaffold) |
| `halliday-sfl.yaml` | Phase 4 |
| `fairclough-cda.yaml` | Phase 4 |
| `van-dijk-sca.yaml` | Phase 4 |
| `wodak-dha.yaml` | Phase 4 |
| `machin-mayr-mcda.yaml` | Phase 4 |
| `barthes-semiotics.yaml` | Phase 4 |
| `peirce-semiotics.yaml` | Phase 4 |
| `lakoff-johnson-cmt.yaml` | Phase 4 |
| `martin-white-appraisal.yaml` | Phase 4 |
| `toulmin-argumentation.yaml` | Phase 4 |
| `aristotle-rhetoric.yaml` | Phase 4 |
