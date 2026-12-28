#!/usr/bin/env bash
# Copy Todd's finished scores from the library to BOTH boxes' Pieces folders
# (~/MidiTutor Pieces), which the Score tab lists: Pinocchio over ssh, and this box
# (Solace) locally, so the two pickers list the same pieces (#6390). Run from Solace
# after adding or fixing a piece. The scores are copyrighted: they live in the local
# score library and are never committed. Only top-level *.musicxml/*.mxl (plus
# trust.json, the per-score badges, #9644, and versions.json, which groups one song's
# Easy / Harder / My mix files, #9627, and added.json, when each piece was added, #8269) are copied; the scanner's omr-*/ working
# folders, partial/ pages and *.pre-annotate.musicxml backups are skipped.
#
# Newer wins (#6390): a file is copied only when the destination lacks it or has an
# OLDER copy, and copies keep the library's time. --dry-run lists what would be copied and
# changes nothing.
# Newer is not enough for a score (#8535): a library file repaired after a fingering edit he saved
# on either box (written into that box's folder, #9988) is newer and lacks it. So a score is
# replaced only when it is still the copy last put there (review/mac-base/, shared with the Review
# app and push_repair.py, and review/solace-base/); before there is one, a version a repair started
# from (<piece>.pre-*) will do. Any other is listed and left alone; Review takes his edits on the
# Mac in when it opens. The replaced copy is kept, dated: in review/score-backups/ on the Mac, in
# score-backups/ here (a review folder here would turn this box's app into a Review mirror).
# SOLACE_PIECES='' skips this box; PINOCCHIO_HOST='' skips the Mac.
# Never call git/python3/cc on the Mac (no Xcode CLT: they pop an install dialog);
# only ls, cp, mv, rm, mkdir, md5 and BSD stat run there.
set -euo pipefail

DRY=0
[[ ${1:-} == --dry-run ]] && DRY=1

# The Mac's address lives in scripts/local_config.json (pinocchio_host; not in git).
config_host=$(sed -n 's/.*"pinocchio_host": *"\([^"]*\)".*/\1/p' "$(dirname "$0")/local_config.json" 2>/dev/null || true)
PINOCCHIO_HOST=${PINOCCHIO_HOST-$config_host}
LIBRARY=${LIBRARY:-/q/Personal/piano/library}
DEST=${PIECES_DEST:-MidiTutor Pieces}  # a scratch folder for tests
SOLACE_PIECES=${SOLACE_PIECES-$HOME/MidiTutor Pieces}

shopt -s nullglob nocaseglob
files=()
for f in "$LIBRARY"/*.musicxml "$LIBRARY"/*.mxl; do
  # Backups (*.pre-annotate.musicxml from annotate_scan.py, *.pre-<fix>.musicxml from hand fixes) are not pieces.
  # *-my-mix files are made on each box (mixes.json, #9627): never copied, so his own survives.
  [[ $f == *.pre-* || $f == *-my-mix.* ]] || files+=("$f")
done
(( ${#files[@]} )) || { echo "No scores in $LIBRARY." >&2; exit 1; }
for extra in trust.json versions.json added.json; do
  [[ -f "$LIBRARY/$extra" ]] && files+=("$LIBRARY/$extra")
done

# stale <mtimes-file>: print the library files the destination lacks or holds older.
# The mtimes file has one "<epoch seconds> <name>" line per destination file. Names
# match ignoring case: the Mac's disk treats Song.mxl and song.mxl as one file.
stale() {
  local f name mine theirs
  for f in "${files[@]}"; do
    name=${f##*/}
    mine=$(stat -c %Y "$f") || return 1
    theirs=$(awk -v n="$name" '{t=$1; sub(/^[0-9]+ /, ""); if (tolower($0) == tolower(n)) print t}' "$1")
    if [[ -z $theirs ]] || (( theirs < mine )); then printf '%s
' "$f"; fi
  done
}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
times=$work/times list=$work/list

# Pieces he added on Pinocchio itself (a MIDI import, #6309) come back to the library
# first, so this box lists them too. Test leftovers, backups and My mix files stay put,
# and so do names scp would read as a pattern ([, *, ?).
if [[ -n $PINOCCHIO_HOST ]]; then
  ssh "$PINOCCHIO_HOST" "ls -1 \"\$HOME/$DEST\"" > "$list"
  mapfile -t theirs < "$list"
  for name in "${theirs[@]}"; do
    [[ $name == *.musicxml || $name == *.mxl ]] || continue
    [[ $name == *.pre-* || $name == *-my-mix.* || $name == *[eE]2[eE]* || $name == *[][*?]* ]] && continue
    [[ -e "$LIBRARY/$name" ]] && continue
    echo "From Pinocchio: $name"
    if (( ! DRY )); then
      # Into a temp name first, so a broken transfer never leaves half a score in the library.
      scp -p "${PINOCCHIO_HOST}:$DEST/$name" "$work/pulled"
      mv "$work/pulled" "$LIBRARY/$name"
      files+=("$LIBRARY/$name")
    fi
  done
