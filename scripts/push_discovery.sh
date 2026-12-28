#!/usr/bin/env bash
# Push the data commit of a discover run. A plain rebase is tried first. On a conflict, only these files are settled
# by rule, nothing else:
#   data.json, CATALOG.md, data/catalog.csv, data/ccn_ein.csv   generated: take the new main's copy, then rebuild them with `hpthub site`
#   hospitals.csv and the three discovery CSVs  written only by the run: keep the run's copy
# A conflict in any other file stops with an error for a person to look at. Everything that does not conflict is
# merged as usual, so other people's changes (a redacted snapshot, a rule) are kept. The rebuild is `site` only:
# `registry` could move a hospital to a website this run did not crawl.
set -u

RUN_OWNED="data/registry/hospitals.csv data/discovery/domains.csv data/discovery/hpt_txt_entries.csv data/discovery/hospital_mrfs.csv"
GENERATED="data.json CATALOG.md data/catalog.csv data/ccn_ein.csv"

rebase_in_progress() {
  [ -d "$(git rev-parse --git-path rebase-merge)" ] || [ -d "$(git rev-parse --git-path rebase-apply)" ]
}

resolve_conflicts() {
  while rebase_in_progress; do
    conflicts=$(git diff --name-only --diff-filter=U) || return 1
    [ -n "$conflicts" ] || return 1
    while IFS= read -r f; do
      case " $GENERATED " in *" $f "*) git checkout --ours -- "$f" || return 1 ;; *)  # --ours is the new main while rebasing
        case " $RUN_OWNED " in *" $f "*) git checkout --theirs -- "$f" || return 1 ;; *)
          echo "conflict in $f: it needs a person to settle it" >&2
          return 1 ;;
        esac ;;
      esac
      git add -- "$f" || return 1
    done <<< "$conflicts"
    GIT_EDITOR=true git rebase --continue && return 0
  done
  return 1
}

rebuild_failed() {
  echo "Catalog not pushed. The branch was rebased; inspect git status and finish the rebuild before retrying." >&2
  exit 1
}

for i in 1 2 3 4; do
  if git pull --rebase origin main; then
    git push && exit 0
  elif ! rebase_in_progress; then
    :  # the pull failed for another reason (network, remote): nothing to resolve, try again
  else
    resolve_conflicts || { git rebase --abort; exit 1; }
    python -m hpthub site || rebuild_failed
    git add -- $GENERATED || rebuild_failed
    git diff --cached --quiet
    case $? in
      0) ;;  # nothing to commit
      1) git commit -m "data: rebuilt after a rebase on the latest main" || rebuild_failed ;;
      *) rebuild_failed ;;
    esac
    git push && exit 0
  fi
  git rebase --abort 2>/dev/null
  sleep $((i * 10))
done
exit 1
