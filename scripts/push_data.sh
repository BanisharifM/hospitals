#!/usr/bin/env bash
# Push the bot's data commit with a plain rebase. A conflict means someone edited the same file, so it is not
# settled in favour of either side: the rebase is aborted, tried again later, and the script fails if it never works.
set -u

for i in 1 2 3 4; do
  git pull --rebase origin main && git push && exit 0
  git rebase --abort 2>/dev/null
  sleep $((i * 10))
done
exit 1
