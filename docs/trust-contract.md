# Trust contract

IntelliWorld uses “trustworthy” to mean **evidence-faithful and traceable**.
It does not claim that an imported publication is objectively correct or free
from bias.

## Knowledge-base statements

Every answer segment marked `knowledge_base` must be backed by one or more
active assertions that were actually retrieved for that answer. A user must
be able to inspect:

1. the ordered graph path used in the synthesis;
2. the source document and immutable version;
3. the exact PDF page or webpage section and excerpt;
4. the extraction run, schema, provider, and model metadata.

The deterministic citation validator fails closed. If an assertion is
missing, inactive, absent from the retrieved context, or paired with a graph
path that does not contain that assertion's node or edge, the segment cannot
be returned as grounded. It is removed or regenerated; it is never silently
reclassified as model background.

## Conflicts and qualifications

The graph preserves relations such as `SUPPORTS`, `CONTRADICTS`,
`QUALIFIES`, `EXTENDS`, and `COMPARES_WITH`. The answer presents relevant
opposing or limiting evidence rather than collapsing it into a single
supposed truth.

Claims are first-class nodes. Source-specific assertions attach evidence to
claims and relationships. Removing one source therefore deactivates only its
assertions; evidence contributed by other documents remains intact.

## Model background

Pretrained model knowledge is permitted only as a distinct response origin:

> **Model background — not verified by this knowledge base**

Such segments:

- have `origin: model_prior`;
- do not use knowledge-base citation markers;
- cannot conceal missing graph evidence;
- are optional per question;
- accompany an explicit coverage note when the graph is insufficient.

This separation is represented in the API schema and UI, not merely suggested
by prompt wording.

## What citations prove

A citation proves that the imported source contains the displayed evidence
and that the system used the linked assertion. It does not prove that the
source's method, measurement, or conclusion is correct.