fi

word() { printf "'%s'" "${1//\'/\'\\\'\'}"; }  # one shell word for the Mac

# Each box: run a command in its pieces folder (md5 -q FILE prints a hash), and put a file there.
# scp speaks SFTP (OpenSSH 9+): the remote path is taken literally, no shell quoting.
on_mac() { ssh "$PINOCCHIO_HOST" "cd \"\$HOME/$DEST\" && PATH=\"\$PATH:/sbin\" && $1" < /dev/null; }
to_mac() { scp -p "$1" "${PINOCCHIO_HOST}:$DEST/$2"; }
on_solace() { (cd "$SOLACE_PIECES" && md5() { md5sum < "$2" | cut -d' ' -f1; } && eval "$1"); }
to_solace() { cp -p "$1" "$SOLACE_PIECES/$2"; }

# known_copy <base folder> <name> <md5>: is that still the version last put there (or repaired from)? $match is our copy of it.
known_copy() {
  local g from=("$1/$2")
  [[ -f $1/$2 ]] || from=("$LIBRARY/${2%.*}".pre-*)
  for g in "$LIBRARY/$2" "${from[@]}"; do
    if [[ -f $g && $(md5sum < "$g") == "$3 "* ]]; then match=$g; return 0; fi
  done
  return 1
}

