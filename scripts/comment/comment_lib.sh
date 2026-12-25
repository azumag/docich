# broadcast/comment_lib.sh - コメント再生・生成の関数ライブラリ (source される)
_COMMENT_DOCICH_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"


_comment_weather_audio_sidecar_path() {
	local base="$1"
	case "$base" in *.txt) base="${base%.txt}" ;; *.playing) base="${base%.playing}" ;; esac
	printf '%s.weather_audio.json' "$base"
}

_comment_weather_audio_managed() {
	local target="$1" sidecar
	sidecar=$(_comment_weather_audio_sidecar_path "$target")
	case "$target" in *_weather_audio_item.txt|*_weather_audio_item.playing) return 0 ;; esac
	[ -e "$sidecar" ] || [ -L "$sidecar" ]
}

_comment_weather_audio_finish() {
	local target="$1" outcome="${2:-failure}" result
	result=$(python3 "${_COMMENT_DOCICH_ROOT:-.}/src/docich/weather_audio_consumer.py" finish \
		--queue-dir "$COMMENT_QUEUE_DIR" "$target" "$outcome" 2>/dev/null) || return 1
	printf '%s' "$result" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("status", ""), end="")' 2>/dev/null
}


_comment_runtime_fence_path() {
	local base="$1"
	case "$base" in *.txt) base="${base%.txt}" ;; *.playing) base="${base%.playing}" ;; esac
	printf '%s.runtime_fence.json' "$base"
}

_comment_runtime_fence_valid() {
	local target="$1" fence
	if _comment_weather_audio_managed "$target"; then
		python3 "${_COMMENT_DOCICH_ROOT:-.}/src/docich/weather_audio_consumer.py" check \
			--queue-dir "$COMMENT_QUEUE_DIR" "$target" >/dev/null 2>&1
		return $?
	fi
	fence=$(_comment_runtime_fence_path "$target")
	case "$target" in *_hanjuku_commentary.txt|*_hanjuku_commentary.playing|*_hanjuku:commentary.txt|*_hanjuku:commentary.playing|*_trpg:*.txt|*_trpg:*.playing|*_chart:chart-659.txt|*_chart:chart-659.playing) ;; *)
		[ -e "$fence" ] || [ -L "$fence" ] || return 0 ;;
	esac
	python3 "${_COMMENT_DOCICH_ROOT:-.}/src/docich/runtime_audio_fence.py" check \
		"${SOREN_ACTIVE_GAME_CONTEXT_FILE:-/home/ubuntu/docich/run-soren-live/game_switch.json}" "$target"
}

_recover_orphan_comment_playing_file() {
	local orphan="$1" now mtime age recovered
	[ -f "$orphan" ] || return 0
	now=$(date +%s)
	mtime=$(stat -f %m "$orphan" 2>/dev/null) \
		|| mtime=$(stat -c %Y "$orphan" 2>/dev/null) \
		|| mtime="$now"
	age=$((now - mtime))
	# 直近で生成された .playing はリネーム直後の可能性があるためスキップ
	if [ "$age" -lt 30 ]; then
		return 0
	fi
	recovered="${orphan%.playing}.txt"
	if _comment_weather_audio_managed "$orphan"; then
		# Once claimed, a worker crash leaves playback uncertain. Preserve the
		# at-most-once contract: write interrupted and never put it back in FIFO.
		if python3 "${_COMMENT_DOCICH_ROOT:-.}/src/docich/weather_audio_consumer.py" recover \
			--queue-dir "${COMMENT_QUEUE_DIR:-tmp/.comment_queue}" "$orphan" >/dev/null 2>&1; then
			rm -f "$orphan" "$(_comment_weather_audio_sidecar_path "$orphan")"
			echo "[_play_comment_queue $(date '+%H:%M:%S') PID=${_cp_my_pid:-$$}] weather_corner孤児をinterruptedとして確定: $(basename "$orphan")" >> tmp/.say_queue/debug.log
		else
			echo "[_play_comment_queue $(date '+%H:%M:%S') PID=${_cp_my_pid:-$$}] weather_corner孤児のreceipt更新待ち: $(basename "$orphan")" >> tmp/.say_queue/debug.log
		fi
		return 0
	fi
	if mv "$orphan" "$recovered" 2>/dev/null; then
		echo "[_play_comment_queue $(date '+%H:%M:%S') PID=${_cp_my_pid:-$$}] リカバリ: $orphan → $recovered" >> tmp/.say_queue/debug.log
	fi
	return 0
}

