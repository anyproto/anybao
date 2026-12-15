#!/usr/bin/env bash
# Where the weekly vendored check reports (.github/workflows/
# vendored-weekly.yml): ONE GitHub issue, opened, updated and closed here.
#
#   tools/vendored-issue.sh <report.md>
#
# The report is `tools/check_vendored.py --report`; its first line names
# the findings. New findings open the issue, or update it with a comment
# (a comment notifies, an edit does not). The same findings as last week
# change nothing. No findings close it. DRY_RUN=1 prints what it would do.
# Needs `gh` with GH_TOKEN; ASSIGNEE (optional) is a GitHub login; RUN_URL
# names the run.
set -euo pipefail

report=${1:?usage: tools/vendored-issue.sh <report.md>}
label=vendored-check
run() { if [ -n "${DRY_RUN:-}" ]; then echo "would run: $*"; else "$@"; fi; }

marker=$(head -n 1 "$report")
case $marker in
  "<!-- vendored-check: "*" -->") ;;
  *) echo "$report is not a report of tools/check_vendored.py" >&2; exit 1 ;;
esac
issue=$(gh issue list --state open --label "$label" --limit 1 --json number --jq '.[0].number // empty')

if [ "$marker" = "<!-- vendored-check:  -->" ]; then
  if [ -n "$issue" ]; then
    run gh issue close "$issue" --comment "The check finds nothing any more.${RUN_URL:+ $RUN_URL}"
  else
    echo "Nothing found, and no issue is open."
  fi
  exit 0
fi

if [ -z "$issue" ]; then
  run gh label create "$label" --force --color d93f0b \
    --description "Packages vendored into the guest kernel need attention"
  url=$(run gh issue create --title "Vendored guest packages need attention" \
    --label "$label" --body-file "$report")
  echo "$url"
  # a separate step: a login that cannot be assigned must not lose the issue
  if [ -n "${ASSIGNEE:-}" ]; then
    run gh issue edit "${url##*/}" --add-assignee "$ASSIGNEE"
  fi
  exit 0
fi

old=$(gh issue view "$issue" --json body --jq '.body' | head -n 1 | tr -d '\r')
if [ "$old" = "$marker" ]; then
  echo "Issue #$issue lists these findings already."
  exit 0
fi
run gh issue edit "$issue" --body-file "$report"
run gh issue comment "$issue" --body "The findings changed; the description above is current.${RUN_URL:+ $RUN_URL}"
