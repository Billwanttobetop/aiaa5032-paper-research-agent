#!/bin/sh
cd "$(dirname "$0")" || exit 1
sh scripts/bootstrap.sh
result=$?
if [ "$result" -eq 0 ]; then
  echo 'Setup complete. Double-click Start.command to open the app.'
fi
printf '\nPress Enter to close... '
read -r answer
exit "$result"
