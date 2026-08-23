#!/usr/bin/env bash
# Break the implementation on purpose, and require the suite to notice.
#
# A test suite written by whoever wrote the implementation can be green for two
# reasons: the code is right, or the test does not look. Nothing in a passing
# run distinguishes them. This does: each mutation below is a change that makes
# the compiler wrong, and if the named test still passes, the test is decoration
# and the script fails.
#
# It is not a survey of every possible mutation -- that would be slow and mostly
# uninformative. Each line here is a specific behaviour this project claims, at
# the exact place where the claim lives in the code.
#
#     bash tools/mutants.sh

set -uo pipefail
cd "$(dirname "$0")/.."

failures=0
checked=0

# mutate FILE FROM TO TEST-FILTER DESCRIPTION
mutate() {
    local file="$1" from="$2" to="$3" filter="$4" what="$5"
    checked=$((checked + 1))

    if ! grep -qF -- "$from" "$file"; then
        echo "SKIP $what"
        echo "     $file no longer contains the code this mutation targets:"
        echo "     $from"
        echo "     The mutation cannot be applied, so nothing was verified."
        failures=$((failures + 1))
        return
    fi

    cp "$file" "$file.mutant-backup"
    # A literal, whole-string replacement: no regex, so nothing else moves.
    python3 - "$file" "$from" "$to" <<'PY'
import sys
path, old, new = sys.argv[1], sys.argv[2], sys.argv[3]
with open(path, encoding="utf-8") as handle:
    text = handle.read()
with open(path, "w", encoding="utf-8") as handle:
    handle.write(text.replace(old, new, 1))
PY

    if cargo test --workspace "$filter" >/dev/null 2>&1; then
        echo "SURVIVED $what"
        echo "         $filter passes with the implementation broken."
        failures=$((failures + 1))
    else
        echo "caught    $what"
    fi

    mv "$file.mutant-backup" "$file"
    # The backup carries an older timestamp than the mutated build, so without
    # this cargo considers the crate fresh and every later run in this checkout
    # keeps testing the mutant. That failure is silent and outlives the script.
    touch "$file"
}

CORE=crates/strictir-core/src

mutate "$CORE/eval.rs" \
    ".max_by_key(|row| row.specificity())" \
    ".min_by_key(|row| row.specificity())" \
    "" \
    "most-specific-wins becomes least-specific-wins"

mutate "$CORE/check.rs" \
    "if claim.forbidden == matches && violation.is_none() {" \
    "if claim.forbidden != matches && violation.is_none() {" \
    "" \
    "a constraint accepts exactly what it forbids"

mutate "$CORE/check.rs" \
    "        if applied == 0 || !could_fail {" \
    "        if false {" \
    "" \
    "a constraint that guards nothing is no longer reported"

mutate "$CORE/check.rs" \
    "        for index in 0..total {
            let combo = combination(axes, index);
            let holds = match claim_condition(&claim.when, axes, &combo) {" \
    "        for index in 0..1 {
            let combo = combination(axes, index);
            let holds = match claim_condition(&claim.when, axes, &combo) {" \
    "" \
    "constraints are checked on the first combination only"

# The two questions the checker asks about outcomes are different, and merging
# them is the mistake this file exists to catch. Satisfaction ("does this
# outcome have the property the author stated") ignores an omitted detail;
# identity ("do these two rows return different things") never can.
mutate "$CORE/ast.rs" \
    "        match &self.detail {
            None => true,
            Some(detail) => outcome.detail.as_deref() == Some(detail.as_str()),
        }" \
    "        true" \
    "" \
    "a constraint stops distinguishing DENY(A) from DENY(B)"

mutate "$CORE/check.rs" \
    "                let text = function.rows[i].outcome.text();" \
    "                let text = function.rows[i].outcome.name.clone();" \
    "" \
    "ambiguity starts treating SHIP(A) and SHIP(B) as one outcome"

mutate "$CORE/check.rs" \
    "            if reachable
                .iter()
                .any(|candidate| claim.matches(&candidate.outcome))" \
    "            if function
                .rows
                .iter()
                .any(|candidate| claim.matches(&candidate.outcome))" \
    "" \
    "a guard counts unreachable rows as something it protects"

mutate "$CORE/lexer.rs" \
    "let text = check_physical_constraints(source, allow_trailing_newline)?;" \
    "let text = check_physical_constraints(source, allow_trailing_newline).unwrap_or(source);" \
    "" \
    "newlines, comments and non-ASCII stop being refused"

echo
if [ "$failures" -eq 0 ]; then
    echo "all $checked mutations were caught"
    exit 0
fi
echo "$failures of $checked mutations were not caught"
echo
echo "A mutation that survives means the behaviour it breaks is not actually"
echo "tested. Add the case to docs/CASES.md -- not a test here."
exit 1
