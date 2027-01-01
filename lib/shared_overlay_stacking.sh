#!/bin/bash
# lib/shared_overlay_stacking.sh - 共通オーバーレイの X 重なり順 (source される)
#
# 下から順に「共通オーバーレイ → コーナー画面 (docich-present-*) → ソ連ゲーム PiP」
# を保つ（ADR 0003 / 0009）。呼び出し側が DISPLAY を設定する。
#
# xfwm4 は同じ above 層の中でフォーカス中の窓を最上位に置く。全画面のコーナー
# （mystery / jiji-news）では present が PiP を完全に隠すため、above を付けた後で
# 順序を確かめ、PiP が下にあるときだけ raise する。raise はフォーカスも PiP へ
# 移すので、直後に元の窓へ戻す（ADR 0009 §4。戻しても順序は保たれる）。
# above の付け直しと _NET_RESTACK_WINDOW では上がらない（2027-01-01 隔離 X で実測）。

# 10進/16進の window id を10進へ揃える。数値でなければ失敗。
_overlay_stack_wid() {
	case "$1" in
	0x*[!0-9a-fA-F]* | 0x | '') return 1 ;;
	0x*) ;;
	*[!0-9]*) return 1 ;;
	esac
	printf '%d\n' "$1"
}

_overlay_stack_is_above() {
	xprop -id "$1" _NET_WM_STATE 2>/dev/null | grep -q '_NET_WM_STATE_ABOVE'
}

# 重なり順を1回だけ収束させる。すべて best-effort。
shared_overlay_restack_once() {
	local wid raw id presents="" pip="" pip_seen=0 covered=0 focus
	for wid in $(xdotool search --name "^Shared overlay" 2>/dev/null); do
		wmctrl -i -r "$wid" -b add,below 2>/dev/null || true
	done
	for wid in $(xdotool search --name "^docich-present" 2>/dev/null); do
		presents="$presents $wid "
		_overlay_stack_is_above "$wid" || wmctrl -i -r "$wid" -b add,above 2>/dev/null || true
	done
	[ -n "$presents" ] || return 0

	# above を持つゲーム窓だけが PiP。全画面表示中・hidden（below）には触らない。
	for wid in $(xdotool search --name "^Unity WebGL Player" 2>/dev/null); do
		if _overlay_stack_is_above "$wid"; then
			pip="$wid"
			break
		fi
	done
	[ -n "$pip" ] || return 0

	# _NET_CLIENT_LIST_STACKING は下→上の順。
	for raw in $(xprop -root _NET_CLIENT_LIST_STACKING 2>/dev/null | sed -n 's/^.*# //p' | tr ',' ' '); do
		id="$(_overlay_stack_wid "$raw")" || continue
		if [ "$id" = "$pip" ]; then
			pip_seen=1
		elif [ "$pip_seen" = 1 ]; then
			case "$presents" in *" $id "*) covered=1 ;; esac
		fi
	done
	[ "$covered" = 1 ] || return 0
	focus="$(xdotool getwindowfocus 2>/dev/null)" || focus=""
	xdotool windowraise "$pip" 2>/dev/null || true
	case "$focus" in
	'' | "$pip" | *[!0-9]*) ;;
	*) xdotool windowfocus "$focus" 2>/dev/null || true ;;
	esac
}
