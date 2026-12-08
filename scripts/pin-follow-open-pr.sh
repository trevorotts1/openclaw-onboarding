#!/usr/bin/env bash
# pin-follow-open-pr.sh BRANCH TITLE BODY_FILE
#
# The PR door for the hourly pin followers. After the follower has pushed its bump
# branch, make sure exactly ONE OPEN pull request carries it:
#   * an OPEN pull request from BRANCH exists  -> update its title and body;
#   * none is open (never opened, or the last one MERGED or was CLOSED)
#                                              -> create a NEW pull request.
# It never edits a merged or closed pull request. The old door asked
# `gh pr view BRANCH`, which answers with the branch's most recent pull request
# whatever its state, so after a merge it retitled the merged pull request and the
# new bump had no open pull request (cc-pin-bump #4119, Dec 7-8 2026).
# Needs GH_TOKEN (the PIN_FOLLOW_TOKEN secret, so the new PR starts CI).
set -euo pipefail
branch="${1:?branch}"; title="${2:?title}"; body_file="${3:?body file}"
open_pr="$(gh pr list --head "$branch" --base main --state open --json number --jq '.[0].number // empty')"
if [ -n "$open_pr" ]; then
  gh pr edit "$open_pr" --title "$title" --body-file "$body_file"
  echo "updated the OPEN pin PR #$open_pr"
else
  gh pr create --base main --head "$branch" --title "$title" --body-file "$body_file"
  echo "no open PR from $branch: created a new one"
fi