_recover_orphan_comment_playing_files() {
	local dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}" orphan has_playing=0
	[ -d "$dir" ] || return 0
	if ! shopt -q failglob; then
		for orphan in "$dir"/*.playing; do
			if [ -f "$orphan" ]; then
				has_playing=1
				break
			fi
		done
		[ "$has_playing" -eq 1 ] || return 0
	fi
	# コメント用 say_enqueue が動作中なら .playing は現役の可能性が高いので触らない
	if pgrep -f "say_enqueue.sh --no-preempt .*\\.comment_queue/.*\\.playing" >/dev/null 2>&1; then
		return 0
	fi
	if shopt -q failglob; then
		while IFS= read -r orphan; do
			_recover_orphan_comment_playing_file "$orphan"
		done < <(find "$dir" -maxdepth 1 -name '*.playing' ! -name '.*' -print 2>/dev/null || true)
	else
		for orphan in "$dir"/*.playing; do
			[ -f "$orphan" ] || continue
			_recover_orphan_comment_playing_file "$orphan"
		done
	fi
}

_comment_speaker_sidecar_candidates() {
	local target="$1" original="${2:-}" base=""
	[ -n "$target" ] || return 0
	printf '%s\n' "${target}.speaker"
	case "$target" in
	*.playing)
		base="${target%.playing}"
		printf '%s\n' "${base}.speaker" "${base}.txt.speaker"
		;;
	*.txt)
		base="${target%.txt}"
		printf '%s\n' "${base}.speaker"
		;;
	esac
	if [ -n "$original" ] && [ "$original" != "$target" ]; then
		printf '%s\n' "${original}.speaker"
		case "$original" in
		*.txt) printf '%s\n' "${original%.txt}.speaker" ;;
		esac
	fi
}

_comment_read_speaker_override() {
	local target="$1" original="${2:-}" sidecar value
	while IFS= read -r sidecar; do
		[ -n "$sidecar" ] || continue
		[ -f "$sidecar" ] || continue
		value=$(cat "$sidecar" 2>/dev/null | tr -d '[:space:]')
		[ -n "$value" ] || continue
		printf '%s' "$value"
		return 0
	done < <(_comment_speaker_sidecar_candidates "$target" "$original" | awk '!seen[$0]++')
	return 1
}

_comment_clear_speaker_sidecars() {
	local target="$1" original="${2:-}" sidecar
	rm -f "$(_comment_runtime_fence_path "$target")"
	rm -f "${target%.*}.dedup_key" 2>/dev/null || true
	while IFS= read -r sidecar; do
		[ -n "$sidecar" ] || continue
		rm -f "$sidecar" 2>/dev/null || true
	done < <(_comment_speaker_sidecar_candidates "$target" "$original" | awk '!seen[$0]++')
}

_comment_playback_context_label() {
	local target="$1" sidecar label base
	if _comment_weather_audio_managed "$target"; then
		printf '%s' "weather_corner"
		return 0
	fi
	sidecar=$(_comment_meta_sidecar_path "$target")
	if [ -f "$sidecar" ]; then
		label=$(python3 - "$sidecar" <<'PY' 2>/dev/null
import json
import sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        data = json.load(f)
except Exception:
    data = {}
print(data.get("contextLabel") or data.get("sourceLabel") or "", end="")
PY
)
		[ -n "$label" ] && { printf '%s' "$label"; return 0; }
	fi
	base=$(basename "$target")
	case "$base" in
	*improve_progress*)         printf '%s' "improve_progress" ;;
	*soren91_ranking_comment*) printf '%s' "soren91:ranking_comment" ;;
	*soren91_midgame_comment*)  printf '%s' "soren91:midgame_comment" ;;
	*soren91_beat_comment*)     printf '%s' "soren91:beat_comment" ;;
	*hanjuku_terminal*)        printf '%s' "hanjuku_terminal" ;;
	*crypto_paper*)             printf '%s' "crypto_paper" ;;
	*)                         printf '%s' "comment" ;;
	esac
}

_comment_playback_overlay_title() {
	local label="${1:-comment}"
	case "$label" in
	improve_progress)          printf '%s' "改善進捗 playback" ;;
	system_progress)           printf '%s' "システム進捗 playback" ;;
	wildcard_progress)         printf '%s' "wildcard進捗 playback" ;;
	monitor_report)            printf '%s' "監視レポート playback" ;;
	meriken_time)              printf '%s' "メリケンAI告知 playback" ;;
	soren91:ranking_comment)   printf '%s' "ランキングコメント playback" ;;
	soren91:midgame_comment)   printf '%s' "試合中実況 playback" ;;
	soren91:beat_comment)      printf '%s' "メリケンAIひとこと playback" ;;
	soren91:*)                 printf '%s' "メリケンAIコメント playback" ;;
	hanjuku_terminal)          printf '%s' "半熟英雄終了結果 playback" ;;
	crypto_paper)              printf '%s' "PAPERコーナー playback" ;;
	comment)                   printf '%s' "コメント返信 playback" ;;
	*)                         printf '%s' "${label} playback" ;;
	esac
}

_comment_has_bilingual_speech() {
	local target="$1" sidecar
	sidecar=$(_comment_meta_sidecar_path "$target")
	[ -s "$sidecar" ] || return 1
	python3 "$_COMMENT_DOCICH_ROOT/src/docich/comment/bilingual.py" has-speech "$sidecar" >/dev/null 2>&1
}

_comment_declares_bilingual_speech() {
	local target="$1" sidecar
	sidecar=$(_comment_meta_sidecar_path "$target")
	[ -s "$sidecar" ] || return 1
	python3 - "$sidecar" <<'PY' >/dev/null 2>&1
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)
except Exception:
    raise SystemExit(1)
raise SystemExit(0 if data.get("bilingual") is True else 1)
PY
}

_comment_play_japanese_translation_fallback() {
	local target="$1" speaker="${2:-}" context_label="${3:-comment}"
	local sidecar japanese_file
	sidecar=$(_comment_meta_sidecar_path "$target")
	japanese_file=$(mktemp "${TMPDIR:-/tmp}/soren_comment_ja_XXXXXXXX" 2>/dev/null || true)
	[ -n "$japanese_file" ] || return 1
	if ! python3 "$_COMMENT_DOCICH_ROOT/src/docich/comment/bilingual.py" extract-language "$sidecar" ja >"$japanese_file" 2>/dev/null || [ ! -s "$japanese_file" ]; then
		rm -f "$japanese_file"
		return 1
	fi
	SAY_VOICEVOX_SPEAKER_OVERRIDE="${speaker:-}" \
		SAY_CONTEXT_LABEL="${context_label}:ja-fallback" \
		"$_COMMENT_DOCICH_ROOT/scripts/audio/say_enqueue.sh" --no-preempt "$japanese_file" "$RADIO_SAY_RATE" 0
	local playback_rc=$?
	rm -f "$japanese_file"
	return "$playback_rc"
}

_comment_play_bilingual_speech() {
	local target="$1" speaker="${2:-}" context_label="${3:-comment}"
	local sidecar combined_wav bundle_dir
	sidecar=$(_comment_meta_sidecar_path "$target")
	combined_wav=$(mktemp "${TMPDIR:-/tmp}/soren_comment_bilingual_XXXXXXXX" 2>/dev/null || true)
	[ -n "$combined_wav" ] || return 1
	bundle_dir="${combined_wav}.bundle"

	if ! BILINGUAL_TTS_HELPER="${BILINGUAL_TTS_HELPER:-$_COMMENT_DOCICH_ROOT/src/docich/comment/bilingual.py}" \
		SAY_VOICEVOX_SPEAKER_OVERRIDE="${speaker:-}" \
		SAY_CONTEXT_LABEL="$context_label" \
		"$_COMMENT_DOCICH_ROOT/scripts/audio/bilingual_comment_tts.sh" -o "$combined_wav" --bundle-dir "$bundle_dir" "$sidecar" "$RADIO_SAY_RATE"; then
		echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 英語翻訳＋日本語返信の事前合成失敗 → 日本語返信のみVOICEVOX fallback: $target" >>tmp/.say_queue/debug.log
		rm -f "$combined_wav"
		rm -rf "$bundle_dir" 2>/dev/null || true
		_comment_play_japanese_translation_fallback "$target" "$speaker" "$context_label" >/dev/null 2>&1 || true
		return 1
	fi

	local playback_rc=1
	if [ -s "$bundle_dir/playlist.txt" ] && [ -s "$bundle_dir/captions.txt" ] \
		&& [ -s "$bundle_dir/translations.json" ]; then
		# ラジオの deferred と同じバンドル再生: セグメント境界ごとにキャプションを同期する。
		# バイリンガル返信は英語テキストが既にあるため、翻訳 API を呼ばず表示テキストを直接渡す。
		DOCICH_CC_TRANSLATIONS_FILE="$bundle_dir/translations.json" \
		SAY_CONTEXT_LABEL="${context_label}:bilingual" SAY_CHUNK_GAP_SEC=0 \
			"$_COMMENT_DOCICH_ROOT/scripts/audio/say_enqueue.sh" --no-preempt --wav-playlist "$bundle_dir/playlist.txt" \
			--caption-chunks "$bundle_dir/captions.txt" "$target" "$RADIO_SAY_RATE" 0
		playback_rc=$?
	else
		# 古い runtime との互換: バンドルが作れない場合は結合 WAV をそのまま再生する。
		SAY_CONTEXT_LABEL="${context_label}:bilingual" \
			"$_COMMENT_DOCICH_ROOT/scripts/audio/say_enqueue.sh" --no-preempt --wav "$combined_wav" "$RADIO_SAY_RATE" 0
		playback_rc=$?
	fi
	rm -f "$combined_wav"
	rm -rf "$bundle_dir" 2>/dev/null || true
	return "$playback_rc"
}

_comment_improve_progress_key() {
	python3 - "${IMPROVE_STATE_FILE:-tmp/state/improve_state.json}" <<'PY' 2>/dev/null
import json
import sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)
except Exception:
    data = {}
pid = str(data.get("pid") or "0")
started = str(data.get("started_at") or "0")
print(f"{pid}:{started}", end="")
PY
}

_comment_improve_progress_marker_file() {
	printf '%s' "${IMPROVE_AUDIO_SUMMARY_PLAYED_MARKER:-tmp/state/improve_progress_audio_played}"
}

_comment_improve_progress_already_played() {
	local key marker
	key=$(_comment_improve_progress_key)
	[ -n "$key" ] || return 1
	marker=$(_comment_improve_progress_marker_file)
	[ "$(cat "$marker" 2>/dev/null || true)" = "$key" ]
}

_comment_mark_improve_progress_played() {
	local key marker
	key=$(_comment_improve_progress_key)
	[ -n "$key" ] || return 0
	marker=$(_comment_improve_progress_marker_file)
	mkdir -p "$(dirname "$marker")" 2>/dev/null || true
	printf '%s' "$key" >"$marker" 2>/dev/null || true
}

_comment_queue_priority() {
	local target="$1" label
	label=$(_comment_playback_context_label "$target" 2>/dev/null || printf '%s' "comment")
	case "$label" in
	soren91:ranking_comment) printf '%s' "00" ;;
	soren91:midgame_comment)  printf '%s' "10" ;;
	*)                       printf '%s' "20" ;;
	esac
}

_comment_queue_ordered_files() {
	local dir="${COMMENT_QUEUE_DIR:-tmp/.comment_queue}" candidate has_candidate=0
	[ -d "$dir" ] || return 0
	if ! shopt -q failglob; then
		for candidate in "$dir"/*.txt "$dir"/.*.txt "$dir"/.txt; do
			[ -f "$candidate" ] || continue
			[ -L "$candidate" ] && continue
			[ "${candidate##*/}" = "played_hashes.txt" ] && continue
			has_candidate=1
			break
		done
		[ "$has_candidate" -eq 1 ] || return 0
	fi
	find "$dir" -maxdepth 1 -type f -name '*.txt' ! -name 'played_hashes.txt' -print 2>/dev/null |
	while IFS= read -r qf; do
		[ -f "$qf" ] || continue
		printf '%s\t%s\n' "$(_comment_queue_priority "$qf")" "$qf"
	done |
	sort -k1,1 -k2,2 |
	cut -f2- || true
}

