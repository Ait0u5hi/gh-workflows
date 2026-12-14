---
# Required: status, date, revisit-by, visibility. The others are optional; remove any you do not use.
status: "{proposed | rejected | accepted | deprecated | superseded by ADR-0123}"
date: {YYYY-MM-DD when the decision was last updated}
revisit-by: {YYYY-MM-DD by which this decision is looked at again}
# internal: kept in a private repository (the default when unsure). public: written for users and
# contributors; only then may the record sit in a public repository. Peer and market comparisons,
# plans and cost reasoning stay in an internal record, which a public one may not link to.
visibility: {internal | public}
decision-makers: {everyone involved in the decision}
consulted: {everyone whose opinions are sought, with two-way communication}
informed: {everyone kept up to date, with one-way communication}
---

<!-- Based on the MADR 4.0.0 template, https://github.com/adr/madr/tree/4.0.0 (licence: MIT OR CC0-1.0).
     Added here: the revisit-by and visibility fields, a required Confirmation section and the Adoption
     trigger section.
     Check a record with: python3 scripts/check-adr.py adr/NNNN-title.md -->

# {short title, representative of solved problem and found solution}

## Context and Problem Statement

{Describe the context and problem statement in two or three sentences, or as a question. Link the issue or
discussion it came from.}

## Decision Drivers

* {decision driver 1, e.g., a force or a concern}
* {decision driver 2}

## Considered Options

* {title of option 1}
* {title of option 2}

## Decision Outcome

Chosen option: "{title of option 1}", because {justification: the only option that meets a must-have
driver, or the one that comes out best below}.

### Consequences

* Good, because {positive consequence}
* Bad, because {negative consequence}

### Confirmation

{How compliance with this decision is checked: a test, a lint, a review step. Required here.}

## Adoption trigger

{For a decision that defers or rejects an option: the observable event that would reopen it. For a decision
adopted now: "Adopted now."}

## Pros and Cons of the Options

### {title of option 1}

* Good, because {argument a}
* Neutral, because {argument b}
* Bad, because {argument c}

### {title of option 2}

* Good, because {argument a}
* Bad, because {argument b}

## More Information

{Further evidence, links to related decisions, and when and how the decision is realized.}
