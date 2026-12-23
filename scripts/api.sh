#!/usr/bin/env bash
# Helper for manual API checks: source this file, then call login / upload.
B=${B:-http://localhost:8000/api/v1}; J=${J:-$(mktemp)}
login() { rm -f "$J"; curl -s -c "$J" $B/auth/me >/dev/null; local c=$(grep csrftoken "$J" | awk '{print $7}')
  curl -s -b "$J" -c "$J" -H "X-CSRFToken: $c" -H "Content-Type: application/json" -d "{\"username\":\"${1:-demo}\",\"password\":\"${2:-demo12345}\"}" $B/auth/login >/dev/null; }
csrf() { grep csrftoken "$J" | awk '{print $7}'; }
upload() { local a=(); for f in "$@"; do a+=(-F "files=@$f"); done; curl -s -b "$J" -H "X-CSRFToken: $(csrf)" "${a[@]}" $B/documents; }
get() { curl -s -b "$J" "$B/$1"; }
