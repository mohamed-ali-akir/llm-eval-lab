#!/usr/bin/env bash
# Stop hook : bloque la fin du tour si des changements existent et que la vérification échoue.
cd "$(dirname "$0")/../.." || exit 0
[ -z "$(git status --porcelain)" ] && exit 0
out=$(PYTHONIOENCODING=utf-8 .venv/Scripts/python scripts/check.py 2>&1)
code=$?
if [ $code -ne 0 ]; then
  echo "$out" | tail -40 >&2
  exit 2
fi
exit 0