# remember <base folder> <library file> [<our copy of what it replaced>]: that is what the box has now. Dated
# now, not with the library's time: Review counts the edits that came in after it.
# The one it replaced is kept in sent/: the Mac app can still have it open (keepEdits.ts).
remember() {
  local name=${2##*/}
  mkdir -p "$1/sent"
  if [[ -n ${3:-} ]]; then cp "$3" "$1/sent/${name%.*}.$(md5sum < "$3" | cut -c1-8).${name##*.}"; fi
  cp "$2" "$1/$name"
}

# his_marks <name>: has he set fingers or ties on it in the Mac app? Then Review sends it: it can tell when the
# library's copy has lost one, and this script can't.
his_marks() {
  local log=$LIBRARY/review/${1%.*}.events.jsonl found=0
  [[ -e $log ]] || return 1
  grep -Eq '"kind": *"fingering"' "$log" || found=$?
  (( found != 1 ))  # 1 = none; 2 = it can't be read, which is not none
}

# overlay_state <name>: ok | no-overlay | no-scan, for the library's copy of that score.
overlay_state() {
  local lib=$LIBRARY
  if command -v cygpath > /dev/null; then lib=$(cygpath -m "$lib"); fi
  MIDITUTOR_LIBRARY=$lib python "$(dirname "$0")/deliver_piece.py" --overlay-state "$1" | cut -f1 | tr -d '\r'
}

stamp=$(date +%Y-%m-%d-%H%M%S)

# copy_to <mac|solace> <what to call it> <hidden name for a file on its way> <backups folder>: copies the files in $list.
copy_to() {
  local box=$1 where=$2 next=$3$stamp-$$ backups=$4 base=$LIBRARY/review/$1-base
  local f i name sum was there kept ready todo match state scores=() plain=() theirs=() ours=() changed=() his=() unseen=() noscan=()
  mapfile -t todo < "$list"
  for f in "${todo[@]}"; do
    name=${f##*/}
    if [[ $name == *.json ]]; then plain+=("$f"); continue; fi
    there=./$(word "$name")
    sum=$("on_$box" "if [ -e $there ]; then md5 -q $there; else echo none; fi")
    if [[ $box == mac && $sum != none ]] && his_marks "$name"; then his+=("$name"); continue; fi
    match=
    # A scanned piece is new to a box only with its overlay ready in Review (#8789): deliver_piece.py.
    if [[ $sum == none ]]; then
      state=$(overlay_state "$name") || state=
      case $state in
        ok) ;;
        no-scan) noscan+=("$name") ;;
        *) unseen+=("$name"); continue ;;
      esac
    fi
    if [[ $sum == none ]] || known_copy "$base" "$name" "$sum"; then scores+=("$f"); theirs+=("$sum"); ours+=("$match"); else changed+=("$name"); fi
  done
  echo "To $where: $(( ${#scores[@]} + ${#plain[@]} )) to copy"
  for f in "${scores[@]}" "${plain[@]}"; do echo "  ${f##*/}"; done
  if (( ${#changed[@]} )); then
    echo "Not copied, changed on $where since we last sent it: ${#changed[@]}"
    printf '  %s\n' "${changed[@]}"
  fi
  if (( ${#his[@]} )); then
    echo "Not copied, he has set fingers or ties on it: Review sends it when it opens: ${#his[@]}"
    printf '  %s\n' "${his[@]}"
  fi
  if (( ${#unseen[@]} )); then
    echo "Not copied, scanned but no overlay in Review yet (scripts/deliver_piece.py <slug> go): ${#unseen[@]}"
    printf '  %s\n' "${unseen[@]}"
  fi
  if (( ${#noscan[@]} )); then
    echo "New with no scan on file, not checked for review: ${#noscan[@]}"
    printf '  %s\n' "${noscan[@]}"
  fi
  if (( DRY )); then return 0; fi
  for f in "${plain[@]}"; do "to_$box" "$f" "${f##*/}"; done
  for i in "${!scores[@]}"; do
    f=${scores[i]} name=${scores[i]##*/} was=${theirs[i]}
    there=./$(word "$name") kept=$backups/$(word "${name%.*}.$stamp.${name##*.}")
    sum=$(md5sum < "$f")
    # Looked at again right before the swap: he may have tapped a note meanwhile.
    if [[ $was == none ]]; then ready="[ ! -e $there ]"
    else ready="mkdir -p $backups && cp -p $there $kept && [ \"\$(md5 -q $there)\" = $was ]"; fi
    if "to_$box" "$f" "$next" &&
       "on_$box" "if [ \"\$(md5 -q $next)\" = ${sum%% *} ] && $ready; then mv $next $there; else rm -f $next; exit 45; fi"; then
      remember "$base" "$f" "${ours[i]}"
    else
      echo "Not copied, it changed on $where just now or the copy failed: $name" >&2
    fi
  done
}

if [[ -n $SOLACE_PIECES ]]; then
  if (( DRY )) && [[ ! -d $SOLACE_PIECES ]]; then SOLACE_PIECES=$work; else mkdir -p "$SOLACE_PIECES"; fi
  : > "$times"
  for g in "$SOLACE_PIECES"/*; do
    [[ -f $g ]] || continue
    t=$(stat -c %Y "$g")
    echo "$t ${g##*/}" >> "$times"
  done
  # A copy that is the library's now is one we put there: from here on, a difference is a change made there.
  for f in "${files[@]}"; do
    if (( ! DRY )) && [[ $f != *.json ]] && cmp -s "$f" "$SOLACE_PIECES/${f##*/}"; then remember "$LIBRARY/review/solace-base" "$f"; fi
  done
  stale "$times" > "$list"
  copy_to solace Solace .incoming- score-backups
fi

if [[ -n $PINOCCHIO_HOST ]]; then
  # Any failure here (the folder, or a file's time) stops the run rather than reading as
  # "missing" and overwriting a newer copy. ./ keeps a name like -x.mxl from reading as a flag.
  ssh "$PINOCCHIO_HOST" "set -e; mkdir -p \"\$HOME/$DEST/review\"; cd \"\$HOME/$DEST\"; for g in *; do if [ -f \"\$g\" ]; then /usr/bin/stat -f '%m %N' \"./\$g\"; fi; done" > "$list"
  sed 's|^\([0-9]*\) \./|\1 |' "$list" > "$times"
  stale "$times" > "$list"
  copy_to mac "the Mac" review/.incoming- review/score-backups
  # Scan review (#9666): layouts, event logs, proposals and the system crops, so his
  # Review tab works on Pinocchio. Its review/outbox.jsonl is never overwritten
  # (the desk app pulls it); the desk's own pushes keep this current after that.
  review=("$LIBRARY"/review/*.layout.json "$LIBRARY"/review/*.events.jsonl "$LIBRARY"/review/*.proposals)
  if (( ! DRY && ${#review[@]} )); then
    scp -r -q "${review[@]}" "${PINOCCHIO_HOST}:$DEST/review/"
    if [[ -d "$LIBRARY/review-pages" ]]; then scp -r -q "$LIBRARY/review-pages" "${PINOCCHIO_HOST}:$DEST/"; fi
  fi
fi
