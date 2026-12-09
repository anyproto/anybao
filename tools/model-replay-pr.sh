#!/usr/bin/env bash
# The failure path of the nightly model replay (ADR-037 §4,
# .github/workflows/model-nightly.yml): turn a failed batch into a pull
# request that pins its seed in runtime/model/seeds.txt.
#
#   tools/model-replay-pr.sh <replay.log>
#
# The log is the output of `machine_matches_the_model`; a batch that
# failed on a state wrote `MODEL_REPLAY_FAILED seed=<seed> traces=<n>`.
# Always exits non-zero: the caller's job stays red. DRY_RUN=1 prints
# what it would do and changes nothing. Needs `gh` with GH_TOKEN;
# REVIEWER (optional) is asked for a review; RUN_URL names the run.
set -euo pipefail

log=${1:?usage: tools/model-replay-pr.sh <replay.log>}
seeds=runtime/model/seeds.txt
run() { if [ -n "${DRY_RUN:-}" ]; then echo "would run: $*"; else "$@"; fi; }

line=$(grep -m1 -oE 'MODEL_REPLAY_FAILED seed=0x[0-9a-f]+ traces=[0-9]+' "$log" || true)
if [ -z "$line" ]; then
  echo "The replay failed without a seed line: not a difference between the machine and the model."
  echo "Look at the log (a build error, or no quint on PATH)."
  exit 1
fi
seed=${line#*seed=}
seed=${seed%% *}
echo "The replay failed with seed $seed."

if grep -qE "^$seed([[:space:]]|\$)" "$seeds"; then
  echo "The seed is pinned in $seeds already: the fix is still open."
  exit 1
fi

# one alarm at a time: a second failing seed goes to the open pull request
open=$(gh pr list --state open --json number,headRefName \
  --jq '[.[] | select(.headRefName | startswith("model-replay/"))][0].number // empty')
if [ -n "$open" ]; then
  echo "Pull request #$open is open for an earlier seed: adding this seed there as a comment."
  run gh pr comment "$open" --body "The nightly replay failed again, with the seed \`$seed\`${RUN_URL:+ ($RUN_URL)}. Reproduce: \`QUINT_SEED=$seed make test-model\`."
  exit 1
fi

branch="model-replay/$seed"
body=$(mktemp)
cat > "$body" <<EOF
The nightly replay of the trigger model found a trace where the Rust state machine (\`anyrt_triggers::machine::Device\`) and the Quint model (\`runtime/model/spec/triggers.qnt\`) differ.

- Seed: \`$seed\` (one batch of 500 traces of 30 steps)${RUN_URL:+
- Run: $RUN_URL}
- Reproduce: \`QUINT_SEED=$seed make test-model\` (add \`QUINT_VERBOSE=1\` for the steps)

This pull request adds the seed to \`runtime/model/seeds.txt\`, so \`pinned_seeds_pass\` replays it on every run. The check \`model\` fails on this branch until the cause is fixed.

What to do:

1. Find which side is wrong. The log below shows the first state that differs: the model's value and the machine's.
2. Fix the machine, or the model with its driver arm in \`runtime/model/tests/replay.rs\`, in this branch.
3. Keep the seed line. It is the regression case.

CI does not start by itself on a pull request that a workflow opened. Push a commit, or close and reopen the pull request, to run the checks.

<details><summary>The end of the replay log</summary>

\`\`\`
$(sed 's/\x1b\[[0-9;]*m//g' "$log" | tail -n 60)
\`\`\`

</details>
EOF

run git switch -c "$branch"
if [ -n "${DRY_RUN:-}" ]; then
  echo "would add to $seeds: $seed  # failed $(date -u +%F)"
  echo "--- pull request body:"; cat "$body"
else
  printf '%s  # failed %s in the nightly replay\n' "$seed" "$(date -u +%F)" >> "$seeds"
  git -c user.name="github-actions[bot]" \
    -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
    commit -q -m "model: pin the seed $seed that fails the replay" "$seeds"
fi
run git push -q origin "$branch"
# shellcheck disable=SC2086
run gh pr create --base main --head "$branch" \
  --title "model: the replay fails with seed $seed" \
  --body-file "$body" ${REVIEWER:+--reviewer "$REVIEWER"}
exit 1
