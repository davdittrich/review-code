# 0004: A report needs proof that every requested line was read

Status: accepted (2027-01-02). Reverses the choice recorded as review-code-vw34. Issues: #117, #118, #119.

## Context

A lane that read one of two files was stored as complete, and a lane at its turn limit was asked for a partial
report. `path` and `repo` targets had no check at all; diff targets trusted the lane's own `inspected` line. An
agent's claim is no proof: it names files, not lines, and a file it skipped looks the same as a file it read.
For review-code-vw34 the owner had kept `No blocking findings` for a whole-tree run whose Standards lane read nothing.

## Decision

- Each lane gets its scope as text. A line counts as read when a tool result in the agent's transcript holds it.
- A report, a post and a fix refuse `coverage-incomplete` while a line is open. Open lines become new, smaller calls,
  down to one line, and a call stays listed while a line is open. When calls for single lines bring nothing, the automatic
  loop stops, names the lines and keeps the run; the same request later continues the run with the listed calls. A call that the
  user denied stops the loop too.
- A second reply to a call adds to the first. It removes no accepted finding.
- A Spec lane also owes one answer for each text block of the spec: a heading, sentence, list item, table row or labelled line.
- Without a transcript (serial mode, other hosts, a reply on stdin with no agent id) coverage is **claimed**: the lane's
  `inspected` names count (a Spec reply claims its whole part), the report and any posted review say so, and the verdict is never `No blocking findings`.

## Alternatives considered

- Trust `inspected`: this is the defect.
- Report with a warning for unread files: readers take a report as a review of the whole target.
- Require a transcript everywhere: other hosts could not run the skill.

## Limits

- Delivery is not understanding. A returned line may still be ignored.
- An answer for each Spec block is not a right answer.
- A hidden instruction in text with no certain end stays readable. It is flagged, not removed.
- The transcript format is undocumented. If it changes, runs fall back to claimed.
- Requirements joined by `;` or "and" stay one text block, so one answer covers them.
- A continued run keeps the spec, PR, MR and issue text and the list of checkout differences of its first start.
- Two live sessions can continue one run. That costs double calls but loses no coverage.
- A run is found only from the checkout that made it.

## Consequences

Large targets cost more calls. A run that cannot read a line gives no report at all.