_comment_audio_ttl_expired() {
	local target="$1" ttl="${COMMENT_AUDIO_ITEM_TTL_SEC:-1800}" now mtime
	case "$ttl" in ''|*[!0-9]*) ttl=1800 ;; esac
	[ "$ttl" -gt 0 ] || return 1
	now=$(date +%s)
	mtime=$(stat -f %m "$target" 2>/dev/null) \
		|| mtime=$(stat -c %Y "$target" 2>/dev/null) \
		|| mtime="$now"
	case "$mtime" in ''|*[!0-9]*) mtime="$now" ;; esac
	[ $((now - mtime)) -gt "$ttl" ]
}

_play_comment_queue() {
	# debug.log ローテーション (500行超→200行に切り詰め)
	local dbg="tmp/.say_queue/debug.log"
	if [ -f "$dbg" ] && [ "$(wc -l < "$dbg")" -gt 500 ]; then
		tail -200 "$dbg" > "${dbg}.tmp" && mv "${dbg}.tmp" "$dbg"
	fi
	_recover_orphan_comment_playing_files
	for qf in $(_comment_queue_ordered_files); do
		if [ -f "$qf" ]; then
			if _comment_audio_ttl_expired "$qf"; then
				local _weather_expire_pending=0
				if _comment_weather_audio_managed "$qf"; then
					_comment_weather_audio_finish "$qf" failure >/dev/null 2>&1 || _weather_expire_pending=1
				fi
				echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] TTL失効で再生せず破棄: $qf" >> tmp/.say_queue/debug.log
				_broadcast_clear_expected_mode "$qf" 2>/dev/null || true
				_comment_clear_generation_meta "$qf" 2>/dev/null || true
				_comment_clear_speaker_sidecars "$qf" 2>/dev/null || true
				if [ "$_weather_expire_pending" -eq 0 ]; then
					rm -f "$qf"
				else
					mv "$qf" "${qf%.txt}.playing" 2>/dev/null || true
				fi
				continue
			fi
			if ! _comment_runtime_fence_valid "$qf"; then
				local _weather_reject_pending=0
				if _comment_weather_audio_managed "$qf"; then
					_comment_weather_audio_finish "$qf" failure >/dev/null 2>&1 || _weather_reject_pending=1
				fi
				_broadcast_clear_expected_mode "$qf" 2>/dev/null || true
				_comment_clear_generation_meta "$qf" 2>/dev/null || true
				_comment_clear_speaker_sidecars "$qf" 2>/dev/null || true
				if [ "$_weather_reject_pending" -eq 0 ]; then
					rm -f "$qf"
				else
					mv "$qf" "${qf%.txt}.playing" 2>/dev/null || true
				fi
				continue
			fi
			local expected_mode="" current_mode=""
			expected_mode=$(_broadcast_read_expected_mode "$qf" 2>/dev/null || true)
			current_mode=$(_broadcast_host_mode 2>/dev/null || printf '%s' "main")
				if [ -n "$expected_mode" ] && [ "$expected_mode" != "$current_mode" ]; then
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] mode不一致で破棄: $qf expected=$expected_mode current=$current_mode" >> tmp/.say_queue/debug.log
					_broadcast_clear_expected_mode "$qf" 2>/dev/null || true
					_comment_clear_generation_meta "$qf" 2>/dev/null || true
					_comment_clear_speaker_sidecars "$qf" 2>/dev/null || true
					rm -f "$qf"
					continue
				fi

			# 重複チェック: 同じ内容を再度再生しない
			local file_hash
			if declare -F _comment_hash_file >/dev/null 2>&1; then
				file_hash=$(_comment_hash_file "$qf" 2>/dev/null || true)
			elif command -v md5 >/dev/null 2>&1; then
				file_hash=$(md5 -q "$qf" 2>/dev/null || true)
			else
				file_hash=$(md5sum "$qf" 2>/dev/null | awk '{print $1}' || true)
			fi
			# Scope-aware dedup: when the producer persisted a dedup identity
			# (e.g. TRPG narration with a dedup_scope), use it instead of the raw
			# content hash. This keeps same-text retry suppression within one
			# occurrence while letting a legitimate repeat in a later scene/run be
			# spoken instead of dropped as a duplicate.
			local dedup_key="$file_hash"
			local _dedup_key_sidecar="${qf%.*}.dedup_key"
			if [ -r "$_dedup_key_sidecar" ]; then
				local _stored_dedup_key
				_stored_dedup_key=$(tr -d '[:space:]' < "$_dedup_key_sidecar" 2>/dev/null || true)
				[ -n "$_stored_dedup_key" ] && dedup_key="$_stored_dedup_key"
			fi
			local _comment_context_label_for_dedupe=""
			_comment_context_label_for_dedupe=$(_comment_playback_context_label "$qf" 2>/dev/null || printf '%s' "comment")
			local _skip_duplicate_check=0
			case "$_comment_context_label_for_dedupe" in
			soren91:ranking_comment|soren91:midgame_comment) _skip_duplicate_check=1 ;;
			weather_corner) _skip_duplicate_check=1 ;;
			# crypto_paper (docich PAPER corner) already carries its own durable,
			# never-expiring per-announcement dedupe upstream (event_id ->
			# receipt marker in _enqueue_audio_delivery), so a queue file here
			# is always a genuinely new, once-only announcement. Deterministic
			# fallback narration can legitimately produce byte-identical text
			# across two different real announcements (e.g. unchanged trading
			# facts, or public data unavailable both times); this content-hash
			# dedupe has no notion of "occasion" and would otherwise drop the
			# later one as a false-positive replay (2026-09-18 outage: every
			# delivery in a 10-minute corner test was skipped this way).
			# Hanjuku terminal deliveries carry a run-scoped durable receipt upstream.
			# Identical summaries from different finished runs are separate events.
			hanjuku_terminal) _skip_duplicate_check=1 ;;
			crypto_paper) _skip_duplicate_check=1 ;;
			esac
				if [ "$_comment_context_label_for_dedupe" = "improve_progress" ] && _comment_improve_progress_already_played; then
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] improve_progress重複スキップ: $qf" >> tmp/.say_queue/debug.log
					_broadcast_clear_expected_mode "$qf" 2>/dev/null || true
					_comment_clear_generation_meta "$qf" 2>/dev/null || true
					_comment_clear_speaker_sidecars "$qf" 2>/dev/null || true
					rm -f "$qf"
					continue
				fi
				if [ "$_skip_duplicate_check" -eq 0 ] && [ -n "$dedup_key" ] && grep -qF "$dedup_key" "$COMMENT_PLAYED_HASHES_FILE" 2>/dev/null; then
				echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 重複スキップ: $qf (hash=$dedup_key)" >> tmp/.say_queue/debug.log
					_broadcast_clear_expected_mode "$qf" 2>/dev/null || true
					_comment_clear_generation_meta "$qf" 2>/dev/null || true
					_comment_clear_speaker_sidecars "$qf" 2>/dev/null || true
					rm -f "$qf"
					continue
				fi

			# 再生前にリネームして他プレイヤーとの二重再生を防ぐ
			local playing_file="${qf%.txt}.playing"
			if mv "$qf" "$playing_file" 2>/dev/null; then
					expected_mode=$(_broadcast_read_expected_mode "$playing_file" 2>/dev/null || true)
					current_mode=$(_broadcast_host_mode 2>/dev/null || printf '%s' "main")
						if [ -n "$expected_mode" ] && [ "$expected_mode" != "$current_mode" ]; then
						echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] mode不一致で再生前破棄: $playing_file expected=$expected_mode current=$current_mode" >> tmp/.say_queue/debug.log
						_broadcast_clear_expected_mode "$playing_file" 2>/dev/null || true
						_comment_clear_generation_meta "$playing_file" 2>/dev/null || true
						_comment_clear_speaker_sidecars "$playing_file" "$qf" 2>/dev/null || true
							rm -f "$playing_file"
							continue
						fi
					local _comment_meta_summary=""
					_comment_meta_summary=$(_comment_generation_debug_summary "$playing_file" 2>/dev/null || true)
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 再生開始: $qf (hash=$file_hash${_comment_meta_summary:+, ${_comment_meta_summary}})" >> tmp/.say_queue/debug.log
					if [ -x ./overlay_notify.sh ]; then
						local _ov_spoken _ov_context_label _ov_title
						_ov_context_label=$(_comment_playback_context_label "$playing_file" 2>/dev/null || printf '%s' "comment")
						_ov_title=$(_comment_playback_overlay_title "$_ov_context_label" 2>/dev/null || printf '%s' "playback")
						_ov_spoken=$(grep -m1 -E '\S' "$playing_file" 2>/dev/null | tr '\n' ' ' | sed -E 's/[[:space:]]+/ /g; s/^ //')
						[ "${#_ov_spoken}" -gt 90 ] && _ov_spoken="${_ov_spoken:0:90}…"
						./overlay_notify.sh chat "$_ov_title" "$(basename "$playing_file")${_comment_meta_summary:+ | ${_comment_meta_summary}}${_ov_spoken:+ | 内容:${_ov_spoken}}" "info" >/dev/null 2>&1 || true
					fi
				# ハッシュを記録（再生開始前に記録して、kill時にも重複防止）
				if [ "$_skip_duplicate_check" -eq 0 ]; then
					echo "$dedup_key" >> "$COMMENT_PLAYED_HASHES_FILE"
					# ハッシュファイルを最新50件に制限
					tail -50 "$COMMENT_PLAYED_HASHES_FILE" > "${COMMENT_PLAYED_HASHES_FILE}.tmp" 2>/dev/null && \
						mv "${COMMENT_PLAYED_HASHES_FILE}.tmp" "$COMMENT_PLAYED_HASHES_FILE" 2>/dev/null
				fi
				# speaker/context override: サイドカーファイル優先。
				# Soren91(メリケンAI)ホストモード中は、サイドカー指定が無い限り
				# コメント読み上げもメリケン話者(既定46)で行う。
				local _cw_vo_speaker=""
				_cw_vo_speaker=$(_comment_read_speaker_override "$playing_file" "$qf" 2>/dev/null || true)
				if [ -z "$_cw_vo_speaker" ] && [ "$current_mode" = "soren91" ]; then
					_cw_vo_speaker="${SOREN91_VOICEVOX_SPEAKER:-14}"
				fi
				local _cw_context_label=""
				_cw_context_label=$(_comment_playback_context_label "$playing_file" 2>/dev/null || printf '%s' "comment")
				local _cw_playback_ok=0
				if ! _comment_runtime_fence_valid "$playing_file"; then
					: # switched/terminated after claim; clean up without speaking
					if _comment_weather_audio_managed "$playing_file"; then
						_comment_weather_audio_finish "$playing_file" failure >/dev/null 2>&1 || true
					fi
				elif _comment_has_bilingual_speech "$playing_file"; then
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 英語翻訳 → 日本語返信の順で再生: $playing_file" >>tmp/.say_queue/debug.log
					if _comment_play_bilingual_speech "$playing_file" "$_cw_vo_speaker" "$_cw_context_label"; then
						_cw_playback_ok=1
					fi
				elif _comment_declares_bilingual_speech "$playing_file"; then
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 英日メタデータ不正 → 通常VOICEVOX経路を抑止: $playing_file" >>tmp/.say_queue/debug.log
				elif SAY_VOICEVOX_SPEAKER_OVERRIDE="${_cw_vo_speaker:-}" SAY_CONTEXT_LABEL="${_cw_context_label:-comment}" "$_COMMENT_DOCICH_ROOT/scripts/audio/say_enqueue.sh" --no-preempt "$playing_file" "$RADIO_SAY_RATE" 0; then
					_cw_playback_ok=1
				fi
				local _weather_receipt_pending=0
				if _comment_weather_audio_managed "$playing_file"; then
					local _weather_outcome="failure" _weather_receipt_status=""
					[ "$_cw_playback_ok" -eq 1 ] && _weather_outcome="success"
					_weather_receipt_status=$(_comment_weather_audio_finish "$playing_file" "$_weather_outcome" 2>/dev/null) || _weather_receipt_pending=1
					if [ "$_weather_receipt_pending" -eq 0 ] && [ "$_weather_receipt_status" != "played" ]; then
						_cw_playback_ok=0
					fi
				fi
				if [ "$_cw_playback_ok" -eq 1 ]; then
					_remember_spoken_comment "$playing_file"
					[ "$_cw_context_label" = "improve_progress" ] && _comment_mark_improve_progress_played
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 再生完了: $playing_file" >>tmp/.say_queue/debug.log
				else
					echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] 再生失敗: $playing_file" >>tmp/.say_queue/debug.log
				fi
					_broadcast_clear_expected_mode "$playing_file" 2>/dev/null || true
					_comment_clear_generation_meta "$playing_file" 2>/dev/null || true
					if [ "$_weather_receipt_pending" -eq 0 ]; then
						_comment_clear_speaker_sidecars "$playing_file" "$qf" 2>/dev/null || true
						rm -f "$playing_file"
					else
						echo "[_play_comment_queue $(date '+%H:%M:%S') PID=$_cp_my_pid] weather_corner receipt保存を再試行するためplaying項目を保持: $(basename "$playing_file")" >> tmp/.say_queue/debug.log
					fi
				fi
			fi
	done

	# コメントが空のタイミングで deferred ラジオを1本だけ流す
	_play_deferred_radio_queue_once
}

# Legacy PID/token files (no longer used — workers are managed externally)
COMMENT_PLAYER_PID_FILE="tmp/.comment_queue/player.pid"

# Legacy stubs — workers are now managed externally via workers/*.sh
start_comment_player() { :; }
stop_comment_player() { :; }
start_comment_watcher() { :; }
stop_comment_watcher() { :; }

#=== プロセス管理 ===

_CLEANUP_ALL_RUNNING=0
