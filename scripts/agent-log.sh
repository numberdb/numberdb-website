#!/usr/bin/env bash

set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
cd "$here"

REPO="${NUMBERDB_AGENT_LOG_REPO:-git@github.com:numberdb/numberdb-agent-log.git}"
CHECKOUT="${NUMBERDB_AGENT_LOG:-$HOME/numberdb-agent-log}"
DRY=""
[ "${1:-}" = "--dry-run" ] && DRY=1

say() { printf '\n=== %s\n' "$*"; }

if [ ! -d "$CHECKOUT/.git" ]; then
	say "cloning $REPO into $CHECKOUT"
	[ -n "$DRY" ] || git clone -q "$REPO" "$CHECKOUT"
	[ -n "$DRY" ] || printf '# Run residue from the numberdb table pipeline\n\nWritten by `scripts/agent-log.sh` in numberdb-website. Not code, and not\npublished: the tables are the source of truth and the generators are public.\nWhat is here is the audit trail -- what each run cost and which model\nanswered, what triage decided, what the critiques found.\n' > "$CHECKOUT/README.md"
fi

say "copying the residue"
for path in agents/critiques agents/lessons; do
	[ -d "$path" ] || continue
	echo "  $path"
	[ -n "$DRY" ] || { mkdir -p "$CHECKOUT/$path"; cp -a "$path/." "$CHECKOUT/$path/"; }
done
[ -n "$DRY" ] || mkdir -p "$CHECKOUT/agents/runs" "$CHECKOUT/agents/table-ideas"
for file in agents/runs/COSTS.tsv agents/table-ideas/SKIPPED.md; do
	[ -f "$file" ] || continue
	echo "  $file"
	[ -n "$DRY" ] || cp -a "$file" "$CHECKOUT/$file"
done
#The verdicts and the batches, which are one file per run and per batch.
for file in agents/runs/*-verdict agents/table-ideas/BATCH-*.md; do
	[ -e "$file" ] || continue
	[ -n "$DRY" ] || cp -a "$file" "$CHECKOUT/$file"
done
echo "  $(ls agents/runs/*-verdict 2>/dev/null | wc -l) verdict(s), $(ls agents/table-ideas/BATCH-*.md 2>/dev/null | wc -l) batch(es)"

#Never the transcripts, and never a key: the residue is prose and numbers,
#but a transcript is whatever the run printed, and one printed a key once.
say "checking nothing secret is going with it"
if [ -n "$(find "$CHECKOUT" -name '*.log' -not -path '*/.git/*' -print -quit 2>/dev/null)" ]; then
	echo "Refusing: a transcript reached the checkout." >&2
	exit 3
fi
if grep -rlIE '(Bearer [A-Za-z0-9_-]{30,}|NUMBERDB_API_KEY=[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY)' \
		"$CHECKOUT" --exclude-dir=.git 2>/dev/null | head -1 | grep -q .; then
	echo "Refusing: something in the residue looks like a credential." >&2
	exit 3
fi
echo "  clean"

if [ -z "$DRY" ]; then
	say "committing"
	(
		cd "$CHECKOUT"
		git add -A
		if [ -n "$(git status --porcelain)" ]; then
			git commit -q -m "residue as of $(date -u +%Y-%m-%dT%H:%MZ)"
			git push -q origin HEAD 2>&1 | tail -2 || true
			echo "  pushed"
		else
			echo "  nothing changed"
		fi
	)
fi

say "preserving all transcripts; private research backups are managed separately"
echo "  $(du -sh agents/runs 2>/dev/null | cut -f1) left in agents/runs"
