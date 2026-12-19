#!/bin/sh
# Guardrail: ADR file numbers are unique and every ADR-NNNN reference resolves.
set -eu

adr_dir="docs/adr"
status=0

numbers=$(ls "$adr_dir" | sed -n 's/^\([0-9][0-9][0-9][0-9]\)-.*\.md$/\1/p' | sort)
duplicates=$(printf '%s\n' "$numbers" | uniq -d)
if [ -n "$duplicates" ]; then
  echo "duplicate ADR numbers in $adr_dir: $duplicates" >&2
  status=1
fi

references=$(
  git grep -hoE 'ADR-[0-9]{4}' -- '*.md' '*.py' 2>/dev/null \
    | sed 's/^ADR-//' | sort -u
)
for number in $references; do
  if ! printf '%s\n' "$numbers" | grep -qx "$number"; then
    echo "ADR-$number is referenced but $adr_dir/$number-*.md does not exist" >&2
    status=1
  fi
done

exit "$status"
