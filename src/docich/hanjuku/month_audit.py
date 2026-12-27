"""Record complete in-game months with no enemy-directed sortie.

The bot can spend a whole game month in the monthly scan, battles, camp recalls
or a failed plan and never launch a sortie.  month_sorties (docich#4642)
already counts confirmed departures toward enemy castles, but it resets on the
next month scope, so the zero month leaves no durable record.  This module
watches the policy state around decide (the caller passes the previous
observation and the new one), closes the month at the boundary and writes a
bounded, secret-free incident to the runtime directory.

The audit is evidence only.  It never sends input, never edits the plan and
never changes a decision.  Writes are best-effort: a failure is reported as a
fixed code by the caller and the observation continues.

Metric (owner decision 2026-11-20):

- confirmed: month_sorties.launches for the closed month.
- departures: distinct chart steps with order_launched,
  sortie_departed_observed or sortie_launch_confirmed in the month.
- zero_sortie: both are 0 and the month was observed from its start.
- move (own-castle transfer) and house repairs are reported separately and
  never make a month non-zero.

Artifacts:

- hanjuku_month_audit.json: open month + pending incident (small, atomic).
- hanjuku_month_audit.jsonl: sealed incidents (append-only, rotate 4 MB).
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json

from ..corner_issue_setting import issue_title_for, runtime_issues_enabled
from .state import egg_memory
from .state.regions import flow as _flow, owned_value
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter

SCHEMA = 1
AUDIT_FILE = 'hanjuku_month_audit.json'
LOG_NAME = 'hanjuku_month_audit'
TITLE_PREFIX = '[半熟英雄] 月内出撃ゼロ'
AFTER_WINDOW_SECONDS = 300
BOSS_NO_BATTLE_SECONDS = 600
# Chapter 9's moving boss can legitimately take most of an hour to come
# round to a wave already placed on its orbit (the first measured contact
# after placement was about 46 minutes). Active pursuit work therefore gets
# a bounded one-hour wait; without that work the ordinary 10-minute alert
# still applies, and even continuous re-aiming cannot suppress it forever.
BOSS_MOVING_AMBUSH_WAIT_SECONDS = 3600
# The measured #5500 entry-to-incident gap was 53s; allow a bounded panel transition.
BOSS_ENTRY_BATTLE_GRACE_SECONDS = 120
# An active boss-targeted march is not evidence that the bot has failed to
# start the battle yet. Match the existing stuck-march expiry boundary.
BOSS_LIVE_SORTIE_MAX_AGE_TICKS = 3000
BOSS_LIVE_SORTIE_STATUSES = frozenset({'en_route', 'launched', 'launched_unconfirmed'})
CAMP_ISSUE_COOLDOWN_SECONDS = 900
SORTIE_ISSUE_COOLDOWN_SECONDS = 900
BATTLE_RESOURCE_ISSUE_COOLDOWN_SECONDS = 900
# Boss entry that an egg holder leaves without any summon decision (g1373
# 2026-11-29 アテナ: スーパーエッグ4個でボスに突入したが、戦闘パネルも卵メニューも
# 読めないまま終わり battle_start/battle_result が一件も出なかった)。勝敗は測れない
# ので、突入から一定時間のうちに卵使用の決定が出なかったことだけを根拠にする。
# 月次処理が前景の間は戦闘入力の機会がないため、この窓には含めない (#7295)。
BOSS_ENTRY_EGG_WINDOW_SECONDS = 600
# 読めない画面(unknown/text)で既定のAだけを連打し続ける状態。会話・イベント・ショップ
# 等の文字送りは正常なAなので対象外(g1373 実測: unknown/text でAを送った約1,060件の
# ほぼ全てがその phase。それ以外の phase で3回以上続いたのは field_menu の3件だけ)。
# 戦闘の phase ではコマンド欄の「こうげき」を盲目に確定しうるので、閾値を下げる。
BLIND_A_SAFE_PHASES = frozenset({
    'dialogue', 'event', 'concert', 'title_or_intro', 'title', 'transition',
    'shop', 'month_menu'})
BLIND_A_BATTLE_PHASES = frozenset({'battle', 'battle_intro'})
BLIND_A_THRESHOLD = 6
BLIND_A_BATTLE_THRESHOLD = 3
# Boss window (a boss entry by a general with eggs, no egg decision yet): g1373
# ブカティーニ sent 52 A in ~95 s on text/unknown screens whose phase flipped
# between dialogue / field / transition (battle messages count as dialogue), so a
# phase-keyed streak never builds. In the window the streak is keyed on the window
# itself and needs a long run (the entry dialogue alone takes ~6 A).
BLIND_A_BOSS_WINDOW = 'boss_window'
BLIND_A_BOSS_THRESHOLD = 20
BLIND_A_GAP_SECONDS = 30
# Frames of unreadable screens while a boss window / blind-A streak is open.
# g1373 2026-11-29: the boss command panel was on the stream while the log said
# text/A, and no frame of it was kept, so the reader gap could not be reproduced.
# Names carry time, screen kind and the buttons sent; incidents copy a bounded
# subset into a private per-incident directory (never uploaded to the issue).
DIAG_FRAME_DIR = 'hanjuku_frames/diag'
DIAG_FRAME_KEEP = 800
# docich#6043: diag frames are only written during a boss/blind episode. An
# incident outside such an episode used to copy whatever older frames the
# directory still held and present them as its own evidence (2026-12-01:
# five different incidents all carried the same 18:17 frames). Only frames
# close to the incident are evidence; older ones are dropped.
DIAG_FRAME_MAX_AGE_S = 600
DIAG_FRAME_KINDS = frozenset({'text', 'unknown', 'boss_attack_started'})
DIAG_PRESERVE_DIR = 'hanjuku_month_audit_frames'
DIAG_PRESERVE_FRAMES = 60
DIAG_PRESERVE_KEEP_DIRS = 5
_DIAG_NAME = re.compile(r'(\d{13})-([a-z_]{1,24})-([a-z_+]{1,16})\.png')
BOSS_ENTRY_EGG_USE_DECISIONS = frozenset({
    'egg_choice_select', 'monster_menu_choice', 'monster_menu_wait',
    'summon_dialogue_paced'})
BOSS_ENTRY_CARD_USE_DECISIONS = frozenset({
    'battle_card', 'battle_card_selected', 'battle_card_effect_confirmed'})
# The boss is down or the chapter moved on: an egg left unused is not a defect.
BOSS_ENTRY_EGG_CLEARED_DECISIONS = frozenset({
    'victory_menu_advance', 'chapter_end_save_accept', 'password_entry_seen',
    'chapter_scope_cleared'})
CAMP_ABANDON_MONTHS = 3
RECALL_KIKAN_COOLDOWN_SECONDS = 900
# owner 2026-12-06: the same screen stalling again after recovery is a new
# occurrence, but the same episode re-seen in the sliding records window must
# not re-file. Per stuck screen, one incident per 30 minutes.
SEMANTIC_STALL_ISSUE_COOLDOWN_SECONDS = 1800
BATTLE_MENU_ACTIONS = frozenset({
    'battle_egg_general_attack', 'battle_egg_break_bait',
    'battle_egg_retreat_attempt', 'battle_egg_opening_preempt',
    'battle_card_selected', 'battle_card', 'battle_card_effect_confirmed',
    'battle_hero_retreat_select', 'battle_retreat_preempted_card',
    'battle_okunote_last_resort', 'battle_okunote_egg_preempt',
    'battle_okunote_summon_preempt', 'battle_okunote_select',
    'battle_survival_select',
})
BATTLE_MENU_CLOSES = frozenset({
    'battle_menu_close', 'battle_one_hit_menu_close', 'battle_egg_conserve',
    'battle_survival_unavailable', 'battle_menu_rescue_exhausted',
    'battle_menu_rescue_reclose', 'battle_card_remaining_unconfirmed',
    'battle_egg_actor_unconfirmed', 'battle_menu_context_recheck',
    'battle_menu_recheck_unconfirmed', 'battle_command_incomplete',
    'battle_card_menu_skipped_confirmed_kit', 'battle_okunote_egg_wait',
    'battle_disabled_defense_probe',
})
BATTLE_MENU_IGNORED_CLOSES = frozenset({
    'battle_menu_close', 'battle_one_hit_menu_close',
})

BATTLE_MENU_ISSUE_COOLDOWN_SECONDS = 900
SORTIE_CARDS_ISSUE_COOLDOWN_SECONDS = 900
SORTIE_CARD_PURPOSES = frozenset({'attack', 'retake', 'boss', 'invade'})
NON_SORTIE_CARD_PURPOSES = frozenset({'move', 'house', 'repair', 'defend', 'recall'})

CHIKUJOU_ISSUE_COOLDOWN_SECONDS = 900
MIN_MONTH_SECONDS = 120
MAX_GAP_SECONDS = 60
MIN_OBSERVATIONS = 20
# A boss phase needs a fair window inside the closed month before the audit
# can claim a missing boss sortie.  Dense 250 ms observations make the
# observation count cheap, but a carry-over sortie plus an unavoidable monthly
# battle can consume most of a shorter late-month window before boss roster
# preparation can even start (docich#7084).  A persistent stall still spans
# the boundary and is judged with the whole following month.
MIN_BOSS_PHASE_SECONDS = 180
MIN_BOSS_PHASE_OBSERVATIONS = 20
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_RECORD_BYTES = 32 * 1024
MAX_STATE_BYTES = 128 * 1024
MAX_TEXT = 160
MAX_LIST = 20
COMMENT_COOLDOWN_SECONDS = 3600
# Correctness failures that recur across attempts should update their rolling
# issue promptly instead of waiting the generic hour.
COMMENT_COOLDOWN_BY_KIND = {
    'battle_loss_with_resources': 900,
    'battle_retreat_with_resources': 900,
    'battle_card_at_hp1': 900,
    'boss_entry_eggs_unused': 900,
    'boss_entry_panel_unread': 900,
    'blind_a_streak': 900,
    # owner 2026-11-29 (#5884): 30分無進捗は同じ章で1時間に1件まで
    'progress_stall': 3600,
    # Soren misplacements can recur every drop while a bad high-stack policy
    # persists; keep one rolling issue but rate-limit occurrence comments.
    'soren_deadline_misplacement': 3600,
}
MAX_ISSUES = 200
DEFAULT_REPO = 'azumag/docich'
BT = chr(96)
LAUNCH_DECISIONS = frozenset({
    'order_launched', 'sortie_departed_observed', 'sortie_launch_confirmed',
    # A kept march is a real departure even when the ▲ unit could not be
    # confirmed on the Y view (g1190-ch1v4: マサラ イデ！→ボス marched while
    # the audit read departures=0 — docich#4826). Months that only have
    # unconfirmed launches still classify as 'unconfirmed_launches'.
    'sortie_launch_unconfirmed_kept',
})
MONTH_RE = re.compile(r'^([0-9]{1,2})-([0-9]{1,2})$')
SIGNAL_LABELS = {
    # owner 2026-11-29 (#5884/#5903): 実プレイ30分で進捗キーが動かない月。
    'progress_stall': '30分間 進捗なし',
    'order_start_without_launch': '出撃開始後に発射されない',
    'launch_confirmation_missing': '出撃成立を確認できない',
    'departure_cancelled': '出撃が取り消される',
    'monthly_scan_hold': '月次処理がマップを占有',
    # owner 2026-11-29 (#5872): 当月内に月次処理が完了している月は「占有」と書かない。
    'monthly_scan_after_done': '月次処理が完了後に挟まる',
    'monthly_scan_yield': '月次処理を出撃へ譲ったが発射なし',
    'camp_recall_loop': '野営帰還を繰り返す',
    'battle_grind': '戦闘が長引く',
    'unread_hold': '未読画面で保留',
    'plan_all_settled': '計画の指示が尽きる',
    'no_orders': '開始可能な指示がない',
    'chart_adjust_stale': '調整チャート待ち',
    'no_source': '出撃元の将軍がいない',
    'garrison_stale_possible': '在城名簿のキャッシュ漏れの可能性',
    'garrison_confirmed_singletons': '各城1名確認済み',
    'stuck_march': '行軍が停滞',
    'sortie_kit_unobserved': '切り札の携行レシートなし',
    'ledger_unknown': '月内出撃数を確認できない',
    'boss_no_battle': 'ボス戦闘が発生しない',
    'boss_cell_missing': 'ボス位置が未測定',
    'boss_hp_missing': 'ボスHPが未観測',
    'boss_pursuit_idle': 'ボス追跡が動いていない',
    'camp_recall_failed': 'キャンプ帰還失敗',
    'camp_recall_cancelled': 'キャンプ帰還キャンセル',
    'camp_recall_unconfirmed': 'キャンプ帰還未確認',
    'camp_no_roof': '帰還先の城が見えない',
    'camp_menu_unread': '野営メニューを読めない',
    'camp_cursor_unread': '野営メニューのカーソルを読めない',
    'camp_recall_limit': '帰還操作が上限に達する',
    'camp_boss_redirect': 'ボス再出撃の帰還が失敗',
    'camp_unclassified_screen': '未分類画面で帰還を取り消す',
    'camp_dispatch_unconfirmed': '帰還入力の送信を確認できない',
    'camp_escape_move_unconfirmed': '崖離脱のフィールド移動を確認できない',
    'camp_arrival_unconfirmed': '帰還到着を確認できない',
    'camp_battle_interrupt': '戦闘で帰還が中断',
    'camp_in_flight': '帰還操作が残っている',
    'sortie_failed': '出撃失敗',
    'sortie_cancelled': '出撃キャンセル',
    'sortie_launch_not_observed': '出撃後に部隊が現れない',
    'sortie_source_menu': '出撃元の城メニューが開かない',
    'sortie_no_source': '出撃元の将軍がいない',
    'sortie_general_missing': '出撃一覧に将軍がいない',
    'sortie_card_menu': '切り札一覧から抜けられない',
    'sortie_card_unread': '携行札を読めない',
    'sortie_no_spare': '移動元に残す将軍がいない',
    'sortie_status_screen': '城ステータスが開き続ける',
    'sortie_hero_egg': '主人公の卵破損で出撃できない',
    'sortie_retry_exhausted': '出撃再試行の上限',
    'sortie_unit_stayed': '将軍が在城のまま',
    'sortie_order_failed': '指示が失敗',
    'battle_retreat_with_resources': '卵/切り札を残して退却',
    'battle_loss_with_resources': '卵/切り札を残して敗北',
    'battle_retreat_with_resources_with_egg': '卵を残して退却',
    'battle_retreat_with_resources_with_card': '切り札を残して退却',
    'battle_loss_with_resources_with_egg': '卵を残して敗北',
    'battle_loss_with_resources_with_card': '切り札を残して敗北',
    'boss_entry_eggs_unused': 'ボス戦で資源を使わず終了',
    'boss_entry_eggs_unused_with_egg': 'ボス戦で卵を使わず終了',
    'boss_entry_eggs_unused_with_card': 'ボス戦で切り札を使わず終了',
    'boss_entry_panel_unread': 'ボス戦の画面を読めず終了',
    'blind_a_streak': '読めない画面でAを連打',
    'battle_retreat_with_egg': '卵を残して退却',
    'battle_retreat_with_card': '切り札を残して退却',
    'battle_loss_with_egg': '卵を残して敗北',
    'battle_loss_with_card': '切り札を残して敗北',
    'camp_abandoned': '野営放置',
    'camp_abandon_3months': '3ヶ月以上野営',
    'chikujou_available_at_end': '築城可能なまま月一終了',
    'chikujou_cancelled_with_resources': '築城可能なのにキャンセル',
    'chikujou_candidate': '未試行の築城候補',
    'boss_month_zero_sortie': 'ボスフェーズで月内ボス出撃ゼロ',
    'boss_sortie_missing': 'ボスへの出撃がない',
    'recall_kikan_selected': '帰還で「きかん」を選択',
    'recall_y_jump_expected': 'Yジャンプが必要',
    'corner_stalled': '画面停滞でコーナー停止',
    'game_over': 'ゲームオーバー',
    'screen_stalled': '画面が停止した',
    'input_stalled': '入力が停滞した',
    'battle_menu_wasted': '戦闘Bメニューの無駄な開閉',
    'battle_menu_no_resource': '卵・切り札・退却・奥の手を実行せず閉じた',
    'sortie_without_cards': '切り札在庫があるのに非携行で出撃',
    'card_inventory_ignored': '切り札在庫を携行していない',
    'semantic_stall': '同一画面が停滞',
    'no_input_fallback': '無入力のフォールバック',
    'unknown': '原因未分類',
}
SIGNAL_ORDER = tuple(SIGNAL_LABELS)
# One stable issue signature per month: the first matching primary cause.
# The full signal list stays in the record for the timeline and evidence.
PRIMARY_LABELS = {
    'plan_starved': '計画の指示が尽きる',
    'departure_failure': '出撃開始後に発射されない',
    'monthly_scan': '月次処理がマップを占有',
    'monthly_scan_after_done': '月次処理が完了後に挟まる',
    'camp_recall': '野営帰還を繰り返す',
    'battle': '戦闘が長引く',
    'unread': '未読画面で保留',
    'no_source': '出撃元の将軍がいない',
    'stuck_march': '行軍が停滞',
    'ledger_unknown': '月内出撃数を確認できない',
    'boss_no_battle': 'ボス戦闘が発生しない',
    'boss_cell_missing': 'ボス位置が未測定',
    'boss_hp_missing': 'ボスHPが未観測',
    'boss_pursuit_idle': 'ボス追跡が動いていない',
    'camp_recall_failed': 'キャンプ帰還失敗',
    'camp_recall_cancelled': 'キャンプ帰還キャンセル',
    'camp_recall_unconfirmed': 'キャンプ帰還未確認',
    'camp_no_roof': '帰還先の城が見えない',
    'camp_menu_unread': '野営メニューを読めない',
    'camp_cursor_unread': '野営メニューのカーソルを読めない',
    'camp_recall_limit': '帰還操作が上限に達する',
    'camp_boss_redirect': 'ボス再出撃の帰還が失敗',
    'camp_unclassified_screen': '未分類画面で帰還を取り消す',
    'camp_dispatch_unconfirmed': '帰還入力の送信を確認できない',
    'camp_escape_move_unconfirmed': '崖離脱のフィールド移動を確認できない',
    'camp_arrival_unconfirmed': '帰還到着を確認できない',
    'camp_battle_interrupt': '戦闘で帰還が中断',
    'camp_in_flight': '帰還操作が残っている',
    'sortie_failed': '出撃失敗',
    'sortie_cancelled': '出撃キャンセル',
    'sortie_launch_not_observed': '出撃後に部隊が現れない',
    'sortie_source_menu': '出撃元の城メニューが開かない',
    'sortie_no_source': '出撃元の将軍がいない',
    'sortie_general_missing': '出撃一覧に将軍がいない',
    'sortie_card_menu': '切り札一覧から抜けられない',
    'sortie_card_unread': '携行札を読めない',
    'sortie_no_spare': '移動元に残す将軍がいない',
    'sortie_status_screen': '城ステータスが開き続ける',
    'sortie_hero_egg': '主人公の卵破損で出撃できない',
    'sortie_retry_exhausted': '出撃再試行の上限',
    'sortie_unit_stayed': '将軍が在城のまま',
    'sortie_order_failed': '指示が失敗',
    'battle_retreat_with_resources': '卵/切り札を残して退却',
    'battle_loss_with_resources': '卵/切り札を残して敗北',
    'battle_retreat_with_resources_with_egg': '卵を残して退却',
    'battle_retreat_with_resources_with_card': '切り札を残して退却',
    'battle_loss_with_resources_with_egg': '卵を残して敗北',
    'battle_loss_with_resources_with_card': '切り札を残して敗北',
    'boss_entry_eggs_unused': 'ボス戦で資源を使わず終了',
    'boss_entry_eggs_unused_with_egg': 'ボス戦で卵を使わず終了',
    'boss_entry_eggs_unused_with_card': 'ボス戦で切り札を使わず終了',
    'boss_entry_panel_unread': 'ボス戦の画面を読めず終了',
    'blind_a_streak': '読めない画面でAを連打',
    'battle_retreat_with_egg': '卵を残して退却',
    'battle_retreat_with_card': '切り札を残して退却',
    'battle_loss_with_egg': '卵を残して敗北',
    'battle_loss_with_card': '切り札を残して敗北',
    'camp_abandoned': '野営放置',
    'camp_abandon_3months': '3ヶ月以上野営',
    'chikujou_available_at_end': '築城可能なまま月一終了',
    'chikujou_cancelled_with_resources': '築城可能なのにキャンセル',
    'chikujou_candidate': '未試行の築城候補',
    'boss_month_zero_sortie': 'ボスフェーズで月内ボス出撃ゼロ',
    'boss_sortie_missing': 'ボスへの出撃がない',
    'recall_kikan_selected': '帰還で「きかん」を選択',
    'recall_y_jump_expected': 'Yジャンプが必要',
    'corner_stalled': '画面停滞でコーナー停止',
    'game_over': 'ゲームオーバー',
    'screen_stalled': '画面が停止した',
    'input_stalled': '入力が停滞した',
    'battle_menu_wasted': '戦闘Bメニューの無駄な開閉',
    'battle_menu_no_resource': '卵・切り札・退却・奥の手を実行せず閉じた',
    'sortie_without_cards': '切り札在庫があるのに非携行で出撃',
    'card_inventory_ignored': '切り札在庫を携行していない',
    'unknown': '原因未分類',
}
PRIMARY_SIGNALS = (
    ('sortie_without_cards', ('sortie_without_cards',)),
    ('battle_menu_wasted', ('battle_menu_wasted',)),
    ('corner_stalled', ('corner_stalled',)),
    ('recall_kikan_selected', ('recall_kikan_selected',)),
    ('boss_month_zero_sortie', ('boss_month_zero_sortie',)),
    ('chikujou_available_at_end', ('chikujou_available_at_end',)),
    ('chikujou_cancelled_with_resources', ('chikujou_cancelled_with_resources',)),
    ('camp_abandoned', ('camp_abandoned',)),
    ('battle_retreat_with_resources', ('battle_retreat_with_resources',)),
    ('battle_loss_with_resources', ('battle_loss_with_resources',)),
    ('boss_entry_eggs_unused', ('boss_entry_eggs_unused',)),
    ('boss_entry_panel_unread', ('boss_entry_panel_unread',)),
    ('blind_a_streak', ('blind_a_streak',)),
    ('sortie_failed', ('sortie_failed',)),
    ('sortie_cancelled', ('sortie_cancelled',)),
    ('camp_recall_failed', ('camp_recall_failed',)),
    ('camp_recall_cancelled', ('camp_recall_cancelled',)),
    ('camp_recall_unconfirmed', ('camp_recall_unconfirmed',)),
    ('camp_escape_move_unconfirmed', ('camp_escape_move_unconfirmed',)),
    ('boss_no_battle', ('boss_no_battle',)),
    ('plan_starved', ('plan_all_settled', 'no_orders')),
    ('departure_failure', ('order_start_without_launch', 'launch_confirmation_missing',
                           'departure_cancelled')),
    # owner 2026-11-29 (#5872): 「合法出撃源が無い」ことが確定できる月は、
    # 月次処理の占有より no_source を primary にする。monthly_scan_hold は
    # 月次処理の決定が1件でもあれば立ち、真因を隠して同型タイトルを量産していた。
    ('no_source', ('no_source',)),
    ('monthly_scan_after_done', ('monthly_scan_after_done',)),
    ('monthly_scan', ('monthly_scan_hold', 'monthly_scan_yield')),
    ('camp_recall', ('camp_recall_loop',)),
    ('battle', ('battle_grind',)),
    ('unread', ('unread_hold',)),
    ('stuck_march', ('stuck_march',)),
    ('ledger_unknown', ('ledger_unknown',)),
)


class AuditError(Exception):
    """Fixed-code audit failure; never carries paths or raw exceptions."""


def _bounded_text(value, limit=MAX_TEXT):
    if not isinstance(value, str):
        return None
    text = ''.join(ch for ch in value if ch >= ' ' and ch != '\x7f').strip()
    return text[:limit] if text else None


def _bounded_int(value, minimum=0, maximum=10 ** 9):
    return value if type(value) is int and minimum <= value <= maximum else None


def _names(value, limit=12):
    if not isinstance(value, list):
        return None
    names = [_bounded_text(item, 48) for item in value[:limit]]
    return [name for name in names if name]


def _bounded_card_flow(value):
    if not isinstance(value, dict):
        return None
    planned = value.get('selection_planned')
    return {'card': _bounded_text(value.get('card'), 48),
            'stage': _bounded_text(value.get('stage'), 16),
            'selection_planned': planned if type(planned) is bool else None}


def _bounded_bool(value):
    return value if type(value) is bool else None


def _bounded_card_gate(value):
    if not isinstance(value, dict):
        return None
    return {'card': _bounded_text(value.get('card'), 48),
            'allowed': _bounded_bool(value.get('allowed')),
            'role': _bounded_text(value.get('role'), 80),
            'source': _bounded_text(value.get('source'), 32),
            'ally_hp': _bounded_int(value.get('ally_hp'), 0, 10 ** 6),
            'enemy_hp': _bounded_int(value.get('enemy_hp'), 0, 10 ** 6),
            'tick': _bounded_int(value.get('tick'), 0, 10 ** 9),
            'seq': _bounded_int(value.get('seq'), 0, 10 ** 6)}


def _bounded_carried_cards(value):
    if not isinstance(value, list):
        return None
    rows = []
    for row in value[:8]:
        if not isinstance(row, dict):
            continue
        rows.append({'card': _bounded_text(row.get('card'), 48),
                     'provenance': _names(row.get('provenance'), limit=6),
                     'state': _bounded_text(row.get('state'), 24),
                     'remaining': _bounded_bool(row.get('remaining')),
                     'usable_in_battle': _bounded_bool(row.get('usable_in_battle'))})
    return rows


def _bounded_flow_events(value, limit=16):
    if not isinstance(value, list):
        return None
    rows = []
    for row in value[-limit:]:
        if not isinstance(row, dict):
            continue
        out = {}
        for key in ('seq', 'tick'):
            out[key] = _bounded_int(row.get(key), 0, 10 ** 9)
        for key in ('event', 'card', 'stage', 'source', 'role', 'cause', 'note'):
            out[key] = _bounded_text(row.get(key), 80)
        for key in ('allowed', 'selection_planned', 'needs_live_list', 'lethal'):
            out[key] = _bounded_bool(row.get(key))
        for key in ('ally_hp', 'enemy_hp', 'enemy_soldiers'):
            out[key] = _bounded_int(row.get(key), 0, 10 ** 6)
        rows.append({key: value for key, value in out.items() if value is not None})
    return rows


def _bounded_critical_survival(value):
    if not isinstance(value, dict):
        return None
    balance = value.get('melee_balance') if isinstance(value.get('melee_balance'), dict) else {}
    return {'needed': _bounded_bool(value.get('needed')),
            'needed_now': _bounded_bool(value.get('needed_now')),
            'needed_observed': _bounded_bool(value.get('needed_observed')),
            'ally_critical_hp': _bounded_bool(value.get('ally_critical_hp')),
            'enemy_summon': _bounded_bool(value.get('enemy_summon')),
            'boss': _bounded_bool(value.get('boss')),
            'behind': _bounded_bool(value.get('behind')),
            'behind_now': _bounded_bool(value.get('behind_now')),
            'card_hp_unread': _bounded_bool(value.get('card_hp_unread')),
            'card_damage_rescue_needed': _bounded_bool(value.get('card_damage_rescue_needed')),
            'melee_balance': {key: _bounded_int(balance.get(key), 0, 10 ** 9)
                              if key != 'soldiers_current' else _bounded_bool(balance.get(key))
                              for key in ('ally_combat', 'enemy_combat', 'ally_melee_score',
                                          'enemy_melee_score', 'soldiers_current')}}


def _text_map(value, limit=12):
    if not isinstance(value, dict):
        return None
    out = {}
    for key, item in list(value.items())[:limit]:
        key = _bounded_text(key, 48) if isinstance(key, str) else None
        item = _bounded_text(item, 48)
        if key and item:
            out[key] = item
    return out or None


def _bounded_unseen(value, limit=12):
    if not isinstance(value, dict):
        return None
    out = {}
    for key, entry in list(value.items())[:limit]:
        if not isinstance(entry, dict):
            continue
        name = _bounded_text(entry.get('castle') or key, 48)
        if not name:
            continue
        row = {'castle': name,
               'month': _bounded_text(entry.get('month'), 16),
               'count': _bounded_int(entry.get('count'), 0, 10 ** 6),
               'scrolls': _bounded_int(entry.get('scrolls'), 0, 10 ** 6),
               'tick': _bounded_int(entry.get('tick'), 0, 10 ** 9)}
        out[name] = {k: v for k, v in row.items() if v is not None}
    return out or None


def _int_map(value, limit=16):
    if not isinstance(value, dict):
        return None
    out = {}
    for key, item in list(value.items())[:limit]:
        key = _bounded_text(key, 48) if isinstance(key, str) else None
        item = _bounded_int(item, 0, 10 ** 6)
        if key and item is not None:
            out[key] = item
    return out or None


def _next_month(month):
    match = MONTH_RE.fullmatch(month) if isinstance(month, str) else None
    if match is None:
        return None
    year, number = int(match.group(1)), int(match.group(2))
    if not 1 <= number <= 12:
        return None
    return f'{year + 1}-1' if number == 12 else f'{year}-{number + 1}'


def _scope(state):
    mem = state.get('policy') if isinstance(state, dict) else None
    if not isinstance(mem, dict):
        return None
    chapter, month = mem.get('chapter'), mem.get('month')
    if type(chapter) is not int or not isinstance(month, str) or not month:
        return None
    return chapter, month


def _identity(state, mem=None):
    mem = mem if isinstance(mem, dict) else {}
    trace = state.get('decision_trace') if isinstance(state, dict) else None
    source = trace if isinstance(trace, dict) else mem.get('_run_identity')
    keys = ('game', 'runtime_id', 'generation', 'lease_id')
    if not isinstance(source, dict):
        return {}
    out = {name: source.get(name) for name in keys}
    if not isinstance(out.get('runtime_id'), str):
        out['runtime_id'] = None
    if type(out.get('generation')) is not int:
        out['generation'] = None
    if not isinstance(out.get('lease_id'), str):
        out['lease_id'] = None
    return out


def _identity_key(identity):
    identity = identity if isinstance(identity, dict) else {}
    return (identity.get('runtime_id'), identity.get('generation'), identity.get('lease_id'))


def _summarize_plan(plan):
    plan = plan if isinstance(plan, dict) else {}
    orders = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    chart = plan.get('chart_plan') if isinstance(plan.get('chart_plan'), dict) else {}
    chart_orders = chart.get('orders') if isinstance(chart.get('orders'), list) else []
    return {
        'active': _bounded_text(plan.get('active'), 64),
        'orders': {_bounded_text(step, 64) or '?': _bounded_text(status, 24) or '?'
                   for step, status in list(orders.items())[:60]
                   if isinstance(step, str) and isinstance(status, str)},
        'chart_plan': {
            'source': _bounded_text(chart.get('source'), 32),
            'request_id': _bounded_text(chart.get('request_id'), 32),
            'orders': [{
                'step': _bounded_text(order.get('step'), 64),
                'purpose': _bounded_text(order.get('purpose'), 32),
                'source': _bounded_text(order.get('source'), 48),
                'target': _bounded_text(order.get('target'), 48),
                'general': _bounded_text(order.get('general'), 48),
                'note': _bounded_text(order.get('note'), 120),
                'after': _bounded_text(order.get('after'), 48),
            } for order in chart_orders[:MAX_LIST] if isinstance(order, dict)],
        },
    }


def _summarize_world(world, tick):
    world = world if isinstance(world, dict) else {}
    tick = tick if type(tick) is int else None
    garrison = world.get('garrison') if isinstance(world.get('garrison'), dict) else {}
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    launched = world.get('launched_orders') if isinstance(world.get('launched_orders'), dict) else {}
    history = world.get('sortie_history') if isinstance(world.get('sortie_history'), list) else []
    ownership = world.get('castle_ownership') if isinstance(world.get('castle_ownership'), dict) else {}

    def age(value):
        started = value.get('tick') if isinstance(value, dict) else None
        if tick is None or type(started) is not int or started < 0 or tick < started:
            return None
        return min(tick - started, 10 ** 7)

    located_names = {
        general
        for names in garrison.values()
        if isinstance(names, (list, tuple))
        for general in names
        if isinstance(general, str) and general
    }
    located_names.update(
        value.get('general')
        for value in sorties.values()
        if isinstance(value, dict)
        and value.get('status') in ('en_route', 'launched_unconfirmed')
        and isinstance(value.get('general'), str) and value.get('general')
    )
    country = world.get('country_general_count')
    country_count = country.get('count') if isinstance(country, dict) else None
    country_count = _bounded_int(country_count, 0, 10 ** 6)
    located_count = len(located_names)
    return {
        'garrison': {_bounded_text(castle, 48) or '?': _names(names, 12)
                     for castle, names in list(garrison.items())[:12]
                     if isinstance(castle, str)},
        'country_general_count': country_count,
        'located_general_count': located_count,
        'unlocated_general_count': (max(country_count - located_count, 0)
                                    if type(country_count) is int else None),
        'sorties': {_bounded_text(step, 64) or '?': {
            'status': _bounded_text(value.get('status'), 32),
            'general': _bounded_text(value.get('general'), 48),
            'source': _bounded_text(value.get('source'), 48),
            'target': _bounded_text(value.get('target') or value.get('planned_target'), 48),
            'purpose': _bounded_text(value.get('purpose'), 32),
            'age_ticks': age(value),
        } for step, value in sorted(
            ((step, value) for step, value in sorties.items() if isinstance(value, dict)),
            key=lambda item: 0 if item[1].get('status') in ('en_route', 'launched_unconfirmed') else 1
        )[:MAX_LIST]},
        'launched_orders': {_bounded_text(step, 64) or '?': {
            'target': _bounded_text(value.get('target'), 48),
            'source': _bounded_text(value.get('source'), 48),
            'general': _bounded_text(value.get('general'), 48),
            'purpose': _bounded_text(value.get('purpose'), 32),
            'age_ticks': age(value),
        } for step, value in list(launched.items())[:MAX_LIST] if isinstance(value, dict)},
        'captured': _names(world.get('captured'), 20),
        'lost': _names(world.get('lost'), 20),
        'castle_ownership': _text_map(ownership, 16),
        'castle_level': _int_map(world.get('castle_level'), 16),
        'chikujou_unseen': _bounded_unseen(world.get('chikujou_unseen')),
        'gold': _bounded_int(world.get('gold'), 0, 10 ** 7),
        'sortie_history': [{
            'outcome': _bounded_text(row.get('outcome'), 24),
            'general': _bounded_text(row.get('general'), 48),
            'target': _bounded_text(row.get('target'), 48),
            'tick': _bounded_int(row.get('tick'), 0, 10 ** 9),
            'age_ticks': age(row),
        } for row in history[-8:] if isinstance(row, dict)],
    }


def _summarize_flow(flow):
    flow = flow if isinstance(flow, dict) else {}
    keys = {
        'month_sub': ('stage', 'kind', 'step', 'attempts', 'reads'),
        'post_month_status': ('stage', 'kind', 'phase_reads', 'floor_yields', 'attempts'),
        'house': ('stage', 'goal', 'kind'),
        'recall': ('stage', 'steps', 'target', 'kind', 'general', 'goal', 'tick',
                   'requested_tick', 'camp', 'boss_move', 'task_recall'),
        'recall_verification': ('status', 'general', 'goal', 'target', 'tick',
                                'requested_tick', 'attempts', 'camp', 'boss_move'),
        'boss_move': ('stage', 'status', 'general', 'target', 'goal', 'tick',
                      'requested_tick', 'attempts', 'camp'),
        'camp_recheck': ('stage', 'general', 'target', 'tick', 'recheck_tick',
                         'steps', 'status', 'attempts'),
        'departure_request': ('status', 'step', 'general', 'target'),
        'scene_hold': ('stage', 'kind'),
        'yes_no_unread': ('stage', 'kind'),
        'army_count_check': ('stage', 'result'),
    }
    out = {}
    for name, fields in keys.items():
        value = flow.get(name)
        if not isinstance(value, dict):
            continue
        row = {}
        for field in fields:
            item = value.get(field)
            if isinstance(item, str):
                row[field] = _bounded_text(item, 48)
            elif type(item) is int:
                row[field] = _bounded_int(item, 0, 10 ** 7)
            elif type(item) is bool:
                row[field] = item
            elif (isinstance(item, (list, tuple)) and len(item) == 2
                  and all(type(part) is int for part in item)):
                row[field] = [_bounded_int(part, 0, 10 ** 7) for part in item]
        if row:
            out[name] = row
    for name, value in list(flow.items())[:24]:
        if name in out or not isinstance(name, str) or not isinstance(value, dict):
            continue
        row = {}
        for field in ('stage', 'kind', 'status', 'result', 'attempts', 'reads', 'steps'):
            item = value.get(field)
            if isinstance(item, str):
                row[field] = _bounded_text(item, 48)
            elif type(item) is int:
                row[field] = _bounded_int(item, 0, 10 ** 7)
        if row:
            out[name] = row
    return out


def _summarize_stats(mem):
    stats = mem.get('stats') if isinstance(mem.get('stats'), dict) else {}
    tally = mem.get('tally') if isinstance(mem.get('tally'), dict) else {}
    return {
        'wins': _bounded_int(stats.get('wins'), 0, 10 ** 6),
        'losses': _bounded_int(stats.get('losses'), 0, 10 ** 6),
        'unclassified': _bounded_int(stats.get('unclassified'), 0, 10 ** 6),
        'cards_confirmed': _bounded_int(stats.get('cards_confirmed'), 0, 10 ** 6),
        'battles_started': _bounded_int(tally.get('battles_started'), 0, 10 ** 6),
        'battles_judged': _bounded_int(tally.get('battles_judged'), 0, 10 ** 6),
        'castle_losses': _bounded_int(tally.get('castle_losses'), 0, 10 ** 6),
    }


def _world_snapshot(mem):
    """WORLD region plus un-migrated top-level observation keys.

    gold, captured, lost, castle_ownership and sortie_history still live at
    the policy top level in long runs (the region migration is gradual).  A
    record that read only mem['world'] showed gold=None and no captures even
    though the state had them.
    """
    from .state.regions import WORLD, region
    data = dict(region(mem, WORLD))
    for key in ('gold', 'captured', 'lost', 'castle_ownership', 'sortie_history',
                'country_general_count'):
        if data.get(key) is None:
            data[key] = mem.get(key)
    return data



def _boss_phase(mem):
    """The boss is the only remaining target, or None.

    Chapter 9's castles exclude the moving ボス tile, while chapters 1-3 and
    5-12 keep it in the castle table and chapter 4 has four 四季王 sites.
    The phase starts only when every non-boss castle is owned and at least
    one boss site is still not ours. A lost normal castle leaves the phase.
    """
    from .. import hanjuku_chart as chart
    chapter = mem.get('chapter')
    if type(chapter) is not int or chapter <= 0:
        return None
    castles = set(chart.castles(chapter) or ())
    bosses = set(chart.boss_sites(chapter) or ())
    if not castles or not bosses or mem.get('boss_defeated') == chapter:
        return None
    owned = set(mem.get('captured') or [])
    owned -= set(mem.get('lost') or [])
    if not mem.get('home_lost'):
        home = chart.home_castle(chapter)
        if home:
            owned.add(home)
    normal = castles - bosses
    if not normal or not normal <= owned:
        return None
    remaining = bosses - owned
    if not remaining:
        return None
    return {
        'chapter': chapter,
        'boss_name': chart.BOSSES.get(chapter),
        'bosses': sorted(remaining),
        'normal_castles': len(normal),
        'owned_count': len(owned),
    }


def _boss_combat_enemy(row):
    """Enemy/monster name carried by a measured combat decision.

    Bosses can appear as the opposing summon monster instead of as a normal
    general panel.  Chapter 5's だいまおう, for example, is measured in the
    egg-battle menu as ``egg_need.enemy_monster`` while ``enemy`` stays empty.
    Only return names explicitly measured on that row: the boss-targeted
    chart step alone is insufficient because field encounters on the march
    use the same step.
    """
    if not isinstance(row, dict):
        return None
    enemy = row.get('enemy')
    if isinstance(enemy, str) and enemy:
        return enemy
    metric = row.get('observed_metric')
    if not isinstance(metric, dict):
        return None
    for key in ('enemy', 'enemy_monster', 'enemy_expected'):
        value = metric.get(key)
        if isinstance(value, str) and value:
            return value
    egg_need = metric.get('egg_need')
    if isinstance(egg_need, dict):
        value = egg_need.get('enemy_monster') or egg_need.get('enemy')
        if isinstance(value, str) and value:
            return value
    return None


def _boss_battle_seen(mem, records, chapter, boss_name):
    """True when this boss phase produced any observed boss fight."""
    from .. import hanjuku_chart as chart
    from .. import hanjuku_reference as reference
    if mem.get('boss_defeated') == chapter:
        return True
    victories = mem.get('boss_victories')
    if isinstance(victories, dict) and victories:
        return True
    if mem.get('boss_hp_seen') is not None:
        return True
    history = mem.get('boss_hp_history')
    if isinstance(history, list) and history:
        return True
    boss_sites = set(chart.boss_sites(chapter) or ())
    for row in mem.get('sortie_history') or ():
        if isinstance(row, dict) and (row.get('target') in boss_sites
                                      or row.get('castle') in boss_sites):
            return True
    boss_names = {boss_name} | set(chart.BOSSES.values()) | set(reference.BOSS_GENERALS)
    if chapter == 4:
        # Chapter 4's four sites are fought as the season kings, not as the
        # chart's ボス name. Without these names a live site battle looks
        # like "no boss battle" to the audit (docich#5397).
        from ..hanjuku_map_sources import SEASON_KINGS
        boss_names |= set(SEASON_KINGS)
    for record in records or ():
        if not isinstance(record, dict):
            continue
        if record.get('decision') in ('battle_start', 'battle_result', 'battle_egg_plan', 'egg_battle'):
            enemy = _boss_combat_enemy(record)
            if enemy in boss_names or reference.is_boss_target(enemy):
                return True
        elif record.get('decision') == 'sortie_outcome':
            metric = record.get('observed_metric')
            castle = record.get('castle') or (metric.get('castle')
                                              if isinstance(metric, dict) else None)
            if castle in boss_sites:
                return True
        elif record.get('decision') in ('boss_defeated', 'boss_victory', 'boss_defeated_observed'):
            return True
    return False


def _rows_boss_battle(rows, chapter, boss_name):
    """Boss battle evidence in a decision window (persisted across observations)."""
    from .. import hanjuku_chart as chart
    from .. import hanjuku_reference as reference
    boss_sites = set(chart.boss_sites(chapter) or ())
    boss_names = {boss_name} | set(chart.BOSSES.values()) | set(reference.BOSS_GENERALS)
    if chapter == 4:
        # See _boss_battle_seen: the season kings are chapter 4's real boss
        # enemies, so a site battle must count as boss evidence.
        from ..hanjuku_map_sources import SEASON_KINGS
        boss_names |= set(SEASON_KINGS)
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        if row.get('decision') in ('battle_start', 'battle_result', 'battle_egg_plan', 'egg_battle'):
            enemy = _boss_combat_enemy(row)
            if enemy in boss_names or reference.is_boss_target(enemy):
                return True
        elif row.get('decision') == 'sortie_outcome':
            metric = row.get('observed_metric')
            castle = row.get('castle') or (metric.get('castle')
                                           if isinstance(metric, dict) else None)
            if castle in boss_sites:
                return True
        elif row.get('decision') in ('boss_defeated', 'boss_victory', 'boss_defeated_observed'):
            return True
    return False


def _boss_entry_evidence(mem, rows, chapter, now):
    """Return a measured boss-site entry, without treating it as a completed battle.

    The Japanese boss-entry message is observed before the battle panel is
    drawn. Keep its timestamp so the audit can defer the zero-battle alert for
    a bounded transition window instead of permanently counting entry as a
    battle.
    """
    from .. import hanjuku_chart as chart
    boss_sites = set(chart.boss_sites(chapter) or ())
    candidates = []
    for row in rows or ():
        if not isinstance(row, dict) or row.get('decision') != 'attack_observed':
            continue
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        castle = _bounded_text(row.get('castle'), 48)
        if castle not in boss_sites:
            castle = _bounded_text(metric.get('castle') or metric.get('target'), 48)
        if castle not in boss_sites:
            continue
        at = row.get('at')
        if type(at) not in (int, float) or not 0 <= at <= now:
            at = None
        candidates.append({
            'at': float(at) if at is not None else None,
            'general': _bounded_text(row.get('general'), 48),
            'castle': castle,
            'step': _bounded_text(row.get('chart_step'), 64),
            'source': 'decision_log',
        })

    from .state.regions import PLAN, region
    plan = region(mem, PLAN)
    attack = plan.get('attack') if isinstance(plan, dict) else None
    if (isinstance(attack, dict) and attack.get('side') == 'attack'
            and attack.get('entry_evidence') == 'measured_boss_entry'
            and attack.get('castle') in boss_sites):
        general = _bounded_text(attack.get('general'), 48)
        castle = _bounded_text(attack.get('castle'), 48)
        step = _bounded_text(attack.get('step'), 64)
        matching = [entry for entry in candidates
                    if entry.get('general') == general
                    and entry.get('castle') == castle
                    and entry.get('step') == step]
        if matching:
            return max(matching, key=lambda entry: entry.get('at') or 0)
        return {'at': None, 'general': general, 'castle': castle,
                'step': step, 'source': 'active_plan'}
    return max(candidates, key=lambda entry: entry.get('at') or 0) if candidates else None


def _remember_boss_entry(current, entry, now):
    """Persist the newest measured entry once, including when only plan state remains."""
    if not isinstance(entry, dict):
        return
    general = _bounded_text(entry.get('general'), 48)
    castle = _bounded_text(entry.get('castle'), 48)
    step = _bounded_text(entry.get('step'), 64)
    source = _bounded_text(entry.get('source'), 24)
    same_entry = (current.get('entry_general') == general
                  and current.get('entry_castle') == castle
                  and current.get('entry_step') == step)
    at = entry.get('at')
    if type(at) not in (int, float) or not 0 <= at <= now:
        at = current.get('entry_observed_at') if same_entry else None
    if type(at) not in (int, float):
        at = now
    previous = current.get('entry_observed_at')
    previous_valid = type(previous) in (int, float)
    # An active-plan observation may arrive before its decision-log row.  The
    # later row is more authoritative even when its event timestamp is older
    # than the fallback observation time; prefer that measured timestamp.
    source_rank = {'active_plan': 0, 'decision_log': 1}
    source_upgrade = (same_entry
                      and source_rank.get(source, -1)
                      > source_rank.get(current.get('entry_source'), -1))
    if (not same_entry or not previous_valid
            or float(at) > float(previous) or source_upgrade):
        current['entry_observed_at'] = float(at)
        current['entry_general'] = general
        current['entry_castle'] = castle
        current['entry_step'] = step
        current['entry_source'] = source


def _boss_entry_grace_active(current, now):
    at = current.get('entry_observed_at')
    return (type(at) in (int, float)
            and max(0.0, float(now) - float(at)) < BOSS_ENTRY_BATTLE_GRACE_SECONDS)


def _boss_incident_id(identity, current):
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|boss|"
           f"{current.get('chapter')}|{current.get('started_at')}")
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]


def _build_boss_incident(runtime, state, after, records, now, current, rows=None):
    mem = after.get('policy') or {}
    context = _context(after)
    if rows is None:
        rows = _read_decisions(runtime, current.get('started_at') or now, now,
                               state.get('identity'))
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    battle_starts = counts.get('battle_start', 0)
    from .. import hanjuku_reference as reference
    boss_enemies = set(reference.BOSS_GENERALS)
    if current.get('chapter') == 4:
        from ..hanjuku_map_sources import SEASON_KINGS
        boss_enemies |= set(SEASON_KINGS)
    boss_battles = sum(1 for row in rows if row.get('decision') == 'battle_start'
                       and (row.get('enemy') == current.get('boss_name')
                            or row.get('enemy') in boss_enemies))
    signals = ['boss_no_battle']
    if current.get('moving_boss_ambush_wait_capped'):
        signals.append('moving_boss_wait_capped')
    if not mem.get('boss_cell'):
        signals.append('boss_cell_missing')
    if not (mem.get('boss_hp_seen') or mem.get('boss_hp_history')):
        signals.append('boss_hp_missing')
    if not any(name.startswith('boss_pursuit') for name in counts):
        signals.append('boss_pursuit_idle')
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    for name in _signals(context, counts, confirmed, departures, battle_starts):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    confidence = 'high'
    reasons = []
    if float(current.get('max_gap_s') or 0) > MAX_GAP_SECONDS:
        reasons.append('observation_gap')
    if int(current.get('observations') or 0) < 20:
        reasons.append('few_observations')
    if context is None:
        reasons.append('context_missing')
    if reasons:
        confidence = 'medium' if reasons == ['observation_gap'] else 'low'
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': current.get('chapter'), 'month': mem.get('month'),
                 'first_at': current.get('started_at'), 'last_at': now,
                 'closed_at': now, 'duration_s': max(0.0, now - current.get('started_at')),
                 'first_tick': current.get('first_tick'), 'last_tick': current.get('last_tick'),
                 'duration_ticks': None, 'observations': current.get('observations'),
                 'max_gap_s': current.get('max_gap_s'), 'started_clean': True}
    move_launches = sum(1 for row in rows if row.get('decision') == 'order_launched'
                        and row.get('purpose') == 'move')
    identity = state.get('identity') or {}
    signal_text = '+'.join(signals) if signals else 'boss_no_battle'
    record = {
        'schema': SCHEMA,
        'event': 'boss_phase_no_battle',
        'kind': 'boss_phase_no_battle',
        'confidence': confidence,
        'confidence_reasons': reasons,
        'chapter': current.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'boss_phase': {
            'chapter': current.get('chapter'),
            'boss_name': current.get('boss_name'),
            'bosses': list(current.get('bosses') or []),
            'started_at': current.get('started_at'),
            'first_tick': current.get('first_tick'),
            'last_at': now,
            'last_tick': current.get('last_tick'),
            'observed_s': max(0.0, now - (current.get('started_at') or now)),
            'observations': current.get('observations'),
            'max_gap_s': current.get('max_gap_s'),
            'battle_count': 0,
            'battle_starts': battle_starts,
            'moving_boss_ambush_wait_capped': current.get('moving_boss_ambush_wait_capped') is True,
            'boss_entry': ({
                'observed_at': float(current.get('entry_observed_at')),
                'age_s': max(0.0, float(now) - float(current.get('entry_observed_at'))),
                'grace_s': BOSS_ENTRY_BATTLE_GRACE_SECONDS,
                'general': _bounded_text(current.get('entry_general'), 48),
                'castle': _bounded_text(current.get('entry_castle'), 48),
                'step': _bounded_text(current.get('entry_step'), 64),
                'source': _bounded_text(current.get('entry_source'), 24),
            } if type(current.get('entry_observed_at')) in (int, float) else None),
            'boss_hp_seen': mem.get('boss_hp_seen'),
            'boss_hp_history_count': len(mem.get('boss_hp_history') or []),
            'boss_cell': mem.get('boss_cell'),
            'captured_count': len(mem.get('captured') or []),
        },
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
            'battle_starts': battle_starts,
            'boss_battles': boss_battles,
            'moves': move_launches,
            'house_dispatches': counts.get('goal_dispatch', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_starts, 'boss_battles': boss_battles},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': current.get('bot_version') or after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    record['incident_id'] = _boss_incident_id(identity, current)
    record['signature'] = 'boss_no_battle'
    record['fingerprint'] = _fingerprint(current.get('chapter'), 'boss_phase_no_battle',
                                          ['boss_no_battle'])
    record['auto_file'] = confidence == 'high'
    return _shrink(record)



CAMP_TERMINAL = {
    'camp_recall_aborted': ('camp_recall_failed', 'failed'),
    'camp_boss_redirect_aborted': ('camp_recall_failed', 'failed'),
    'camp_recall_skipped': ('camp_recall_cancelled', 'cancelled'),
    'camp_recall_unconfirmed': ('camp_recall_unconfirmed', 'unconfirmed'),
    'camp_escape_move_unconfirmed': ('camp_escape_move_unconfirmed', 'unconfirmed'),
}
CAMP_OUTCOME_RANK = {'failed': 0, 'cancelled': 1, 'unconfirmed': 2}


def _camp_reason_code(decision, event, reason):
    if decision == 'camp_escape_move_unconfirmed':
        return 'camp_escape_move_unconfirmed'
    # The explicit terminal event is authoritative. The shared Japanese
    # fallback sentence used to contain "到着" even when no A receipt existed,
    # so substring matching could label a pre-dispatch failure as an arrival
    # failure (docich#5248).
    if event == 'dispatch_unconfirmed':
        return 'camp_dispatch_unconfirmed'
    if event == 'arrival_unconfirmed':
        return 'camp_arrival_unconfirmed'
    text = f"{event or ''} {reason or ''}"
    if 'camp_menu_not_opened' in text or 'メニューが開かない' in text:
        return 'camp_menu_unread'
    if 'cursor_unconfirmed' in text or 'カーソル' in text:
        return 'camp_cursor_unread'
    if '上限' in text:
        return 'camp_recall_limit'
    if '屋根' in text or 'no_roof' in text:
        return 'camp_no_roof'
    if 'unclassified_screen' in text or '未分類' in text:
        return 'camp_unclassified_screen'
    if 'arrival_unconfirmed' in text:
        return 'camp_arrival_unconfirmed'
    if decision == 'camp_boss_redirect_aborted':
        return 'camp_boss_redirect'
    return 'other'


def _bounded_cell(value):
    return list(value) if (isinstance(value, (list, tuple)) and len(value) == 2
                           and all(type(item) is int for item in value)) else None


def _bounded_jump_evidence(value):
    if not isinstance(value, dict):
        return None
    active, seen = value.get('active'), value.get('seen')
    evidence = {'attempt': _bounded_int(value.get('attempt'), 0, 10 ** 6),
                'active': active if type(active) is bool else None,
                'seen': seen if type(seen) is bool else None,
                'moves': _bounded_int(value.get('moves'), 0, 10 ** 6),
                'wait': _bounded_int(value.get('wait'), 0, 10 ** 6),
                'age': _bounded_int(value.get('age'), 0, 10 ** 6),
                'last_result': _bounded_text(value.get('last_result'), 64)}
    return evidence if any(item is not None for item in evidence.values()) else None


def _camp_event(record):
    """One terminal camp-recall or cliff-escape incident, or None."""
    if not isinstance(record, dict):
        return None
    decision = record.get('decision')
    if decision not in CAMP_TERMINAL and decision != 'camp_group_screen':
        return None
    event = record.get('resulting_event') if isinstance(record.get('resulting_event'), str) else None
    if decision == 'camp_group_screen' and event != 'unclassified_screen_closed':
        return None
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    # Cliff escape confirms a field-cursor move, not a camp return. Be
    # defensive against older callers that still label it as unconfirmed.
    if decision == 'camp_recall_unconfirmed' and metric.get('escape_move') is True:
        return None
    if decision == 'camp_escape_move_unconfirmed' and metric.get('escape_move') is not True:
        return None
    # docich#6495: older records could label a foreign-picker preemption as an
    # escape failure. The terminal status is the authoritative classification;
    # a preempted wait is retry evidence, not a defect incident.
    if (decision == 'camp_escape_move_unconfirmed'
            and metric.get('status') == 'dispatch_preempted'):
        return None
    if decision in CAMP_TERMINAL:
        kind, outcome = CAMP_TERMINAL[decision]
    else:
        kind, outcome = 'camp_recall_cancelled', 'cancelled'
    reason = record.get('reason') if isinstance(record.get('reason'), str) else None
    camp = _bounded_cell(metric.get('camp'))
    target_cell = _bounded_cell(metric.get('target_cell'))
    camp_world = _bounded_cell(metric.get('camp_world'))
    boss_cell = _bounded_cell(metric.get('boss_cell'))
    y_jump = _bounded_jump_evidence(metric.get('y_jump'))
    castle = _bounded_text(metric.get('castle'), 48)
    general = _bounded_text(record.get('general') or metric.get('general'), 48)
    return {
        'kind': kind,
        'outcome': outcome,
        'decision': decision,
        'reason_code': _camp_reason_code(decision, event, reason),
        'reason': _bounded_text(reason, 200),
        'resulting_event': _bounded_text(event, 64),
        'general': general,
        'camp': camp,
        'target_cell': target_cell,
        'camp_world': camp_world,
        'boss_cell': boss_cell,
        'y_jump': y_jump,
        'castle': castle,
        'stage': _bounded_text(metric.get('stage'), 32),
        'steps': _bounded_int(metric.get('steps'), 0, 10 ** 6),
        'fort_status_reads': _bounded_int(metric.get('fort_status_reads'), 0, 10 ** 6),
        'fort_status_observations': _bounded_int(metric.get('fort_status_observations'), 0, 10 ** 6),
        'fort_list_observations': _bounded_int(metric.get('fort_list_observations'), 0, 10 ** 6),
        'fort_menu_observations': _bounded_int(metric.get('fort_menu_observations'), 0, 10 ** 6),
        'input_receipt_confirmed': (
            metric.get('input_receipt_confirmed') is True
            if 'input_receipt_confirmed' in metric else metric.get('input_sent') is True),
        'input_sent': metric.get('input_sent') is True,
        'picker_closed': metric.get('picker_closed') is True,
        'escape_move': metric.get('escape_move') is True,
        'interrupted': metric.get('interrupted') is True,
        'mode_lost': metric.get('mode_lost') is True,
        'recent_screens': [kind for kind in
                           (_bounded_text(raw, 32) for raw in
                            (metric.get('recent_screens')
                             if isinstance(metric.get('recent_screens'), list) else [])[:6])
                           if kind is not None],
        'screen': _bounded_text(metric.get('screen_kind') or metric.get('screen')
                                or record.get('screen_kind'), 32),
        'screen_text': _bounded_text(metric.get('screen_text') or metric.get('text'), 120),
        'observed_general': _bounded_text(metric.get('observed_general'), 48),
        'at': record.get('at') if type(record.get('at')) in (int, float) else None,
    }


def _build_camp_incident(runtime, state, after, event, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    signals = [event['kind']]
    if event.get('reason_code') and event['reason_code'] != 'other':
        signals.append(event['reason_code'])
    flow = (context or {}).get('flow') or {}
    if flow.get('recall'):
        signals.append('camp_in_flight')
    if counts.get('camp_menu_unread'):
        signals.append('camp_menu_unread')
    if counts.get('camp_recall_battle') or counts.get('camp_recall_interrupted'):
        signals.append('camp_battle_interrupt')
    seen, unique = set(), []
    for name in signals:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    signals = unique[:8]
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    identity = state.get('identity') or {}
    # owner 2026-11-29 (#5869): dispatch の待機が設計上の上限（6 steps）に達して
    # 「未確認のまま保持」した終端は、詰まりではなく設計どおり。入力の受理は
    # 確認できている（input_receipt_confirmed）のに picker が閉じない場合、
    # 毎月 high confidence で起票され続けるため confidence を下げる。
    confidence, camp_reasons = 'high', []
    if (event['kind'] == 'camp_recall_unconfirmed'
            and event.get('input_receipt_confirmed') is True
            and event.get('picker_closed') is not True
            and type(event.get('steps')) is int and event['steps'] >= 6):
        confidence = 'medium'
        camp_reasons = ['dispatch_bound_reached']
    record = {
        'schema': SCHEMA,
        'event': event['kind'],
        'kind': event['kind'],
        'confidence': confidence,
        'confidence_reasons': camp_reasons,
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'camp_event': dict(event),
        'sorties': {
            'confirmed': confirmed,
            'departures': None,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"{event['kind']}|{event['reason_code']}|{event.get('camp')}|"
           f"{event.get('general')}|{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = event['kind']
    record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], [event['kind']])
    record['auto_file'] = True
    return _shrink(record)



SORTIE_TERMINAL = {
    'sortie_launch_failed': ('sortie_failed', 'failed'),
    'order_failed': ('sortie_failed', 'failed'),
    'sortie_cancelled_observed': ('sortie_cancelled', 'cancelled'),
}


def _sortie_reason_code(decision, record):
    text = ' '.join(str(record.get(key) or '') for key in
                    ('deviation_reason', 'reason', 'resulting_event'))
    if decision == 'sortie_launch_failed':
        return 'sortie_launch_not_observed'
    if decision == 'sortie_cancelled_observed':
        return 'sortie_unit_stayed'
    if decision == 'situation_held':
        return 'sortie_retry_exhausted'
    if '城メニュー' in text or '開かず' in text:
        return 'sortie_source_menu'
    if '本城も出せない' in text:
        return 'sortie_no_source'
    if '出撃一覧に見えない' in text:
        return 'sortie_general_missing'
    if '切り札一覧' in text:
        return 'sortie_card_menu'
    if '携行札を読めない' in text:
        return 'sortie_card_unread'
    if '移動元に残す将軍がいない' in text:
        return 'sortie_no_spare'
    if 'ステータス表示が開き続けた' in text:
        return 'sortie_status_screen'
    if '卵破損' in text:
        return 'sortie_hero_egg'
    if '出撃要求が送信・受理されない' in text:
        return 'sortie_order_unaccepted'
    return 'sortie_order_failed'


def _sortie_event(record):
    """One terminal sortie failure/cancel decision, or None."""
    if not isinstance(record, dict):
        return None
    decision = record.get('decision')
    variant = record.get('strategy_variant')
    if decision == 'situation_held':
        if variant not in ('attack_retry_exhausted', 'boss_retry_exhausted'):
            return None
        kind, outcome = 'sortie_failed', 'failed'
    elif decision in SORTIE_TERMINAL:
        kind, outcome = SORTIE_TERMINAL[decision]
    else:
        return None
    # owner 2026-11-29 (#5856): an order closed with 'carried_kit_empty' was
    # deliberately cancelled so the wave would not depart unarmed (docich#5353,
    # owner: resources before losses). That is not a sortie failure to file.
    if (decision == 'order_failed'
            and str(record.get('deviation_reason') or '') == 'carried_kit_empty'):
        return None
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    step = _bounded_text(record.get('chart_step') or metric.get('step'), 64)
    general = _bounded_text(record.get('general') or metric.get('general'), 48)
    source = _bounded_text(record.get('source') or metric.get('source'), 48)
    target = _bounded_text(record.get('target') or metric.get('target'), 48)
    purpose = _bounded_text(record.get('purpose') or metric.get('purpose'), 32)
    reason = record.get('deviation_reason') or record.get('reason')
    return {
        'kind': kind,
        'outcome': outcome,
        'decision': decision,
        'reason_code': _sortie_reason_code(decision, record),
        'reason': _bounded_text(reason, 200),
        'step': step,
        'step_local': step.rsplit(':', 1)[-1] if step else None,
        'general': general,
        'source': source,
        'target': target,
        'purpose': purpose,
        'misses': _bounded_int(metric.get('misses'), 0, 10 ** 6),
        'strategy_variant': _bounded_text(variant, 40),
        'at': record.get('at') if type(record.get('at')) in (int, float) else None,
        'screen': _bounded_text(record.get('screen_kind'), 32),
    }



def _castle_ownership_events(runtime, state, event, now):
    """Ownership decisions on the cancelled/failed sortie's castles.

    #7530: a move-order cancellation is explainable when the target castle
    was lost mid-march, but the incident only listed the month's plain
    lost-castle names without their timing.  Correlate the decision rows so
    the next incident shows whether the loss came before or after the
    cancellation instead of requiring a VM log dive.
    """
    target = event.get('target')
    source = event.get('source')
    castles = {name for name in (target, source) if isinstance(name, str) and name}
    if not castles:
        return []
    since = max(0.0, float(now) - 900)
    rows = _read_decisions(runtime, since, now, state.get('identity'))
    cancel_at = event.get('at') if type(event.get('at')) in (int, float) else None
    out = []
    for row in rows:
        if row.get('decision') not in ('castle_lost_observed', 'castle_owned_observed'):
            continue
        castle = row.get('castle')
        if not isinstance(castle, str) or castle not in castles:
            continue
        at = row.get('at') if type(row.get('at')) in (int, float) else None
        entry = {
            'decision': row['decision'],
            'castle': castle,
            'at': at,
            'role': 'target' if castle == target else 'source',
        }
        if cancel_at is not None and at is not None:
            entry['seconds_before_cancel'] = round(cancel_at - at, 1)
        out.append(entry)
    return out[-4:]


def _build_sortie_incident(runtime, state, after, event, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    castle_events = _castle_ownership_events(runtime, state, event, now)
    if castle_events:
        event['castle_events'] = castle_events
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    signals = [event['kind']]
    if event.get('reason_code'):
        signals.append(event['reason_code'])
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    # docich#5162 (owner 2026-11-23): only the explicit "order was not sent or
    # accepted" reason is transient when the month has other confirmed launches.
    # Unknown order failures, confirmed launch failures, and exhausted retries
    # remain high so an unrelated failure cannot be silently downgraded.
    month_scope = month_sorties.get('scope') if isinstance(month_sorties, dict) else None
    same_month_scope = (
        isinstance(month_scope, (list, tuple))
        and list(month_scope) == [mem.get('chapter'), mem.get('month')]
        and mem.get('chapter') is not None and mem.get('month') is not None
    )
    confidence, confidence_reasons = 'high', []
    if (event.get('decision') == 'order_failed'
            and event.get('reason_code') == 'sortie_order_unaccepted'
            and same_month_scope and type(confirmed) is int and confirmed > 0):
        confidence = 'medium'
        confidence_reasons = ['sortie_month_launched']
    identity = state.get('identity') or {}
    record = {
        'schema': SCHEMA,
        'event': event['kind'],
        'kind': event['kind'],
        'confidence': confidence,
        'confidence_reasons': confidence_reasons,
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'sortie_event': dict(event),
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
            'sortie_launch_failed': counts.get('sortie_launch_failed', 0),
            'sortie_cancelled_observed': counts.get('sortie_cancelled_observed', 0),
            'sortie_launch_unverified': counts.get('sortie_launch_unverified', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"{event['kind']}|{event['reason_code']}|{event.get('step_local')}|"
           f"{event.get('general')}|{event.get('target')}|{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = event['kind']
    record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'], [event['kind']])
    record['auto_file'] = True
    return _shrink(record)


SORTIE_NON_PURPOSES = frozenset({'move', 'house', 'repair', 'recall', 'defend'})


def _context_order(after, step):
    context = _context(after)
    chart = ((context or {}).get('plan') or {}).get('chart_plan') or {}
    orders = chart.get('orders') if isinstance(chart.get('orders'), list) else []
    for order in orders:
        if isinstance(order, dict) and order.get('step') == step:
            return order
    launched = (((context or {}).get('world') or {}).get('launched_orders') or {})
    order = launched.get(step) if isinstance(launched, dict) else None
    return order if isinstance(order, dict) else {}



def _remaining_cards(selected, used):
    used = [card for card in (used or []) if isinstance(card, str)]
    remaining = []
    for card in selected or ():
        if not isinstance(card, str):
            continue
        if card in used:
            used.remove(card)
        else:
            remaining.append(card)
    return remaining[:12]


def _remaining_cards_are_unconfirmed(remaining, *evidence_groups):
    """Require enough unconfirmed evidence for every remaining copy.

    One physical selection can appear in both attempted and unclassified
    ledgers; use the maximum per-name count across evidence sources rather
    than adding overlapping ledgers. One attempt at one of five identical
    cards must not hide the other four as untried resources.
    """
    remaining_counts = Counter(card for card in remaining if isinstance(card, str))
    if not remaining_counts:
        return False
    unconfirmed_counts = Counter()
    for group in evidence_groups:
        group_counts = Counter(card for card in (group or ()) if isinstance(card, str))
        unconfirmed_counts |= group_counts
    return not (remaining_counts - unconfirmed_counts)


def _battle_resources(record):
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    # docich#5542/#5551: a ledger-sourced count is the last observed value,
    # not a battle-time remaining egg. Counting it produced repeated false
    # "eggs left" incidents, so only a measured count is resource evidence.
    egg = _bounded_int(metric.get('egg_uses'), 0, 10 ** 6)
    egg_ledger = egg
    egg_selected = _bounded_int(metric.get('egg_selected'), 0, 10 ** 6)
    ledger_only = False
    if metric.get('egg_uses_source') == 'ledger':
        # owner 2026-11-26 (option B): 台帳の正数は実残数ではないが、この戦闘で
        # 卵戦に入っていないなら「卵を使わなかった」ことの証拠にはなる。
        # 実測（egg_available_unused）がある場合を除き、台帳のみの場合は
        # egg_ledger_only を立てて判別できるようにする。
        # owner (egg-loss detection): この戦闘で卵を選択した実測
        # (egg_selected) がある場合、台帳の正数は選択前の値を読んだものなので
        # 残存の証拠に使わない。
        measured = metric.get('egg_available_unused') is True
        unavailable_proven = (metric.get('egg_white_seen') is not True
                              and (metric.get('egg_menu_unavailable_seen') is True
                                   or metric.get('egg_broken_known') is True
                                   or metric.get('egg_absent_known') is True))
        if unavailable_proven:
            ledger_only = False
            egg = 0
        else:
            ledger_only = (not measured and (egg or 0) > 0
                           and not egg_selected
                           and metric.get('egg_battle') is not True)
            egg = 1 if (measured or ledger_only) else 0
    selected = [card for card in (metric.get('cards_selected') or [])
                if isinstance(card, str)][:12]
    used = [card for card in (metric.get('cards_used') or [])
            if isinstance(card, str)][:12]
    pending = record.get('card')
    if not isinstance(pending, str):
        pending = metric.get('card_pending') if isinstance(metric.get('card_pending'), str) else None
    from .judgment.battle import _card_selection_copy_entries
    # cards_selected records selection actions. A bounded retry is another
    # action against the same unconfirmed copy, so collapse that lineage before
    # treating duplicate entries as separate remaining resources (#6777).
    remaining = _remaining_cards(_card_selection_copy_entries(
        metric, legacy_retry_attempts=True), used)
    if pending and pending not in remaining and pending not in used:
        remaining.append(pending)
    # owner 2026-11-26: a battle that never opened the card list carries no
    # selection history; the flow now records the measured leftover names so
    # a real "lost with carried cards" still counts.
    for card in (metric.get('cards_left_unused') or ()):
        if isinstance(card, str) and card not in remaining and card not in used:
            remaining.append(card)
    # owner 決定 2026-11-23 (#5117): the live list proved this card missing
    # (battle_card_missing), so it is not carried and not a remaining resource.
    missing = {card for card in (metric.get('cards_missing') or ())
               if isinstance(card, str)}
    remaining = [card for card in remaining if card not in missing]
    # docich#5101: keep the remaining-card signature unchanged (the retreat with
    # a card left is the alert either way), but expose whether that card had
    # already been tried, so triage can tell "the spend attempt failed" from
    # "the card was never given a chance".
    # Keep multiplicity: each list entry is one bounded selection attempt.
    attempted = [card for card in (metric.get('cards_attempted') or ())
                 if isinstance(card, str)][:12]
    retried = [card for card in (metric.get('cards_spend_retry') or ())
               if isinstance(card, str)][:12]
    resources = []
    if egg:
        resources.append('egg')
    if remaining:
        resources.append('card')
    return {
        'resources': resources,
        'egg_uses': egg,
        'egg_uses_ledger': egg_ledger,
        'egg_selected': egg_selected,
        'egg_ledger_only': bool(ledger_only),
        'cards_selected': selected,
        'cards_used': used,
        'cards_remaining': remaining[:12],
        'cards_missing': sorted(missing)[:12],
        'card_pending': pending,
        'cards_attempted': sorted(attempted)[:12],
        'cards_spend_retry': sorted(retried)[:12],
        'cards_retry_selected': sorted(card for card in (metric.get('cards_retry_selected') or ())
                                       if isinstance(card, str))[:12],
        'cards_unconfirmed_egg_drop': _egg_drop_cards(remaining)[:12],
        # docich#5158: selections whose announce receipt never calibrated are
        # the same structural gap as egg-drop cards — the audit cannot tell a
        # used card from an unused one.
        # Keep duplicate entries so the audit can distinguish one
        # unconfirmed copy from several identical copies.
        'cards_unclassified': sorted(card for card in (metric.get('cards_unclassified') or ())
                                     if isinstance(card, str))[:12],
    }


def _egg_drop_cards(cards):
    """Remaining cards whose consumption this audit cannot confirm (#5165).

    Egg-drop cards act by dropping the enemy's egg. v129 forbids treating an
    enemy HP drop as a confirmed consumption without a calibrated screen
    signature, so a remaining egg-drop card is *structurally unconfirmed*
    rather than evidence that the bot skipped a usable card.
    """
    from .. import hanjuku_reference as reference
    out = []
    for card in cards:
        row = reference.CARDS.get(card) if isinstance(card, str) else None
        if isinstance(row, dict) and (row.get('egg_drop') or 0) > 0:
            out.append(card)
    return out


# Must match judgment.battle.RETREAT_RESOURCE_FLOOR_HP (a test guards the
# equality). At or below this HP the battle flow deliberately stops every
# card/egg detour and retreats: g460 lost the general 24 -> 12 -> 0 while
# waiting in card menus. A retreat there is the designed safety valve, not a
# resource left behind (owner 2026-11-23, docich#5130).
SAFETY_FLOOR_HP = 4


def _hp_value(value):
    """Bounded HP for the safety-floor check, accepting a digit string.

    The retreat record normally carries an int, but a decoded screen value can
    arrive as a numeric string; a silent None there would disable the floor and
    file the designed safety valve as 'resources left behind' (docich#5202).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return _bounded_int(value, -1, 10 ** 6)


def _battle_resource_event(record):
    """Loss/retreat while eggs or cards remain, or None."""
    if not isinstance(record, dict):
        return None
    decision = record.get('decision')
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    if decision == 'battle_hero_retreat_select':
        if record.get('choice') != 'たいきゃく':
            return None
        outcome = 'retreat'
        outcome_source = None
    elif decision == 'battle_retreat_preempted_card':
        outcome = 'retreat'
        outcome_source = None
    elif decision == 'battle_result':
        if record.get('outcome') == 'loss':
            outcome = 'loss'
            outcome_source = 'battle_end'
        elif (record.get('outcome') == 'unclassified'
              and type(metric.get('ally_hp')) is int
              and metric.get('ally_hp') == 0
              and metric.get('enemy_hp') is None):
            # The panel can disappear after the ally reaches 0 HP before the
            # enemy HP is readable. Treat that measured ally-zero as a loss;
            # both-zero and unread ally HP stay ambiguous and are dropped.
            outcome = 'loss'
            outcome_source = 'ally_zero_enemy_unread'
        else:
            return None
    else:
        return None
    if outcome == 'retreat':
        hp = _hp_value(metric.get('ally_hp'))
        if hp is not None and 0 < hp <= SAFETY_FLOOR_HP:
            return None
    resources = _battle_resources(record)
    if not resources['resources']:
        return None
    general = _bounded_text(record.get('general') or record.get('ally')
                            or metric.get('general'), 48)
    return {
        'kind': ('battle_loss_with_resources' if outcome == 'loss'
                 else 'battle_retreat_with_resources'),
        'outcome': outcome,
        'outcome_source': outcome_source,
        'decision': decision,
        'resources': resources['resources'],
        'egg_uses': resources['egg_uses'],
        'egg_uses_ledger': resources.get('egg_uses_ledger'),
        'egg_selected': resources.get('egg_selected'),
        # Rendering shows egg_summon_seen, so the event must carry the measured
        # flag instead of the renderer reading a missing key as False. Keep
        # the two supporting reasons next to it for triage.
        'egg_summon_seen': metric.get('egg_summon_seen') is True,
        'egg_last_resort_gates': (metric.get('egg_last_resort_gates')
                                  if isinstance(metric.get('egg_last_resort_gates'), dict) else None),
        'egg_available_unused': metric.get('egg_available_unused') is True,
        'egg_battle': metric.get('egg_battle') is True,
        'egg_ledger_only': resources.get('egg_ledger_only') is True,
        # F2: 白行の実測だけが「戦闘中に使える卵を見た」証拠。台帳由来の
        # egg_available_unused と区別して high 判定に渡す。
        'egg_white_seen': metric.get('egg_white_seen') is True,
        'egg_menu_unavailable_seen': metric.get('egg_menu_unavailable_seen') is True,
        'egg_menu_unread_seen': metric.get('egg_menu_unread_seen') is True,
        'command_open_pending': metric.get('command_open_pending') is True,
        'command_open_owner': _bounded_text(metric.get('command_open_owner'), 32),
        'resource_menu_observed': metric.get('resource_menu_observed') is True,
        'resource_menu_after_egg': metric.get('resource_menu_after_egg') is True,
        'egg_broken_known': metric.get('egg_broken_known') is True,
        'egg_absent_known': metric.get('egg_absent_known') is True,
        'cards_selected': resources['cards_selected'],
        'cards_used': resources['cards_used'],
        'cards_remaining': resources['cards_remaining'],
        'cards_unconfirmed_egg_drop': resources['cards_unconfirmed_egg_drop'],
        # docich#5165/#5158: every remaining card is either an egg-drop card or
        # a selection whose announce signature never calibrated. The audit
        # cannot confirm the use, so this is a detection-limit signal, not proof
        # the bot wasted a usable card.
        # docich#5198: a remaining card the survival list already tried is the
        # same unconfirmed signature even when the settle never reached the
        # cards_unclassified ledger (e.g. the flow was dropped or the battle
        # ended mid-attempt). docich#6777: an announce retry's re-selection is
        # collapsed back into the same physical-copy lineage before this check;
        # the retry receipt therefore downgrades that one ambiguous copy instead
        # of minting extra high-confidence remaining copies.
        'cards_unconfirmed_only': _remaining_cards_are_unconfirmed(
            resources['cards_remaining'], resources['cards_unconfirmed_egg_drop'],
            resources['cards_unclassified'], resources['cards_attempted'],
            resources['cards_spend_retry']),
        'cards_unclassified': resources['cards_unclassified'],
        'cards_attempted': resources['cards_attempted'],
        'cards_spend_retry': resources['cards_spend_retry'],
        'cards_retry_selected': resources.get('cards_retry_selected') or [],
        'card_pending': resources['card_pending'],
        'general': general,
        'enemy': _bounded_text(record.get('enemy') or metric.get('enemy'), 48),
        'castle': _bounded_text(record.get('castle') or metric.get('castle'), 48),
        'side': _bounded_text(record.get('side') or metric.get('side'), 16),
        'step': _bounded_text(record.get('chart_step') or metric.get('step'), 64),
        'ally_hp': _bounded_int(metric.get('ally_hp'), 0, 10 ** 6),
        'enemy_hp': _bounded_int(metric.get('enemy_hp'), 0, 10 ** 6),
        'retreat_selected': metric.get('hero_retreat_selected') is True,
        'reason': _bounded_text(record.get('reason'), 200),
        'at': record.get('at') if type(record.get('at')) in (int, float) else None,
    }


def _battle_reveal_failed_cards(rows, event):
    """Carried cards this same battle could not even reveal in the egg menu."""
    step = event.get('step')
    if not isinstance(step, str) or not step:
        return []
    event_at = event.get('at') if type(event.get('at')) in (int, float) else None
    boundary = None
    if event_at is not None:
        for row in rows or ():
            if not isinstance(row, dict) or row.get('chart_step') != step:
                continue
            at = row.get('at')
            if type(at) not in (int, float) or at >= event_at:
                continue
            if row.get('decision') in ('battle_start', 'battle_result'):
                boundary = at if boundary is None else max(boundary, at)
    cards = []
    for row in rows or ():
        if not isinstance(row, dict) or row.get('decision') != 'battle_summon_card_reveal_failed':
            continue
        if row.get('chart_step') != step:
            continue
        at = row.get('at')
        if boundary is not None and (type(at) not in (int, float) or at < boundary):
            # The same march can contain more than one fight. A reveal failure
            # before the previous result/start is evidence for that older fight,
            # not for the loss currently being audited.
            continue
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        for card in [row.get('card'), *(metric.get('cards_left') or ())]:
            if isinstance(card, str) and card and card not in cards:
                cards.append(card)
    return cards[:12]


def _build_battle_resource_incident(runtime, state, after, event, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    unrevealed = _battle_reveal_failed_cards(rows, event)
    if unrevealed:
        event['cards_unrevealed'] = unrevealed
        event['cards_unconfirmed_only'] = _remaining_cards_are_unconfirmed(
            event.get('cards_remaining'), event.get('cards_unconfirmed_egg_drop'),
            event.get('cards_unclassified'), event.get('cards_attempted'),
            event.get('cards_spend_retry'), unrevealed)
    departures, launch_events = _departures(rows)
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    signals = [event['kind']]
    for resource in event['resources']:
        signals.append(f"{event['kind']}_with_{resource}")
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    # docich#5165: an egg-drop-only remaining card cannot be confirmed by the
    # current signatures, so keep the occurrence in the ledger at medium rather
    # than filing it as a high-confidence loss. A real egg or a plain card keeps
    # the high signal. When an egg is also left behind, the egg is measured
    # evidence on its own: keep the incident high and only record the card
    # signature limit in the reasons.
    confidence, confidence_reasons = 'high', []
    post_summon = (type(event.get('egg_selected')) is int and event['egg_selected'] > 0
                   and event.get('egg_summon_seen') is True)
    resource_menu_opportunity = (event.get('resource_menu_observed') is True
                                 and (not post_summon
                                      or event.get('resource_menu_after_egg') is True))
    if (event.get('command_open_pending') is True
            and not resource_menu_opportunity):
        confidence = 'medium'
        confidence_reasons = ['resource_menu_open_unconfirmed']
    elif event.get('cards_unconfirmed_only'):
        # docich#5542/F2: 台帳の正数だけでは戦闘時点の残数を確定できない。
        # ただし battle 側の ``egg_available_unused`` は「この戦闘で卵戦・
        # melee-only 召喚・使用不可表示が無く、所持卵が残っていた」ことの
        # 戦闘内証拠であり、未確認札の署名限界で卵自体の損失まで medium に
        # 隠さない。白行が読めた場合も同じく卵の実測として high を維持する。
        # どちらも無い台帳のみの正数と未確認札が重なる敗北は検知限界の
        # occurrence として medium に留める。
        egg_proven = (event.get('egg_available_unused') is True
                      or event.get('egg_white_seen') is True)
        if 'egg' in (event.get('resources') or ()) and egg_proven:
            confidence_reasons = ['cards_unconfirmed_signature_card_only']
        else:
            confidence = 'medium'
            confidence_reasons = ['cards_unconfirmed_signature']
    identity = state.get('identity') or {}
    record = {
        'schema': SCHEMA,
        'event': event['kind'],
        'kind': event['kind'],
        'confidence': confidence,
        'confidence_reasons': confidence_reasons,
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'battle_event': dict(event),
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"{event['kind']}|{','.join(event['resources'])}|"
           f"{event.get('general')}|{event.get('step')}|{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = event['kind']
    if 'egg' in event['resources']:
        # An egg-backed loss is a different incident from a card-only loss:
        # the chapter-wide fingerprint used to make every battle resource
        # event comment on the same open issue across all 12 chapters.
        fingerprint_signals = [event['kind'], f"{event['kind']}_with_egg"]
    else:
        fingerprint_signals = [event['kind']]
    record['fingerprint'] = _fingerprint(mem.get('chapter'), event['kind'],
                                         fingerprint_signals)
    record['auto_file'] = True
    kind = event['kind']
    if kind in ('boss_entry_eggs_unused', 'boss_entry_panel_unread',
                'blind_a_streak', 'battle_loss_with_resources'):
        # owner 2026-11-29 (#5898): a loss that left an egg behind needs the
        # frames of the last minutes, or the next round cannot tell whether the
        # egg menu was shown at all.  docich#7584: パネル未読シグネチャは読めなかった
        # 画面の証拠が主題なので同じ枠数を確保する。
        since = event.get('entered_at')
        if since is None and kind == 'battle_loss_with_resources':
            at = event.get('at')
            since = (float(at) - 180.0) if type(at) in (int, float) else None
        diag = _preserve_diag_frames(
            runtime, record['incident_id'],
            since=since, newest=True, now=now,
            limit=(DIAG_PRESERVE_FRAMES
                   if kind in ('boss_entry_eggs_unused', 'boss_entry_panel_unread') else 30))
        record['evidence']['diag_frames'] = diag
    return _shrink(record)


def _track_battle_resources(runtime, state, after, records, now, on_sealed=None):
    events = [event for event in (_battle_resource_event(record) for record in records or ())
              if event]
    if not events:
        return
    events.sort(key=lambda event: 0 if event['outcome'] == 'loss' else 1)
    event = events[0]
    chapter = (after.get('policy') or {}).get('chapter')
    key = '|'.join(str(part or '') for part in (
        chapter, event['kind'], ','.join(event['resources']),
        event.get('general'), event.get('step')))
    table = state.setdefault('battle_resource_events', {})
    if not isinstance(table, dict):
        table = state['battle_resource_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < BATTLE_RESOURCE_ISSUE_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_battle_resource_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': event['kind'],
                  'resources': list(event['resources']), 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)


def _boss_entry_eggs(mem, general):
    """(remaining egg uses, source) the bot had measured for ``general``, or (None, None).

    ``mem['egg_uses']`` is the ledger but it is not stable (g1373 2026-11-29: it
    held only one general at the end although アテナ's 4 uses were read twice),
    so the status reads are the fallback. Unknown stays unknown: a general with
    no measured egg (ピスタチオ/マンゴスチン: egg None, grey egg row) never fires.
    """
    if not isinstance(mem, dict) or not isinstance(general, str) or not general:
        return None, None
    rec = egg_memory.record(mem, general)
    if (isinstance(rec, dict)
            and (rec.get('broken') is True or rec.get('present') is False
                 or rec.get('uses') == 0)):
        return None, None
    if general in (mem.get('egg_recheck') or []):
        return None, None
    ledger = mem.get('egg_uses')
    if isinstance(ledger, dict):
        uses = egg_memory.current_uses(mem, general, rec)
        if type(uses) is int and uses > 0:
            return uses, 'egg_uses_ledger'
    for key in ('general_statuses', 'post_month_status_last'):
        block = owned_value(mem, key)
        statuses = block.get('statuses') if isinstance(block, dict) else None
        row = statuses.get(general) if isinstance(statuses, dict) else None
        if (isinstance(row, dict) and row.get('egg') and row.get('broken') is not True
                and type(row.get('uses')) is int and row['uses'] > 0):
            return row['uses'], key
    return None, None


def _boss_entry_confirmed_cards(mem, general, step):
    """Cards proven carried by a departure binding, never plan/stock inference."""
    if not isinstance(mem, dict) or not isinstance(general, str) or not general:
        return []
    world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
    launched = world.get('launched_orders') if isinstance(world.get('launched_orders'), dict) else {}
    snapshots = []
    if isinstance(step, str) and step:
        row = launched.get(step)
        snapshots = [row] if isinstance(row, dict) else []
    else:
        snapshots = []
    cards = []
    spent_by_step = mem.get('kit_spent') if isinstance(mem.get('kit_spent'), dict) else {}
    spent = spent_by_step.get(step) if isinstance(step, str) else []
    spent = spent if isinstance(spent, list) else []
    for snapshot in snapshots:
        binding = snapshot.get('departure_binding')
        binding = binding if isinstance(binding, dict) else {}
        if binding.get('general') != general:
            continue
        remaining = [card for card in (binding.get('cards') or [])
                     if isinstance(card, str) and card]
        for card in spent:
            if card in remaining:
                remaining.remove(card)
        for card in remaining:
            if card not in cards:
                cards.append(card)
    return cards[:3]


def _boss_entry_resource_names(resources):
    labels = {'egg': '卵', 'card': '切り札'}
    names = [labels.get(name, name) for name in (resources or [])]
    return 'と'.join(names) if names else '卵'


def _boss_entry_event(entry, now):
    used = set(entry.get('used_resources') or ())
    entry_resources = entry.get('resources') or ['egg']
    resources = [name for name in entry_resources if name not in used]
    egg_required = 'egg' in entry_resources
    egg_ended = type(entry.get('ally_egg_ended_at')) in (int, float)
    egg_unavailable = type(entry.get('egg_unavailable_at')) in (int, float)
    if egg_required and not egg_ended and not egg_unavailable:
        resources = [name for name in resources if name != 'card']
    if not resources:
        return None
    cards = list(entry.get('confirmed_cards') or []) if 'card' in resources else []
    labels = {'egg': '卵', 'card': '切り札'}
    # docich#7584 (2026-12-21): 窓内で戦闘の決定行はあるのに敵名が一度も
    # 読めなかった場合、資源未使用は温存判断のミスではなくパネル未読が上位
    # 原因なので、資源未使用とは別シグネチャで起票する。戦闘行がゼロの場合は
    # 従来どおり（戦闘へ進めなかった側の問題として資源未使用に残す）。
    panel_unread = (int(entry.get('battle_rows') or 0) > 0
                    and type(entry.get('panel_read_at')) not in (int, float))
    kind = 'boss_entry_panel_unread' if panel_unread else 'boss_entry_eggs_unused'
    return {
        'kind': kind,
        'outcome': 'ended_unobserved',
        'decision': 'attack_observed',
        'resources': resources,
        'egg_uses': entry.get('egg_uses'),
        'egg_source': entry.get('egg_source'),
        'egg_ledger_only': entry.get('egg_source') == 'egg_uses_ledger',
        'cards_selected': [], 'cards_used': [], 'cards_remaining': cards,
        'confirmed_cards': list(entry.get('confirmed_cards') or []),
        'card_pending': None,
        'general': entry['general'],
        'enemy': None,
        'castle': entry.get('castle'),
        'side': 'attack',
        'step': entry.get('step'),
        'ally_hp': None,
        'enemy_hp': None,
        'retreat_selected': False,
        'entered_at': entry['at'],
        'observed_seconds': round(_boss_entry_active_seconds(entry, now), 1),
        'battle_rows': int(entry.get('battle_rows') or 0),
        'panel_read': type(entry.get('panel_read_at')) in (int, float),
        'reason': (('ボス城へ突入した将軍について、戦闘の決定行はあるのに敵名・HP・メニュー測定が一度も読めず、'
                    + 'と'.join(labels.get(name, name) for name in resources) +
                    'の使用決定も記録されないまま観測窓が終わった。パネル未読が上位原因とみられる')
                   if panel_unread else
                   ('ボス城へ突入した将軍について、' + 'と'.join(labels.get(name, name) for name in resources) +
                    'の使用決定が記録されないまま観測窓が終わった。敗北・HP0は観測していない')),
        'at': entry['at'],
    }


def _boss_entry_window_suspended(after):
    """Foreground monthly work leaves no opportunity to spend boss resources."""
    if not isinstance(after, dict):
        return False
    if after.get('screen_kind') == 'month_menu':
        return True
    mem = after.get('policy')
    flow = _flow(mem) if isinstance(mem, dict) else {}
    for key in ('month_sub', 'post_month_status', 'house'):
        value = flow.get(key)
        if isinstance(value, dict) and value:
            return True
    return False


def _boss_entry_active_seconds(entry, now):
    value = entry.get('active_seconds') if isinstance(entry, dict) else None
    if type(value) in (int, float) and value >= 0:
        return float(value)
    at = entry.get('at') if isinstance(entry, dict) else None
    if type(at) not in (int, float):
        return 0.0
    return max(0.0, float(now) - float(at))


def _boss_entry_advance_clock(state, active, after, now):
    """Advance boss-entry windows only over frames where battle input was possible.

    The interval since the previous audit observation belonged to that previous
    frame's foreground owner.  A long month-end scan can therefore sit inside a
    boss entry without consuming the 600-second resource-use window (#7295).
    """
    if not isinstance(state, dict):
        return
    current_suspended = _boss_entry_window_suspended(after)
    last = state.get('boss_entry_clock_at')
    was_suspended = state.get('boss_entry_clock_suspended') is True
    state['boss_entry_clock_at'] = float(now)
    state['boss_entry_clock_suspended'] = current_suspended
    if type(last) not in (int, float) or was_suspended:
        return
    delta = max(0.0, float(now) - float(last))
    if delta <= 0:
        return
    for entry in active:
        current = entry.get('active_seconds')
        if type(current) in (int, float) and current >= 0:
            base = float(current)
        else:
            at = entry.get('at')
            base = max(0.0, float(last) - float(at)) if type(at) in (int, float) else 0.0
        entry['active_seconds'] = min(10 ** 7, base + delta)


def _boss_entry_record_general(record):
    """Measured acting general on a battle record, across its two log shapes."""
    if not isinstance(record, dict):
        return None
    general = record.get('general')
    if isinstance(general, str) and general:
        return general
    ally = record.get('ally')
    if isinstance(ally, str) and ally:
        return ally
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    for key in ('general', 'ally'):
        value = metric.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _boss_entry_decision_matches(entry, record):
    """A resource-use decision may close a boss-entry window only when its
    explicit actor/step evidence does not belong to a different battle."""
    general = _boss_entry_record_general(record)
    if isinstance(general, str) and general and entry.get('general') and general != entry.get('general'):
        return False
    step = record.get('chart_step')
    if (record.get('decision') in BOSS_ENTRY_CARD_USE_DECISIONS
            and isinstance(general, str) and general and general == entry.get('general')):
        # A chained sortie can keep the launch/re-arm step on its card flow.
        # The measured battle actor is stronger than that stale step. Terminal
        # battle results keep the stricter step check: a mismatched terminal
        # must not close the boss window merely because the same general fought
        # another chained battle (the blind-A regression tests pin that).
        return True
    if isinstance(step, str) and step and entry.get('step') and step != entry.get('step'):
        return False
    return True


def _boss_entry_active_entries(state):
    """Normalize the persisted active boss-entry windows.

    The first implementation kept only one window, so a parallel boss wave
    overwrote the previous entry before its egg-use evidence could arrive
    (docich#6703).  Current state is a list; the old single dict is migrated
    in memory without requiring a state-file version bump.
    """
    stored = state.get('boss_entry_eggs')
    rows = []
    if isinstance(stored, list):
        rows = stored
    elif isinstance(stored, dict):
        if isinstance(stored.get('entries'), list):
            rows = stored.get('entries') or []
        elif stored.get('general'):
            rows = [stored]
    entries = []
    for row in rows:
        if (isinstance(row, dict) and isinstance(row.get('general'), str)
                and type(row.get('at')) in (int, float)):
            entries.append(dict(row))
    return entries


def _boss_entry_use_targets(entries, record):
    """Choose the entry or entries one resource-use decision can prove.

    Explicit step/general evidence is restrictive.  Without it, a use cannot
    close every parallel window: the visible battle is normally the newest
    entered boss sortie, so only that latest plausible entry is closed.
    """
    matches = [entry for entry in entries if _boss_entry_decision_matches(entry, record)]
    if not matches:
        return []
    record_general = _boss_entry_record_general(record)
    if (record.get('decision') in BOSS_ENTRY_CARD_USE_DECISIONS
            and isinstance(record_general, str) and record_general):
        # Actor evidence alone does not say which of two sequential attempts by
        # the same general a card belonged to. Prefer an exact sortie step when
        # it is present; otherwise fall back to the newest plausible attempt by
        # that actor because the card flow's step can be a stale chain snapshot.
        step = record.get('chart_step')
        if isinstance(step, str) and step:
            exact = [entry for entry in matches if entry.get('step') == step]
            if exact:
                return exact
        at = record.get('at') if type(record.get('at')) in (int, float) else None
        if at is None:
            return matches[-1:]
        plausible = [entry for entry in matches if float(entry.get('at') or 0) <= float(at)]
        if not plausible:
            return []
        latest = max(float(entry.get('at') or 0) for entry in plausible)
        return [entry for entry in plausible if float(entry.get('at') or 0) == latest]
    if record.get('chart_step') or record.get('general'):
        return matches
    at = record.get('at') if type(record.get('at')) in (int, float) else None
    if at is None:
        return matches[-1:]
    plausible = [entry for entry in matches if float(entry.get('at') or 0) <= float(at)]
    if not plausible:
        return []
    latest = max(float(entry.get('at') or 0) for entry in plausible)
    return [entry for entry in plausible if float(entry.get('at') or 0) == latest]


def _boss_entry_terminal_rows(state):
    rows = state.get('boss_entry_terminal_results')
    if not isinstance(rows, list):
        return []
    return [row for row in rows
            if isinstance(row, dict) and type(row.get('at')) in (int, float)]


def _record_boss_entry_terminal(state, record, at):
    general = _bounded_text(record.get('general') or record.get('ally'), 48)
    step = _bounded_text(record.get('chart_step'), 64)
    if not general and not step:
        return
    rows = _boss_entry_terminal_rows(state)
    row = {'general': general or None, 'step': step or None, 'at': float(at)}
    if not any(existing.get('general') == row['general']
               and existing.get('step') == row['step']
               and float(existing.get('at') or 0) == row['at']
               for existing in rows):
        rows.append(row)
    state['boss_entry_terminal_results'] = rows[-30:]


def _boss_entry_terminal_seen(state, entry):
    if type(entry.get('terminal_at')) in (int, float):
        return True
    for row in _boss_entry_terminal_rows(state):
        if float(row.get('at') or 0) < float(entry.get('at') or 0):
            continue
        general = row.get('general')
        step = row.get('step')
        if general and entry.get('general') and general != entry.get('general'):
            continue
        if step and entry.get('step') and step != entry.get('step'):
            continue
        if general or step:
            return True
    return False


def _boss_entry_combat_window_open(state):
    return any(not _boss_entry_terminal_seen(state, entry)
               for entry in _boss_entry_active_entries(state))


def _track_boss_entry_eggs(runtime, state, after, records, now, on_sealed=None):
    """Boss entries by generals with resources that never produced use decisions.

    Anchored on the boss ``attack_observed`` row, not on ``mem['battle']`` or
    ``battle_result``: the boss fight can run without either (g1373 アテナ).
    Parallel boss waves are tracked independently; one entry must not overwrite
    another before its own step-attributed use evidence can arrive (#6703).
    """
    from .. import hanjuku_chart as chart
    mem = after.get('policy') or {}
    chapter = mem.get('chapter')
    active = [entry for entry in _boss_entry_active_entries(state)
              if entry.get('chapter') == chapter]
    _boss_entry_advance_clock(state, active, after, now)

    def finish(entry, end_at):
        if entry is None:
            return
        if entry.get('chapter') != chapter:
            return
        event = _boss_entry_event(entry, end_at)
        if event is None:
            return
        key = '|'.join(str(part or '') for part in (
            chapter, event['kind'], event.get('general'), event.get('step')))
        table = state.setdefault('boss_entry_egg_events', {})
        if not isinstance(table, dict):
            table = state['boss_entry_egg_events'] = {}
        last = table.get(key)
        if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < BATTLE_RESOURCE_ISSUE_COOLDOWN_SECONDS:
            last['count'] = int(last.get('count') or 1) + 1
            last['last_at'] = float(now)
            return
        incident = _build_battle_resource_incident(runtime, state, after, event, now)
        _append_incident(runtime, incident, on_sealed)
        table[key] = {'at': float(now), 'kind': event['kind'], 'count': 1}
        if len(table) > 30:
            for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
                table.pop(stale, None)

    def remove_entry(target):
        for index, entry in enumerate(active):
            if entry is target:
                active.pop(index)
                return

    for record in records or ():
        if not isinstance(record, dict):
            continue
        decision = record.get('decision')
        at = record.get('at') if type(record.get('at')) in (int, float) else float(now)
        # docich#7584: 窓内の戦闘行を数え、敵名が読めたかを記録する。資源未使用と
        # パネル未読を分ける材料で、起票判定自体は変えない。将軍/step の evidence が
        # 矛盾しない行だけを数える（_boss_entry_decision_matches 既存の判定を再利用）。
        if decision in ('battle_start', 'battle_result', 'battle_egg_plan', 'egg_battle'):
            enemy = _boss_combat_enemy(record)
            # HP・卵メニューの測定値があればパネルは可読だったとみなす。敵名だけを
            # 見ると卵戦の終了行（敵名を持たないが enemy_hp / 召喚・メニュー測定は
            # ある）を未読と誤る。逆にこれらが全て無い行だけが並ぶ窓は、パネル自体を
            # 読めていない上位原因のシグネチャ（docich#7584）。
            metric = record.get('observed_metric')
            metric = metric if isinstance(metric, dict) else {}
            hp_read = any(type(metric.get(key)) in (int, float)
                          and not isinstance(metric.get(key), bool)
                          for key in ('ally_hp', 'enemy_hp'))
            menu_read = any(metric.get(key) for key in (
                'egg_summon_seen', 'egg_menu_unavailable_seen', 'egg_selected',
                'cards_used', 'cards_selected', 'cards_left_unused'))
            panel_evidence = bool(enemy) or hp_read or menu_read
            for entry in active:
                if (float(entry.get('at') or 0) <= float(at)
                        and _boss_entry_decision_matches(entry, record)):
                    entry['battle_rows'] = int(entry.get('battle_rows') or 0) + 1
                    if panel_evidence and type(entry.get('panel_read_at')) not in (int, float):
                        entry['panel_read_at'] = float(at)
        if decision == 'attack_observed':
            metric = record.get('observed_metric')
            metric = metric if isinstance(metric, dict) else {}
            castle = record.get('castle')
            general = record.get('general') or metric.get('general')
            if not (isinstance(castle, str) and castle and chart.is_boss_castle(castle)):
                continue
            if not isinstance(general, str) or not general:
                continue
            step = _bounded_text(record.get('chart_step'), 64) or None
            duplicate = False
            for entry in list(active):
                same_general = entry.get('general') == general
                same_entry = same_general and entry.get('step') == step and entry.get('castle') == castle
                if same_entry:
                    duplicate = True
                elif same_general:
                    # A fresh entry by the same general proves the previous
                    # attempt ended even when no battle_end row was observed.
                    finish(entry, at)
                    remove_entry(entry)
            if duplicate:
                continue
            uses, source = _boss_entry_eggs(mem, general)
            cards = _boss_entry_confirmed_cards(mem, general, step)
            resources = []
            if uses:
                resources.append('egg')
            if cards:
                resources.append('card')
            if resources:
                active.append({'general': _bounded_text(general, 48), 'castle': _bounded_text(castle, 48),
                               'step': step, 'chapter': chapter, 'at': float(at),
                               'active_seconds': 0.0,
                               'resources': resources, 'used_resources': [],
                               'confirmed_cards': cards,
                               'egg_uses': uses, 'egg_source': source})
        elif decision == 'battle_ally_egg_ended':
            metric = record.get('observed_metric')
            metric = metric if isinstance(metric, dict) else {}
            target_record = record
            if isinstance(metric.get('ally'), str) and metric.get('ally') and not record.get('general'):
                target_record = dict(record)
                target_record['general'] = metric.get('ally')
            for entry in _boss_entry_use_targets(active, target_record):
                entry['ally_egg_ended_at'] = float(at)
        elif decision in BOSS_ENTRY_EGG_USE_DECISIONS:
            for entry in _boss_entry_use_targets(active, record):
                used = entry.setdefault('used_resources', [])
                if 'egg' in (entry.get('resources') or []) and 'egg' not in used:
                    used.append('egg')
                if all(name in used for name in (entry.get('resources') or [])):
                    remove_entry(entry)
        elif decision == 'egg_row_unavailable':
            for entry in _boss_entry_use_targets(active, record):
                # A measured grey/unavailable egg row contradicts the weaker
                # entry-time ledger: the bot cannot be faulted for not pressing a
                # row the menu does not offer.  This is not a use receipt, but it
                # removes the egg from the resources this window can demand.
                entry['egg_unavailable_at'] = float(at)
                used = entry.setdefault('used_resources', [])
                if 'egg' in (entry.get('resources') or []) and 'egg' not in used:
                    used.append('egg')
                if all(name in used for name in (entry.get('resources') or [])):
                    remove_entry(entry)
        elif decision in BOSS_ENTRY_CARD_USE_DECISIONS:
            for entry in _boss_entry_use_targets(active, record):
                used = entry.setdefault('used_resources', [])
                if 'card' in (entry.get('resources') or []) and 'card' not in used:
                    used.append('card')
                if all(name in used for name in (entry.get('resources') or [])):
                    remove_entry(entry)
        elif decision == 'battle_result':
            terminal = dict(record)
            if not terminal.get('general') and terminal.get('ally'):
                terminal['general'] = terminal.get('ally')
            metric = record.get('observed_metric')
            metric = metric if isinstance(metric, dict) else {}
            egg_unavailable = (metric.get('egg_menu_unavailable_seen') is True
                               or metric.get('egg_broken_known') is True
                               or metric.get('egg_absent_known') is True)
            for entry in _boss_entry_use_targets(active, terminal):
                if float(entry.get('at') or 0) <= float(at):
                    entry['terminal_at'] = float(at)
                    if egg_unavailable:
                        entry['egg_unavailable_at'] = float(at)
                        used = entry.setdefault('used_resources', [])
                        if 'egg' in (entry.get('resources') or []) and 'egg' not in used:
                            used.append('egg')
            _record_boss_entry_terminal(state, record, at)
        elif decision in BOSS_ENTRY_EGG_CLEARED_DECISIONS:
            active.clear()
    for entry in list(active):
        if _boss_entry_active_seconds(entry, now) >= BOSS_ENTRY_EGG_WINDOW_SECONDS:
            finish(entry, now)
            remove_entry(entry)
    if active:
        state['boss_entry_eggs'] = active
    else:
        state.pop('boss_entry_eggs', None)


def _diag_buttons(actions):
    if not isinstance(actions, (list, tuple)):
        return 'unknown'
    if not actions:
        return 'hold'
    names = []
    for item in actions:
        buttons = item.get('buttons') if isinstance(item, dict) else None
        if isinstance(buttons, (list, tuple)):
            names += [str(x)[:6] for x in buttons if isinstance(x, str)]
    return re.sub(r'[^a-z+]', '', '+'.join(names).lower())[:16] or 'other'


def _diag_frame_wanted(state, after):
    if after.get('screen_kind') not in DIAG_FRAME_KINDS:
        return False
    return _boss_entry_combat_window_open(state) or bool(state.get('blind_a'))


def _save_diag_frame(runtime, state, after, actions, frame, now):
    """Keep the pixels of an unreadable screen during a boss window (bounded)."""
    if frame is None or not _diag_frame_wanted(state, after):
        return
    directory = Path(runtime) / DIAG_FRAME_DIR
    parent = directory.parent
    if parent.is_symlink() or directory.is_symlink():
        return
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{int(float(now) * 1000):013d}-{after.get('screen_kind')}-{_diag_buttons(actions)}.png"
    if _DIAG_NAME.fullmatch(name) is None:
        return
    target = directory / name
    if target.is_symlink():
        return
    target.write_bytes(frame.png_bytes())
    names = sorted(entry.name for entry in os.scandir(directory)
                   if _DIAG_NAME.fullmatch(entry.name))
    for stale in names[:-DIAG_FRAME_KEEP]:
        try:
            (directory / stale).unlink()
        except OSError:
            pass


def _preserve_diag_frames(runtime, incident_id, *, since=None, newest=True,
                          limit=DIAG_PRESERVE_FRAMES, now=None,
                          max_age_s=DIAG_FRAME_MAX_AGE_S):
    """Copy a bounded subset of the diag frames next to the incident.

    Returns the evidence dict (names are time-ordered; nothing is uploaded).
    """
    source = Path(runtime) / DIAG_FRAME_DIR
    try:
        if source.is_symlink() or not source.is_dir():
            return None
        names = sorted(entry.name for entry in os.scandir(source)
                       if _DIAG_NAME.fullmatch(entry.name))
    except OSError:
        return None
    if since is not None:
        floor = int(float(since) * 1000) - 2000
        names = [name for name in names if int(name[:13]) >= floor]
    if since is None and now is not None and type(max_age_s) in (int, float) and max_age_s > 0:
        # Without a window start the newest frames the directory holds
        # may belong to another episode entirely, so require them to be recent.
        # Dropping the rest keeps the evidence honest (and empty when
        # there is nothing recent to show).
        newest_ms = int(float(now) * 1000) - int(max_age_s * 1000)
        names = [name for name in names if int(name[:13]) >= newest_ms]
    if not names:
        return None
    chosen = names[-limit:] if newest else names[:limit]
    base = Path(runtime) / DIAG_PRESERVE_DIR
    target = base / str(incident_id)
    try:
        if base.is_symlink() or target.is_symlink():
            return None
        target.mkdir(parents=True, exist_ok=True)
        kept = []
        for name in chosen:
            link = source / name
            if link.is_symlink():
                continue
            shutil.copyfile(link, target / name)
            kept.append(name)
        dirs = sorted((d for d in os.scandir(base) if d.is_dir(follow_symlinks=False)),
                      key=lambda d: d.stat().st_mtime)
        for stale in dirs[:-DIAG_PRESERVE_KEEP_DIRS]:
            shutil.rmtree(stale.path, ignore_errors=True)
    except OSError:
        return None
    if not kept:
        return None
    return {'dir': f'{DIAG_PRESERVE_DIR}/{incident_id}', 'count': len(kept),
            'first': kept[0], 'last': kept[-1],
            'name_format': '<epoch_ms>-<screen_kind>-<buttons>.png'}


def _only_a_press(actions):
    """True when ``actions`` is nothing but plain A presses."""
    if not isinstance(actions, (list, tuple)) or not actions:
        return False
    return all(isinstance(item, dict) and item.get('type', 'pad') == 'pad'
               and item.get('buttons') == ['a'] for item in actions)


BLIND_A_REVIEWED_DECISIONS = frozenset({
    # These records are the reasoned owner of an A press, not a blind fallback.
    # Keep both spellings used by older decision rows for card selection.
    'battle_card_select', 'battle_card_selected', 'battle_card',
    'battle_survival_select', 'battle_egg_break_bait', 'battle_menu_plain_command',
    'monster_menu_choice', 'starter_navigation', 'prompt',
    'event_text_advance', 'month_text_advance', 'summon_dialogue_paced',
    'summon_dialogue_advanced',
    'chapter_end_save_accept', 'victory_menu_advance', 'egg_choice_select',
    'battle_okunote_select', 'battle_hero_retreat_select', 'unknown_hold_advance',
    'season_king_battle_text',
})


def _reviewed_a_press(records):
    return any(isinstance(row, dict) and row.get('decision') in BLIND_A_REVIEWED_DECISIONS
               for row in records or ())


def _track_blind_a(runtime, state, after, actions, now, records=None, on_sealed=None):
    """Plain A sent again and again while the screen is unreadable.

    g1373 2026-11-29: the bot pressed A on unknown/text screens around a boss
    entry and the audit could not say whether that was dialogue or a blind
    command confirm. Dialogue-like phases are normal; any other phase that keeps
    getting a blind A (or a battle phase after a few) is recorded with the phase
    and the recent decisions so the screen can be identified.
    """
    if actions is None:
        return
    mem = after.get('policy') or {}
    kind = after.get('screen_kind')
    phase = after.get('phase')
    last_phase = phase
    if kind in ('unknown', 'text') and _boss_entry_combat_window_open(state):
        phase = BLIND_A_BOSS_WINDOW
        eligible = True
    else:
        eligible = (kind in ('unknown', 'text') and isinstance(phase, str) and phase
                    and phase not in BLIND_A_SAFE_PHASES)
    streak = state.get('blind_a')
    streak = streak if isinstance(streak, dict) else None
    if streak is not None:
        last_a_at = streak.get('last_a_at', streak.get('last_at'))
        if float(now) - float(last_a_at or 0) > BLIND_A_GAP_SECONDS:
            streak = None
    if not eligible:
        state.pop('blind_a', None)
        return
    if _only_a_press(actions) and _reviewed_a_press(records):
        # A cursor/list/prompt owner explained this exact A. It is evidence of a
        # readable intent even when the frame classifier cannot read the screen.
        state.pop('blind_a', None)
        return
    if _only_a_press(actions):
        if streak is None or streak.get('phase') != phase:
            streak = {'phase': phase, 'screen_kind': kind, 'n': 0, 'first_at': float(now),
                      'filed': False}
        streak['n'] = int(streak.get('n') or 0) + 1
        streak['last_at'] = float(now)
        streak['last_a_at'] = float(now)
        streak['screen_kind'] = kind
    elif isinstance(actions, (list, tuple)) and not actions:
        pass  # a hold neither counts nor extends the time since the last blind A
    else:
        streak = None
    if streak is None:
        state.pop('blind_a', None)
        return
    state['blind_a'] = streak
    if phase == BLIND_A_BOSS_WINDOW:
        threshold = BLIND_A_BOSS_THRESHOLD
    else:
        threshold = BLIND_A_BATTLE_THRESHOLD if phase in BLIND_A_BATTLE_PHASES else BLIND_A_THRESHOLD
    if streak.get('filed') or streak['n'] < threshold:
        return
    streak['filed'] = True
    event = {
        'kind': 'blind_a_streak', 'outcome': 'streak', 'decision': None,
        'resources': [], 'cards_selected': [], 'cards_used': [], 'cards_remaining': [],
        'card_pending': None, 'general': None, 'enemy': None, 'castle': None,
        'side': None, 'step': phase, 'ally_hp': None, 'enemy_hp': None,
        'retreat_selected': False,
        'phase': phase, 'last_phase': last_phase, 'screen_kind': kind, 'a_presses': streak['n'],
        'streak_seconds': round(float(now) - float(streak['first_at']), 1),
        'reason': ('文字・カーソルを読めない画面で、会話・イベント以外の phase に'
                   '既定のAだけを送り続けた。画面の種類は未特定'),
        'at': float(now),
    }
    chapter = mem.get('chapter')
    key = f'{chapter}|blind_a_streak|{phase}|{kind}'
    table = state.setdefault('blind_a_events', {})
    if not isinstance(table, dict):
        table = state['blind_a_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < BATTLE_RESOURCE_ISSUE_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_battle_resource_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': 'blind_a_streak', 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)


def _stale_sortie_cancel_reconciliation(after, event):
    """An aged unverified launch being settled is bookkeeping, not a fresh cancel."""
    if not isinstance(event, dict) or event.get('kind') != 'sortie_cancelled':
        return False
    step = event.get('step')
    if not isinstance(step, str) or not step:
        return False
    world = ((after.get('policy') or {}).get('world') or {})
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    sortie = sorties.get(step) if isinstance(sorties.get(step), dict) else None
    if not isinstance(sortie, dict):
        return False
    age = sortie.get('age_ticks')
    tick = sortie.get('tick')
    now_tick = (after.get('policy') or {}).get('tick')
    if type(age) is not int and type(tick) is int and type(now_tick) is int:
        age = now_tick - tick
    return (sortie.get('status') == 'cancelled'
            and not sortie.get('purpose')
            and type(age) is int and age >= 100)


def _track_sortie(runtime, state, after, records, now, on_sealed=None):
    events = [event for event in (_sortie_event(record) for record in records or ()) if event]
    if not events:
        return
    events.sort(key=lambda event: 0 if event['outcome'] == 'failed' else 1)
    event = events[0]
    if event['decision'] in ('order_failed', 'situation_held'):
        order = _context_order(after, event.get('step'))
        purpose = event.get('purpose') or (order or {}).get('purpose')
        if purpose in SORTIE_NON_PURPOSES:
            return
        if purpose:
            event['purpose'] = purpose
        for key in ('general', 'source', 'target'):
            if not event.get(key) and order.get(key):
                event[key] = _bounded_text(order.get(key), 48)
    chapter = (after.get('policy') or {}).get('chapter')
    if event['kind'] == 'sortie_cancelled':
        # docich#6367: a cancelled row with no purpose and hundreds of aged
        # observations is the settlement of an older unverified launch. The
        # new order often never reached the input step, so filing it as a fresh
        # cancellation hides the real phantom-sortie bookkeeping problem.
        if _stale_sortie_cancel_reconciliation(after, event):
            return
        # docich#5136 (owner 2026-11-23): a cancellation the bot retries is not a
        # stalled month. Once the month has confirmed launches, the cancelled
        # attempt was transient; filing it as a high-confidence bug buries the
        # real stalls. #5107 already bounds the retry gate, so the month itself
        # proves whether the retry worked.
        observed = state.get('observed') or {}
        launches = observed.get('ledger_launches')
        month = (after.get('policy') or {}).get('month')
        if (type(launches) is int and launches > 0
                and observed.get('ledger_scope') == [chapter, month]):
            return
    key = '|'.join(str(part or '') for part in (
        chapter, event['kind'], event['reason_code'], event.get('step_local'),
        event.get('general'), event.get('target')))
    table = state.setdefault('sortie_events', {})
    if not isinstance(table, dict):
        table = state['sortie_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < SORTIE_ISSUE_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_sortie_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': event['kind'],
                  'reason': event['reason_code'], 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)



def _camp_generals(mem):
    statuses = ((mem.get('general_statuses') or {}).get('statuses') or {})
    current = {}
    for name, row in statuses.items():
        if not isinstance(name, str) or not isinstance(row, dict):
            continue
        if row.get('location') != 'camp':
            continue
        if row.get('location_observed') is False:
            continue
        hp = row.get('hp')
        if type(hp) is int and hp <= 0:
            continue
        current[name] = row
    return current


def _camp_month_starts(mem):
    start = mem.get('month_start_tick')
    if type(start) is not int or start <= 0:
        return []
    durations = mem.get('month_durations')
    durations = durations if isinstance(durations, list) else []
    starts = [start]
    for duration in reversed(durations[-6:]):
        if type(duration) is not int or duration <= 0:
            break
        previous = starts[-1] - duration
        if previous < 0:
            break
        starts.append(previous)
    return starts


def _camp_first_month(month, months):
    """The month a camp started in, derived from its measured age (docich#6022).

    A ledger entry created after the camp was already old used to record the
    *observation* month as ``first_month`` while ``first_tick`` came from the
    camp's real start, so an incident could say '3 months' and 'first month
    22-11' at the same time. Derive the label from the age instead; anything
    unparseable keeps the observation month rather than inventing one.
    """
    if not isinstance(month, str) or type(months) is not int or months <= 1:
        return month
    try:
        chapter, number = month.rsplit('-', 1)
        start = int(number) - (months - 1)
    except (AttributeError, TypeError, ValueError):
        return month
    return f'{chapter}-{start}' if start >= 1 else month


def _camp_age_months(mem, general):
    seen = ((mem.get('camp_status_seen') or {}).get('actors') or {})
    entry = seen.get(general) if isinstance(seen, dict) else None
    first_tick = entry.get('tick') if isinstance(entry, dict) else None
    if type(first_tick) is not int or first_tick <= 0:
        return None
    starts = _camp_month_starts(mem)
    if not starts:
        return None
    return min(1 + sum(1 for start in starts if start > first_tick), 24)


def _camp_recall_dispatched(mem, state, general):
    verification = (_flow(mem).get('recall_verification') or {})
    if not isinstance(verification, dict):
        return False
    if (verification.get('general') != general
            or verification.get('status') != 'dispatched'
            or verification.get('input_sent') is not True):
        return False
    if type(verification.get('chapter')) is not int or verification['chapter'] != mem.get('chapter'):
        return False
    current = _identity(state, mem)
    proof = verification.get('identity')
    return bool(_identity_key(current)[0] and _identity_key(current)[1] is not None
                and isinstance(proof, dict)
                and _identity_key(proof) == _identity_key(current))


def _boss_camp_within_exemption(mem, general, row):
    from .state.camp_policy import (BOSS_CAMP_EXEMPT_MONTHS,
                                    CH10_WH_RELAY_EXTRA_MONTHS,
                                    _boss_camp_holds_siege, _boss_move_ready)

    exempt = mem.get('boss_camp_exempt')
    months = exempt.get(general) if isinstance(exempt, dict) else None
    chapter = mem.get('chapter')
    limit = BOSS_CAMP_EXEMPT_MONTHS
    if chapter == 10 and _boss_move_ready(row, chapter):
        limit += CH10_WH_RELAY_EXTRA_MONTHS
    return (_boss_camp_holds_siege(row, chapter)
            and type(months) is int and months <= limit)


def _build_camp_abandon_incident(runtime, state, after, stay, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows_wide = _read_decisions(runtime, max(0.0, float(now) - 1800), now,
                                state.get('identity'))
    rows = [row for row in rows_wide
            if type(row.get('at')) in (int, float) and row['at'] >= float(now) - 120]
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    signals = ['camp_abandoned', 'camp_abandon_3months']
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    identity = state.get('identity') or {}
    row = stay.get('row') or {}
    recall_names = ('retreat_recheck_unconfirmed', 'retreat_recheck_invalidated',
                    'retreat_recheck_pending', 'camp_status_recall_pending',
                    'recall_arrival_status_started', 'recall_in_castle_observed')
    recall_rows = [r for r in rows_wide
                   if r.get('decision') in recall_names
                   and r.get('general') in (None, stay.get('general'))]
    recall_attempts = [
        {'decision': r.get('decision'),
         'general': r.get('general'),
         'at': r.get('at'),
         'reason': _bounded_text(r.get('reason'), 96),
         'resulting_event': _bounded_text(r.get('resulting_event'), 64)}
        for r in recall_rows[-5:]
    ]
    record = {
        'schema': SCHEMA,
        'event': 'camp_abandoned',
        'kind': 'camp_abandoned',
        'confidence': 'high',
        'confidence_reasons': [],
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'camp_stay': {
            'general': stay.get('general'),
            'months': stay.get('months'),
            'first_tick': stay.get('first_tick'),
            'first_month': stay.get('first_month'),
            'hp': row.get('hp'),
            'max_hp': row.get('max_hp'),
            'egg': row.get('egg'),
            'broken': row.get('broken'),
            'status_text': _bounded_text(row.get('status_text'), 80),
            'castle_candidate': _bounded_text(
                (row.get('marker') or {}).get('castle_candidate'), 48),
            'camp_observed': row.get('camp_observed') is True,
            'last_tick': _bounded_int(row.get('tick'), 0, 10 ** 9),
        },
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'recall_attempts': recall_attempts,
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"camp_abandoned|{stay.get('general')}|{stay.get('first_tick')}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = 'camp_abandoned'
    record['fingerprint'] = _fingerprint(mem.get('chapter'), 'camp_abandoned',
                                         ['camp_abandoned'])
    record['auto_file'] = True
    return _shrink(record)



def _chikujou_staffed(mem):
    world = _world_snapshot(mem)
    garrison = world.get('garrison') if isinstance(world.get('garrison'), dict) else {}
    staffed = {name for name, roster in garrison.items()
               if isinstance(name, str) and isinstance(roster, list) and roster}
    statuses = ((mem.get('general_statuses') or {}).get('statuses') or {})
    for name, row in statuses.items():
        if (isinstance(name, str) and isinstance(row, dict)
                and row.get('location') == 'castle' and row.get('castle')):
            staffed.add(row['castle'])
    return staffed


_CHIKUJOU_HOLD_LABELS = {
    'egg_unverified': '卵回復の支払いが未確認',
    'recruit_pending': '将軍募集が未決',
}


def _chikujou_hold(shop, records, month):
    """Why this month never opened 築城, when the hold is by design.

    docich#5045: an unresolved egg payment or recruit question freezes the
    card/castle rows (flows.month._hold_month_cards) until it settles.
    That is a fail-closed hold, not a silent loss, so the audit names the
    reason and keeps the loss countable instead of reporting an unexplained
    month end (docich#5094). A released hold sets chikujou back to check,
    so a skipped row here still means nobody got to open it.
    """
    if not isinstance(shop, dict) or shop.get('chikujou') not in ('skipped', None):
        return None
    held = bool(shop.get('cards_held') or shop.get('chikujou_held'))
    for row in reversed(records or ()):
        if not isinstance(row, dict) or row.get('decision') != 'month_cards_held_for_recruit':
            continue
        if month is not None and row.get('month') not in (None, month):
            continue
        held = True
        break
    if not held:
        return None
    egg, recruit = shop.get('egg'), shop.get('recruit')
    if egg == 'unverified' or (recruit == 'deferred_egg'
                               and egg not in ('done', 'not_needed', 'skipped', None)):
        return 'egg_unverified'
    return 'recruit_pending'


_CHIKUJOU_COST_DECLINE = '築城の実費が不明か必要資金を割るため、支払わず見送る'


def _chikujou_cost_declined(records, month):
    """The native quote was declined as unaffordable this month (docich#5081).

    `affordable` only compares gold with reserve + a fixed spare; it cannot
    see the real per-castle price the bot read in the うむッ/いかんッ frame.
    A month that ended after the bot declined that price is not a missed
    build, the same way a month skipped for an observed refusal is not
    (#5061). Only a decline recorded for this month counts: decisions are
    read in a 120 s window that can span a month boundary.
    """
    last_decline = None
    for row in records or ():
        if not isinstance(row, dict) or row.get('decision') != 'chikujou_declined':
            continue
        if row.get('reason') != _CHIKUJOU_COST_DECLINE:
            continue
        if month is not None and row.get('month') not in (None, month):
            continue
        at = row.get('at')
        if type(at) in (int, float) and (last_decline is None or at > last_decline):
            last_decline = at
        if last_decline is None:
            return True  # undated record: the decline still stands
    if last_decline is None:
        return False
    # A later quote/confirm in the same month means the bot reopened 築城
    # after the decline; that month can still be a real missed build.
    for row in records or ():
        if not isinstance(row, dict) or row.get('decision') not in (
                'chikujou_confirm', 'chikujou_continue'):
            continue
        if month is not None and row.get('month') not in (None, month):
            continue
        at = row.get('at')
        if type(at) in (int, float) and at > last_decline:
            return False
    return True


def _chikujou_menu_unreadable(records, month):
    """The ちくじょう row stayed unreadable until the month was closed.

    docich#5079 makes the bounded wait and the final skipped month visible
    in `chikujou_menu_unreadable`; the audit must name that cause instead of
    reporting a reason-less high-confidence missed build (docich#5097).
    Only the terminal `skipped` record counts, not the retry observations.
    """
    for row in records or ():
        if not isinstance(row, dict) or row.get('decision') != 'chikujou_menu_unreadable':
            continue
        if month is not None and row.get('month') not in (None, month):
            continue
        metric = row.get('observed_metric')
        if isinstance(metric, dict) and metric.get('skipped') is True:
            return True
    return False


def _chikujou_affordability_unverified(records, month):
    """A terminal affordability read failure is a named, non-high-confidence hold."""
    for row in records or ():
        if not isinstance(row, dict) or row.get('decision') != 'chikujou_affordability_unverified':
            continue
        if month is not None and row.get('month') not in (None, month):
            continue
        metric = row.get('observed_metric')
        if isinstance(metric, dict) and metric.get('skipped') is True:
            return True
    return False


def _chikujou_snapshot(after, before, record, records):
    from .strategy import economy
    month = record.get('month') if isinstance(record.get('month'), str) else None
    chosen = None
    for state in (after, before):
        if not isinstance(state, dict):
            continue
        mem = state.get('policy')
        if not isinstance(mem, dict):
            continue
        shop = mem.get('shop')
        if not isinstance(shop, dict):
            continue
        if month is not None and shop.get('key') not in (None, month):
            continue
        chosen = (state, mem, shop)
        if shop.get('key') == month:
            break
    if chosen is None:
        return None
    state, mem, shop = chosen
    metric = record.get('observed_metric') if isinstance(record.get('observed_metric'), dict) else {}
    # The policy balance is refreshed from the current screen header. The
    # outer runtime state's duplicate gold and transaction-level gold_after
    # can both predate a later purchase (g1190 ch1 2-1 / docich#5465: 35G
    # outside, 30G in policy). Prefer the live policy balance; event/outer
    # snapshots are fallbacks only when the policy has no current reading.
    gold = mem.get('gold') if type(mem.get('gold')) is int else None
    if type(gold) is not int:
        gold = next((value for value in (metric.get('gold_end'), metric.get('gold_after'),
                                         metric.get('gold'), state.get('gold'))
                     if type(value) is int), None)
    if type(gold) is not int:
        gold = shop.get('gold_end') if type(shop.get('gold_end')) is int else shop.get('gold_start')
    reserve = economy._chikujou_reserve(mem, shop)
    if type(gold) is not int or reserve is None:
        return None
    tried = {name for name in (shop.get('chikujou_tried') or []) if isinstance(name, str)}
    # docich#5026: the shop ledger merges a chikujou sub's rows only when the
    # sub finishes, so a live sub's refusals and level-5 sightings (each
    # recorded in an earlier observation, not in this batch) were counted as
    # still-available candidates. Read the same exclusions the flow uses.
    sub = _flow(mem).get('month_sub')
    if (isinstance(sub, dict) and sub.get('kind') == 'chikujou'
            and sub.get('key') in (None, shop.get('key'))):
        tried.update(name for name in (sub.get('rows_tried') or [])
                     if isinstance(name, str))
        if isinstance(sub.get('chosen'), str):
            tried.add(sub['chosen'])
    upgrades = {entry.get('castle') for entry in (shop.get('chikujou_upgrades') or [])
                if isinstance(entry, dict)}
    maxed, unavailable = set(), set()
    for row in records or ():
        if not isinstance(row, dict):
            continue
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        if row.get('decision') == 'chikujou_max_level_seen':
            maxed.update(name for name in (metric.get('castles') or []) if isinstance(name, str))
        if row.get('decision') == 'chikujou_castle_unavailable':
            name = metric.get('castle')
            if isinstance(name, str):
                unavailable.add(name)
    staffed = _chikujou_staffed(mem)
    raw_candidates = economy._chikujou_candidates(mem)
    candidates = [name for name in raw_candidates
                  if name not in tried and name not in upgrades
                  and name not in maxed and name not in unavailable]
    staffed_candidates = [name for name in candidates if name in staffed]
    # month.py skips 築城 for up to two months after it read a refusal from the
    # native list with this exact castle set (mem['chikujou_refused']). The
    # refusal is the observation that these candidates cannot be built right
    # now, so a month that skipped for it is not a missed build. A changed
    # castle set no longer matches, so the alert still fires then (docich#5061).
    refused = mem.get('chikujou_refused')
    refused_castles = refused.get('castles') if isinstance(refused, dict) else None
    refusal_covered = (isinstance(refused_castles, list) and bool(refused_castles)
                       and sorted(refused_castles) == sorted(raw_candidates))
    affordable = economy._chikujou_affordable(gold, reserve)
    cost_declined = _chikujou_cost_declined(records, month)
    # docich#5186/#5195/#5200/#5201/#5163: the flow's own reserve math (or the
    # ch9 broken-hero hold) decided the month's gold could not cover the
    # build. month.py keeps the row on 'check' and records each failing
    # (gold, reserve) eval on shop['chikujou_last_eval']; a False marker for
    # this month means the last eval failed before the end, so the unbuilt
    # month is an explained hold, not a silent loss. The marker is a dict the
    # flow writes only at eval time, so a stale marker from an earlier month
    # is ignored.
    last_eval = shop.get('chikujou_last_eval')
    reserve_skipped = (isinstance(last_eval, dict)
                       and last_eval.get('affordable') is False
                       and (month is None or last_eval.get('month') in (None, month)))
    return {
        'month': month or shop.get('key'),
        'gold': gold,
        'reserve': reserve,
        'shop_status': shop.get('chikujou'),
        'candidates': candidates[:8],
        'staffed_candidates': staffed_candidates[:8],
        'tried': sorted(tried)[:8],
        'upgrades': sorted(name for name in upgrades if isinstance(name, str))[:8],
        'maxed': sorted(maxed)[:8],
        'unavailable': sorted(unavailable)[:8],
        'affordable': affordable,
        'refusal_covered': refusal_covered,
        # docich#5151: name the refusal state the flow used to skip, so a month
        # that ended with candidates can be told apart from one that skipped
        # inside the two-month refusal window without re-reading the run.
        'refused_skips': int(refused.get('skips') or 0) if isinstance(refused, dict) else 0,
        'refused_castles': (sorted(name for name in refused_castles if isinstance(name, str))[:8]
                            if isinstance(refused_castles, list) else []),
        'cost_declined': cost_declined,
        'reserve_skipped': reserve_skipped,
        # docich#6240: the month's build slot was yielded to a starved boss
        # dispatch and re-queued unpaid (flows.month._requeue_unpaid_month_sub).
        # The leftover close / month end that follows is a designed deferral,
        # not a proven missed build, so it stays countable at medium.
        'yielded_to_dispatch': bool(shop.get('chikujou_yielded')),
        'menu_unreadable': _chikujou_menu_unreadable(records, month),
        'affordability_unverified': _chikujou_affordability_unverified(records, month),
        'held_for': _chikujou_hold(shop, records, month),
        'buildable': bool(affordable and staffed_candidates and not refusal_covered
                          and not cost_declined),
    }


def _month_confirm_is_exit(record, after, records):
    """docich#6242: a bare ``month_confirm`` is any month-menu yes/no.

    The same うむッ!/いかんッ! prompt gates the merchant entry and in-flight
    sub payments, and a dispatch yield can drop the sub tracker on that very
    frame — ch9 30-6 filed ``chikujou_available_at_end`` on a recruit fee
    confirm while the month kept running. Only an armed-exit confirmation
    (``observed_metric.exit_armed``) or a same-month ``month_done`` in the
    evidence may close the month for the build audit.
    """
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    if metric.get('exit_armed') is True:
        return True
    month = record.get('month')
    if not isinstance(month, str):
        mem = after.get('policy') if isinstance(after, dict) else None
        month = mem.get('month') if isinstance(mem, dict) else None
    for row in records or ():
        if (isinstance(row, dict) and row.get('decision') == 'month_done'
                and row.get('month') in (None, month)):
            return True
    return False


def _chikujou_event(record, after, before, records):
    if not isinstance(record, dict):
        return None
    decision = record.get('decision')
    if decision == 'month_confirm' and record.get('choice') not in (None, 'うむッ!'):
        return None
    if decision not in ('month_done', 'month_confirm', 'chikujou_declined',
                         'chikujou_leftover'):
        return None
    if decision == 'month_confirm' and not _month_confirm_is_exit(record, after, records):
        return None
    snapshot = _chikujou_snapshot(after, before, record, records)
    if not snapshot or not snapshot.get('buildable'):
        return None
    if decision == 'chikujou_declined':
        reason = record.get('reason') if isinstance(record.get('reason'), str) else ''
        if '候補' not in reason and snapshot.get('shop_status') not in ('done', 'skipped'):
            return None
        outcome = 'cancelled'
    elif decision == 'chikujou_leftover':
        outcome = 'cancelled'
    else:
        outcome = 'ended'
    snapshot['outcome'] = outcome
    snapshot['decision'] = decision
    snapshot['reason'] = _bounded_text(record.get('reason'), 200)
    return snapshot


def _chikujou_terminal_diagnostic(rows, month):
    """Keep the last bounded build-list evidence that explains an untried candidate."""
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        if month is not None and row.get('month') not in (None, month):
            continue
        decision = row.get('decision')
        metric = row.get('observed_metric')
        if not isinstance(metric, dict):
            metric = {}
        if decision == 'chikujou_held':
            deviation_reason = row.get('deviation_reason')
            hold_reason = row.get('reason')
        elif decision == 'month_sub_abort':
            # docich#6234 kept build_scroll on a generic abort, but the audit
            # only read chikujou_held, so the exact scan state still never
            # reached the filed issue (docich#7009). Surface the same bounded
            # evidence here; it is diagnostic only, not proof that the row was absent.
            scroll = metric.get('build_scroll')
            if not isinstance(scroll, dict):
                continue
            scroll = dict(scroll)
            if type(scroll.get('presses')) is int:
                scroll['scrolls'] = scroll['presses']
            if type(scroll.get('same')) is int:
                scroll['stalled'] = scroll['same']
            if isinstance(metric.get('text'), str):
                scroll['text'] = metric['text']
            metric = scroll
            deviation_reason = 'month_sub_abort_scan_incomplete'
            hold_reason = row.get('reason')
        else:
            continue

        def names(key, cap):
            value = metric.get(key)
            if not isinstance(value, list):
                return []
            return [_bounded_text(item, 48) for item in value[:cap]
                    if isinstance(item, str)]

        diagnostic = {
            'deviation_reason': _bounded_text(deviation_reason, 80),
            'reason': _bounded_text(hold_reason, 200),
            'visible': names('visible', 4),
            'seen': names('seen', 16),
            'missing': names('missing', 8),
            'unseen': names('unseen', 8),
            'scrolls': metric.get('scrolls') if type(metric.get('scrolls')) is int else None,
            'stalled': metric.get('stalled') if type(metric.get('stalled')) is int else None,
            'castle': _bounded_text(metric.get('castle'), 48),
            'text': _bounded_text(metric.get('text'), 120),
            'stage': _bounded_text(metric.get('stage'), 32),
            'selected': _bounded_text(metric.get('selected'), 48),
            'direction': _bounded_text(metric.get('direction'), 8),
            'mode': _bounded_text(metric.get('mode'), 12),
            'action': _bounded_text(metric.get('action'), 8),
            'input_episodes': (metric.get('input_episodes')
                               if type(metric.get('input_episodes')) is int else None),
            'since_new_row': (metric.get('since_new_row')
                              if type(metric.get('since_new_row')) is int else None),
            'end_down': metric.get('end_down') if type(metric.get('end_down')) is bool else None,
            'end_up': metric.get('end_up') if type(metric.get('end_up')) is bool else None,
            'catalog_unreliable': (metric.get('catalog_unreliable')
                                   if type(metric.get('catalog_unreliable')) is bool else None),
            'screen_kind': _bounded_text(metric.get('screen_kind'), 32),
        }
        # docich#5993: the last scroll frames explain why the candidate row
        # never matched (window position vs label recognition). Keep a bounded
        # trace of the scroll metrics that immediately precede the hold.
        trace = []
        for item in reversed(rows):
            if len(trace) >= 8:
                break
            if not isinstance(item, dict) or item.get('decision') != 'chikujou_scroll':
                continue
            if month is not None and item.get('month') not in (None, month):
                continue
            scroll_metric = item.get('observed_metric')
            if not isinstance(scroll_metric, dict):
                continue
            visible = scroll_metric.get('visible')
            trace.append({
                'visible': [_bounded_text(entry, 48) for entry in (visible or [])
                            if isinstance(entry, str)][:4],
                'selected': _bounded_text(scroll_metric.get('selected'), 48),
                'direction': _bounded_text(scroll_metric.get('direction'), 8),
                'action': _bounded_text(scroll_metric.get('action'), 8),
                'scrolls': (scroll_metric.get('scrolls')
                            if type(scroll_metric.get('scrolls')) is int else None),
            })
        if trace:
            diagnostic['scroll_trace'] = list(reversed(trace))
        return {key: value for key, value in diagnostic.items()
                if value is not None and value != []}
    return None


# docich#6049: every terminal ``_chikujou_wait`` hold returns to B without
# confirming the castle row or the payment. Like ``castle_scan_exhausted``
# (docich#5993) these are bounded fail-closed holds, not proven missed
# builds, so a month that ends on one stays countable at medium confidence
# instead of filing a reason-less high-confidence alarm. This is the full
# set of reasons ``flows/month.py::_chikujou_wait`` can record on a
# ``chikujou_held`` decision.
_CHIKUJOU_UNVERIFIED_HOLDS = frozenset({
    'castle_list_unread',
    'list_payment_unconfirmed',
    'result_frame_unchanged',
    'result_castle_unconfirmed',
    'confirmation_result_unconfirmed',
    'quote_castle_unconfirmed',
    'quote_cursor_unread',
    'refusal_frame_unchanged',
    'castle_selection_unconfirmed',
    'build_screen_unclassified',
})


def _build_chikujou_incident(runtime, state, after, event, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    terminal_diagnostic = _chikujou_terminal_diagnostic(rows, event.get('month'))
    if terminal_diagnostic:
        event = dict(event)
        event['terminal_diagnostic'] = terminal_diagnostic
    departures, launch_events = _departures(rows)
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    kind = ('chikujou_available_at_end' if event.get('outcome') == 'ended'
            else 'chikujou_cancelled_with_resources')
    # docich#5045 option 3: a month that ended while the card/castle rows were
    # held for an unresolved egg/recruit question is a fail-closed hold, not a
    # silent loss. Keep the occurrence in the ledger so the redesign can be
    # judged on counts, but do not file it as a high-confidence alarm (the
    # issue filer defaults to min_confidence=high).
    held_for = event.get('held_for') if event.get('outcome') == 'ended' else None
    menu_unreadable = (event.get('menu_unreadable')
                       if event.get('outcome') == 'ended' else None)
    affordability_unverified = (event.get('affordability_unverified')
                                if event.get('outcome') == 'ended' else None)
    # docich#5186: the flow's reserve math held the build money all month.
    # The hold is now recorded, so count it like the other explained holds
    # instead of filing a reason-less chikujou_available_at_end.
    reserve_skipped = (event.get('reserve_skipped')
                       if event.get('outcome') == 'ended' else None)
    scan_exhausted = (terminal_diagnostic is not None
                      and terminal_diagnostic.get('deviation_reason') == 'castle_scan_exhausted')
    unverified_hold = (terminal_diagnostic.get('deviation_reason')
                       if terminal_diagnostic is not None else None)
    if unverified_hold not in _CHIKUJOU_UNVERIFIED_HOLDS:
        unverified_hold = None
    confidence, confidence_reasons = 'high', []
    if held_for:
        confidence = 'medium'
        confidence_reasons = [f'chikujou_held_for_{held_for}']
    elif menu_unreadable:
        # docich#5097: the row was unreadable, not a reason-less missed build.
        confidence = 'medium'
        confidence_reasons = ['chikujou_menu_unreadable']
    elif affordability_unverified:
        # docich#5186: a transient unread balance/reserve is not proof that
        # optional construction was affordable at the decision point.
        confidence = 'medium'
        confidence_reasons = ['chikujou_affordability_unverified']
    elif reserve_skipped:
        confidence = 'medium'
        confidence_reasons = ['chikujou_reserve_skipped']
    elif scan_exhausted:
        # docich#5993: an exhausted scan is a bounded fail-closed hold. With
        # the row evidence now preserved, keep the occurrence countable but
        # do not file it as a proven missed build.
        confidence = 'medium'
        confidence_reasons = ['chikujou_scan_exhausted']
    elif unverified_hold:
        # docich#6049: the same fail-closed class as castle_scan_exhausted —
        # the month ended on a bounded wait that never confirmed the castle
        # row or the payment, so it is not a proven missed build.
        confidence = 'medium'
        confidence_reasons = [f'chikujou_{unverified_hold}']
    elif event.get('yielded_to_dispatch'):
        # docich#6240: the sub was popped by the boss-dispatch yield (or the
        # month_sub_lost path) and the unpaid slot re-queued to 'check'. The
        # orphaned castle list the leftover handler then closes — or a month
        # that ends before dispatch frees — is the designed deferral itself,
        # so it must not file as a high-confidence missed build.
        confidence = 'medium'
        confidence_reasons = ['chikujou_yielded_to_dispatch']
    signals = [kind, 'chikujou_candidate']
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    identity = state.get('identity') or {}
    record = {
        'schema': SCHEMA,
        'event': kind,
        'kind': kind,
        'confidence': confidence,
        'confidence_reasons': confidence_reasons,
        'chikujou_held_for': held_for,
        'chikujou_menu_unreadable': menu_unreadable,
        'chikujou_affordability_unverified': affordability_unverified,
        'chikujou_reserve_skipped': reserve_skipped,
        'chikujou_scan_exhausted': scan_exhausted,
        'chikujou_unverified_hold': unverified_hold,
        'chikujou_yielded_to_dispatch': bool(event.get('yielded_to_dispatch')),
        'chikujou_refused_skips': event.get('refused_skips'),
        'chikujou_refused_castles': list(event.get('refused_castles') or []),
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'chikujou_event': dict(event),
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"{kind}|{event.get('month')}|{mem.get('chapter')}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = kind
    record['fingerprint'] = _fingerprint(mem.get('chapter'), kind, [kind])
    record['auto_file'] = True
    if kind == 'chikujou_available_at_end':
        # docich#5990: the month ended with an untried castle row the scan never
        # showed. Keep the scan frames so the next round can tell a missed
        # window from a castle the list will never offer.
        record['evidence']['diag_frames'] = _preserve_diag_frames(
            runtime, record['incident_id'],
            since=(float(now) - 240.0), newest=True, now=now, limit=30)
    return _shrink(record)


def _track_chikujou(runtime, state, before, after, records, now, on_sealed=None):
    mem = after.get('policy') or {}
    chapter, month = mem.get('chapter'), mem.get('month')
    # A decline or terminal unreadable row is emitted in an earlier observe()
    # call than month_done.  Keep the current observation as the only source
    # of terminal events, but classify it using recent same-month evidence.
    history = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                              state.get('identity'))
    evidence = [row for row in history
                if row.get('month') == month
                and row.get('chapter') in (None, chapter)]
    evidence.extend(records or ())
    events = [event for event in
              (_chikujou_event(record, after, before, evidence) for record in records or ())
              if event]
    if not events:
        return
    events.sort(key=lambda event: 0 if event.get('outcome') == 'ended' else 1)
    event = events[0]
    event_month = event.get('month') or month
    watch = state.get('chikujou_watch')
    if (not isinstance(watch, dict) or watch.get('chapter') != chapter
            or watch.get('month') != event_month):
        watch = {'chapter': chapter, 'month': event_month, 'reported': False}
        state['chikujou_watch'] = watch
    if watch.get('reported'):
        return
    incident = _build_chikujou_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    watch['reported'] = True
    watch['reported_at'] = float(now)
    watch['kind'] = incident.get('kind')



def _recall_kikan_event(record):
    if not isinstance(record, dict) or record.get('decision') != 'camp_recall_cursor':
        return None
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    if metric.get('choice') != 'きかん':
        return None
    if metric.get('move') not in (None, 'here'):
        return None
    current = metric.get('current')
    if not (isinstance(current, list) and len(current) == 3
            and all(type(value) is int for value in current[:2])
            and isinstance(current[2], str)):
        current = None
    return {
        'decision': 'camp_recall_cursor',
        'choice': 'きかん',
        'current': current,
        'move': metric.get('move'),
        'at': record.get('at') if type(record.get('at')) in (int, float) else None,
        'reason': _bounded_text(record.get('reason'), 200),
    }


def _build_recall_kikan_incident(runtime, state, after, event, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    recall = ((mem.get('flow') or {}).get('recall') or {})
    recall = recall if isinstance(recall, dict) else {}
    signals = ['recall_kikan_selected', 'recall_y_jump_expected']
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    identity = state.get('identity') or {}
    record = {
        'schema': SCHEMA,
        'event': 'recall_kikan_selected',
        'kind': 'recall_kikan_selected',
        'confidence': 'high',
        'confidence_reasons': [],
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'recall_event': {
            **event,
            'goal': _bounded_text(recall.get('goal'), 48),
            'camp': (list(recall['target']) if isinstance(recall.get('target'), (list, tuple))
                     and len(recall['target']) == 2 else None),
            'general': _bounded_text(recall.get('general') or recall.get('actor'), 48),
            'stage': _bounded_text(recall.get('stage'), 32),
            'fort': recall.get('fort') is True,
            'boss': recall.get('boss') is True,
            'y_jumps': copy.deepcopy(mem.get('y_jumps') or {}),
            'y_jumped': copy.deepcopy(mem.get('y_jumped') or {}),
        },
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"recall_kikan_selected|{record['recall_event'].get('goal')}|"
           f"{record['recall_event'].get('general')}|{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = 'recall_kikan_selected'
    record['fingerprint'] = _fingerprint(mem.get('chapter'), 'recall_kikan_selected',
                                         ['recall_kikan_selected'])
    record['auto_file'] = True
    return _shrink(record)


def _track_recall_kikan(runtime, state, after, records, now, on_sealed=None):
    events = [event for event in (_recall_kikan_event(record) for record in records or ())
              if event]
    if not events:
        return
    event = events[0]
    mem = after.get('policy') or {}
    chapter = mem.get('chapter')
    recall = ((mem.get('flow') or {}).get('recall') or {})
    recall = recall if isinstance(recall, dict) else {}
    key = '|'.join(str(part or '') for part in (
        chapter, recall.get('goal'), recall.get('general') or recall.get('actor'),
        tuple(recall.get('target') or ())))
    table = state.setdefault('recall_kikan_events', {})
    if not isinstance(table, dict):
        table = state['recall_kikan_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < RECALL_KIKAN_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_recall_kikan_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': 'recall_kikan_selected', 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)



def _track_semantic_stall(runtime, state, after, records, now, on_sealed=None):
    """File the observation-only semantic stall as its own incident.

    owner 2026-12-06: `semantic_stall_observed` (orchestrator, #4528) used to
    be evidence only -- the 2.5 h defence-egg command box and the merchant
    screen freeze were visible in the decisions log but reached nobody. One
    incident per stuck screen per cooldown; the episode key is the screen
    identity (chapter/phase/kind/text), so a recurrence after recovery files
    again while the sliding records window cannot re-file the same episode.
    """
    rows = [row for row in records or ()
            if isinstance(row, dict) and row.get('decision') == 'semantic_stall_observed']
    if not rows:
        return
    row = rows[-1]
    mem = after.get('policy') or {}
    chapter = mem.get('chapter')
    metric = row.get('observed_metric') if isinstance(row.get('observed_metric'), dict) else {}
    text = metric.get('text') or ''
    key = '|'.join(str(part or '') for part in (
        chapter, row.get('phase'), row.get('screen'), text[:80]))
    table = state.setdefault('semantic_stall_events', {})
    if not isinstance(table, dict):
        table = state['semantic_stall_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < SEMANTIC_STALL_ISSUE_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_semantic_stall_incident(runtime, state, after, row, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': 'semantic_stall', 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)


def _track_no_input_fallback(runtime, state, after, records, now, on_sealed=None):
    """File the generic no-input fallback reaching its frozen-screen bound.

    owner 2026-12-06: the fallback is the last resort below every owner and
    hold escape -- if it fires, some owner held the screen without input for
    the whole bound. Episode key is chapter/phase/screen plus the frozen frame
    digest prefix, so a genuinely different frozen screen is a new episode.
    """
    rows = [row for row in records or ()
            if isinstance(row, dict) and row.get('decision') == 'no_input_fallback']
    if not rows:
        return
    row = rows[-1]
    mem = after.get('policy') or {}
    chapter = mem.get('chapter')
    metric = row.get('observed_metric') if isinstance(row.get('observed_metric'), dict) else {}
    digest = str(metric.get('frame_sha256') or '')[:12]
    key = '|'.join(str(part or '') for part in (
        chapter, row.get('phase'), row.get('screen'), digest))
    table = state.setdefault('no_input_fallback_events', {})
    if not isinstance(table, dict):
        table = state['no_input_fallback_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < SEMANTIC_STALL_ISSUE_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_semantic_stall_incident(runtime, state, after, row, now,
                                              kind='no_input_fallback')
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': 'no_input_fallback', 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)


def _build_semantic_stall_incident(runtime, state, after, row, now,
                                   kind='semantic_stall'):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    metric = row.get('observed_metric') if isinstance(row.get('observed_metric'), dict) else {}
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                 'first_at': now, 'last_at': now, 'closed_at': now,
                 'duration_s': 0.0, 'first_tick': mem.get('tick'),
                 'last_tick': mem.get('tick'), 'duration_ticks': None,
                 'observations': 0, 'max_gap_s': 0.0, 'started_clean': True}
    identity = state.get('identity') or {}
    if kind == 'no_input_fallback':
        event = {
            'screen': _bounded_text(row.get('screen'), 32),
            'phase': _bounded_text(row.get('phase'), 32),
            'frozen_observations': metric.get('frozen_observations'),
        }
        reasons = ['同一画面で入力0件の観測が上限を超え、既定入力のフォールバックに到達した']
    else:
        event = {
            'screen': _bounded_text(row.get('screen'), 32),
            'phase': _bounded_text(row.get('phase'), 32),
            'text': _bounded_text(metric.get('text'), 120),
            'observations': metric.get('observations'),
            'limit': metric.get('limit'),
            'observations_with_input': _bounded_int(metric.get('observations_with_input'), 0, 10 ** 6),
        }
        reasons = ['同一の画面種別・文言・メニュー行が上限まで連続観測された']
    record = {
        'schema': SCHEMA,
        'event': kind,
        'kind': kind,
        'confidence': 'high',
        'confidence_reasons': reasons,
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        kind: event,
        'sorties': {
            'confirmed': None,
            'departures': None,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {},
        'signals': [kind],
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|{kind}|"
           f"{event.get('phase')}|{event.get('screen')}|{event.get('text') or ''}|{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = kind
    record['fingerprint'] = _fingerprint(mem.get('chapter'), kind, [kind])
    record['auto_file'] = True
    return _shrink(record)


def _battle_menu_key(after):
    mem = after.get('policy') if isinstance(after, dict) else None
    mem = mem if isinstance(mem, dict) else {}
    cur = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    return (cur.get('general') or cur.get('ally'), cur.get('step'))


def _battle_menu_actions(records):
    return [row for row in records or ()
            if isinstance(row, dict) and row.get('decision') in BATTLE_MENU_ACTIONS]


def _battle_menu_close(records):
    rows = [row for row in records or ()
            if isinstance(row, dict) and row.get('decision') in BATTLE_MENU_CLOSES]
    if not rows:
        return None
    for row in rows:
        if row.get('decision') not in BATTLE_MENU_IGNORED_CLOSES:
            return row
    return rows[0]


def _build_battle_menu_incident(runtime, state, after, watch, close, now):
    mem = after.get('policy') or {}
    cur = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    signals = ['battle_menu_wasted', 'battle_menu_no_resource']
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    identity = state.get('identity') or {}
    observed = state.get('observed') if isinstance(state.get('observed'), dict) else None
    if observed is not None:
        month = _month_summary(observed, now)
    else:
        month = None
    record = {
        'schema': SCHEMA,
        'event': 'battle_menu_wasted',
        'kind': 'battle_menu_wasted',
        'confidence': 'high',
        'confidence_reasons': [],
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': month,
        'previous_month_summary': _closed_month_summary(state, mem.get('month')),
        
        'battle_menu': {
            'general': _bounded_text(watch.get('general'), 48),
            'step': _bounded_text(watch.get('step'), 64),
            'opened_at': watch.get('opened_at'),
            'closed_at': float(now),
            'duration_s': round(max(0.0, float(now) - float(watch.get('opened_at') or now)), 1),
            'ally_hp': watch.get('ally_hp'),
            'enemy_hp': watch.get('enemy_hp'),
            'side': _bounded_text(cur.get('side'), 16),
            'close_decision': _bounded_text(close.get('decision'), 64),
            'close_reason': _bounded_text(close.get('reason'), 200),
            'close_metric': copy.deepcopy(close.get('observed_metric') or {}),
            'executed_actions': [],
        },
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"battle_menu_wasted|{watch.get('general')}|{watch.get('step')}|"
           f"{int(float(watch.get('opened_at') or now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = 'battle_menu_wasted'
    record['fingerprint'] = _fingerprint(mem.get('chapter'), 'battle_menu_wasted',
                                         ['battle_menu_wasted'])
    record['auto_file'] = True
    return _shrink(record)


def _track_battle_menu(runtime, state, before, after, records, now, on_sealed=None):
    is_menu = after.get('screen_kind') == 'battle_menu'
    watch = state.get('battle_menu_watch')
    if not is_menu:
        if not isinstance(watch, dict):
            return
        actions = list(watch.get('actions') or []) + _battle_menu_actions(records)
        close = _battle_menu_close(records)
        state['battle_menu_watch'] = None
        if not close or actions or close.get('decision') in BATTLE_MENU_IGNORED_CLOSES:
            return
        chapter = (after.get('policy') or {}).get('chapter')
        key = '|'.join(str(part or '') for part in (
            chapter, watch.get('general'), watch.get('step')))
        table = state.setdefault('battle_menu_events', {})
        if not isinstance(table, dict):
            table = state['battle_menu_events'] = {}
        last = table.get(key)
        if (isinstance(last, dict)
                and float(now) - float(last.get('at') or 0) < BATTLE_MENU_ISSUE_COOLDOWN_SECONDS):
            last['count'] = int(last.get('count') or 1) + 1
            return
        incident = _build_battle_menu_incident(runtime, state, after, watch, close, now)
        _append_incident(runtime, incident, on_sealed)
        table[key] = {'at': float(now), 'kind': 'battle_menu_wasted', 'count': 1}
        if len(table) > 30:
            for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
                table.pop(stale, None)
        return
    if not isinstance(watch, dict):
        key = _battle_menu_key(after)
        mem = after.get('policy') or {}
        cur = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
        watch = {
            'opened_at': float(now),
            'general': key[0],
            'step': key[1],
            'ally_hp': cur.get('ally_hp'),
            'enemy_hp': cur.get('enemy_hp'),
            'actions': [],
        }
        state['battle_menu_watch'] = watch
    elif _battle_menu_key(after) != (watch.get('general'), watch.get('step')):
        state['battle_menu_watch'] = None
        return
    for row in _battle_menu_actions(records):
        action = row.get('decision')
        if isinstance(action, str) and action not in watch.setdefault('actions', []):
            watch['actions'].append(action)



def _positive_card_stock(mem):
    stock = mem.get('card_stock') if isinstance(mem.get('card_stock'), dict) else {}
    positive = {}
    for name, count in stock.items():
        if isinstance(name, str) and type(count) is int and count > 0:
            positive[name] = count
    return positive


def _fallback_carry_stock(stock, general):
    """Positive stock this actor could legally use as an egg-safe fallback.

    A card count is not a missed carry merely because it exists in the field:
    fallback eligibility requires an egg-safe card and honors static actor
    restrictions (for example an egg-holding general may not carry
    バグストーム).  Planned-card absences are judged against the same fallback
    set instead of the raw inventory.
    """
    from .. import hanjuku_reference as reference
    usable = {}
    for name, count in (stock or {}).items():
        row = reference.CARDS.get(name)
        if (not isinstance(row, dict) or row.get('egg_drop') != 0
                or not reference.card_carry_allowed(name, general)):
            continue
        usable[name] = count
    return usable


def _sortie_plan_order(mem, step):
    plan = mem.get('plan') if isinstance(mem.get('plan'), dict) else {}
    chart = plan.get('chart_plan') if isinstance(plan.get('chart_plan'), dict) else {}
    orders = chart.get('orders') if isinstance(chart.get('orders'), list) else []
    planned = {}
    for order in orders:
        if isinstance(order, dict) and order.get('step') == step:
            planned = order
            break
    world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
    launched = world.get('launched_orders')
    snapshot = launched.get(step) if isinstance(launched, dict) else None
    if isinstance(snapshot, dict):
        # A confirmed departure snapshot copied the whole order before it left.
        # Do not let a later same-step rebuild add keys the original did not have.
        if isinstance(snapshot.get('departure_binding'), dict):
            order = dict(snapshot)
            # snapshot['cards'] was overwritten with the measured kit at
            # confirmation. It is evidence about what departed, not the plan.
            order.pop('cards', None)
            if 'cards' in planned:
                order['cards'] = planned.get('cards')
        else:
            order = {**planned, **snapshot}
    else:
        order = dict(planned)
    expected = None
    sorties = world.get('sorties')
    sortie = sorties.get(step) if isinstance(sorties, dict) else None
    evidence = sortie.get('evidence') if isinstance(sortie, dict) else None
    if isinstance(evidence, dict) and isinstance(evidence.get('expected_metric'), dict):
        expected = evidence['expected_metric']
    if not (isinstance(expected, dict) and isinstance(expected.get('cards'), list)):
        contexts = plan.get('order_context')
        context = contexts.get(step) if isinstance(contexts, dict) else None
        expected = context.get('expected_metric') if isinstance(context, dict) else None
    if isinstance(expected, dict) and isinstance(expected.get('cards'), list):
        # Mechanical step ids do not include their cards. A rebuild may reuse
        # one after the sortie leaves; the confirmed attempt's expectation is
        # the launch-time plan, while snapshot['cards'] is the measured kit.
        order['cards'] = list(expected['cards'])
    return order


def _card_names(value):
    if isinstance(value, str):
        name = value.strip()
        return [name] if name else []
    if isinstance(value, list):
        names = []
        for card in value:
            if isinstance(card, str) and card.strip():
                names.append(card.strip())
        return names
    return []


def _sortie_carried_cards(mem, step, record, records=None):
    carried = []
    measured = False
    rare = (mem.get('rare_card_kit') or {}).get(step)
    carried += _card_names(rare)
    strong = (mem.get('strong_card_kit') or {}).get(step)
    carried += _card_names(strong)
    dropper = (mem.get('dropper_card_kit') or {}).get(step)
    if isinstance(dropper, dict):
        carried += _card_names(dropper.get('card'))

    keys = ('cards', 'card', 'cards_selected')

    def add_receipt(source):
        nonlocal measured
        if not isinstance(source, dict):
            return
        for key in keys:
            value = source.get(key)
            if key in source and value is not None:
                measured = True
                carried.extend(_card_names(value))

    add_receipt(record)
    add_receipt(record.get('observed_metric'))

    # A measured confirmation is the source of truth. Missing context is not
    # an empty kit: blind approval and legacy launches have no measured receipt.
    plan = mem.get('plan') if isinstance(mem.get('plan'), dict) else {}
    contexts = plan.get('order_context')
    context = contexts.get(step) if isinstance(contexts, dict) else None
    context = context if isinstance(context, dict) else {}
    add_receipt(context.get('observed_metric'))

    world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
    launched = world.get('launched_orders')
    snapshot = launched.get(step) if isinstance(launched, dict) else None
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    binding = snapshot.get('departure_binding')
    binding = binding if isinstance(binding, dict) else {}
    binding_has_receipt = any(key in binding and binding[key] is not None for key in keys)
    if binding_has_receipt:
        add_receipt(binding)
        # Without a measured binding, snapshot.cards may just copy the plan.
        add_receipt(snapshot)

    for row in records or ():
        if (not isinstance(row, dict) or row is record
                or row.get('decision') != 'sortie_confirm'
                or row.get('chart_step') != step):
            continue
        add_receipt(row)

    # Preserve None (unobserved) separately from [] (measured empty).
    return carried if measured or carried else None

def _dropped_cards_for_step(records, step):
    """Cards the selection screen proved absent and the sortie dropped."""
    dropped = []
    for row in records or ():
        if (not isinstance(row, dict) or row.get('decision') != 'card_dropped'
                or row.get('chart_step') != step):
            continue
        dropped.extend(_card_names(row.get('dropped')))
    return dropped



def _autocarry_empty_rows_for_step(mem, step):
    """The departure-time auto-carry evaluation persisted for this sortie step.

    docich#7361: 監査に渡る records は発射確認の frame 分だけで、出撃時点の
    cards_autocarry_empty は別 frame にこぼれる。v2111 の帳簿
    （autocarry_empty_recorded）は chapter 寿命で mem に残るため、監査は
    そこから直接読む。v2111 初期の値は detail なしの True で、その場合は
    記録があった事実だけを返す。
    """
    recorded = mem.get('autocarry_empty_recorded')
    if not isinstance(recorded, dict) or step not in recorded:
        return []
    detail = recorded.get(step)
    if not isinstance(detail, dict):
        return [{'path': None, 'stock': None, 'skip_reasons': None,
                 'spent': None, 'dropped': None, 'fixed': None, 'limit': None,
                 'detail_missing': True}]
    return [{
        'path': detail.get('path'),
        'stock': detail.get('stock'),
        'skip_reasons': detail.get('skip_reasons'),
        'spent': detail.get('spent'),
        'dropped': detail.get('dropped'),
        'fixed': detail.get('fixed'),
        'limit': detail.get('limit'),
    }]

def _sortie_cards_event(record, mem, records=None):
    if not isinstance(record, dict) or record.get('decision') not in LAUNCH_DECISIONS:
        return None
    step = record.get('chart_step')
    if not isinstance(step, str) or not step:
        return None
    order = _sortie_plan_order(mem, step)
    purpose = record.get('purpose') or order.get('purpose')
    if purpose in NON_SORTIE_CARD_PURPOSES:
        return None
    if purpose not in SORTIE_CARD_PURPOSES and order.get('target') is None:
        return None
    stock = _positive_card_stock(mem)
    if not stock:
        return None
    # A positive field count is not automatically usable by every sortie.
    # バルムンク is intentionally boss-only: carrying it on an ordinary
    # attack/retake is prohibited, so it must not make an empty ordinary kit
    # look like a missed opportunity. Boss-purpose orders and measured boss
    # castles keep the card eligible.
    from .. import hanjuku_chart as chart, hanjuku_reference as reference
    boss_order = (purpose == 'boss' or chart.is_boss_castle(order.get('target')))
    if not boss_order:
        stock = {name: count for name, count in stock.items()
                 if name not in reference.BOSS_ONLY_CARDS}
    # owner 2026-11-24 (v1448) / 2026-11-26: when the plan names no card, the
    # kit planner only carries a card whose 卵落 is exactly 0. A stock holding
    # nothing eligible therefore cannot be a missed carry; flagging it was a
    # false 'sortie_without_cards' (g1190 ch2: イッテツーン/フットバース
    # only, both 卵落 > 0, empty plan). A plan that names cards keeps those
    # cards while they are actually in stock; when they are absent, only a
    # fallback card the actor could legally carry counts as a missed carry.
    normal_kit_audit = False
    planned = _card_names(order.get('cards'))
    general = record.get('general') or order.get('general')
    if not boss_order and not _card_names(order.get('cards')):
        # 通常キット注文 (kit_policy) は監査も純粋 selector で判定する:
        # selector が空を返す在庫 (ボス予約のみ・卵持ち将軍のバグストームのみ等) では
        # 選べる札が無かったのであり、誤って起票しない。plan に marker が無くても
        # launched_orders のスナップショットから解決する。
        audit_order = order
        if audit_order.get('kit_policy') != 'normal_sortie':
            world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
            launched = world.get('launched_orders')
            snapshot = launched.get(step) if isinstance(launched, dict) else None
            if isinstance(snapshot, dict) and snapshot.get('kit_policy') == 'normal_sortie':
                audit_order = snapshot
        if audit_order.get('kit_policy') == 'normal_sortie':
            merged = dict(audit_order)
            for key in ('general', 'target', 'source', 'purpose'):
                if not merged.get(key) and record.get(key):
                    merged[key] = record.get(key)
            from .strategy.kit import select_normal_sortie_cards
            excluded = (set((mem.get('kit_spent') or {}).get(step) or ())
                        | set((mem.get('card_drop') or {}).get(step) or ())
                        | set(_dropped_cards_for_step(records, step)))
            chosen = select_normal_sortie_cards(mem, merged, excluded=excluded)
            if not chosen:
                return None
            stock = {name: count for name, count in stock.items() if name in chosen}
            normal_kit_audit = True
    if not planned and not normal_kit_audit:
        stock = _fallback_carry_stock(stock, general)
    elif planned and not any(card in stock for card in planned):
        stock = _fallback_carry_stock(stock, general)
    # docich#7366: ここまでの在庫は月末（監査時）スナップショットであり、
    # 出撃後に台帳へ入った札を「出撃時に携行できた」と誤判定する。出撃時の
    # 自動携行評価（chapter 寿命の帳簿 autocarry_empty_recorded、在庫は
    # フィルタ前の全正エントリ）が残っていればそれが出撃時点の台帳なので、
    # スナップショットに無い札は携行不可能だったとして落とす。帳簿が無い
    # （kit 非空・v2111 初期の detail なし）場合は従来どおり月末在庫で判断する。
    departure_rows = _autocarry_empty_rows_for_step(mem, step)
    departure_stock = None
    for row in departure_rows:
        if isinstance(row, dict) and isinstance(row.get('stock'), dict):
            departure_stock = row['stock']
            break
    if departure_stock is not None:
        stock = {name: count for name, count in stock.items()
                 if type(departure_stock.get(name)) is int and departure_stock[name] > 0}
    if not stock:
        return None
    carried = _sortie_carried_cards(mem, step, record, records)
    if carried:
        return None
    # owner 2026-11-26 (#5510): a card the selection screen proved absent is
    # dropped by design (bounded readings -> card_dropped) and the sortie
    # leaves without it. That is not a missed opportunity, so an empty kit
    # fully explained by those drops is not filed.
    dropped = []
    if planned:
        # card_drop is chapter-lifetime policy state; the decision rows passed
        # to the month-end audit are only a short trailing window.  A drop at
        # departure minutes earlier is the same measured absence and must not
        # become a false missed-carry incident merely because its row aged out.
        dropped = sorted(set((mem.get('card_drop') or {}).get(step) or ())
                         | set(_dropped_cards_for_step(records, step)))
    if planned and dropped:
        remaining = list(planned)
        for name in dropped:
            if name in remaining:
                remaining.remove(name)
        if not remaining:
            return None
    carried_observed = carried is not None
    kind = 'sortie_without_cards' if carried_observed else 'sortie_kit_unconfirmed'
    return {
        'kind': kind,
        'carried': carried,
        'carried_observed': carried_observed,
        'decision': record.get('decision'),
        'step': step,
        'purpose': _bounded_text(purpose, 32),
        'general': _bounded_text(record.get('general') or order.get('general'), 48),
        'source': _bounded_text(record.get('source') or order.get('source'), 48),
        'target': _bounded_text(record.get('target') or order.get('target'), 48),
        'inventory': dict(sorted(stock.items())[:12]),
        'planned_cards': [card for card in (order.get('cards') or [])
                          if isinstance(card, str)][:12],
        'reason': _bounded_text(record.get('reason'), 200),
        'at': record.get('at') if type(record.get('at')) in (int, float) else None,
        'autocarry_empty': _autocarry_empty_rows_for_step(mem, step),
    }


def _build_sortie_cards_incident(runtime, state, after, event, now):
    mem = after.get('policy') or {}
    context = _context(after)
    rows = _read_decisions(runtime, max(0.0, float(now) - 120), now,
                           state.get('identity'))
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    month_sorties = (context or {}).get('month_sorties') or {}
    confirmed = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    measured_empty = event.get('carried_observed') is True
    kind = event.get('kind') or 'sortie_without_cards'
    signals = ['sortie_without_cards' if measured_empty else 'sortie_kit_unobserved',
               'card_inventory_ignored']
    for name in _signals(context, counts, confirmed, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    identity = state.get('identity') or {}
    record = {
        'schema': SCHEMA,
        'event': kind,
        'kind': kind,
        'confidence': 'high' if measured_empty else 'low',
        'confidence_reasons': [] if measured_empty else ['carried_kit_unobserved'],
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'month_summary': _month_summary(state.get('observed'), now)
        if isinstance(state.get('observed'), dict) else None,
        'sortie_event': dict(event),
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_launched': counts.get('order_launched', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
           f"{kind}|{event.get('step')}|{event.get('general')}|"
           f"{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = kind
    record['fingerprint'] = _fingerprint(mem.get('chapter'), kind, [signals[0]])
    record['auto_file'] = measured_empty
    return _shrink(record)


def _track_sortie_cards(runtime, state, after, records, now, on_sealed=None):
    mem = after.get('policy') or {}
    events = [event for event in
              (_sortie_cards_event(record, mem, records) for record in records or ())
              if event]
    if not events:
        return
    event = events[0]
    chapter = mem.get('chapter')
    key = '|'.join(str(part or '') for part in (
        chapter, event.get('kind'), event.get('step'), event.get('general')))
    table = state.setdefault('sortie_cards_events', {})
    if not isinstance(table, dict):
        table = state['sortie_cards_events'] = {}
    last = table.get(key)
    if (isinstance(last, dict)
            and float(now) - float(last.get('at') or 0) < SORTIE_CARDS_ISSUE_COOLDOWN_SECONDS):
        last['count'] = int(last.get('count') or 1) + 1
        return
    incident = _build_sortie_cards_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': event.get('kind'), 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)


def _track_camp_abandon(runtime, state, after, now, on_sealed=None):
    mem = after.get('policy') or {}
    chapter, month = mem.get('chapter'), mem.get('month')
    if type(chapter) is not int or not isinstance(month, str):
        return
    current = _camp_generals(mem)
    if not current and not isinstance(state.get('camp_watch'), dict):
        return
    complete = (mem.get('general_statuses') or {}).get('complete') is True
    watch = state.get('camp_watch')
    if (not isinstance(watch, dict) or watch.get('chapter') != chapter
            or not isinstance(watch.get('generals'), dict)):
        watch = {'chapter': chapter, 'month': month, 'generals': {}, 'departed': []}
        state['camp_watch'] = watch
    generals = watch['generals']
    departed = watch.get('departed')
    if not isinstance(departed, list):
        departed = watch['departed'] = []
    if watch.get('month') != month:
        for name, entry in list(generals.items()):
            if name in current:
                entry['months'] = int(entry.get('months') or 1) + 1
                entry['last_month'] = month
            elif complete:
                generals.pop(name, None)
                if name not in departed:
                    departed.append(name)
        watch['month'] = month
    seen = ((mem.get('camp_status_seen') or {}).get('actors') or {})
    for name, row in current.items():
        entry = generals.get(name)
        age = _camp_age_months(mem, name)
        first_tick = seen.get(name, {}).get('tick') if isinstance(seen.get(name), dict) else None
        if entry is None:
            if name in departed:
                departed.remove(name)
                months = 1
                first_tick = mem.get('tick') if type(mem.get('tick')) is int else first_tick
            else:
                months = max(1, age or 1)
            entry = {'months': months, 'first_month': _camp_first_month(month, months),
                     'first_tick': first_tick, 'reported': False,
                     'last_month': month}
            generals[name] = entry
        else:
            entry_first_tick = entry.get('first_tick')
            stale_episode_age = (type(first_tick) is int and type(entry_first_tick) is int
                                 and first_tick < entry_first_tick)
            if not stale_episode_age:
                entry['months'] = max(int(entry.get('months') or 1), age or 1)
            if not entry.get('first_tick'):
                entry['first_tick'] = first_tick
        entry['hp'] = row.get('hp')
    if complete:
        for name in list(generals):
            if name not in current:
                generals.pop(name, None)
                if name not in departed:
                    departed.append(name)
    if len(departed) > 50:
        del departed[:-50]
    for name, row in current.items():
        entry = generals.get(name)
        if not isinstance(entry, dict) or entry.get('reported'):
            continue
        if int(entry.get('months') or 0) < CAMP_ABANDON_MONTHS:
            continue
        if _camp_recall_dispatched(mem, state, name):
            continue
        if _boss_camp_within_exemption(mem, name, row):
            continue
        incident = _build_camp_abandon_incident(
            runtime, state, after,
            {'general': name, 'months': entry.get('months'),
             'first_tick': entry.get('first_tick'),
             'first_month': entry.get('first_month'), 'row': row}, now)
        _append_incident(runtime, incident, on_sealed)
        entry['reported'] = True
        entry['reported_at'] = float(now)
    if len(generals) > 30:
        for stale in sorted(generals, key=lambda name: generals[name].get('first_tick') or 0)[:-30]:
            generals.pop(stale, None)


def _track_camp(runtime, state, after, records, now, on_sealed=None):
    events = [event for event in (_camp_event(record) for record in records or ()) if event]
    if not events:
        return
    events.sort(key=lambda event: CAMP_OUTCOME_RANK.get(event['outcome'], 9))
    event = events[0]
    chapter = (after.get('policy') or {}).get('chapter')
    key = '|'.join(str(part or '') for part in (
        chapter, event['kind'], event['reason_code'], event.get('camp'),
        event.get('general'), event.get('castle')))
    table = state.setdefault('camp_events', {})
    if not isinstance(table, dict):
        table = state['camp_events'] = {}
    last = table.get(key)
    if isinstance(last, dict) and float(now) - float(last.get('at') or 0) < CAMP_ISSUE_COOLDOWN_SECONDS:
        last['count'] = int(last.get('count') or 1) + 1
        last['last_at'] = float(now)
        return
    incident = _build_camp_incident(runtime, state, after, event, now)
    _append_incident(runtime, incident, on_sealed)
    table[key] = {'at': float(now), 'kind': event['kind'],
                  'reason': event['reason_code'], 'count': 1}
    if len(table) > 30:
        for stale in sorted(table, key=lambda name: table[name].get('at') or 0)[:-30]:
            table.pop(stale, None)


def _has_live_boss_staging_move(mem):
    """A live chapter-12 staging march that is still boss preparation.

    The owner-approved staging design deliberately sends no boss wave while
    the hero/followers are still gathering at ヘリオポリス. Counting those
    minutes as "zero boss battles" produced docich#6698 before the first
    wave could even start. Once the phase is ready the suppression ends:
    followers may still be travelling, but the staging castle is expected to
    attack and only a real boss-bound sortie may defer the incident.
    """
    chapter = mem.get('chapter')
    if chapter != 12:
        return False
    staging = mem.get('boss_staging')
    if not isinstance(staging, dict):
        from .state.regions import PLAN, region
        staging = (region(mem, PLAN) or {}).get('boss_staging')
    if not isinstance(staging, dict) or staging.get('phase') != 'gathering':
        return False
    try:
        from .. import hanjuku_chart as chart
        spec = chart.boss_staging(chapter)
    except (ImportError, AttributeError):
        spec = None
    castle = (spec or {}).get('castle')
    if not isinstance(castle, str) or not castle:
        return False
    tick = _bounded_int(mem.get('tick'), 0, 10 ** 9)
    if tick is None:
        return False
    world = _world_snapshot(mem)
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    for value in list(sorties.values())[:MAX_LIST]:
        if not isinstance(value, dict):
            continue
        if value.get('status') not in BOSS_LIVE_SORTIE_STATUSES:
            continue
        if value.get('purpose') != 'move' or value.get('target') != castle:
            continue
        started = value.get('tick')
        age = None
        if type(started) is int and 0 <= started <= tick:
            age = tick - started
        if age is None or age <= BOSS_LIVE_SORTIE_MAX_AGE_TICKS:
            return True
    return False


def _has_live_boss_attack_sortie(mem, phase):
    """Whether a recent, unsettled sortie is still heading to a boss site.

    A 600-second boss phase can contain a newly launched boss wave. Do not
    report a zero-battle failure while that march is still active. Unknown age
    is treated conservatively; a march older than the existing 3000-tick
    stuck-march boundary no longer suppresses the audit.
    """
    world = _world_snapshot(mem)
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    launched = world.get('launched_orders') if isinstance(world.get('launched_orders'), dict) else {}
    tick = _bounded_int(mem.get('tick'), 0, 10 ** 9)
    boss_sites = set(phase.get('bosses') or ())
    if not boss_sites:
        return False
    for step, value in list(sorties.items())[:MAX_LIST]:
        if not isinstance(value, dict):
            continue
        if value.get('status') not in BOSS_LIVE_SORTIE_STATUSES:
            continue
        target = value.get('target') or value.get('planned_target')
        if target not in boss_sites:
            continue
        purpose = value.get('purpose')
        if purpose is None and isinstance(launched.get(step), dict):
            purpose = launched[step].get('purpose')
        if purpose not in (None, 'attack'):
            continue
        started = value.get('tick')
        age = None
        if tick is not None and type(started) is int and 0 <= started <= tick:
            age = tick - started
        if age is None or age <= BOSS_LIVE_SORTIE_MAX_AGE_TICKS:
            return True
    return False


def _moving_boss_ambush_active(mem):
    """Chapter-9 wave work whose wait for the moving boss is real.

    A successful re-aim leaves ``orbit_cell`` on the wave entry.  While that
    entry remains owned by the wave, standing or marching toward the orbit is
    the correct way to meet the moving boss; it does not need a fresh probe
    every few minutes to remain valid.  Placement-in-progress is covered by
    the fresher pursuit helper.  Both forms are safe here only because the
    deferral has the one-hour cap above: continuous re-aim churn or a stale
    wave cannot hide a permanent failure beyond that bound.
    """
    if not isinstance(mem, dict) or mem.get('chapter') != 9:
        return False
    wave = owned_value(mem, 'boss_wave_generals')
    if isinstance(wave, dict):
        for entry in wave.values():
            orbit = entry.get('orbit_cell') if isinstance(entry, dict) else None
            if (isinstance(orbit, (list, tuple)) and len(orbit) == 2
                    and all(type(v) is int for v in orbit)):
                return True
    tick = mem.get('tick')
    return type(tick) is int and _progress_live_boss_pursuit(mem, tick) is not None


def _track_boss(runtime, state, after, records, now, on_sealed=None):
    mem = after.get('policy') or {}
    phase = _boss_phase(mem)
    current = state.get('boss') if isinstance(state.get('boss'), dict) else None
    if phase is None:
        if current:
            state['last_boss'] = {**current, 'ended_at': now}
            state['boss'] = None
        return
    restart = (not current or current.get('chapter') != phase['chapter']
               or list(current.get('bosses') or []) != list(phase['bosses']))
    tick = _bounded_int(mem.get('tick'), 0, 10 ** 9)
    if restart:
        current = {
            'chapter': phase['chapter'],
            'boss_name': phase['boss_name'],
            'bosses': list(phase['bosses']),
            'started_at': float(now),
            'first_tick': tick,
            'last_at': float(now),
            'last_tick': tick,
            'observations': 1,
            'max_gap_s': 0.0,
            'battle_count': 0,
            'battle_at': None,
            'reported': False,
            'incident_id': None,
            'bot_version': _bounded_text(after.get('bot_version'), 80),
        }
        state['boss'] = current
    else:
        gap = max(0.0, float(now) - float(current.get('last_at') or now))
        current['max_gap_s'] = max(float(current.get('max_gap_s') or 0.0), gap)
        current['last_at'] = float(now)
        current['last_tick'] = tick
        current['observations'] = int(current.get('observations') or 0) + 1
        version = _bounded_text(after.get('bot_version'), 80)
        if version:
            current['bot_version'] = version
    _remember_boss_entry(
        current, _boss_entry_evidence(mem, records, phase['chapter'], now), now)
    if _boss_battle_seen(mem, records, phase['chapter'], phase['boss_name']):
        if not current.get('battle_at'):
            current['battle_count'] = 1
            current['battle_at'] = float(now)
            current['battle_tick'] = tick
        return
    if current.get('battle_at') or current.get('reported'):
        return
    elapsed = float(now) - float(current.get('started_at') or now)
    if elapsed < BOSS_NO_BATTLE_SECONDS:
        return
    if (elapsed < BOSS_MOVING_AMBUSH_WAIT_SECONDS
            and _moving_boss_ambush_active(mem)):
        current['moving_boss_ambush_deferred'] = True
        return
    if (current.pop('moving_boss_ambush_deferred', None)
            and elapsed >= BOSS_MOVING_AMBUSH_WAIT_SECONDS):
        current['moving_boss_ambush_wait_capped'] = True
    if _has_live_boss_attack_sortie(mem, phase):
        current['live_boss_sortie_deferred'] = True
        return
    current.pop('live_boss_sortie_deferred', None)
    if _has_live_boss_staging_move(mem):
        current['boss_staging_deferred'] = True
        return
    current.pop('boss_staging_deferred', None)
    rows = _read_decisions(runtime, current.get('started_at') or now, now,
                           state.get('identity'))
    _remember_boss_entry(
        current, _boss_entry_evidence(mem, [*(rows or ()), *(records or ())],
                                     phase['chapter'], now), now)
    if _boss_entry_grace_active(current, now):
        current['boss_entry_deferred'] = True
        return
    current.pop('boss_entry_deferred', None)
    if _rows_boss_battle(rows, phase['chapter'], phase['boss_name']):
        current['battle_count'] = 1
        current['battle_at'] = float(now)
        current['battle_source'] = 'decision_log'
        return
    incident = _build_boss_incident(runtime, state, after, records, now, current, rows=rows)
    _append_incident(runtime, incident, on_sealed)
    current['reported'] = True
    current['incident_id'] = incident.get('incident_id')
    current['reported_at'] = float(now)


def _hero_home_guard_wait(mem):
    """Best-effort read of the strategy layer's narrow hero-guard wait predicate."""
    try:
        from .strategy import routes
        return routes.hero_home_guard_wait(mem)
    except Exception:
        return False


def _context(state):

    """Bounded game context from one observation; never copies the whole mem."""
    if not isinstance(state, dict):
        return None
    mem = state.get('policy')
    if not isinstance(mem, dict):
        return None
    scope = _scope(state)
    if scope is None:
        return None
    from .state.regions import FLOW, PLAN, region
    world = _world_snapshot(mem)
    plan = region(mem, PLAN)
    flow = region(mem, FLOW)
    tick = _bounded_int(mem.get('tick'), 0, 10 ** 9)
    durations = mem.get('month_durations')
    durations = durations if isinstance(durations, list) else []
    durations = [value for value in durations[-6:]
                 if type(value) is int and 0 <= value <= 10 ** 7]
    return {
        'chapter': scope[0],
        'month': scope[1],
        'tick': tick,
        'month_start_tick': _bounded_int(mem.get('month_start_tick'), 0, 10 ** 9),
        'month_durations': durations,
        'bot_version': _bounded_text(state.get('bot_version'), 80),
        'screen_kind': _bounded_text(state.get('screen_kind'), 32),
        'phase': _bounded_text(state.get('phase'), 32),
        'plan': _summarize_plan(plan),
        'world': _summarize_world(world, tick),
        'flow': _summarize_flow(flow),
        'stats': _summarize_stats(mem),
        'month_sorties': _copy_month_sorties(mem.get('month_sorties')),
        'hero_guard': {'waiting': _hero_home_guard_wait(mem)},
    }


def _copy_month_sorties(value):
    if not isinstance(value, dict):
        return None
    scope = value.get('scope')
    scope = [scope[0], scope[1]] if (isinstance(scope, list) and len(scope) == 2
                                     and type(scope[0]) is int and isinstance(scope[1], str)) else None
    launches = _bounded_int(value.get('launches'), 0, 10 ** 6)
    return {'scope': scope, 'launches': launches}


def capture(state):
    """Bounded snapshot of the pre-decide state, or None when not ready."""
    try:
        return _context(state)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return None


def camp_watch_hint(runtime, *, identity=None, limit=8):
    """Bounded per-general consecutive camp months from the audit state.

    The policy's own exemption counter is rebuilt from status snapshots and can
    lose months when a battle leaves a stale ``field`` row. The audit counts
    the same camps month by month from a complete status list, so the bot hands
    this read-only hint to the policy at observation start. It is evidence, not
    a command: the policy still requires a current camp row before using it.
    """
    runtime = Path(runtime)
    path = runtime / AUDIT_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return None
        raw = path.read_bytes()[:MAX_STATE_BYTES]
        state = json.loads(raw.decode('utf-8'))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(state, dict) or state.get('schema') != SCHEMA:
        return None
    if identity is not None and _identity_key(state.get('identity')) != _identity_key(identity):
        return None
    watch = state.get('camp_watch')
    generals = watch.get('generals') if isinstance(watch, dict) else None
    month = watch.get('month') if isinstance(watch, dict) else None
    if not isinstance(generals, dict):
        return None
    out = {}
    for name, row in list(generals.items())[:limit]:
        if not isinstance(name, str) or not isinstance(row, dict):
            continue
        if row.get('last_month') != month:
            continue
        months = row.get('months')
        if type(months) is int and 0 < months <= 24:
            out[name] = months
    if not out:
        return None
    return {'identity': state.get('identity') or {},
            'month': month, 'generals': out}


def _new_state(identity):
    return {
        'schema': SCHEMA,
        'identity': identity or {},
        'observed': None,
        'boss': None,
        'pending': None,
        'last_close': None,
        'last_sealed': None,
        'write_tick': 0,
    }


def _read_state(runtime):
    path = Path(runtime) / AUDIT_FILE
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > MAX_STATE_BYTES:
            return None
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('schema') != SCHEMA:
        return None
    return data


def _write_state(runtime, state):
    path = Path(runtime) / AUDIT_FILE
    if path.is_symlink():
        raise AuditError('unsafe_audit_state')
    from ..game_switch import atomic_write_json
    atomic_write_json(path, state)


def _open_month(before, after, now, *, started_clean):
    mem = after.get('policy') or {}
    tick = _bounded_int(mem.get('tick'), 0, 10 ** 9)
    month_sorties = _copy_month_sorties(mem.get('month_sorties'))
    scope = [mem.get('chapter'), mem.get('month')]
    ledger_ok = (month_sorties is not None and month_sorties.get('scope') == scope
                 and month_sorties.get('launches') is not None)
    return {
        'chapter': mem.get('chapter'),
        'month': mem.get('month'),
        'first_at': float(now),
        'first_tick': tick,
        'last_at': float(now),
        'last_tick': tick,
        'observations': 1,
        'max_gap_s': 0.0,
        'started_clean': bool(started_clean),
        'ledger_scope': month_sorties.get('scope') if ledger_ok else None,
        'ledger_launches': month_sorties.get('launches') if ledger_ok else None,
        'bot_version': _bounded_text(after.get('bot_version'), 80),
    }


def _touch_month(observed, after, now):
    mem = after.get('policy') or {}
    gap = max(0.0, float(now) - float(observed.get('last_at') or now))
    observed['max_gap_s'] = max(float(observed.get('max_gap_s') or 0.0), gap)
    observed['last_at'] = float(now)
    tick = _bounded_int(mem.get('tick'), 0, 10 ** 9)
    if tick is not None:
        observed['last_tick'] = tick
    observed['observations'] = int(observed.get('observations') or 0) + 1
    version = _bounded_text(after.get('bot_version'), 80)
    if version:
        observed['bot_version'] = version
    month_sorties = _copy_month_sorties(mem.get('month_sorties'))
    scope = [observed.get('chapter'), observed.get('month')]
    if (month_sorties is not None and month_sorties.get('scope') == scope
            and month_sorties.get('launches') is not None):
        observed['ledger_scope'] = month_sorties['scope']
        observed['ledger_launches'] = month_sorties['launches']


def _read_decisions(runtime, since, until, identity):
    runtime = Path(runtime)
    rows = []
    for name in ('hanjuku_decisions.previous.jsonl', 'hanjuku_decisions.jsonl'):
        path = runtime / name
        try:
            if path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            offset = max(0, size - MAX_READ_BYTES)
            with path.open('rb') as stream:
                stream.seek(offset)
                raw = stream.read(MAX_READ_BYTES + 1)
            if offset:
                raw = raw.partition(b'\n')[2]
            lines = raw.decode('utf-8', errors='replace').splitlines()
        except (OSError, ValueError):
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get('event') != 'decision':
                continue
            at = row.get('at')
            if type(at) not in (int, float) or not since <= at <= until:
                continue
            if identity and any(row.get(name) not in (None, identity.get(name))
                                for name in ('runtime_id', 'generation', 'lease_id')):
                continue
            rows.append(row)
    rows.sort(key=lambda row: row.get('at') or 0)
    return rows


def _coverage(rows, since, until):
    if not rows:
        return 0.0
    first = rows[0].get('at')
    last = rows[-1].get('at')
    if type(first) not in (int, float) or type(last) not in (int, float):
        return 0.0
    span = max(1.0, float(until) - float(since))
    covered = max(0.0, min(float(until), float(last)) - max(float(since), float(first)))
    return min(1.0, covered / span)


def _departures(rows):
    keys = set()
    events = 0
    for row in rows:
        decision = row.get('decision')
        if decision not in LAUNCH_DECISIONS:
            continue
        # A move into our own castle is a transfer, not an enemy sortie.
        if row.get('purpose') == 'move':
            continue
        events += 1
        step = row.get('chart_step')
        if isinstance(step, str) and step:
            keys.add(step)
        else:
            keys.add(f"{decision}:{row.get('at')}")
    return len(keys), events


def _boss_departures(rows, chapter):
    from .. import hanjuku_chart as chart
    bosses = set(chart.boss_sites(chapter) or ())
    keys = set()
    events = 0
    for row in rows:
        decision = row.get('decision')
        if decision not in LAUNCH_DECISIONS:
            continue
        if row.get('purpose') == 'move':
            continue
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        target = row.get('target') or metric.get('target') or metric.get('planned_target')
        purpose = row.get('purpose') or metric.get('purpose')
        if purpose != 'boss' and target not in bosses:
            continue
        events += 1
        step = row.get('chart_step')
        if isinstance(step, str) and step:
            keys.add(step)
        else:
            keys.add(f"{decision}:{row.get('at')}")
    return len(keys), events


def _decision_counts(rows):
    """Count every observed decision; rare names can determine audit signals."""
    counts = Counter(row.get('decision') for row in rows
                     if isinstance(row.get('decision'), str))
    starts = counts.get('order_start', 0)
    if starts:
        read_only = sum(1 for row in rows
                        if row.get('decision') == 'order_start'
                        and row.get('roster_probe') is True)
        counts['order_start_roster_probe'] = read_only
        counts['order_start_departure'] = starts - read_only
    # docich#6038: each order_start_blocked row names the first
    # order_start_blocker gate per pending order; tally the gates so a held
    # month shows which gate starved dispatch, not just that it did.
    for row in rows:
        if row.get('decision') != 'order_start_blocked':
            continue
        metric = row.get('observed_metric')
        blocked = metric.get('blocked') if isinstance(metric, dict) else None
        for entry in blocked or ():
            if not isinstance(entry, dict):
                continue
            blocker = entry.get('blocker')
            if isinstance(blocker, str) and blocker:
                counts[f'order_start_blocked:{blocker[:48]}'] += 1
    return dict(counts.most_common())


def _decision_rows(rows, limit):
    out = []
    for row in rows[-limit:]:
        item = {
            'at': row.get('at') if type(row.get('at')) in (int, float) else None,
            'decision': _bounded_text(row.get('decision'), 64),
            'chart_step': _bounded_text(row.get('chart_step'), 64),
            'screen_kind': _bounded_text(row.get('screen_kind'), 32),
            'general': _bounded_text(row.get('general'), 48),
            'ally': _bounded_text(row.get('ally'), 48),
            'enemy': _bounded_text(row.get('enemy'), 48),
            'castle': _bounded_text(row.get('castle'), 48),
            'side': _bounded_text(row.get('side'), 16),
            'outcome': _bounded_text(row.get('outcome'), 16),
            'source': _bounded_text(row.get('source'), 48),
            'target': _bounded_text(row.get('target'), 48),
            'purpose': _bounded_text(row.get('purpose'), 32),
            'reason': _bounded_text(row.get('reason'), 120),
        }
        metric = row.get('observed_metric')
        if isinstance(metric, dict):
            for key in ('ally_hp', 'enemy_hp'):
                value = _bounded_int(metric.get(key), 0, 10 ** 6)
                if value is not None:
                    item[key] = value
        if row.get('decision') == 'battle_transition_frame':
            bounded_metric = _bounded_battle_transition_metric(metric)
            if bounded_metric:
                item['observed_metric'] = bounded_metric
        if row.get('decision') == 'input_silence_owner_snapshot':
            bounded_silence = _bounded_silence_visual_metric(metric)
            if bounded_silence:
                item['observed_metric'] = bounded_silence
        if row.get('decision') in NAV_TARGET_METRIC_DECISIONS:
            bounded_nav = _bounded_nav_target_metric(metric)
            if bounded_nav:
                item['observed_metric'] = bounded_nav
        if row.get('decision') in ('order_start_blocked', 'boss_order_no_start'):
            # docich#6038: keep the per-order gate evidence in the bounded
            # row window so the audit record names the blocker, not only
            # the aggregate counts.
            metric = row.get('observed_metric')
            blocked = metric.get('blocked') if isinstance(metric, dict) else None
            item['blocked'] = [
                {'step': _bounded_text(entry.get('step'), 64),
                 'blocker': _bounded_text(entry.get('blocker'), 48),
                 'status': _bounded_text(entry.get('status'), 24)}
                for entry in (blocked or ())[:8] if isinstance(entry, dict)]
            blocked_count = metric.get('blocked_count') if isinstance(metric, dict) else None
            if type(blocked_count) is int:
                item['blocked_count'] = blocked_count
        out.append(item)
    return out


def _outcomes(rows):
    outcomes = Counter()
    for row in rows:
        if row.get('decision') != 'sortie_outcome':
            continue
        metric = row.get('observed_metric')
        outcome = metric.get('outcome') if isinstance(metric, dict) else None
        if isinstance(outcome, str):
            outcomes[outcome] += 1
    return dict(outcomes)


def _live_march_wave(context):
    """A healthy march launched before this month still explains zero new launches."""
    world = (context or {}).get('world') or {}
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    for row in sorties.values():
        age = row.get('age_ticks') if isinstance(row, dict) else None
        if (isinstance(row, dict)
                and row.get('status') in ('en_route', 'launched_unconfirmed')
                and row.get('purpose') != 'move'
                and row.get('target') not in set(world.get('captured') or ())
                and type(age) is int and age <= 3000):
            return True
    return False


def _boss_held_for_hero_only(rows):
    """The month's boss holds all name a source that lists only the hero.

    Owner 2026-12-12: the hero never sorties alone against a boss (a defeat
    is game over and a restart), so a boss month that stays at zero because
    every source roster held only him is the accepted outcome, not a defect to
    file. One roster naming any other general keeps the month a candidate.
    """
    chart = _progress_chart()
    hero = getattr(chart, 'HERO', None) or 'どうし'
    hero_only = False
    for row in rows:
        if row.get('decision') != 'boss_companion_required':
            continue
        metric = row.get('observed_metric')
        present = metric.get('present') if isinstance(metric, dict) else None
        if not isinstance(present, list):
            continue
        names = {name for name in present if isinstance(name, str)}
        if names - {hero}:
            return False
        if hero in names:
            hero_only = True
    return hero_only


def _boss_pursuit_placed(rows):
    """Measured field-boss wave placement/contact in the closing month."""
    return any(row.get('decision') in (
        'boss_pursuit_on_station', 'boss_pursuit_station_held', 'boss_ambush_contact')
        for row in rows if isinstance(row, dict))


def _ambiguous_boss_departures_unconfirmed(rows, chapter):
    """Boss-targeted picker closes whose departure A may already have landed."""
    from .. import hanjuku_chart as chart
    bosses = set(chart.boss_sites(chapter) or ())

    def boss_targeted(row, metric):
        target = (row.get('target') or row.get('planned_target')
                  or metric.get('target') or metric.get('planned_target'))
        purpose = row.get('purpose') or metric.get('purpose')
        return purpose == 'boss' or target in bosses

    requested = set()
    unresolved = {}
    for row in rows:
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        if row.get('decision') == 'sortie_departure_requested':
            if boss_targeted(row, metric) and isinstance(row.get('chart_step'), str):
                requested.add(row['chart_step'])
            continue
        step = row.get('chart_step')
        decision = row.get('decision')
        if decision in ('order_launched', 'order_failed', 'sortie_departed_observed',
                        'sortie_launch_confirmed', 'sortie_launch_unconfirmed_kept'):
            requested.discard(step)
            if decision in LAUNCH_DECISIONS:
                unresolved.pop(step, None)
            continue
        if decision == 'sortie_cancelled_observed':
            requested.discard(step)
            attempts = unresolved.get(step)
            if boss_targeted(row, metric) and attempts:
                attempts.pop()
                if not attempts:
                    unresolved.pop(step, None)
            continue
        if decision != 'order_launched_unconfirmed':
            continue
        if not boss_targeted(row, metric):
            continue
        if 'departure_input_sent' in metric:
            ambiguous = metric.get('departure_input_sent') is True
        else:
            ambiguous = step in requested
        requested.discard(step)
        unresolved.setdefault(step, []).append(ambiguous)
    return sum(bool(ambiguous) for attempts in unresolved.values() for ambiguous in attempts)


def _no_measured_sortie_source(context):
    """No measured castle can legally launch while keeping a defender.

    The boss-month zero check is a gameplay defect only when a launch was
    actually available.  In the singleton endgame the already-launched wave
    can be the reason every roster has at most one free defender; waiting for
    arrivals or the bounded consolidation recovery is then wave spacing, not
    inaction.  Unknown/missing rosters are not proof either way, so they do
    not activate this downgrade.

    Chapter 9's completed corridor is stricter than the generic roster count:
    only the final road castle can send a march that reaches the moving boss.
    A pair measured farther back is material for the consolidation moves, not
    a legal boss source (#6490).
    """
    world = (context or {}).get('world') or {}
    garrison = world.get('garrison') if isinstance(world.get('garrison'), dict) else {}
    if not garrison:
        return False
    source_scope = None
    chapter = (context or {}).get('chapter')
    chart = _progress_chart()
    if chart is not None and type(chapter) is int:
        road = chart.corridor(chapter) or ()
        if road:
            owned = set(world.get('captured') or ()) - set(world.get('lost') or ())
            home = chart.home_castle(chapter)
            if home:
                owned.add(home)
            if chart.corridor_next(chapter, owned) is None:
                source_scope = {road[-1]}
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    busy = {row.get('general') for row in sorties.values()
            if isinstance(row, dict)
            and row.get('status') in ('en_route', 'launched_unconfirmed')
            and isinstance(row.get('general'), str)}
    scoped_measured = False
    for castle, names in garrison.items():
        if source_scope is not None and castle not in source_scope:
            continue
        if not isinstance(names, (list, tuple)):
            continue
        scoped_measured = True
        free = {name for name in names if isinstance(name, str) and name not in busy}
        if len(free) >= 2:
            return False
    # If the only legal source has never been read, its roster is unknown
    # rather than proven insufficient; keep the incident evidence high.
    if source_scope is not None and not scoped_measured:
        return False
    return True


def _confirmed_singleton_garrison(context):
    """Every general is accounted for and no measured castle has a spare.

    The country status count is the independent total.  When it matches the
    located count, equality rules out an unread cache hiding additional
    generals; singleton rosters are then a resource constraint the bot cannot
    sortie out of while keeping defenders, not a stalled dispatch.  Missing
    or mismatching totals keep the ordinary high-confidence zero audit.
    """
    world = (context or {}).get('world') or {}
    garrison = world.get('garrison') if isinstance(world.get('garrison'), dict) else {}
    staffed = [len(names) for names in garrison.values() if isinstance(names, (list, tuple))]
    country_count = _bounded_int(world.get('country_general_count'), 0, 10 ** 6)
    located_count = _bounded_int(world.get('located_general_count'), 0, 10 ** 6)
    return (bool(staffed) and max(staffed) <= 1
            and type(country_count) is int and type(located_count) is int
            and country_count == located_count)


def _signals(context, counts, confirmed, departures, battle_count):
    out = []
    flow = (context or {}).get('flow') or {}
    world = (context or {}).get('world') or {}
    plan = (context or {}).get('plan') or {}
    orders = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    order_starts = counts.get('order_start_departure')
    if order_starts is None:
        order_starts = counts.get('order_start')
    if order_starts and not departures:
        out.append('order_start_without_launch')
    if counts.get('sortie_launch_unverified') and not departures:
        out.append('launch_confirmation_missing')
    if counts.get('sortie_cancelled_observed'):
        out.append('departure_cancelled')
    if counts.get('post_month_sortie_floor'):
        out.append('monthly_scan_yield')
    if counts.get('post_month_status') or counts.get('post_month_status_close_probe') \
            or counts.get('month_sub_step') or flow.get('post_month_status') or flow.get('month_sub'):
        # owner 2026-11-29 (#5872): 当月内に month_done まで終えている月は
        # 「占有」ではなく「完了後に挟まった」として記録する（事実は残す）。
        out.append('monthly_scan_after_done' if counts.get('month_done')
                   else 'monthly_scan_hold')
    camp = sum(counts.get(name, 0) for name in counts if 'camp' in name or name.startswith('recall'))
    if camp >= 10:
        out.append('camp_recall_loop')
    if battle_count >= 20 or counts.get('battle_draw_hold', 0) >= 10:
        out.append('battle_grind')
    unread = counts.get('unknown_hold_advance', 0) + counts.get('situation_held', 0)
    if unread >= 30 or flow.get('scene_hold') or flow.get('yes_no_unread'):
        out.append('unread_hold')
    if orders:
        if all(status in ('failed', 'done') for status in orders.values()):
            out.append('plan_all_settled')
    else:
        out.append('no_orders')
    if counts.get('chart_adjust_request'):
        out.append('chart_adjust_stale')
    garrison = world.get('garrison') if isinstance(world.get('garrison'), dict) else {}
    staffed = [len(names) for names in garrison.values() if isinstance(names, list)]
    if not staffed or max(staffed) <= 1:
        out.append('no_source')
        country_count = _bounded_int(world.get('country_general_count'), 0, 10 ** 6)
        located_count = _bounded_int(world.get('located_general_count'), 0, 10 ** 6)
        if type(country_count) is int and type(located_count) is int:
            out.append('garrison_stale_possible' if country_count > located_count
                       else 'garrison_confirmed_singletons')
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    if _live_march_wave(context):
        out.append('active_march_wave')
    if any(counts.get(name) for name in (
            'boss_pursuit_on_station', 'boss_pursuit_station_held', 'boss_ambush_contact')):
        out.append('active_boss_wave')
    # Match the world layer's live-march contract: an old arrival/overdue
    # receipt is historical evidence, not a unit that is still on the road.
    if any(
        isinstance(row, dict)
        and row.get('status') in ('en_route', 'launched_unconfirmed')
        and type(row.get('age_ticks')) is int
        and row['age_ticks'] > 3000
        for row in sorties.values()
    ):
        out.append('stuck_march')
    if confirmed is None:
        out.append('ledger_unknown')
    seen, result = set(), []
    for name in out:
        if name in seen:
            continue
        seen.add(name)
        result.append(name)
    result.sort(key=lambda name: SIGNAL_ORDER.index(name) if name in SIGNAL_ORDER else len(SIGNAL_ORDER))
    return result[:8]


def _confidence(observed, context, ledger_ok, chapter_changed, irregular, coverage, duration_s):
    reasons = []
    if not observed.get('started_clean'):
        reasons.append('first_partial_month')
    if chapter_changed:
        reasons.append('chapter_change')
    if irregular:
        reasons.append('month_jump')
    if not ledger_ok:
        reasons.append('ledger_scope_mismatch')
    if float(observed.get('max_gap_s') or 0) > MAX_GAP_SECONDS:
        reasons.append('observation_gap')
    if duration_s < MIN_MONTH_SECONDS:
        reasons.append('short_month')
    if int(observed.get('observations') or 0) < MIN_OBSERVATIONS:
        reasons.append('few_observations')
    if coverage < 0.9:
        reasons.append('decision_log_coverage')
    if context is None:
        reasons.append('context_missing')
    soft = {'observation_gap', 'decision_log_coverage'}
    if not reasons:
        return 'high', reasons
    if len(reasons) == 1 and reasons[0] in soft:
        return 'medium', reasons
    return 'low', reasons


def _month_summary(observed, close_at):
    first_at = float(observed.get('first_at') or close_at)
    last_at = float(observed.get('last_at') or close_at)
    first_tick = observed.get('first_tick')
    last_tick = observed.get('last_tick')
    return {
        'chapter': observed.get('chapter'),
        'month': observed.get('month'),
        'first_at': first_at,
        'last_at': last_at,
        'closed_at': float(close_at),
        'duration_s': max(0.0, last_at - first_at),
        'first_tick': first_tick,
        'last_tick': last_tick,
        'duration_ticks': (last_tick - first_tick
                           if type(first_tick) is int and type(last_tick) is int
                           and last_tick >= first_tick else None),
        'observations': int(observed.get('observations') or 0),
        'max_gap_s': float(observed.get('max_gap_s') or 0.0),
        'started_clean': bool(observed.get('started_clean')),
    }


def _closed_month_summary(state, live_month):
    """The just-closed month's summary when it is the live month's predecessor.

    Incidents detected at the month-start scan (camp neglect, merchant
    leftovers) file in the first observations of the newborn month, so their
    ``month_summary`` degenerates to one observation and zero seconds even
    though the audit watched the whole closing month.  The close record keeps
    that month's measurements; expose them only when the closed month is the
    live month's direct predecessor, so a stale close never attaches.
    """
    close = state.get('last_close') if isinstance(state.get('last_close'), dict) else None
    summary = close.get('summary') if isinstance(close, dict) else None
    if not isinstance(summary, dict):
        return None
    if _next_month(summary.get('month')) != live_month:
        return None
    return dict(summary)


def _primary_signal(signals):
    for name, members in PRIMARY_SIGNALS:
        if any(signal in members for signal in signals):
            return name
    return 'unknown'


def _incident_id(identity, chapter, month):
    raw = f"{identity.get('runtime_id')}|{identity.get('generation')}|{chapter}|{month}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]


def _fingerprint(chapter, kind, signals):
    raw = f"{chapter}|{kind}|{'+'.join(signals)}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def _month_key(record):
    """The exact game-month instance used for cross-issue duplicate suppression."""
    if not isinstance(record, dict):
        return None
    summary = record.get('month_summary')
    summary = summary if isinstance(summary, dict) else {}
    fingerprint = record.get('fingerprint')
    month = record.get('month') or summary.get('month')
    first_tick = summary.get('first_tick')
    if (not isinstance(fingerprint, str) or not fingerprint
            or not isinstance(month, str) or not month
            or type(first_tick) is not int):
        return None
    return (fingerprint, month, first_tick)


def _month_key_marker(key):
    if key is None:
        return None
    fingerprint, month, first_tick = key
    if not re.fullmatch(r'[0-9a-f]{8,64}', fingerprint):
        return None
    if not re.fullmatch(r'[0-9]+-[0-9]+', month):
        return None
    return f'<!-- hanjuku-month-audit key={fingerprint}/{month}/{first_tick} -->'


def _issue_markers(record):
    lines = [
        f"<!-- hanjuku-month-audit fingerprint={record.get('fingerprint')} -->",
        f"<!-- hanjuku-month-audit occurrence={record.get('incident_id')} -->",
    ]
    marker = _month_key_marker(_month_key(record))
    if marker:
        lines.append(marker)
    return lines


def _body_has_month_key(body, key):
    """True when an issue body records this exact fingerprint/month/first_tick.

    New bodies carry a compact marker. Bodies filed before that marker existed
    still embed the incident JSON, so fall back to the bounded month_summary
    fields instead of treating every same-fingerprint issue as a duplicate.
    """
    if not isinstance(body, str) or key is None:
        return False
    marker = _month_key_marker(key)
    if marker and marker in body:
        return True
    fingerprint, month, first_tick = key
    if f'hanjuku-month-audit fingerprint={fingerprint}' not in body:
        return False
    match = re.search(r'"month_summary"\s*:\s*\{(.*?)\n\s*\}', body, re.S)
    if match is None:
        return False
    summary = match.group(1)
    tick_match = re.search(r'"first_tick"\s*:\s*(-?[0-9]+)', summary)
    month_match = re.search(r'"month"\s*:\s*"((?:\\.|[^"\\])*)"', summary)
    if tick_match is None or month_match is None:
        return False
    try:
        body_month = json.loads(f'"{month_match.group(1)}"')
    except ValueError:
        return False
    return body_month == month and int(tick_match.group(1)) == first_tick


def _find_month_key_issue(issues, key):
    for issue in issues:
        if _body_has_month_key(issue.get('body'), key):
            return issue
    return None


def _shrink(record):
    """Drop the largest optional evidence until the record fits the bound."""
    while len(json.dumps(record, ensure_ascii=False).encode('utf-8')) > MAX_RECORD_BYTES:
        node = None
        path = None
        for candidate in (('decisions', 'before'), ('after', 'rows'),
                          ('plan', 'chart_plan', 'orders'), ('world', 'sortie_history'),
                          ('world', 'garrison')):
            node = record
            for key in candidate:
                node = node.get(key) if isinstance(node, dict) else None
            if isinstance(node, (list, dict)) and node:
                path = candidate
                break
        if path is None:
            raise AuditError('incident_exceeds_record_bound')
        node = record
        for key in path[:-1]:
            node = node[key]
        current = node[path[-1]]
        if isinstance(current, list):
            node[path[-1]] = current[:len(current) // 2]
        else:
            node[path[-1]] = dict(list(current.items())[:len(current) // 2])
        record['truncated'] = True
    return record


def _build_incident(runtime, observed, context, rows, close_at, identity, *, kind, confirmed,
                    departures, launch_events, coverage, confidence, reasons,
                    chapter_changed, irregular, boss_month=None):
    counts = _decision_counts(rows)
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    signals = _signals(context, counts, confirmed, departures, battle_count)
    if kind in ('boss_month_zero_sortie', 'boss_month_zero_unverified'):
        signals = ['boss_month_zero_sortie'] + [name for name in signals
                                               if name != 'boss_month_zero_sortie']
    move_launches = sum(1 for row in rows if row.get('decision') == 'order_launched'
                        and row.get('purpose') == 'move')
    record = {
        'schema': SCHEMA,
        'event': {'zero_sortie': 'month_zero_sortie',
                  'zero_unverified': 'month_zero_unverified',
                  'boss_month_zero_sortie': 'month_boss_zero_sortie',
                  'boss_month_zero_unverified': 'month_boss_zero_unverified',
                  'unconfirmed_launches': 'month_unconfirmed_launches'}.get(
                      kind, 'month_unconfirmed_launches'),
        'kind': kind,
        'confidence': confidence,
        'confidence_reasons': reasons,
        'chapter': observed.get('chapter'),
        'month': observed.get('month'),
        'month_summary': _month_summary(observed, close_at),
        'sorties': {
            'confirmed': confirmed,
            'departures': departures,
            'launch_events': launch_events,
            'order_start': counts.get('order_start', 0),
            'order_start_departure': counts.get('order_start_departure',
                                                 counts.get('order_start', 0)),
            'order_start_roster_probe': counts.get('order_start_roster_probe', 0),
            'order_launched': counts.get('order_launched', 0),
            'sortie_launch_confirmed': counts.get('sortie_launch_confirmed', 0),
            'sortie_launch_unverified': counts.get('sortie_launch_unverified', 0),
            'sortie_launch_failed': counts.get('sortie_launch_failed', 0),
            'sortie_departure_requested': counts.get('sortie_departure_requested', 0),
            'sortie_cancelled_observed': counts.get('sortie_cancelled_observed', 0),
            'sortie_outcomes': _outcomes(rows),
            'moves': move_launches,
            'house_dispatches': counts.get('goal_dispatch', 0),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'boss_month': boss_month or {},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': round(coverage, 3),
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': observed.get('bot_version'),
            'identity': identity,
        },
        'context_missing': context is None,
        'chapter_changed': bool(chapter_changed),
        'irregular_month': bool(irregular),
        'created_at': float(close_at),
    }
    record['incident_id'] = _incident_id(identity, observed.get('chapter'), observed.get('month'))
    primary = _primary_signal(signals)
    record['signature'] = primary
    record['fingerprint'] = _fingerprint(observed.get('chapter'), kind, [primary])
    record['auto_file'] = (kind in ('zero_sortie', 'boss_month_zero_sortie')
                            and confidence == 'high')
    return _shrink(record)


def _after_summary(rows, close_at, window_end):
    departures, events = _departures(rows)
    first = min((row.get('at') for row in rows
                 if row.get('decision') in LAUNCH_DECISIONS
                 and type(row.get('at')) in (int, float)), default=None)
    return {
        'window_start_at': float(close_at),
        'window_end_at': float(window_end),
        'complete': float(window_end) >= float(close_at) + AFTER_WINDOW_SECONDS,
        'decisions': len(rows),
        'counts': _decision_counts(rows),
        'departures': departures,
        'launch_events': events,
        'recovered': departures > 0,
        'first_launch_seconds': (round(float(first) - float(close_at), 1)
                                 if first is not None else None),
        'outcomes': _outcomes(rows),
        'rows': _decision_rows(rows, 20),
    }


def _card_miss_confidence(card, battle):
    """Evidence-aware confidence for a carried-card-miss incident.

    `high` is reserved for rows whose self-contained battle evidence both is
    complete enough to audit and independently shows that use was needed: the
    fight was lost, the damage gate had allowed this card, and a measured
    critical/behind survival state existed.  Rows that merely prove a leftover
    card are detection-limit or design signals, not high-confidence defects.
    """
    missing = []
    if battle.get('outcome') not in ('win', 'loss', 'in_progress', 'unclassified'):
        missing.append('outcome')
    if type(battle.get('ally_hp_at_end')) is not int or type(battle.get('enemy_hp_at_end')) is not int:
        missing.append('end_hp')
    if type(battle.get('card_opened')) is not bool:
        missing.append('card_opened')
    elif (battle.get('card_opened')
          and (type(battle.get('ally_hp_at_open')) is not int
               or type(battle.get('enemy_hp_at_open')) is not int)):
        missing.append('open_hp')
    if type(battle.get('enemy_summon_observed')) is not bool:
        missing.append('enemy_summon_observed')
    critical = battle.get('critical_survival') if isinstance(battle.get('critical_survival'), dict) else {}
    if any(type(critical.get(key)) is not bool
           for key in ('needed', 'enemy_summon', 'boss', 'behind')):
        missing.append('critical_survival')
    carried = battle.get('carried_cards') if isinstance(battle.get('carried_cards'), list) else []
    carried_row = next((row for row in carried
                        if isinstance(row, dict) and row.get('card') == card), None)
    if not (carried_row and carried_row.get('provenance')):
        missing.append('carried_card_provenance')
    elif not any(source not in ('planned_cards', 'order_plan')
                 for source in carried_row.get('provenance')):
        missing.append('carried_card_actual_provenance')
    gate = battle.get('damage_gate') if isinstance(battle.get('damage_gate'), dict) else {}
    if type(gate.get('allowed')) is not bool or not gate.get('role'):
        missing.append('damage_gate')
    history = battle.get('card_flow_history')
    if not isinstance(history, list) or (battle.get('card_opened') is True and not history):
        missing.append('card_flow_history')
    if missing:
        return 'low', ['missing_evidence:' + ','.join(missing)]

    outcome = battle.get('outcome')
    allowed = gate.get('allowed') is True
    need = bool(critical.get('needed_observed') or critical.get('needed')
                or critical.get('behind'))
    if outcome != 'loss':
        return 'medium', ['evidence_complete_but_outcome_not_loss']
    if not allowed:
        return 'medium', ['evidence_complete_but_damage_gate_not_allowed']
    if not need:
        return 'medium', ['evidence_complete_but_survival_need_unproven']
    if any(isinstance(row, dict) and row.get('event') == 'use_unclassified'
           and row.get('card') == card for row in history):
        # docich#6366: ``use_unclassified`` means the card row was selected and
        # the announce could not be calibrated. That is uncertain consumption
        # evidence, not proof the card was never given a chance; keep the
        # occurrence for triage but do not auto-file it as a definite miss.
        return 'medium', ['card_use_unclassified']
    return 'high', ['loss_with_allowed_card_and_survival_need']


def _track_card_miss(runtime, state, after, records, now, on_sealed):
    """Seal a card_miss incident when a carried card was left unused.

    The bot emits one `battle_boss_card_missed` decision per battle when it
    attacks in an enemy summon-beast/boss battle while a carried 切り札 was
    planned but never opened.  Filing goes through the same gh/scan path as
    every other audit incident.
    """
    if not isinstance(records, (list, tuple)):
        return False
    mem = after.get('policy') if isinstance(after, dict) else None
    mem = mem if isinstance(mem, dict) else {}
    identity = _identity(after, mem)
    seen = state.get('card_miss_ids')
    seen = seen if isinstance(seen, list) else []
    sealed = False
    for row in records:
        if not isinstance(row, dict) or row.get('decision') != 'battle_boss_card_missed':
            continue
        card = row.get('card')
        if not isinstance(card, str) or not card:
            continue
        at = row.get('at') if type(row.get('at')) in (int, float) else now
        raw = '|'.join(str(part) for part in (
            identity.get('runtime_id'), mem.get('chapter'), int(float(at)), card))
        incident_id = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
        if incident_id in seen:
            continue
        seen.append(incident_id)
        state['card_miss_ids'] = seen[-20:]
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        battle = {
            'ally': _bounded_text(row.get('ally'), 48),
            'enemy': _bounded_text(row.get('enemy'), 48),
            'castle': _bounded_text(row.get('castle'), 48),
            'side': _bounded_text(row.get('side'), 16),
            'at': float(at),
            'reason': _bounded_text(row.get('reason'), 120),
            'screen': _bounded_text(row.get('screen_kind') or metric.get('screen')
                                    or metric.get('screen_kind'), 32),
            'screen_text': _bounded_text(metric.get('text') or metric.get('screen_text'), 96),
            'cards_left': _names(metric.get('cards_left'), limit=8),
            'scrolls': _bounded_int(metric.get('scrolls'), 0, 10),
            'rearms': _bounded_int(metric.get('rearms'), 0, 10),
            'summon_card_scroll_out': (metric.get('summon_card_scroll_out')
                                       if type(metric.get('summon_card_scroll_out')) is bool
                                       else None),
            'summon_card_exhausted_tick': _bounded_int(
                metric.get('summon_card_exhausted_tick'), 0, 10 ** 9),
            'card_flow': _bounded_card_flow(metric.get('card_flow')),
            'outcome': _bounded_text(metric.get('outcome'), 24),
            'ally_hp_at_open': _bounded_int(metric.get('ally_hp_at_open'), 0, 10 ** 6),
            'enemy_hp_at_open': _bounded_int(metric.get('enemy_hp_at_open'), 0, 10 ** 6),
            'ally_hp_at_end': _bounded_int(metric.get('ally_hp_at_end'), 0, 10 ** 6),
            'enemy_hp_at_end': _bounded_int(metric.get('enemy_hp_at_end'), 0, 10 ** 6),
            'start_ally_hp': _bounded_int(metric.get('start_ally_hp'), 0, 10 ** 6),
            'start_enemy_hp': _bounded_int(metric.get('start_enemy_hp'), 0, 10 ** 6),
            'card_opened': _bounded_bool(metric.get('card_opened')),
            'any_card_opened': _bounded_bool(metric.get('any_card_opened')),
            'card_open_card': _bounded_text(metric.get('card_open_card'), 48),
            'card_open_stage': _bounded_text(metric.get('card_open_stage'), 24),
            'card_open_source': _bounded_text(metric.get('card_open_source'), 48),
            'critical_survival': _bounded_critical_survival(metric.get('critical_survival')),
            'carried_cards': _bounded_carried_cards(metric.get('carried_cards')),
            'damage_gate': _bounded_card_gate(metric.get('damage_gate')),
            'card_flow_opens': _bounded_flow_events(metric.get('card_flow_opens'), limit=8),
            'card_flow_history': _bounded_flow_events(metric.get('card_flow_history')),
            'cursor': _bounded_int(metric.get('cursor'), 0, 224),
            'empty_egg': metric.get('empty_egg') if type(metric.get('empty_egg')) is bool else None,
            'summon_egg_unavailable': (metric.get('summon_egg_unavailable')
                                       if type(metric.get('summon_egg_unavailable')) is bool
                                       else None),
            'enemy_summon_observed': (metric.get('enemy_summon_observed')
                                      if type(metric.get('enemy_summon_observed')) is bool
                                      else None),
        }
        confidence, confidence_reasons = _card_miss_confidence(card, battle)
        record = {
            'schema': SCHEMA,
            'kind': 'card_miss',
            'confidence': confidence,
            'confidence_reasons': confidence_reasons,
            'chapter': mem.get('chapter'),
            'month': mem.get('month'),
            'card': card,
            'battle_event': battle,
            'month_summary': {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                              'observations': (state.get('observed') or {}).get('observations'),
                              'duration_s': None, 'max_gap_s': None},
            'evidence': {'runtime_dir': str(Path(runtime).name),
                         'decisions': 'hanjuku_decisions.jsonl',
                         'bot_version': (after.get('bot_version') or mem.get('bot_version')),
                         'identity': identity},
            'created_at': float(at),
        }
        record['incident_id'] = incident_id
        record['signature'] = 'card_miss'
        record['fingerprint'] = _fingerprint(mem.get('chapter'), 'card_miss',
                                             [card, str(row.get('castle') or '')])
        record['auto_file'] = confidence == 'high'
        _append_incident(runtime, record, on_sealed)
        sealed = True
    return sealed


def _boss_battle_context(record, mem):
    """A battle_card record belongs to a boss battle.

    The bot's HP1 resource hold deliberately leaves boss battles alone, so an
    audit alarm must not fire for a boss card opened at HP1. Match the same
    evidence as ``judgment.battle._boss_battle``: chapter boss names, reference
    boss generals/monsters, a boss castle, and a measured boss entry. The
    battle_card row names the enemy; the current policy battle supplies the
    castle/entry context only when it is the same enemy.
    """
    from .. import hanjuku_chart as chart, hanjuku_reference as reference
    enemy = record.get('enemy')
    if isinstance(enemy, str) and enemy and (enemy in chart.BOSSES.values()
                                             or reference.is_boss_target(enemy)):
        return True
    battle = mem.get('battle') if isinstance(mem, dict) else None
    battle = battle if isinstance(battle, dict) else {}
    same = not battle.get('enemy') or battle.get('enemy') == enemy
    if same and battle.get('entry_evidence') == 'measured_boss_entry':
        return True
    castle = record.get('castle')
    if (not isinstance(castle, str) or not castle) and same:
        castle = battle.get('castle')
    return bool(isinstance(castle, str) and castle and chart.is_boss_castle(castle))


def _card_at_hp1_event(record, mem):
    """A trump card opened while a non-boss enemy general sits at HP1, or None.

    Owner 2026-11-25: ボス戦以外では、相手のHPが1なら切り札や奥の手や卵を
    使わない. This alarm exists so a regression of that rule is visible even
    when the battle is won. `battle_card` is the earliest durable record that
    the flow planned a card; a selection/use receipt would come later and may
    never calibrate.
    """
    if not isinstance(record, dict) or record.get('decision') != 'battle_card':
        return None
    if _hp_value(record.get('enemy_hp')) != 1:
        return None
    card = record.get('card')
    if not isinstance(card, str) or not card:
        return None
    mem = mem if isinstance(mem, dict) else {}
    if _boss_battle_context(record, mem):
        return None
    battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    same = not battle.get('enemy') or battle.get('enemy') == record.get('enemy')
    context = battle if same else {}
    metric = record.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    damage = metric.get('card_damage_gate')
    damage = damage if isinstance(damage, dict) else {}
    ally_hp = record.get('ally_hp')
    if ally_hp is None:
        ally_hp = context.get('ally_hp')
    at = record.get('at') if type(record.get('at')) in (int, float) else None
    return {
        'card': card,
        'at': at,
        'battle': {
            'ally': _bounded_text(context.get('ally'), 48),
            'enemy': _bounded_text(record.get('enemy') or context.get('enemy'), 48),
            'castle': _bounded_text(record.get('castle') or context.get('castle'), 48),
            'side': _bounded_text(record.get('side') or context.get('side'), 16),
            'at': at,
            'ally_hp': _bounded_int(ally_hp, 0, 10 ** 6),
            'enemy_hp': 1,
            'enemy_soldiers': _bounded_int(context.get('enemy_soldiers'), 0, 6),
            'reason': _bounded_text(record.get('reason'), 200),
            'resulting_event': _bounded_text(record.get('resulting_event'), 64),
            'stage': _bounded_text(metric.get('stage'), 32),
            'screen': _bounded_text(record.get('screen_kind'), 32),
            'damage_role': _bounded_text(damage.get('role'), 64),
        },
    }


def _track_card_at_hp1(runtime, state, after, records, now, on_sealed):
    """Seal an incident when a card is opened at non-boss enemy HP1.

    The v1506 resource hold makes this path unreachable by design. Filing the
    earliest `battle_card` record is the regression alarm: waiting for a
    calibrated use receipt would hide attempts that never announce.
    """
    if not isinstance(records, (list, tuple)):
        return False
    mem = after.get('policy') if isinstance(after, dict) else None
    mem = mem if isinstance(mem, dict) else {}
    identity = _identity(after, mem)
    seen = state.get('card_hp1_ids')
    seen = seen if isinstance(seen, list) else []
    sealed = False
    for row in records:
        event = _card_at_hp1_event(row, mem)
        if event is None:
            continue
        card = event['card']
        battle = event['battle']
        at = event['at'] if event['at'] is not None else now
        raw = '|'.join(str(part) for part in (
            identity.get('runtime_id'), mem.get('chapter'), int(float(at)), card,
            battle.get('enemy') or '', row.get('decision_id') or ''))
        incident_id = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
        if incident_id in seen:
            continue
        seen.append(incident_id)
        state['card_hp1_ids'] = seen[-20:]
        record = {
            'schema': SCHEMA,
            'kind': 'battle_card_at_hp1',
            'confidence': 'high',
            'confidence_reasons': ['card_opened_at_non_boss_enemy_hp1'],
            'chapter': mem.get('chapter'),
            'month': mem.get('month'),
            'card': card,
            'battle_event': battle,
            'month_summary': {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                              'observations': (state.get('observed') or {}).get('observations'),
                              'duration_s': None, 'max_gap_s': None},
            'evidence': {'runtime_dir': str(Path(runtime).name),
                         'decisions': 'hanjuku_decisions.jsonl',
                         'bot_version': (after.get('bot_version') or mem.get('bot_version')),
                         'identity': identity},
            'created_at': float(at),
        }
        record['incident_id'] = incident_id
        record['signature'] = 'battle_card_at_hp1'
        record['fingerprint'] = _fingerprint(
            mem.get('chapter'), 'battle_card_at_hp1',
            [card, battle.get('enemy') or battle.get('castle') or ''])
        record['auto_file'] = True
        _append_incident(runtime, record, on_sealed)
        sealed = True
    return sealed


def _append_incident(runtime, record, on_sealed=None):
    from ..hanjuku_run import append_log
    append_log(Path(runtime), LOG_NAME, record)
    if callable(on_sealed):
        on_sealed(record)


def record_incident(runtime, record, on_sealed=None):
    """Append one already-sealed incident (fault_issue reuses this pipeline).

    The monthly audit owns the incident log format, the gh dedupe and the
    secret scan; a non-monthly producer must not write a second log.
    """
    _append_incident(runtime, record, on_sealed)
    return record


PROGRESS_STALL_ALERT_SECONDS = 1800
PROGRESS_STALL_COOLDOWN_SECONDS = 3600
PROGRESS_STALL_MAX_SAMPLE_GAP = 300
PROGRESS_STALL_STATE = 'hanjuku_progress_stall.json'
PROGRESS_STALL_STATE_LIMIT = 64 * 1024
PROGRESS_STALL_CASTLE_LIMIT = 96
PROGRESS_STALL_ORDER_LIMIT = 96
# A launch attempt walks source castle, cards and target picker before the
# departure commit. Keep it distinct from the march itself: 800 observations
# (~12 minutes at the measured g1635 ch12 cadence) covers the long preparation
# path without making a vanished attempt unbounded. Attack-enabling transfers
# use the same bounded grace once the 30-minute alarm becomes due; the grace
# starts once per no-progress window rather than restarting with each transfer.
PROGRESS_LAUNCH_PREP_MAX_AGE_TICKS = 800
PROGRESS_MOVE_PREP_GRACE_TICKS = PROGRESS_LAUNCH_PREP_MAX_AGE_TICKS
# The boss entry is the next bounded stage of the same forward work as the
# march: the wave is inside the boss fight and only its outcome can move the
# chapter. Keep the same preparation-length bound after arrival; a seed/panel
# that never resolves remains visible to the battle and boss-entry audits.
PROGRESS_BOSS_ENTRY_GRACE_TICKS = PROGRESS_LAUNCH_PREP_MAX_AGE_TICKS
# A field boss wave is forward work while its pursuit is being remeasured or
# re-aimed.  900 ticks (~15 minutes at the measured cadence) covers the
# pursuit cooldown plus menu contention; a wave whose probe no longer runs
# becomes visible to this watchdog again instead of hiding behind the mere
# existence of old boss_wave_generals entries.
PROGRESS_BOSS_PURSUIT_FRESH_TICKS = 900
PROGRESS_STALL_RECEIPT = 'hanjuku_resume.json'
# Same shape as naming.RUNTIME_ID_PATTERN; the audit validates it itself so a
# receipt cannot name a directory outside the runtimes root.
_PROGRESS_RUNTIME_ID = re.compile(r'^g([1-9][0-9]*)-([a-f0-9]{6,32})$')
_PROGRESS_CARRY_KEYS = (
    'accum', 'cleared_max', 'chapters', 'reported_at', 'last_progress', 'key',
    'started_month')


def _progress_key(mem):
    """Diagnostic tuple for the incident; never a progress decision.

    The old reset key [chapter, len(captured), chart_step] is kept only so the
    incident can show what was on screen; a captured count that moves because
    a castle was lost and retaken, or an A->B->A chart/order step, is not
    progress (#5885 follow-up).
    """
    if not isinstance(mem, dict):
        return None
    chapter = mem.get('chapter')
    if type(chapter) is not int:
        return None
    captured = mem.get('captured')
    count = len(captured) if isinstance(captured, (list, tuple, set)) else None
    battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    plan = mem.get('plan') if isinstance(mem.get('plan'), dict) else {}
    step = battle.get('step') if battle else plan.get('active')
    return [chapter, count, step if isinstance(step, str) else None]


def _progress_state_path(runtime):
    return Path(runtime) / PROGRESS_STALL_STATE


def _read_progress_record(path):
    """Bounded regular-file JSON object; None when absent, unsafe or broken."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > PROGRESS_STALL_STATE_LIMIT:
            return None
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path, payload):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding='utf-8')
    tmp.replace(path)


def _progress_chart():
    """The data-layer chart module, or None when unavailable."""
    try:
        from .. import hanjuku_chart
    except Exception:  # noqa: BLE001 - progress reporting must not stop the audit
        return None
    return hanjuku_chart


def _progress_cleared(mem):
    """The durable cleared count; None when the progress record is unusable."""
    try:
        from ..hanjuku_progress import policy_cleared
        return policy_cleared(mem)
    except Exception:  # noqa: BLE001 - cleared evidence is optional, others continue
        return None


def _progress_speedrun(chart, chapter):
    try:
        return bool(chart.speedrun_enabled(chapter))
    except Exception:  # noqa: BLE001
        return False


def _progress_launched_steps(chart, mem, chapter):
    """Chart step IDs that are both in force and marked launched."""
    plan = mem.get('plan') if isinstance(mem.get('plan'), dict) else {}
    launched = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    try:
        orders = chart.orders(chapter)
    except Exception:  # noqa: BLE001
        return ()
    steps = []
    for order in orders or ():
        step = order.get('step') if isinstance(order, dict) else None
        if isinstance(step, str) and step and launched.get(step) == 'launched':
            steps.append(step)
    return steps


def _progress_advance(state, mem, chapter):
    """Record observed progress in ``state``; return its kind or None.

    Only a larger chapter, a newly cleared chapter, a castle name never held
    in this chapter, a chart order that just became launched, a new
    attack-side battle win, or a measured chapter-end transition milestone
    counts. A road win by a unique marching attack / retake sortie is
    attack-side evidence even when the entry message did not establish the
    battle location. Attack wins are forward evidence: a castle siege can
    need several defender defeats before the capture itself. Boss defeat,
    the measured chapter-end save and the completed starter-party departure
    are likewise one-shot end-of-chapter outcomes: the concert/starter
    sequence can take many minutes before the next chapter number is
    measured, but it is not stalled play. Counts, losses, defensive wins,
    the chart step visited and the home castle are not progress by
    themselves.
    """
    kind = None
    cleared = _progress_cleared(mem)
    known = state.get('cleared_max')
    if type(known) is not int or known < 0:
        known = None
    if known is None:
        # Unknown is not zero: keep None until the first readable count, then
        # baseline it only, so a chapter reached before evidence became
        # readable is not "progress".
        state['cleared_max'] = (cleared if type(cleared) is int and cleared >= 0
                                else None)
    elif type(cleared) is int and cleared > known:
        # A save load that rewinds chapters never lowers the maximum.
        state['cleared_max'] = cleared
        kind = 'cleared'
    chapter_max = state.get('chapter_max')
    if type(chapter_max) is not int or chapter_max < 0:
        chapter_max = None
    if chapter_max is None:
        state['chapter_max'] = chapter
    elif chapter > chapter_max:
        # A larger chapter is forward progress even without chapter_evidence.
        # A cleared increase above wins when both happen together.
        state['chapter_max'] = chapter
        if kind is None:
            kind = 'chapter'
    chapters = state.get('chapters')
    if not isinstance(chapters, dict):
        chapters = {}
        state['chapters'] = chapters
    row = chapters.get(str(chapter))
    first_seen = not isinstance(row, dict)
    if first_seen:
        # The first look at a chapter baselines what is already held; it is
        # not evidence that the run moved forward during this audit.
        row = {'castles': [], 'orders': []}
        chapters[str(chapter)] = row
    save = mem.get('chapter_end_save')
    transition_milestones = (
        ('boss_defeated', mem.get('boss_defeated') == chapter),
        ('chapter_end_save', isinstance(save, dict) and save.get('chapter') == chapter),
        ('chapter_transition', mem.get('chapter_transition_pending') is True),
    )
    for milestone, present in transition_milestones:
        if not present:
            continue
        seen_key = f'{milestone}_progress'
        if row.get(seen_key) is True:
            continue
        row[seen_key] = True
        # Unlike the initial castle/order inventory these markers exist only
        # while the current chapter is ending. Even when the audit first sees
        # the chapter in that state, the marker is fresh transition evidence
        # and must not be treated as pre-existing inventory.
        kind = kind or milestone
    castles = row.get('castles') if isinstance(row.get('castles'), list) else []
    row['castles'] = castles
    chart = _progress_chart()
    home = None
    if chart is not None:
        try:
            home = chart.home_castle(chapter)
        except Exception:  # noqa: BLE001
            home = None
    if (isinstance(home, str) and home and home not in castles
            and len(castles) < PROGRESS_STALL_CASTLE_LIMIT):
        # The home castle starts owned and normally never appears in captured;
        # always keeping it means losing and retaking it is not a new name.
        castles.append(home)
    captured = mem.get('captured')
    for name in (captured if isinstance(captured, (list, tuple, set)) else ()):
        if not isinstance(name, str) or not name or name in castles:
            continue
        if len(castles) >= PROGRESS_STALL_CASTLE_LIMIT:
            break
        castles.append(name)
        if not first_seen:
            kind = kind or 'castle'
    orders = row.get('orders') if isinstance(row.get('orders'), list) else []
    row['orders'] = orders
    if chart is not None and _progress_speedrun(chart, chapter):
        for step in _progress_launched_steps(chart, mem, chapter):
            if step in orders:
                continue
            if len(orders) >= PROGRESS_STALL_ORDER_LIMIT:
                break
            orders.append(step)
            if not first_seen:
                kind = kind or 'chart_step'
    boss_seen = mem.get('boss_hp_seen') if isinstance(mem.get('boss_hp_seen'), dict) else {}
    monster = boss_seen.get('monster')
    boss_hp = boss_seen.get('hp')
    if isinstance(monster, str) and monster and type(boss_hp) is int and boss_hp > 0:
        # Boss HP is direct forward evidence in the endgame: a wave can hurt
        # the boss through a summon-only fight whose seed never becomes the
        # ordinary two-general battle record, so no attack_win/castle row may
        # exist.  Track each monster separately; the first readable value is a
        # baseline and only a measured decrease counts.
        minima = row.get('boss_hp_min')
        if not isinstance(minima, dict):
            minima = {}
            row['boss_hp_min'] = minima
        known_hp = minima.get(monster)
        if type(known_hp) is not int or known_hp <= 0:
            if len(minima) < 16:
                minima[monster] = boss_hp
        elif boss_hp < known_hp:
            minima[monster] = boss_hp
            kind = kind or 'boss_hp'
    stats = mem.get('stats') if isinstance(mem.get('stats'), dict) else {}
    attack_wins = stats.get('attack_wins')
    attack_wins = attack_wins if type(attack_wins) is int and attack_wins >= 0 else 0
    known_attack_wins = state.get('attack_wins_max')
    if type(known_attack_wins) is not int or known_attack_wins < 0:
        # A missing counter is zero in the post-v1820 ledger. Baseline it here
        # so hotloaded/resumed memory cannot mistake old wins for new evidence.
        state['attack_wins_max'] = attack_wins
    elif attack_wins > known_attack_wins:
        state['attack_wins_max'] = attack_wins
        kind = kind or 'attack_win'
    return kind


def _progress_live_boss_pursuit(mem, now):
    """Fresh boss-pursuit work that suppresses a progress-stall incident.

    Boss waves can legitimately spend tens of minutes on the field before the
    moving boss reaches them.  That wait is not automatically idle: the
    pursuit probes must keep remeasuring and re-aiming the wave.  Count only
    evidence of that active work.  A stale wave, a suspended pursuit route,
    or a silent probe still allows the ordinary 30-minute stall incident.
    """
    wave = owned_value(mem, 'boss_wave_generals') if isinstance(mem, dict) else None
    if not isinstance(wave, dict) or not wave or type(now) is not int:
        return None
    flow_state = _flow(mem)
    suspended = flow_state.get('boss_pursuit_suspended')
    if type(suspended) is int and now < suspended:
        return None
    probe = flow_state.get('boss_pursuit')
    started = flow_state.get('boss_pursuit_start_tick')
    if (isinstance(probe, dict) and type(started) is int
            and 0 <= now - started < PROGRESS_BOSS_PURSUIT_FRESH_TICKS):
        return {'step': probe.get('step'), 'age_ticks': now - started,
                'limit_ticks': PROGRESS_BOSS_PURSUIT_FRESH_TICKS,
                'purpose': 'attack', 'evidence': 'boss_pursuit_probe'}
    newest = None
    for general, entry in wave.items():
        if not isinstance(entry, dict):
            continue
        tick = entry.get('pursuit_tick')
        if type(tick) is not int:
            continue
        age = now - tick
        if age < 0 or age >= PROGRESS_BOSS_PURSUIT_FRESH_TICKS:
            continue
        if newest is None or tick > newest[0]:
            newest = (tick, age, general, entry)
    if newest is None:
        return None
    tick, age, general, entry = newest
    return {'step': entry.get('step'), 'age_ticks': age,
            'limit_ticks': PROGRESS_BOSS_PURSUIT_FRESH_TICKS,
            'purpose': 'attack', 'evidence': 'boss_pursuit',
            'general': general}


def _progress_live_attack_sortie(mem, state=None, move_grace=False):
    """Return live forward sortie work suppressing a progress alert.

    A progress incident exists to find waves that are not moving. An attack or
    retake already on the map is the opposite: the game is resolving exactly
    the chart step the month is waiting for. Their outcome is already bounded
    by the sortie/march watchdogs, so the progress incident must wait for that
    outcome instead of firing while the only correct action is to let the wave
    continue.

    The same boundary is needed before the world-map row exists. The
    source/cards/target walk is also real forward work: g1635 ch12 re-armed
    the retake, spent the next minutes in the measured card/target path, and
    the 30-minute alarm fired in the middle of that preparation. Preparation
    is therefore evidence only while it is fresh; once the bounded preparation
    window expires, the normal stall incident is allowed to fire.

    A measured boss entry is the same chain after the march: the fight can
    still produce boss-HP, attack-win, or chapter-end evidence, and its own
    bounded audits watch failures.  Defer only inside a fresh entry window.
    A field boss wave likewise defers only while its pursuit probe or re-aim
    receipt is fresh; the wave record alone is not enough.

    A transfer into an owned castle is still not progress by itself. Chapter
    charts can nevertheless front-load several bounded transfers that stage
    generals for the next attack rows (docich#6850: seven アルマムーン→タタール
    transfers immediately preceded the トリフェ/クラボニア/ジャンセニア waves).
    When the 30-minute alarm becomes due in the middle of such a transfer, the
    audit gets one bounded grace window. The window starts only at the alarm
    boundary and is not reset by each transfer, so an endless shuffle still
    files; a pure move without a later pending attack never qualifies.
    """
    if not isinstance(mem, dict) or type(mem.get('tick')) is not int:
        return None
    world = mem.get('world') if isinstance(mem.get('world'), dict) else {}
    sorties = world.get('sorties') if isinstance(world.get('sorties'), dict) else {}
    launched = (world.get('launched_orders')
                if isinstance(world.get('launched_orders'), dict) else {})
    plan = mem.get('plan') if isinstance(mem.get('plan'), dict) else {}
    boss_entries = (world.get('boss_entry_last')
                    if isinstance(world.get('boss_entry_last'), dict) else {})
    if (not sorties and not launched and not plan and not boss_entries
            and not owned_value(mem, 'boss_wave_generals')):
        return None
    try:
        from .os_layer.world import _owned, march_arrival_limit
    except Exception:  # noqa: BLE001 - progress reporting must not stop the audit
        return None
    now = int(mem.get('tick') or 0)
    chapter = mem.get('chapter')
    try:
        owned = _owned(mem)
    except Exception:  # noqa: BLE001 - unknown ownership must not suppress
        owned = set()
    order_states = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    order_starts = (mem.get('order_start_tick')
                    if isinstance(mem.get('order_start_tick'), dict) else {})
    chart_plan = plan.get('chart_plan') if isinstance(plan.get('chart_plan'), dict) else {}
    rows = [row for row in (chart_plan.get('orders') or [])
            if isinstance(row, dict) and isinstance(row.get('step'), str)]
    planned = {row.get('step'): row for row in rows}
    row_index = {row.get('step'): index for index, row in enumerate(rows)}

    def attack_purpose(purpose, *probes):
        if purpose:
            return purpose
        # Chart orders carry attack semantics by target rather than a purpose
        # field. Boss retry evidence can therefore leave a live en-route wave
        # with purpose=None even though its destination is still hostile
        # (docich#6764). Treat only an unowned final target as attack evidence;
        # explicit move/house purposes and transfers into owned castles still
        # do not defer the progress incident.
        for probe in probes:
            if not isinstance(probe, dict):
                continue
            for key in ('target', 'transit_to', 'planned_target'):
                target = probe.get(key)
                if isinstance(target, str) and target and target not in owned:
                    return 'attack'
        return None

    def move_purpose(purpose, *probes):
        if purpose == 'move':
            return 'move'
        if purpose:
            return None
        for probe in probes:
            if not isinstance(probe, dict):
                continue
            target = probe.get('target')
            if isinstance(target, str) and target and target in owned:
                return 'move'
        return None

    def pending_attack_after(index):
        for row in rows[index:]:
            step = row.get('step')
            if order_states.get(step) not in (None, 'pending'):
                continue
            if attack_purpose(row.get('purpose'), row) in ('attack', 'retake'):
                return True
        return False

    def supports_later_attack(step):
        index = row_index.get(step)
        return index is not None and pending_attack_after(index + 1)

    def bounded(step, probe, start_tick, purpose, evidence, fixed_limit=None):
        if type(start_tick) is not int:
            return None
        age = now - start_tick
        if age < 0:
            return None
        if fixed_limit is not None:
            limit = fixed_limit
        else:
            try:
                limit = march_arrival_limit(mem, probe)
            except Exception:  # noqa: BLE001 - unknown distance must not suppress
                return None
        if age >= limit:
            return None
        return {'step': step, 'age_ticks': age, 'limit_ticks': limit,
                'purpose': purpose, 'evidence': evidence}

    move_candidate = None
    for step, sortie in sorties.items():
        if not isinstance(sortie, dict):
            continue
        if sortie.get('status') not in ('en_route', 'launched_unconfirmed'):
            continue
        order = launched.get(step) if isinstance(launched.get(step), dict) else {}
        purpose = attack_purpose(sortie.get('purpose') or order.get('purpose'), order, sortie)
        if purpose in ('attack', 'retake'):
            live = bounded(step, sortie, sortie.get('tick'), purpose, 'world_sortie')
            if live is not None:
                return live
            continue
        purpose = move_purpose(sortie.get('purpose') or order.get('purpose'), order, sortie)
        if purpose == 'move' and supports_later_attack(step) and move_candidate is None:
            move_candidate = bounded(step, sortie, sortie.get('tick'), purpose,
                                     'world_move_sortie')

    flow_state = _flow(mem)
    preparation = []
    attempt = flow_state.get('sortie_attempt') if isinstance(flow_state.get('sortie_attempt'), dict) else {}
    if (isinstance(attempt.get('step'), str) and attempt.get('step')
            and not attempt.get('interrupted')):
        preparation.append((attempt['step'], attempt.get('confirmation_tick'), 'confirmed_sortie_attempt'))
    request = flow_state.get('departure_request') if isinstance(flow_state.get('departure_request'), dict) else {}
    if isinstance(request.get('step'), str) and request.get('step'):
        preparation.append((request['step'], request.get('requested_tick'), 'departure_request'))
    active = plan.get('active')
    if isinstance(active, str) and active:
        preparation.append((active, order_starts.get(active), 'order_start_preparation'))
    seen = set()
    for step, start_tick, evidence in preparation:
        if step in seen:
            continue
        seen.add(step)
        if order_states.get(step) not in (None, 'pending'):
            continue
        order = planned.get(step) or {}
        snapshot = request.get('snapshot') if step == request.get('step') else {}
        planned_purpose = order.get('purpose') or (snapshot.get('purpose') if isinstance(snapshot, dict) else None)
        purpose = attack_purpose(planned_purpose, order, snapshot)
        probe = order or (snapshot if isinstance(snapshot, dict) else {})
        if type(start_tick) is not int:
            start_tick = order_starts.get(step)
        if purpose in ('attack', 'retake'):
            live = bounded(step, probe, start_tick, purpose,
                           evidence, PROGRESS_LAUNCH_PREP_MAX_AGE_TICKS)
            if live is not None:
                return live
            continue
        purpose = move_purpose(planned_purpose, order, snapshot)
        if purpose == 'move' and supports_later_attack(step) and move_candidate is None:
            move_candidate = bounded(step, probe, start_tick, purpose,
                                     evidence, PROGRESS_LAUNCH_PREP_MAX_AGE_TICKS)

    chart = _progress_chart()
    newest_entry = None
    if chart is not None:
        for entry in boss_entries.values():
            if not isinstance(entry, dict):
                continue
            castle = entry.get('castle')
            if (entry.get('side') != 'attack'
                    or entry.get('entry_evidence') != 'measured_boss_entry'
                    or not isinstance(castle, str) or not castle):
                continue
            try:
                boss_target = chart.is_boss_castle(castle)
            except Exception:  # noqa: BLE001 - progress reporting must not stop the audit
                boss_target = False
            if not boss_target:
                continue
            tick = entry.get('tick')
            if type(tick) is not int:
                continue
            age = now - tick
            if age < 0 or age >= PROGRESS_BOSS_ENTRY_GRACE_TICKS:
                continue
            if newest_entry is None or tick > newest_entry[0]:
                newest_entry = (tick, age, entry)
    if newest_entry is not None:
        tick, age, entry = newest_entry
        return {'step': entry.get('step'), 'age_ticks': age,
                'limit_ticks': PROGRESS_BOSS_ENTRY_GRACE_TICKS,
                'purpose': 'attack', 'evidence': 'boss_entry'}

    pursuit = _progress_live_boss_pursuit(mem, now)
    if pursuit is not None:
        return pursuit

    if not move_grace or not isinstance(state, dict):
        return None
    grace = state.get('move_prep_grace')
    grace = grace if isinstance(grace, dict) else None
    if move_candidate is not None:
        if (grace is None or grace.get('chapter') != chapter
                or type(grace.get('tick')) is not int):
            grace = {'chapter': chapter, 'tick': now, 'step': move_candidate['step']}
            state['move_prep_grace'] = grace
        start = grace.get('tick')
        age = now - start if type(start) is int else -1
        if 0 <= age < PROGRESS_MOVE_PREP_GRACE_TICKS:
            move_candidate['grace_age_ticks'] = age
            move_candidate['grace_limit_ticks'] = PROGRESS_MOVE_PREP_GRACE_TICKS
            return move_candidate
        return None
    if grace is None or grace.get('chapter') != chapter or type(grace.get('tick')) is not int:
        return None
    age = now - grace['tick']
    if age < 0 or age >= PROGRESS_MOVE_PREP_GRACE_TICKS or not pending_attack_after(0):
        return None
    return {'step': grace.get('step'), 'age_ticks': age,
            'limit_ticks': PROGRESS_MOVE_PREP_GRACE_TICKS,
            'purpose': 'move', 'evidence': 'move_prep_grace'}


def _carry_progress_state(runtime, identity):
    """Continue a resumed run's counter from its source runtime, else {}.

    Resume starts a new generation runtime, so a local state file never
    survives on its own. The verified receipt names the boundary it restored;
    only that older runtime's own progress state is read.
    """
    runtime = Path(runtime)
    receipt = _read_progress_record(runtime / PROGRESS_STALL_RECEIPT)
    if (not receipt or receipt.get('start_mode') != 'resume'
            or receipt.get('new_game') is True):
        return {}
    # A receipt is only trusted when it names this exact runtime and was
    # consumed (claimed/verified). Older records without these fields keep the
    # start_mode/source checks below.
    receipt_runtime_id = receipt.get('runtime_id')
    if receipt_runtime_id is not None and receipt_runtime_id != runtime.name:
        return {}
    receipt_status = receipt.get('status')
    if receipt_status is not None and receipt_status not in {'claimed', 'verified'}:
        return {}
    boundary = receipt.get('source_boundary')
    if not isinstance(boundary, dict):
        return {}
    source_id, source_generation = boundary.get('runtime_id'), boundary.get('generation')
    if not isinstance(source_id, str) or type(source_generation) is not int:
        return {}
    match = _PROGRESS_RUNTIME_ID.fullmatch(source_id)
    if match is None or int(match.group(1)) != source_generation:
        return {}
    current_id = identity.get('runtime_id') if isinstance(identity, dict) else None
    current_generation = identity.get('generation') if isinstance(identity, dict) else None
    if (not isinstance(current_id, str) or type(current_generation) is not int
            or source_id == current_id or source_generation >= current_generation):
        return {}
    source_dir = runtime.parent / source_id
    if source_dir.is_symlink():
        return {}
    carried = _read_progress_record(source_dir / PROGRESS_STALL_STATE)
    if not carried or not any(key in carried for key in _PROGRESS_CARRY_KEYS):
        return {}
    state = {key: carried[key] for key in _PROGRESS_CARRY_KEYS if key in carried}
    # The gap between runtimes is not play time; the first sample only sets
    # the new origin.
    state['last_at'] = None
    state['carried_from'] = source_id
    return state


def _progress_battle_is_defense(mem, battle):
    """Whether the live battle is forced defense rather than forward work."""
    if not isinstance(battle, dict) or not battle:
        return False
    if battle.get('side') == 'defense':
        return True
    if battle.get('side') == 'attack':
        return False
    castle = battle.get('castle')
    if not isinstance(castle, str) or not castle:
        return False
    ownership = mem.get('castle_ownership') if isinstance(mem, dict) else None
    proof = ownership.get(castle) if isinstance(ownership, dict) else None
    if (isinstance(proof, dict) and proof.get('owner') == 'own'
            and proof.get('chapter') == mem.get('chapter')):
        return True
    try:
        from .os_layer.world import _owned
        return castle in _owned(mem if isinstance(mem, dict) else {})
    except Exception:  # noqa: BLE001 - progress reporting must not stop the audit
        captured = mem.get('captured') if isinstance(mem, dict) else None
        return isinstance(captured, list) and castle in captured


def _progress_stall_observe(runtime, mem, after, now, on_sealed, run=None):
    """Accumulate play time without progress; file one issue at 30 minutes.

    ``run`` is the corner's run state (``meta['hanjuku']``), the only place the
    real ``playing`` / ``gameplay_seen`` / ``phase`` exist. ``after`` is the
    bot's own memory, so callers without run state keep the old compatibility
    keys there.
    """
    identity = _identity(after, mem)
    if (not isinstance(identity.get('runtime_id'), str)
            or type(identity.get('generation')) is not int):
        # A partial identity could carry a different generation's counter.
        # Write nothing so the next observation can retry.
        return None
    if isinstance(run, dict):
        playing = run.get('playing') is True and run.get('gameplay_seen') is True
        if run.get('terminal_reason') or run.get('terminal_candidate'):
            playing = False
        phase = run.get('phase') if run.get('phase') is not None else after.get('phase')
    else:
        playing = after.get('playing') is True and after.get('gameplay_seen') is True
        phase = after.get('phase')
    path = _progress_state_path(runtime)
    carried = False
    if path.is_symlink():
        # Treat an unsafe entry as an empty state; never read through it.
        state = {}
    else:
        state = _read_progress_record(path)
        if state is None:
            if os.path.lexists(path):
                state = {}    # corrupt, oversized or unreadable: start over
            else:
                state = _carry_progress_state(runtime, identity)
                carried = bool(state)
    if not isinstance(state, dict):
        state = {}
    if not playing:
        # A pause or another corner must not leave a stale origin that is later
        # counted as play. Only rewrite the state when it actually has one (or
        # a resume just supplied the carried state once).
        if state and (state.get('last_at') is not None or carried):
            state['last_at'] = None
            _write_json(path, state)
        return None
    key = _progress_key(mem)
    if key is None:
        return None
    chapter = key[0]
    battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
    advanced = _progress_advance(state, mem, chapter)
    if advanced is not None:
        state['accum'] = 0.0
        state['reported_at'] = None
        state['last_progress'] = {'kind': advanced, 'at': float(now)}
        state['last_at'] = float(now)
        state['started_month'] = mem.get('month')
        state.pop('move_prep_grace', None)
    else:
        if not isinstance(state.get('started_month'), str):
            # First observation of a fresh window (no progress baseline yet):
            # the month read now is where the stall starts (review of #5906).
            state['started_month'] = mem.get('month')
        last_at = state.get('last_at')
        accum = state.get('accum')
        accum = float(accum) if type(accum) in (int, float) and accum >= 0 else 0.0
        gap = float(now) - float(last_at) if type(last_at) in (int, float) else 0.0
        if (0.0 <= gap <= PROGRESS_STALL_MAX_SAMPLE_GAP
                and not _progress_battle_is_defense(mem, battle)):
            # Defense is externally imposed occupancy: the bot cannot launch or
            # move the next attack while the forced fight is open.  Its wins are
            # intentionally not forward progress, so neither is its elapsed time
            # idle no-progress time.  Unclassified road/attack battles still
            # count; otherwise an always-on battle would silence this watchdog.
            accum += gap
        state['accum'] = accum
        state['last_at'] = float(now)
    state['key'] = key
    state['month'] = mem.get('month')
    accum = float(state.get('accum') or 0.0)
    reported = state.get('reported_at')
    cooling = (type(reported) in (int, float)
               and float(now) - float(reported) < PROGRESS_STALL_COOLDOWN_SECONDS)
    if battle:
        # Do not seal a stall incident in the middle of the battle that may
        # itself produce the next castle/chapter progress.  The accumulated
        # time is kept: if the battle is lost or leaves the plan unchanged,
        # the first post-battle observation still files immediately.  A stuck
        # battle remains the battle/screen watchdogs' responsibility.
        _write_json(path, state)
        return None
    if _progress_live_attack_sortie(
            mem, state=state, move_grace=accum >= PROGRESS_STALL_ALERT_SECONDS) is not None:
        # Same boundary as an active battle, one level up: a long attack or
        # retake march is already bounded by the march-overdue watchdog.  Keep
        # the accumulated clock, but do not file while that wave can still
        # produce the attack win/castle progress it was sent to make.  A
        # transfer only joins this boundary after the alarm is due, only when
        # the chart says it stages a later attack, and only inside the single
        # bounded grace window recorded in the state file.
        _write_json(path, state)
        return None
    if accum < PROGRESS_STALL_ALERT_SECONDS or cooling:
        _write_json(path, state)
        return None
    state['reported_at'] = float(now)
    _write_json(path, state)
    record = _progress_stall_incident(
        runtime, mem, after, key, accum, now, state.get('last_progress'), phase,
        started_month=state.get('started_month'))
    record_incident(runtime, record, on_sealed)
    if not callable(on_sealed):
        # With a callback (the bot passes spawn_issue_filer) the sealed record
        # already started the filer; starting a second one for the same record
        # races on the existing-issue check and posts twice.
        spawn_issue_filer(runtime, record)
    return key


def _stall_plan_orders(plan, chapter_plan):
    """Current orders first, unregistered ones as pending (docich#5906 review).

    The monthly plan table lists only rows that already carry a status, so an
    order adopted this month (still unregistered) vanished and the table showed
    the superseded ones instead. The chart plan is the current intent: put its
    steps first, default an unregistered step to 'pending', then keep any
    remaining measured statuses after them.
    """
    orders = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    current = []
    for row in (chapter_plan.get('orders') or []):
        step = row.get('step') if isinstance(row, dict) else None
        if isinstance(step, str) and step not in current:
            current.append(step)
    merged = {}
    for step in current:
        merged[step] = orders.get(step) or 'pending'
    for step, status in orders.items():
        if step not in merged:
            merged[step] = status
    return merged


def _progress_stall_incident(runtime, mem, after, key, accum, now, last_progress=None,
                             phase=None, started_month=None):
    chapter = key[0]
    tally = mem.get('tally') if isinstance(mem.get('tally'), dict) else {}
    identity = _identity(after, mem)
    last = last_progress if isinstance(last_progress, dict) else {}
    last_kind = (last.get('kind')
                 if last.get('kind') in {'cleared', 'chapter', 'castle', 'chart_step', 'attack_win',
                                         'boss_hp', 'boss_defeated', 'chapter_end_save', 'chapter_transition'}
                 else None)
    last_at = last.get('at') if type(last.get('at')) in (int, float) else None
    plan = mem.get('plan') if isinstance(mem.get('plan'), dict) else {}
    chapter_plan = plan.get('chart_plan') if isinstance(plan.get('chart_plan'), dict) else {}
    since = float(now) - max(900.0, float(accum))
    try:
        rows = _read_decisions(runtime, since, float(now) + 1, identity)
    except (OSError, ValueError):
        rows = []
    counts = _decision_counts(rows)
    battle_counts = _battle_counts(rows, tally)
    window = max(0.0, float(accum))
    signature = f'progress_stalled_30m:ch{chapter}'
    detail = (f"{int(window)}秒 進捗キーが変わりません（chapter={chapter} / "
              f"captured={key[1]} / chart_step={key[2]} / phase="
              f"{phase if phase is not None else after.get('phase')}）")
    hero_guard_waiting = _hero_home_guard_wait(mem)
    confidence_reasons = [f'実プレイで {int(window)} 秒 進捗が変わっていない']
    if hero_guard_waiting:
        confidence_reasons.append('hero_home_guard_wait')
    record = {
        'schema': SCHEMA,
        'event': 'progress_stall',
        'kind': 'progress_stall',
        'confidence': 'high',
        'confidence_reasons': confidence_reasons,
        'chapter': chapter,
        'month': mem.get('month'),
        'month_summary': {
            'chapter': chapter,
            'month': started_month or mem.get('month'),
            'month_end': mem.get('month'),
            'observations': len(rows),
            'duration_s': round(window, 1),
            'max_gap_s': 0.0,
        },
        'signals': ['progress_stall'],
        'fault': {
            'signature': signature,
            'count': 1,
            'detail': detail,
            'first_at': float(now) - window,
            'last_at': float(now),
            'window_s': round(window, 1),
        },
        'progress': {
            'stalled_seconds': round(window, 1),
            'captured': key[1],
            'chart_step': key[2],
            'last_progress': ({'kind': last_kind, 'at': last_at}
                              if last_kind is not None else None),
            'phase': phase if phase is not None else after.get('phase'),
            'months_advanced': _months_advanced(started_month or mem.get('month'),
                                              mem.get('month')),
            'battles': {
                'started': battle_counts['started'],
                'judged': battle_counts['judged'],
                'wins': battle_counts['wins'],
                'losses': battle_counts['losses'],
                'unclassified': battle_counts['unclassified'],
            },
        },
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'plan': {'orders': _stall_plan_orders(plan, chapter_plan),
                 'chart_plan': {'orders': chapter_plan.get('orders') or []}},
        'world': {
            'gold': mem.get('gold'),
            'captured': list(mem.get('captured') or [])[-12:],
            'lost': list(mem.get('lost') or [])[-12:],
            'garrison': {},
            'sorties': {},
        },
        'sorties': {},
        'evidence': {
            'runtime_dir': str(Path(runtime).name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': after.get('bot_version'),
            'identity': identity,
        },
        'hero_guard': {'waiting': hero_guard_waiting,
                       'suppression': 'hero_home_guard_wait' if hero_guard_waiting else None},
        'created_at': float(now),
    }
    raw = (f"{identity.get('runtime_id')}|{identity.get('generation')}|progress_stall|"
           f"{chapter}|{int(float(now))}")
    record['incident_id'] = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    record['signature'] = signature
    record['fingerprint'] = _fingerprint(chapter, 'progress_stall', ['progress_stall'])
    record['auto_file'] = not hero_guard_waiting
    return _shrink(record)


ISSUE_LOG = 'hanjuku_month_audit_issue.log'
ISSUE_LOG_LIMIT = 1024 * 1024


def spawn_issue_filer(runtime, record):
    """Start the gh filing CLI for one sealed incident, without waiting.

    Called from the command bot's effect loop only while the corner is
    running. The child is detached and writes its result to the runtime log;
    the game observation never waits for gh.
    """
    if not isinstance(record, dict) or record.get('auto_file') is not True:
        return False
    if os.environ.get('DOCICH_DISABLE_ISSUE_FILER') == '1':
        return False
    if not runtime_issues_enabled(runtime, 'hanjuku-hero'):
        return False            # recorded locally; the operator turned filing off
    incident_id = record.get('incident_id')
    if not isinstance(incident_id, str) or not incident_id:
        return False
    root = Path(__file__).resolve().parents[3]
    runtime = Path(runtime)
    log_path = runtime / ISSUE_LOG
    if log_path.is_symlink():
        return False
    try:
        if log_path.exists() and log_path.stat().st_size > ISSUE_LOG_LIMIT:
            os.replace(log_path, runtime / (ISSUE_LOG + '.previous'))
    except OSError:
        pass
    env = os.environ.copy()
    pythonpath = str(root / 'src')
    if env.get('PYTHONPATH'):
        pythonpath += os.pathsep + env['PYTHONPATH']
    env['PYTHONPATH'] = pythonpath
    path_parts = ['/usr/local/bin', '/usr/bin', '/bin', '/snap/bin',
                  str(Path.home() / '.local' / 'bin')]
    current = [part for part in env.get('PATH', '').split(os.pathsep) if part]
    env['PATH'] = os.pathsep.join(path_parts + [part for part in current
                                                if part not in path_parts])
    command = [sys.executable, '-m', 'docich.hanjuku.month_audit',
               '--runtime', str(runtime), 'file',
               '--incident', incident_id, '--repo', 'azumag/docich']
    try:
        fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'ab') as output:
            subprocess.Popen(command, cwd=str(root), env=env,
                             stdin=subprocess.DEVNULL, stdout=output,
                             stderr=subprocess.STDOUT, start_new_session=True,
                             close_fds=True)
    except OSError:
        _note_filer_problem(runtime, record, 'spawn_failed')
        return False
    return True


def _note_filer_problem(runtime, record, reason):
    """owner 2026-11-26: issue が作られない原因を判断できるよう、失敗を残す。

    The filer is a detached child, so a failure there used to vanish (its log
    lives in the runtime directory and nobody reads it). One bounded decision
    per failure keeps it visible in the decisions log.
    """
    try:
        from ..hanjuku_run import append_log
        append_log(Path(runtime), 'hanjuku_decisions', {
            'decision': 'issue_filer_failed',
            'deviation_reason': reason,
            'chart_step': None,
            'observed_metric': {'incident_id': record.get('incident_id'),
                                'kind': record.get('kind')},
            'reason': 'issue 発行の子プロセスを起動できなかった',
        })
    except Exception:
        return False
    return True


def _seal(runtime, state, now, on_sealed=None):
    pending = state.get('pending')
    if not isinstance(pending, dict):
        return False
    record = pending.get('incident')
    if not isinstance(record, dict):
        state['pending'] = None
        return False
    window_end = min(float(now), float(pending.get('window_end_at') or now))
    rows = _read_decisions(runtime, pending.get('window_start_at') or now,
                           window_end, state.get('identity'))
    record['after'] = _after_summary(rows, pending.get('window_start_at') or now, window_end)
    record['sealed_at'] = float(now)
    record['after']['early'] = float(now) < float(pending.get('window_end_at') or now)
    record = _shrink(record)
    _append_incident(runtime, record, on_sealed)
    state['pending'] = None
    state['last_sealed'] = {
        'incident_id': record.get('incident_id'),
        'kind': record.get('kind'),
        'month': record.get('month'),
        'at': float(now),
    }
    _write_state(runtime, state)
    return True


def _seal_if_due(runtime, state, now, on_sealed=None):
    pending = state.get('pending')
    if not isinstance(pending, dict):
        return False
    if float(now) < float(pending.get('window_end_at') or 0):
        return False
    return _seal(runtime, state, now, on_sealed)


def _boss_month_coverage(state, boss_phase, observed, close_at):
    """Boss-phase coverage inside the closed month (docich#5120).

    state['boss'] is the tracker as of the last in-month observation (the
    boundary observation updates it after the close).  A phase that spans
    the boundary covers the whole month; one that began inside it only
    covers [started_at, close_at].  A tracker for a different episode, or
    none at all, means the current phase was first seen at the boundary,
    so its in-month coverage is not provable.  Coverage below the floor
    cannot prove a missing boss sortie — the bot had no fair window to
    launch one — so such months downgrade to unverified.
    """
    info = {'in_month_s': None, 'in_month_observations': None,
            'phase_sufficient': False}
    tracker = state.get('boss') if isinstance(state.get('boss'), dict) else None
    if tracker is not None and (
            tracker.get('chapter') != boss_phase.get('chapter')
            or sorted(tracker.get('bosses') or []) != sorted(boss_phase.get('bosses') or [])):
        tracker = None
    started = tracker.get('started_at') if tracker is not None else None
    first_at = observed.get('first_at')
    if type(started) in (int, float) and type(first_at) in (int, float):
        info['in_month_s'] = round(
            max(0.0, float(close_at) - max(float(started), float(first_at))), 1)
        if float(started) >= float(first_at):
            info['in_month_observations'] = _bounded_int(
                tracker.get('observations'), 0, 10 ** 9)
        else:
            # The phase covers the whole month, so every in-month
            # observation is also a boss-phase observation.
            info['in_month_observations'] = _bounded_int(
                observed.get('observations'), 0, 10 ** 9)
    if (info['in_month_s'] is not None
            and info['in_month_s'] >= MIN_BOSS_PHASE_SECONDS
            and info['in_month_observations'] is not None
            and info['in_month_observations'] >= MIN_BOSS_PHASE_OBSERVATIONS):
        info['phase_sufficient'] = True
    return info


def _close_month(runtime, state, before, after, now, on_sealed=None):
    observed = state.get('observed')
    if not isinstance(observed, dict):
        return
    chapter, month = observed.get('chapter'), observed.get('month')
    close_at = float(now)
    context = before if (isinstance(before, dict)
                         and (before.get('chapter'), before.get('month')) == (chapter, month)) else None
    ledger_scope = observed.get('ledger_scope')
    confirmed = observed.get('ledger_launches')
    if context is not None:
        month_sorties = context.get('month_sorties')
        if isinstance(month_sorties, dict):
            ledger_scope = month_sorties.get('scope')
            confirmed = month_sorties.get('launches')
    ledger_ok = ledger_scope == [chapter, month] and type(confirmed) is int
    if not ledger_ok:
        confirmed = None
    after_mem = after.get('policy') or {}
    after_chapter = after_mem.get('chapter')
    after_month = after_mem.get('month')
    chapter_changed = type(after_chapter) is int and after_chapter != chapter
    if type(after_chapter) is not int:
        chapter_changed = True
    next_month = _next_month(month)
    irregular = bool(next_month is not None and isinstance(after_month, str)
                     and after_month != next_month)
    if next_month is None:
        irregular = True
    observed = dict(observed)
    # The gap between the last in-month observation and the boundary counts:
    # a launch or capture can hide in it, so the month is not fully observed.
    observed['max_gap_s'] = max(float(observed.get('max_gap_s') or 0.0),
                                max(0.0, close_at - float(observed.get('last_at') or close_at)))
    since = float(observed.get('first_at') or close_at)
    until = float(observed.get('last_at') or close_at)
    rows = _read_decisions(runtime, since, until, state.get('identity'))
    coverage = _coverage(rows, since, until)
    departures, launch_events = _departures(rows)
    boss_phase = _boss_phase(after_mem)
    boss_departures, boss_events = _boss_departures(rows, chapter)
    boss_month = None
    if boss_phase is not None:
        tracker = state.get('boss') if isinstance(state.get('boss'), dict) else {}
        boss_month = {
            'boss_name': boss_phase.get('boss_name'),
            'bosses': boss_phase.get('bosses'),
            'departures': boss_departures,
            'launch_events': boss_events,
            'started_at': tracker.get('started_at'),
            'observations': tracker.get('observations'),
        }
        boss_month.update(_boss_month_coverage(state, boss_phase, observed, close_at))
        boss_month['ambiguous_departure_inputs'] = _ambiguous_boss_departures_unconfirmed(rows, chapter)
    duration_s = max(0.0, until - since)
    confidence, reasons = _confidence(observed, context, ledger_ok, chapter_changed,
                                      irregular, coverage, duration_s)
    # A phase that began moments before the month closed never gave the bot
    # a window to launch a boss sortie, so zero departures is not evidence
    # of a stall (docich#5120).  Downgrade like any other weak-evidence
    # month; the phase carries into the next month's judgment.  Months that
    # did produce a boss departure keep their classification — the coverage
    # fields stay in boss_month as diagnostics only.
    if (boss_month is not None and boss_departures == 0
            and not boss_month.get('phase_sufficient')):
        if 'short_boss_phase' not in reasons:
            reasons.append('short_boss_phase')
        confidence = 'low'
    if (boss_month is not None and boss_departures == 0 and confidence == 'high'
            and _no_measured_sortie_source(context)):
        confidence = 'medium'
        if 'no_source' not in reasons:
            reasons.append('no_source')
    if (boss_month is not None and boss_departures == 0 and confidence == 'high'
            and _boss_held_for_hero_only(rows)):
        confidence = 'medium'
        if 'no_source' not in reasons:
            reasons.append('no_source')
    if (boss_month is not None and boss_departures == 0 and confidence == 'high'
            and boss_month.get('ambiguous_departure_inputs')):
        confidence = 'medium'
        if 'departure_input_unconfirmed' not in reasons:
            reasons.append('departure_input_unconfirmed')
    if (boss_month is not None and boss_departures == 0 and confidence == 'high'
            and _boss_pursuit_placed(rows)):
        # In the field-boss chapters a wave already placed on the track is the
        # boss sortie's working end state.  A measured on-station/contact row
        # proves that the month was spent maintaining that wave, so zero new
        # boss departures is spacing rather than inaction.  Probe-only or
        # failed pursuit attempts do not join this boundary: they do not prove
        # that a wave was actually positioned, so this boundary does not downgrade them.
        confidence = 'medium'
        if 'active_boss_wave' not in reasons:
            reasons.append('active_boss_wave')
    if (boss_month is None and departures == 0 and confirmed == 0
            and confidence == 'high' and _confirmed_singleton_garrison(context)):
        confidence = 'medium'
        if 'garrison_confirmed_singletons' not in reasons:
            reasons.append('garrison_confirmed_singletons')
    if (departures == 0 and confirmed == 0 and confidence == 'high'
            and _live_march_wave(context)):
        # A wave launched in earlier months can still be marching when the
        # month closes. Not launching another unit then is wave spacing, not
        # inaction; keep the evidence as unverified instead of auto-filing a
        # zero-sortie defect (docich#6362).
        confidence = 'medium'
        if 'active_march_wave' not in reasons:
            reasons.append('active_march_wave')
    if (departures == 0 and confirmed == 0 and confidence == 'high'
            and isinstance(context, dict)
            and (context.get('hero_guard') or {}).get('waiting') is True):
        confidence = 'medium'
        if 'hero_home_guard_wait' not in reasons:
            reasons.append('hero_home_guard_wait')
    if not observed.get('started_clean'):
        kind = 'skipped'
    elif chapter_changed:
        kind = 'skipped'
    elif irregular:
        kind = 'skipped'
    elif boss_month is not None and boss_departures == 0:
        kind = ('boss_month_zero_sortie' if confidence == 'high'
                else 'boss_month_zero_unverified')
    elif departures == 0 and confirmed == 0 and confidence == 'high':
        kind = 'zero_sortie'
    elif departures == 0 and (confirmed is None or confidence != 'high'):
        kind = 'zero_unverified'
    elif departures > 0 and confirmed == 0:
        kind = 'unconfirmed_launches'
    else:
        kind = 'ok'
    state['last_close'] = {
        'chapter': chapter,
        'month': month,
        'kind': kind,
        'confidence': confidence,
        'confirmed': confirmed,
        'departures': departures,
        'at': close_at,
        # Boundary-detected incidents file inside the newborn month, whose own
        # summary degenerates to a single observation.  Keep the closed month's
        # measurements so the filing can attach the month the evidence is
        # actually about.
        'summary': {
            'chapter': chapter,
            'month': month,
            'first_at': observed.get('first_at'),
            'last_at': observed.get('last_at'),
            'duration_s': duration_s,
            'first_tick': observed.get('first_tick'),
            'last_tick': observed.get('last_tick'),
            'observations': observed.get('observations'),
            'max_gap_s': observed.get('max_gap_s'),
        },
    }
    if kind in ('zero_sortie', 'zero_unverified', 'unconfirmed_launches',
                'boss_month_zero_sortie', 'boss_month_zero_unverified'):
        if state.get('pending'):
            _seal(runtime, state, close_at, on_sealed)
        record = _build_incident(
            runtime, observed, context, rows, close_at, state.get('identity'), kind=kind,
            confirmed=confirmed, departures=departures, launch_events=launch_events,
            coverage=coverage, confidence=confidence, reasons=reasons,
            chapter_changed=chapter_changed, irregular=irregular,
            boss_month=boss_month)
        state['pending'] = {
            'incident': record,
            'window_start_at': close_at,
            'window_end_at': close_at + AFTER_WINDOW_SECONDS,
        }
    # The boundary we just saw is the next month's start, so it is fully
    # observed even when the month that just closed was the first (partial)
    # month of this run. A chapter change or a month jump is different.
    state['_next_started_clean'] = not chapter_changed and not irregular


def observe(runtime, before, after, records=None, *, now=None, on_sealed=None, actions=None,
            frame=None, run=None):
    """Update the audit for one observation; never raises into the game loop.

    ``run`` is the corner's run state (``meta['hanjuku']``), which is where the
    observation's real ``playing`` / ``gameplay_seen`` / ``phase`` live. The
    bot's own state does not carry them (#5885 follow-up).
    """
    runtime = Path(runtime)
    now = time.time() if now is None else float(now)
    if not isinstance(after, dict):
        return None
    mem = after.get('policy')
    if not isinstance(mem, dict):
        return None
    chapter, month = mem.get('chapter'), mem.get('month')
    # owner 2026-11-29 (#5884): 画面停滞とは別に「進捗が進まない」30分を監視する。
    # 実プレイ中だけ積算し、状態は runtime 配下の JSON に残すのでラン再起動を跨ぐ。
    # 前進の判定に月は使わない。チェックポイント再開直後など月が読めない観測でも
    # 時計を進め・引き継ぐため、月の必須チェックより前に、他の監視とは別に
    # 例外を隔離して1回だけ実行する。
    try:
        _progress_stall_observe(runtime, mem, after, now, on_sealed, run)
    except Exception as exc:  # noqa: BLE001 - must not stop the rest of the audit
        print(f"hanjuku-month-audit: tracker_failed _progress_stall_observe "
              f"{type(exc).__name__}", file=sys.stderr)
    if type(chapter) is not int or not isinstance(month, str) or not month:
        return None
    identity = _identity(after, mem)
    state = _read_state(runtime)
    if (not isinstance(state, dict) or state.get('schema') != SCHEMA
            or _identity_key(state.get('identity')) != _identity_key(identity)):
        state = _new_state(identity)
    force = False
    if _seal_if_due(runtime, state, now, on_sealed):
        force = True
    observed = state.get('observed')
    if not isinstance(observed, dict):
        state['observed'] = _open_month(before, after, now, started_clean=False)
        force = True
    elif (observed.get('chapter'), observed.get('month')) != (chapter, month):
        _close_month(runtime, state, before, after, now, on_sealed)
        started = bool(state.pop('_next_started_clean', False))
        state['observed'] = _open_month(before, after, now, started_clean=started)
        force = True
    else:
        _touch_month(observed, after, now)
    # A broken tracker must not hide the other incidents or skip the state
    # write. Each tracker is isolated and the failure is named on stderr (the
    # bot's log captures it); the observation continues.
    def _diag_tracker():
        try:
            _save_diag_frame(runtime, state, after, actions, frame, now)
        except (OSError, ValueError, AttributeError):
            pass    # diagnostics must never stop the audit

    trackers = (
        ('_track_boss', lambda: _track_boss(runtime, state, after, records, now, on_sealed)),
        ('_track_camp', lambda: _track_camp(runtime, state, after, records, now, on_sealed)),
        ('_track_sortie', lambda: _track_sortie(runtime, state, after, records, now, on_sealed)),
        ('_track_battle_resources', lambda: _track_battle_resources(
            runtime, state, after, records, now, on_sealed)),
        ('_track_boss_entry_eggs', lambda: _track_boss_entry_eggs(
            runtime, state, after, records, now, on_sealed)),
        ('_track_blind_a', lambda: _track_blind_a(
            runtime, state, after, actions, now, records, on_sealed)),
        ('_save_diag_frame', _diag_tracker),
        ('_track_card_at_hp1', lambda: _track_card_at_hp1(
            runtime, state, after, records, now, on_sealed)),
        ('_track_camp_abandon', lambda: _track_camp_abandon(
            runtime, state, after, now, on_sealed)),
        ('_track_chikujou', lambda: _track_chikujou(
            runtime, state, before, after, records, now, on_sealed)),
        ('_track_card_miss', lambda: _track_card_miss(
            runtime, state, after, records, now, on_sealed)),
        ('_track_recall_kikan', lambda: _track_recall_kikan(
            runtime, state, after, records, now, on_sealed)),
        ('_track_semantic_stall', lambda: _track_semantic_stall(
            runtime, state, after, records, now, on_sealed)),
        ('_track_no_input_fallback', lambda: _track_no_input_fallback(
            runtime, state, after, records, now, on_sealed)),
        ('_track_battle_menu', lambda: _track_battle_menu(
            runtime, state, before, after, records, now, on_sealed)),
        ('_track_sortie_cards', lambda: _track_sortie_cards(
            runtime, state, after, records, now, on_sealed)),
    )
    for name, tracker in trackers:
        try:
            tracker()
        except Exception as exc:  # noqa: BLE001 - one tracker must not stop the rest
            print(f"hanjuku-month-audit: tracker_failed {name} "
                  f"{type(exc).__name__}", file=sys.stderr)
    state['write_tick'] = int(state.get('write_tick') or 0) + 1
    # The open-month counters only advance if every observation persists them:
    # a write every tenth observation restarted from the last file and could
    # never accumulate past one. The record is about one kilobyte, far below
    # the bot state the same process already writes.
    _write_state(runtime, state)
    return state



def _bounded_seconds(value):
    return round(float(value), 1) if type(value) in (int, float) and 0 <= value <= 10 ** 7 else None


def _terminal_bot_state(runtime):
    """Best-effort bounded final bot state for terminal incident evidence."""
    try:
        from ..retroarch_boundary import read_record
        state = read_record(Path(runtime) / 'hanjuku_bot.json', limit=256 * 1024)
    except Exception:
        return {}
    return state if isinstance(state, dict) else {}


def _bounded_chart_review(value):
    if not isinstance(value, dict):
        return None
    by_type = value.get('by_type') if isinstance(value.get('by_type'), dict) else {}
    types = {}
    for key, count in list(by_type.items())[:8]:
        name = _bounded_text(key, 64)
        if name and type(count) is int and 0 <= count <= 10 ** 6:
            types[name] = count
    out = {
        'file': _bounded_text(value.get('file'), 64),
        'proposals': _bounded_int(value.get('proposals'), 0, 10 ** 6),
        'by_type': types or None,
        'off_chart_requests': _bounded_int(value.get('off_chart_requests'), 0, 10 ** 6),
        'adjusted_orders': _bounded_int(value.get('adjusted_orders'), 0, 10 ** 6),
        'battle_outcomes': _bounded_int(value.get('battle_outcomes'), 0, 10 ** 6),
        'unattributed_battles': _bounded_int(value.get('unattributed_battles'), 0, 10 ** 6),
    }
    return {key: item for key, item in out.items() if item is not None} or None


def _terminal_battle_summary(value):
    """Bounded in-progress battle facts for a game-over postmortem.

    A fatal hero defeat reaches the title screen before ``battle_end`` can
    write ``battle_result``. The durable bot state often still has the live
    battle record; keep only the identities, coarse resources and measured HP
    needed to attribute that terminal fight.
    """
    if not isinstance(value, dict):
        return None
    out = {}
    ally = value.get('ally') or value.get('general')
    for key, source in (('ally', ally), ('enemy', value.get('enemy')),
                        ('castle', value.get('castle')), ('side', value.get('side')),
                        ('chart_step', value.get('step') or value.get('chart_step'))):
        text = _bounded_text(source, 48 if key not in ('side',) else 16)
        if text:
            out[key] = text
    for key in ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'):
        number = _bounded_int(value.get(key), 0, 10 ** 6)
        if number is not None:
            out[key] = number
    for key in ('ally_hp_unread', 'ally_hp_positive_seen', 'ally_egg_summoned',
                'ally_egg_lost', 'egg_summon_seen', 'egg_battle'):
        if type(value.get(key)) is bool:
            out[key] = value[key]
    for key in ('cards_used', 'cards_selected', 'cards_missing', 'planned_cards'):
        names = _names(value.get(key), limit=4)
        if names:
            out[key] = names
            out[f'{key}_count'] = len(value.get(key) or ()) if isinstance(value.get(key), list) else len(names)
    return out or None


def record_game_over(runtime, *, run, identity, rotation_request_id=None,
                     terminal_evidence=None, chart_review=None, now=None, spawn=True):
    """Append one game-over incident and file it as a follow-up issue.

    A game over is a normal terminal state for the game, but for the automated
    run it is the loss report that must feed the next chart/policy improvement.
    The corner calls this after durable terminal evidence exists and before the
    runtime is torn down. The incident id is deterministic for that terminal
    frame, so a repeated corner tick cannot append duplicates; filing itself
    remains the detached, secret-scanned monthly-audit pipeline.
    """
    now = time.time() if now is None else float(now)
    runtime = Path(runtime)
    run = run if isinstance(run, dict) else {}
    identity = identity if isinstance(identity, dict) else {}
    bot_state = _terminal_bot_state(runtime)
    context_state = bot_state if isinstance(bot_state.get('policy'), dict) else run
    context = _context(context_state)
    mem = context_state.get('policy') if isinstance(context_state.get('policy'), dict) else {}
    chapter = (context or {}).get('chapter')
    if type(chapter) is not int:
        chapter = mem.get('chapter') if type(mem.get('chapter')) is int else None
    month = (context or {}).get('month')
    if not isinstance(month, str) or not month:
        month = mem.get('month') if isinstance(mem.get('month'), str) else None
    evidence = terminal_evidence if isinstance(terminal_evidence, dict) else run
    evidence = evidence if isinstance(evidence, dict) else {}
    frame = evidence.get('frame_sha256') or run.get('frame_sha256')
    frame = frame if isinstance(frame, str) else ''
    observed_at = evidence.get('observed_at') if type(evidence.get('observed_at')) in (int, float) else now
    runtime_id = identity.get('runtime_id') or run.get('runtime_id') or runtime.name
    generation = identity.get('generation') if type(identity.get('generation')) is int else run.get('generation')
    raw_id = f"{runtime_id}|{generation}|game_over|{frame or observed_at}"
    incident_id = hashlib.sha256(raw_id.encode('utf-8')).hexdigest()[:20]
    for existing in load_incidents(runtime):
        if existing.get('incident_id') == incident_id:
            return existing
    rows = _read_decisions(runtime, 0.0, now, identity)
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    title_hold = None
    if (type(evidence.get('observed_monotonic')) in (int, float)
            and type(evidence.get('title_since')) in (int, float)):
        title_hold = _bounded_seconds(evidence['observed_monotonic'] - evidence['title_since'])
    bot_version = bot_state.get('bot_version') or run.get('bot_version')
    record = {
        'schema': SCHEMA,
        'event': 'game_over',
        'kind': 'game_over',
        'confidence': 'high',
        'confidence_reasons': [
            'ゲームプレイ後のタイトル復帰を連続確認し、terminal_reason=game_over が永続化された',
        ],
        'chapter': chapter,
        'month': month,
        'game_over': {
            'runtime_id': _bounded_text(runtime_id, 64),
            'generation': _bounded_int(generation, 0, 10 ** 9),
            'observed_at': float(observed_at),
            'phase': _bounded_text(evidence.get('phase') or run.get('phase'), 32),
            'terminal_evidence': _bounded_text(evidence.get('terminal_evidence'), 64),
            'frame_sha256': _bounded_text(frame, 64),
            'title_count': _bounded_int(evidence.get('title_count'), 0, 10 ** 6),
            'title_hold_s': title_hold,
            'observations': _bounded_int(evidence.get('observations'), 0, 10 ** 9),
            'actions_sent': _bounded_int(evidence.get('actions_sent'), 0, 10 ** 9),
            'battles_started': _bounded_int(evidence.get('battles_started'), 0, 10 ** 6),
            'battles_finished': _bounded_int(evidence.get('battles_finished'), 0, 10 ** 6),
            'captured': _names(mem.get('captured')),
            'lost': _names(mem.get('lost')),
            'home_lost': mem.get('home_lost') if type(mem.get('home_lost')) is bool else None,
            'terminal_battle': _terminal_battle_summary(mem.get('battle')),
            'rotation_request_id': _bounded_text(rotation_request_id, 64),
            'chart_review': _bounded_chart_review(chart_review),
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': ['game_over'],
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'sorties': {'departures': departures, 'launch_events': launch_events},
        'evidence': {
            'runtime_dir': str(runtime.name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': bot_version,
            'identity': identity,
        },
        'created_at': now,
    }
    record['incident_id'] = incident_id
    record['signature'] = 'game_over'
    record['fingerprint'] = _fingerprint(chapter, 'game_over', [
        str(runtime_id), str(generation), frame or str(observed_at)])
    record['auto_file'] = True
    record = _shrink(record)
    _append_incident(runtime, record)
    if spawn:
        spawn_issue_filer(runtime, record)
    return record


def record_corner_stall(runtime, *, reason, run, identity, rotation_request_id=None,
                        terminal_evidence=None, now=None, spawn=True):
    """Append one screen/input-stall corner stop incident and file it.

    Called by the corner owner before the slot is released to rotation. The
    helper is deliberately independent of the open-month state: the corner is
    already terminal, and the bot will not observe another month.
    """
    if reason not in ('screen_stalled', 'input_stalled'):
        return None
    now = time.time() if now is None else float(now)
    runtime = Path(runtime)
    run = run if isinstance(run, dict) else {}
    identity = identity if isinstance(identity, dict) else {}
    bot_state = _terminal_bot_state(runtime)
    context_state = bot_state if isinstance(bot_state.get('policy'), dict) else run
    mem = context_state.get('policy') if isinstance(context_state.get('policy'), dict) else {}
    evidence = terminal_evidence if isinstance(terminal_evidence, dict) else run.get('terminal_evidence')
    evidence = evidence if isinstance(evidence, dict) else {}
    raw_id = (f"{identity.get('runtime_id')}|{identity.get('generation')}|"
              f"{reason}|{evidence.get('frame_sha256')}")
    incident_id = hashlib.sha256(raw_id.encode('utf-8')).hexdigest()[:20]
    for existing in load_incidents(runtime):
        if existing.get('incident_id') == incident_id:
            return existing
    context = _context(context_state) if context_state else None
    if context is None and context_state is not run:
        context_state = run
        mem = run.get('policy') if isinstance(run.get('policy'), dict) else {}
        context = _context(context_state) if context_state else None
    unchanged_seconds = _bounded_seconds(run.get('unchanged_seconds'))
    input_idle_seconds = None
    if reason == 'input_stalled':
        for source in (run, evidence):
            observed = source.get('observed_monotonic') if isinstance(source, dict) else None
            last_input = source.get('last_input_monotonic') if isinstance(source, dict) else None
            if type(observed) in (int, float) and type(last_input) in (int, float):
                input_idle_seconds = _bounded_seconds(observed - last_input)
                break
    stall_seconds = max((value for value in (unchanged_seconds, input_idle_seconds)
                         if type(value) in (int, float)), default=300.0)
    decision_window = max(600.0, stall_seconds + 180.0)
    rows = _read_decisions(runtime, max(0.0, now - decision_window), now, identity)
    counts = _decision_counts(rows)
    departures, launch_events = _departures(rows)
    battle_count = sum(counts.get(name, 0) for name in counts
                       if name.startswith('battle_') or name == 'monster_menu_choice')
    # The input-silence owner snapshot names which bounded wait owned the
    # screen while nothing acted.  Without it in the incident body every
    # corner-stall filing stays undiagnosable from GitHub alone (docich#7479:
    # three snapshots were recorded before the stop but only the VM log
    # carried their content).
    silence = None
    for row in reversed(rows):
        if row.get('decision') != 'input_silence_owner_snapshot':
            continue
        metric = row.get('observed_metric')
        metric = metric if isinstance(metric, dict) else {}
        owners = metric.get('owners')
        silence = {
            'screen': _bounded_text(row.get('screen'), 32),
            'phase': _bounded_text(row.get('phase'), 32),
            'threshold': _bounded_int(metric.get('threshold'), 0, 10 ** 6),
            'owners': {
                str(key)[:32]: (sorted(str(item)[:32] for item in value)[:8]
                                if isinstance(value, list)
                                else bool(value))
                for key, value in list(owners.items())[:12]
            } if isinstance(owners, dict) else None,
            'active_plan': _bounded_text(metric.get('active_plan'), 64),
            'frozen_streak': _bounded_int(metric.get('frozen_streak'), 0, 10 ** 9),
        }
        break
    kind = 'corner_stalled'
    signals = [kind, reason]
    for name in _signals(context, counts, None, departures, battle_count):
        if name not in signals:
            signals.append(name)
    signals = signals[:8]
    record = {
        'schema': SCHEMA,
        'event': 'corner_stalled',
        'kind': kind,
        'confidence': 'high',
        'confidence_reasons': [],
        'chapter': (context or {}).get('chapter'),
        'month': (context or {}).get('month'),
        'corner_stall': {
            'reason': reason,
            'unchanged_seconds': unchanged_seconds,
            'tick': (context or {}).get('tick'),
            'actions_sent': _bounded_int(run.get('actions_sent'), 0, 10 ** 9),
            'phase': _bounded_text(run.get('phase'), 32),
            'bot_version': _bounded_text(context_state.get('bot_version') or run.get('bot_version'), 80),
            'chapter': mem.get('chapter') if isinstance(mem, dict) else None,
            'month': mem.get('month') if isinstance(mem, dict) else None,
            'runtime_id': _bounded_text(identity.get('runtime_id'), 64),
            'generation': _bounded_int(identity.get('generation'), 0, 10 ** 9),
            'rotation_request_id': _bounded_text(rotation_request_id, 64),
            'input_silence': silence,
            'terminal_evidence': {
                'reason': _bounded_text(evidence.get('terminal_reason'), 32),
                'frame_sha256': _bounded_text(evidence.get('frame_sha256'), 64),
                'tick': _bounded_int(evidence.get('tick'), 0, 10 ** 9),
            } if evidence else None,
        },
        'plan': copy.deepcopy((context or {}).get('plan') or {}),
        'world': copy.deepcopy((context or {}).get('world') or {}),
        'flow': copy.deepcopy((context or {}).get('flow') or {}),
        'stats': copy.deepcopy((context or {}).get('stats') or {}),
        'battles': {'decisions': battle_count},
        'signals': signals,
        'decisions': {
            'total': len(rows),
            'counts': counts,
            'coverage': None,
            'before': _decision_rows(rows, 30),
            'after': None,
        },
        'evidence': {
            'runtime_dir': str(runtime.name),
            'decisions': 'hanjuku_decisions.jsonl',
            'events': 'hanjuku_events.jsonl',
            'frames': 'hanjuku_frames/',
            'bot_version': context_state.get('bot_version') or run.get('bot_version'),
            'identity': identity,
        },
        'created_at': now,
    }
    record['incident_id'] = incident_id
    record['signature'] = kind
    record['fingerprint'] = _fingerprint(record.get('chapter'), kind, [reason])
    record['auto_file'] = True
    record = _shrink(record)
    _append_incident(runtime, record)
    if spawn:
        spawn_issue_filer(runtime, record)
    return record


def load_incidents(runtime):
    """Sealed incidents, oldest first; never raises on a malformed line."""
    runtime = Path(runtime)
    rows = []
    for name in (f'{LOG_NAME}.jsonl', f'{LOG_NAME}.previous.jsonl'):
        path = runtime / name
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open(encoding='utf-8', errors='ignore') as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and row.get('schema') == SCHEMA:
                        rows.append(row)
        except OSError:
            continue
    rows.sort(key=lambda row: row.get('created_at') or 0)
    return rows


def _md(value):
    if value is None:
        return ''
    return str(value).replace('|', '\\|').replace('\n', ' ')[:160]


def _clock(value):
    if type(value) not in (int, float):
        return ''
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).strftime('%H:%M:%SZ')


_JST = dt.timezone(dt.timedelta(hours=9))


def _occurred_at(value):
    """Event occurrence time as ISO8601 in JST for recurrence comments."""
    if type(value) not in (int, float):
        return ''
    return dt.datetime.fromtimestamp(value, _JST).isoformat(timespec='seconds')


def _cell(value):
    text = _md(value)
    return f'{BT}{text}{BT}' if text else ''


def _metric_compact(row):
    """Compact projection of blocker-gate entries for blocker-class rows.

    ``order_start_blocked`` / ``boss_order_no_start`` records carry the first
    startability gate per step. Bounded decision rows keep them at top level
    in ``row['blocked']`` (see the conversion near ``_decision_rows``), while
    raw journal rows carry them in ``observed_metric['blocked']``; accept
    both shapes. Render at most four ``step:blocker`` pairs inline.
    """
    metric = row.get('observed_metric')
    metric = metric if isinstance(metric, dict) else {}
    blocked = row.get('blocked')
    if not isinstance(blocked, list) or not blocked:
        blocked = metric.get('blocked')
    if not isinstance(blocked, list) or not blocked:
        return ''
    parts = []
    for entry in blocked[:4]:
        if isinstance(entry, dict) and entry.get('step') and entry.get('blocker'):
            parts.append(f"{entry.get('step')}:{entry.get('blocker')}")
    if not parts:
        return ''
    total = row.get('blocked_count')
    if type(total) is not int:
        total = metric.get('blocked_count')
    if type(total) is not int:
        total = len(blocked)
    extra = f"+{total - len(parts)}" if total > len(parts) else ''
    return f"blocked({','.join(parts)}{extra})"


def _silence_visual_compact(row):
    """Render input-silence frame evidence inline for stall-class timelines.

    docich#8514: a no-input streak on an unknown screen is either a dark
    transition (wait is correct) or a lit unrecognized screen (recognizer
    gap).  The bounded visual metrics decide which without opening VM
    frames, so they ride the reason cell like the blocked gates do.
    """
    if row.get('decision') != 'input_silence_owner_snapshot':
        return ''
    metric = row.get('observed_metric')
    bounded = _bounded_silence_visual_metric(metric)
    if not bounded:
        return ''
    parts = []
    if 'dark25' in bounded:
        parts.append(f"dark={bounded['dark25']}")
    if 'lit150' in bounded:
        parts.append(f"lit={bounded['lit150']}")
    if bounded.get('frame_sha256_12'):
        parts.append(f"frame={bounded['frame_sha256_12']}")
    return 'visual<' + ','.join(parts) + '>' if parts else ''


def _reason_with_metric(row):
    reason = _md(row.get('reason'))
    compact = _metric_compact(row) or _silence_visual_compact(row)
    return f"{reason} [{compact}]" if compact else reason


def _card_miss_bool(value):
    if value is True:
        return 'true'
    if value is False:
        return 'false'
    return 'unknown'


def _card_miss_flow(value):
    if not isinstance(value, dict):
        return 'なし'
    card = _md(value.get('card')) or '不明'
    stage = _md(value.get('stage')) or '不明'
    return (f"card={card} / stage={stage}"
            f" / selection_planned={_card_miss_bool(value.get('selection_planned'))}")


def _timeline(record):
    rows = (record.get('decisions') or {}).get('before') or []
    noisy = {'situation_held', 'unknown_hold_advance', 'battle_draw_hold'}
    useful = [row for row in rows if row.get('decision') not in noisy]
    if useful:
        return useful[-20:], len(useful) != len(rows)
    return rows[-3:], True


def _render_card_at_hp1(record):
    battle = record.get('battle_event') or {}
    evidence = record.get('evidence') or {}
    identity = evidence.get('identity') or {}
    ally_hp = battle.get('ally_hp') if type(battle.get('ally_hp')) is int else '不明'
    soldiers = (battle.get('enemy_soldiers')
                if type(battle.get('enemy_soldiers')) is int else '不明')
    return '\n'.join([
        *_issue_markers(record),
        f"## {_issue_title(record)}",
        '',
        f"- 判定: **battle_card_at_hp1** (confidence: {BT}{record.get('confidence')}{BT})",
        f"- ラン: {BT}{identity.get('runtime_id')}{BT} / generation {BT}{identity.get('generation')}{BT} / {BT}{evidence.get('bot_version')}{BT}",
        f"- 章: ch{record.get('chapter')} / 月: {record.get('month')}",
        f"- 使用札: {record.get('card')}",
        f"- 戦闘: {battle.get('ally') or '不明'} vs {battle.get('enemy') or '不明'}"
        f" / 城: {battle.get('castle') or '不明'} / side: {battle.get('side') or '不明'}",
        f"- HP: 敵 {battle.get('enemy_hp')} / 自軍 {ally_hp} / 敵兵士 {soldiers}",
        f"- 時刻: {_clock(battle.get('at'))}",
        f"- 画面: {BT}{battle.get('screen') or '不明'}{BT}"
        f" / stage: {BT}{battle.get('stage') or '不明'}{BT}"
        f" / resulting_event: {BT}{battle.get('resulting_event') or '不明'}{BT}",
        f"- 札の判定: {BT}{battle.get('damage_role') or '不明'}{BT}",
        f"- 理由: {_md(battle.get('reason')) or ''}",
        '',
        'ボス戦以外で相手将軍HP1のときに切り札が選択されました。',
        'v1506 の `_hp1_resource_hold` が効いていれば、このカードは開かれません。',
        'HP読取・ボス判定・カードフローのどこで温存が外れたかを確認してください。',
    ])


def _render_card_miss(record):
    battle = record.get('battle_event') or {}
    evidence = record.get('evidence') or {}
    identity = evidence.get('identity') or {}
    critical = battle.get('critical_survival') if isinstance(battle.get('critical_survival'), dict) else {}
    gate = battle.get('damage_gate') if isinstance(battle.get('damage_gate'), dict) else {}
    carried = next((row for row in (battle.get('carried_cards') or [])
                    if isinstance(row, dict) and row.get('card') == record.get('card')), {})
    provenance = ','.join(carried.get('provenance') or []) or '不明'
    events = []
    for row in (battle.get('card_flow_history') or [])[-6:]:
        if not isinstance(row, dict):
            continue
        detail = row.get('role') or row.get('cause') or row.get('source') or ''
        events.append(f"{row.get('seq')}:{row.get('event')}:{row.get('card') or '-'}"
                      f"{'/' + detail if detail else ''}")
    flow_history = ' / '.join(events) or '未記録'
    return '\n'.join([
        *_issue_markers(record),
        f"## {_issue_title(record)}",
        '',
        f"- 判定: **card_miss** (confidence: {BT}{record.get('confidence')}{BT})",
        f"- ラン: {BT}{identity.get('runtime_id')}{BT} / generation {BT}{identity.get('generation')}{BT} / {BT}{evidence.get('bot_version')}{BT}",
        f"- 章: ch{record.get('chapter')} / 月: {record.get('month')}",
        f"- 未使用の携行札: {record.get('card')}",
        f"- 戦闘: {battle.get('ally') or '不明'} vs {battle.get('enemy') or '不明'}"
        f" / 城: {battle.get('castle') or '不明'} / side: {battle.get('side') or '不明'}",
        f"- 時刻: {_clock(battle.get('at'))}",
        f"- 画面: {BT}{battle.get('screen') or '不明'}{BT}"
        f" / scrolls: {battle.get('scrolls') if type(battle.get('scrolls')) is int else '不明'}"
        f" / cursorY: {battle.get('cursor') if type(battle.get('cursor')) is int else '不明'}",
        f"- 卵状態: empty_egg={_card_miss_bool(battle.get('empty_egg'))}"
        f" / summon_egg_unavailable={_card_miss_bool(battle.get('summon_egg_unavailable'))}"
        f" / enemy_summon_observed={_card_miss_bool(battle.get('enemy_summon_observed'))}",
        f"- card_flow: {_card_miss_flow(battle.get('card_flow'))}",
        f"- 戦闘結果: {battle.get('outcome') or '不明'}"
        f" / 開封HP: 自 {battle.get('ally_hp_at_open') if type(battle.get('ally_hp_at_open')) is int else '不明'}"
        f" vs 敵 {battle.get('enemy_hp_at_open') if type(battle.get('enemy_hp_at_open')) is int else '不明'}"
        f" / 終了HP: 自 {battle.get('ally_hp_at_end') if type(battle.get('ally_hp_at_end')) is int else '不明'}"
        f" vs 敵 {battle.get('enemy_hp_at_end') if type(battle.get('enemy_hp_at_end')) is int else '不明'}",
        f"- 瀕死/劣勢: needed={_card_miss_bool(critical.get('needed'))}"
        f" / observed={_card_miss_bool(critical.get('needed_observed'))}"
        f" / behind={_card_miss_bool(critical.get('behind'))}"
        f" / enemy_summon={_card_miss_bool(critical.get('enemy_summon'))}"
        f" / boss={_card_miss_bool(critical.get('boss'))}",
        f"- damage gate: allowed={_card_miss_bool(gate.get('allowed'))}"
        f" / role={BT}{gate.get('role') or '不明'}{BT}"
        f" / source={BT}{gate.get('source') or '不明'}{BT}",
        f"- 携行 provenance: {BT}{provenance}{BT} / state={BT}{carried.get('state') or '不明'}{BT}",
        f"- card_flow履歴: {BT}{flow_history}{BT}",
        f"- 切り札行揭示: rearms={battle.get('rearms') if type(battle.get('rearms')) is int else '不明'}"
        f" / scroll_out={_card_miss_bool(battle.get('summon_card_scroll_out'))}"
        f" / exhausted_tick={battle.get('summon_card_exhausted_tick') if type(battle.get('summon_card_exhausted_tick')) is int else '不明'}",
        f"- 表示文言: {_md(battle.get('screen_text')) or '未記録'}",
        f"- 携行札候補: {', '.join(battle.get('cards_left') or []) or '未記録'}",
        f"- 理由: {battle.get('reason') or ''}",
        '',
        '敵召喚獣戦/ボス戦で、卵なし・奥の手不可のときに携行切り札を開かず攻撃へ進みました。',
        '切り札を開けなかった画面遷移と、未使用のまま攻撃した判断を確認してください。',
    ])


def _render_soren_deadline_misplacement(record):
    """Compact deterministic body for a Soren deadline misplacement."""
    event = record.get('soren_event') or {}
    actual = event.get('actual_new_piece') or {}
    chosen = event.get('chosen_estimate') or {}
    lower = event.get('best_lower_alternative') or {}
    merge = event.get('best_merge_alternative') or {}
    evidence = record.get('evidence') or {}
    lines = [
        *_issue_markers(record),
        f"## {_issue_title(record)}",
        '',
        f"- 判定: **{record.get('kind')}** (confidence: {BT}{record.get('confidence')}{BT})",
        f"- turn: {event.get('turn')} → {event.get('next_turn')} / score {event.get('score')}",
        f"- ドロップ: x={event.get('decision_x')} / piece type={actual.get('type')}"
        f" / 実着地 top={actual.get('top_y')} / deadline={event.get('deadline_y')}",
        f"- 選択位置の独立推定: x={chosen.get('x')} / top={chosen.get('top_y')}",
        f"- 検証: {BT}{event.get('verification') or '不明'}{BT}"
        f" / candidates={event.get('candidate_count')}"
        f" / lower={event.get('lower_candidate_count')}",
    ]
    if event.get('decision_reason'):
        lines.append(f"- 戦略理由: {_md(event.get('decision_reason'))}")
    lines += ['', '### 安全だった代替', '']
    if lower:
        lines.append(f"- デッドライン内: x={lower.get('x')} / top={lower.get('top_y')}"
                     f" / support={lower.get('support_id')}")
    if merge:
        lines.append(f"- 同type併合候補: x={merge.get('x')} / top={merge.get('top_y')}"
                     f" / target={merge.get('target_id')} / gap={merge.get('contact_gap')}")
    if not lower and not merge:
        lines.append('- 代替候補の内訳は JSON 証拠を参照')
    lines += [
        '',
        '### 証拠',
        '',
        f"- monitor: {BT}{evidence.get('events')}{BT} / history: {BT}{evidence.get('frames')}{BT}",
        f"- 盤面: prev {event.get('prev_piece_count')} pieces / curr {event.get('curr_piece_count')} pieces",
        f"- incident_id: {BT}{record.get('incident_id')}{BT}",
        '',
        '<details><summary>JSON</summary>',
        '',
        f"{BT * 3}json",
        json.dumps(record, ensure_ascii=False, sort_keys=True, indent=1)[:24000],
        f"{BT * 3}",
        '',
        '</details>',
        '',
        '実着地したピースがデッドラインを超え、前盤面に安全な代替配置または有効な同type併合候補があった場合だけ記録しています。'
        '代替がない局面は対象外です。strategy_runner / enforce_deadline_safety が安全候補を実行前に退避できなかった経路を調べてください。',
    ]
    return '\n'.join(lines)


def _bounded_point(value, limit=4096):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    out = []
    for item in value:
        if type(item) not in (int, float) or abs(item) > limit:
            return None
        out.append(round(item, 1))
    return out


# docich#7262: the ch9 タオ>サヌト march looped arrival_unverified /
# target_not_under_marker for 30 minutes while the audit rows dropped every
# observed metric, so the roof geometry that decides the mismatch never
# reached the issue evidence. These decisions carry bounded geometry and
# retry counters into the row window.
NAV_TARGET_METRIC_DECISIONS = frozenset({
    'target_not_under_marker', 'target_cell_accepted', 'target_roof_align',
    'arrival_unverified', 'y_jump_confirm', 'y_jump_failed', 'y_jump_unreachable',
    'sortie_target_rejump', 'align_failed', 'align_trusted_landing',
    'unexpected_target', 'sortie_departure_not_accepted', 'sortie_departure_resend',
    'nav_stuck',
})


def _bounded_nav_target_metric(metric):
    if not isinstance(metric, dict):
        return None
    out = {}
    for key in ('cursor', 'marker', 'screen_cursor', 'world_cursor', 'cell', 'residual', 'goal'):
        point = _bounded_point(metric.get(key))
        if point:
            out[key] = point
    for key in ('misses', 'held', 'moves', 'resends', 'request_misses', 'sent_misses',
                'attempt', 'pressed_frames'):
        value = _bounded_int(metric.get(key), 0, 1000)
        if value is not None:
            out[key] = value
    want = metric.get('want')
    if isinstance(want, str) and len(want) <= 16:
        out['want'] = want
    roofs = metric.get('roofs')
    if type(roofs) is int and 0 <= roofs <= 1000:
        # arrival_unverified/nav_stuck carry the visible-roof count, not a list.
        out['roofs'] = roofs
    elif isinstance(roofs, list):
        bounded_roofs = []
        for roof in roofs[:6]:
            if not isinstance(roof, dict):
                continue
            entry = {}
            kind = roof.get('kind')
            if isinstance(kind, str) and len(kind) <= 16:
                entry['kind'] = kind
            target = _bounded_point(roof.get('target'))
            if target:
                entry['target'] = target
            if type(roof.get('clipped')) is bool:
                entry['clipped'] = roof['clipped']
            if entry:
                bounded_roofs.append(entry)
        if bounded_roofs:
            out['roof_list'] = bounded_roofs
    return out or None


def _bounded_silence_visual_metric(metric):
    if not isinstance(metric, dict):
        return None
    out = {}
    for key in ('dark25', 'lit150'):
        value = metric.get(key)
        if type(value) in (int, float) and 0 <= value <= 1:
            out[key] = value
    digest = metric.get('frame_sha256_12')
    if isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{12}', digest):
        out['frame_sha256_12'] = digest
    return out or None


def _bounded_battle_transition_metric(metric):
    if not isinstance(metric, dict):
        return None
    out = {}
    for key in ('dark25', 'battle_edge_dark70', 'battle_paper_left', 'battle_paper_right'):
        value = metric.get(key)
        if type(value) in (int, float) and 0 <= value <= 1:
            out[key] = value
    value = metric.get('text_chars')
    if type(value) is int and 0 <= value <= 1000:
        out['text_chars'] = value
    for key in ('battle_panel_present', 'hand_present'):
        if type(metric.get(key)) is bool:
            out[key] = metric[key]
    pending = metric.get('pending')
    if isinstance(pending, list):
        names = [item for item in pending[:6]
                 if isinstance(item, str) and re.fullmatch(r'[a-z0-9_:-]{1,40}', item)]
        if names:
            out['pending'] = names
    digest = metric.get('frame_sha256_12')
    if isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{12}', digest):
        out['frame_sha256_12'] = digest
    return out or None


def _battle_transition_metric_detail(row):
    if row.get('decision') != 'battle_transition_frame':
        return ''
    metric = _bounded_battle_transition_metric(row.get('observed_metric'))
    if not metric:
        return ''
    parts = []
    for key, label in (
            ('dark25', 'dark'), ('battle_edge_dark70', 'edge'),
            ('battle_paper_left', 'paperL'), ('battle_paper_right', 'paperR')):
        if key in metric:
            parts.append(f'{label}={metric[key]}')
    if 'text_chars' in metric:
        parts.append(f"text={metric['text_chars']}")
    for key, label in (('battle_panel_present', 'panel'), ('hand_present', 'hand')):
        if key in metric:
            parts.append(f'{label}={int(metric[key])}')
    if metric.get('pending'):
        parts.append('pending=' + '+'.join(metric['pending']))
    if metric.get('frame_sha256_12'):
        parts.append(f"frame={metric['frame_sha256_12']}")
    return 'visual<' + ','.join(parts) + '>' if parts else ''


def _render_game_over(record):
    over = record.get('game_over') or {}
    evidence = record.get('evidence') or {}
    identity = evidence.get('identity') or {}
    review = over.get('chart_review') or {}
    counts = ((record.get('decisions') or {}).get('counts') or {})
    rows = ((record.get('decisions') or {}).get('before') or [])[-8:]
    lines = [
        *_issue_markers(record),
        f"## {_issue_title(record)}",
        '',
        f"- 判定: **game_over** (confidence: {BT}{record.get('confidence')}{BT})",
        f"- ラン: {BT}{identity.get('runtime_id')}{BT} / generation {BT}{identity.get('generation')}{BT} / {BT}{evidence.get('bot_version')}{BT}",
        f"- 章/月: ch{record.get('chapter')} {record.get('month') or ''}",
        f"- 終端: {_clock(over.get('observed_at'))} / phase {BT}{over.get('phase') or '不明'}{BT}"
        f" / title_count {over.get('title_count')} / evidence {BT}{over.get('terminal_evidence') or '不明'}{BT}",
        f"- 観測: {over.get('observations')}回 / 入力 {over.get('actions_sent')}回"
        f" / 戦闘開始 {over.get('battles_started')} / 戦闘終了 {over.get('battles_finished')}",
        f"- 出撃: departure {((record.get('sorties') or {}).get('departures'))}"
        f" / launch_events {((record.get('sorties') or {}).get('launch_events'))}",
        f"- 城: captured={over.get('captured') or '不明'} / lost={over.get('lost') or '不明'}"
        f" / home_lost={over.get('home_lost')}",
    ]
    terminal_battle = over.get('terminal_battle') or {}
    if terminal_battle:
        combatants = ' vs '.join(part for part in (terminal_battle.get('ally'), terminal_battle.get('enemy')) if part)
        hp = '/'.join(str(terminal_battle[key]) for key in ('ally_hp', 'enemy_hp')
                      if key in terminal_battle)
        resources = []
        if terminal_battle.get('ally_egg_summoned') is True:
            resources.append('卵召喚済み' + ('/終了' if terminal_battle.get('ally_egg_lost') is True else ''))
        for key, label in (('cards_used', '使用札'), ('cards_selected', '選択札'),
                           ('cards_missing', '不足札'), ('planned_cards', '携行予定')):
            if terminal_battle.get(key):
                resources.append(f"{label}={terminal_battle[key]}")
        lines += [
            '',
            '### 終端の進行中戦闘',
            '',
            f"- 戦闘: {_md(combatants or '不明')} / 城 {_md(terminal_battle.get('castle') or '不明')}"
            f" / side {BT}{terminal_battle.get('side') or '不明'}{BT}"
            f" / step {BT}{terminal_battle.get('chart_step') or '不明'}{BT}",
            f"- HP: {hp or '不明'} / start {terminal_battle.get('start_ally_hp', '不明')}/{terminal_battle.get('start_enemy_hp', '不明')}"
            f" / ally_hp_unread={terminal_battle.get('ally_hp_unread')}",
            f"- 資源: {' / '.join(resources) if resources else '未観測'}",
        ]
    lines += [
        '',
        '### chart review',
        '',
        f"- file: {BT}{review.get('file') or 'hanjuku_chart_review.json'}{BT}"
        f" / proposals {review.get('proposals', 0)}"
        f" / by_type {review.get('by_type') or {}}",
        f"- battle_outcomes {review.get('battle_outcomes', 0)}"
        f" / unattributed_battles {review.get('unattributed_battles', 0)}"
        f" / off_chart_requests {review.get('off_chart_requests', 0)}",
        '',
        '### 直近の判断',
        '',
    ]
    if counts:
        top = ' / '.join(f'{name}={count}' for name, count in list(counts.items())[:8])
        lines.append(f"- 件数: {top}")
    else:
        lines.append('- 件数: 記録なし')
    for row in rows:
        detail = ' '.join(part for part in (
            f"{_clock(row.get('at'))}",
            f"{BT}{row.get('decision')}{BT}" if row.get('decision') else '',
            f"step={_md(row.get('chart_step'))}" if row.get('chart_step') else '',
            f"{_md(row.get('ally'))}vs{_md(row.get('enemy'))}" if row.get('ally') and row.get('enemy') else '',
            f"outcome={_md(row.get('outcome'))}" if row.get('outcome') else '',
            f"castle={_md(row.get('castle'))}" if row.get('castle') else '',
            f"side={_md(row.get('side'))}" if row.get('side') else '',
            f"HP={row.get('ally_hp')}/{row.get('enemy_hp')}" if 'ally_hp' in row and 'enemy_hp' in row else '',
            _battle_transition_metric_detail(row),
            f"target={_md(row.get('target'))}" if row.get('target') else '',
            f"reason={_md(row.get('reason'))}" if row.get('reason') else '',
        ) if part)
        lines.append(f"- {detail}")
    lines += [
        '',
        'ゲーム側の終了として検出されました。直近の敗北・防衛・出撃判断と chart review の提案を確認し、'
        '次回のランで直すべきチャートまたは policy の改善対象を決めてください。',
    ]
    return '\n'.join(lines)


def _diag_frames_line(record):
    diag = (record.get('evidence') or {}).get('diag_frames')
    if not isinstance(diag, dict):
        return '- 診断フレーム: 保存なし(該当画面のフレームが残っていない)'
    return (f"- 診断フレーム: VM の run ディレクトリ {BT}{diag.get('dir')}{BT} に"
            f" {diag.get('count')}枚 (非公開・{diag.get('name_format')})")


def _battle_counts(rows, tally):
    """Window battle counts for a stall incident (docich#5989).

    The policy tally does not carry battle outcomes, so the window's own
    decision rows are the only evidence. A tally value is used only when the
    window has no rows for that field, and None stays None rather than
    pretending a count.
    """
    def _outcome(row):
        value = row.get('outcome')
        if isinstance(value, str):
            return value
        metric = row.get('observed_metric')
        if isinstance(metric, dict):
            value = metric.get('outcome')
            if isinstance(value, str):
                return value
        return None

    results = [row for row in rows if row.get('decision') == 'battle_result']
    starts = sum(1 for row in rows if row.get('decision') == 'battle_start')
    wins = sum(1 for row in results if _outcome(row) == 'win')
    losses = sum(1 for row in results if _outcome(row) == 'loss')
    unclassified = len(results) - wins - losses
    return {
        'started': starts if starts else tally.get('battles_started'),
        'judged': len(results) if results else tally.get('battles_judged'),
        'wins': wins if results else tally.get('battles_won'),
        'losses': losses if results else tally.get('battles_lost'),
        'unclassified': unclassified if results else tally.get('battles_unclassified'),
    }


def _months_advanced(start, end):
    """How many month steps a stall window crossed (docich#5985).

    Months look like <year>-<month> (strategy.economy._month_key); only a
    readable forward pair counts, so an unknown or backward span reports
    None instead of inventing progress.
    """
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    try:
        start_year, start_month = start.rsplit(chr(45), 1)
        end_year, end_month = end.rsplit(chr(45), 1)
        moved = ((int(end_year) * 12 + int(end_month))
                 - (int(start_year) * 12 + int(start_month)))
    except (AttributeError, TypeError, ValueError):
        return None
    return moved if moved >= 0 else None


def _month_span(month):
    # '16-4', or '16-3 → 16-4' when the stall spans a month change.
    start = month.get('month')
    end = month.get('month_end')
    if isinstance(end, str) and end and end != start:
        return str(start) + ' → ' + end
    return str(start)


def render(record):
    """Deterministic Markdown for one incident."""
    if not isinstance(record, dict):
        raise AuditError('invalid_incident')
    if record.get('kind') == 'game_over':
        return _render_game_over(record)
    if record.get('kind') == 'soren_deadline_misplacement':
        return _render_soren_deadline_misplacement(record)
    if record.get('kind') == 'card_miss':
        return _render_card_miss(record)
    if record.get('kind') == 'battle_card_at_hp1':
        return _render_card_at_hp1(record)
    month = record.get('month_summary') or {}
    sorties = record.get('sorties') or {}
    signals = record.get('signals') or []
    labels = [SIGNAL_LABELS.get(name, name) for name in signals]
    labels_text = ' / '.join(labels) if labels else '未分類'
    identity = (record.get('evidence') or {}).get('identity') or {}
    kind = record.get('kind')
    confidence = record.get('confidence')
    camp = record.get('camp_event') or {}
    sortie = record.get('sortie_event') or {}
    battle = record.get('battle_event') or {}
    stay = record.get('camp_stay') or {}
    chikujou = record.get('chikujou_event') or {}
    boss_month = record.get('boss_month') or {}
    boss = record.get('boss_phase') or {}
    boss_entry = boss.get('boss_entry') if isinstance(boss.get('boss_entry'), dict) else None
    recall = record.get('recall_event') or {}
    stall = record.get('corner_stall') or {}
    progress_row = record.get('progress') or {}
    progress = {**progress_row, 'month_start': month.get('month'), 'month_end': month.get('month_end')}
    battles = progress_row.get('battles') or {}
    battle_menu = record.get('battle_menu') or {}
    sortie_cards = record.get('sortie_event') or {}
    body = [
        *_issue_markers(record),
        f"## {_issue_title(record)}",
        '',
        f"- 判定: **{kind}** (confidence: {BT}{confidence}{BT})",
        f"- シグネチャ: {labels_text}",
        f"- ラン: {BT}{identity.get('runtime_id')}{BT} / generation {BT}{identity.get('generation')}{BT} / {BT}{(record.get('evidence') or {}).get('bot_version')}{BT}",
        f"- 月: ch{month.get('chapter')} {_month_span(month)}（観測 {month.get('observations')}回 / {round(float(month.get('duration_s') or 0), 1)}秒 / max gap {round(float(month.get('max_gap_s') or 0), 1)}秒）",
        f"- 判定理由: {', '.join(record.get('confidence_reasons') or []) or 'なし'}",
    ]
    previous = record.get('previous_month_summary')
    if isinstance(previous, dict) and previous.get('month'):
        month_line = next((i for i, line in enumerate(body)
                           if line.startswith('- 月: ')), None)
        if month_line is not None:
            body.insert(month_line + 1,
                        f"- 前月: ch{previous.get('chapter')} {previous.get('month')}"
                        f"（観測 {previous.get('observations')}回 / {round(float(previous.get('duration_s') or 0), 1)}秒"
                        f" / max gap {round(float(previous.get('max_gap_s') or 0), 1)}秒）"
                        "——月初検出の証拠月はこちら")
    if not camp:
        body.append(f"- 出撃: 確定 {sorties.get('confirmed')} / 発射 {sorties.get('departures')} / order_start {sorties.get('order_start')} / order_launched {sorties.get('order_launched')}")
    body.append('')
    fault = record.get('fault') or {}
    if kind == 'no_input_fallback':
        fallback_event = record.get('no_input_fallback') or {}
        body += [
            '### 無入力のフォールバック',
            '',
            f"- 画面: {BT}{fallback_event.get('screen')}{BT} / phase: {BT}{fallback_event.get('phase')}{BT}",
            f"- 無入力の連続観測: {fallback_event.get('frozen_observations')}回",
            '',
        ]
    if kind == 'semantic_stall':
        stall_event = record.get('semantic_stall') or {}
        body += [
            '### 同一画面の停滞',
            '',
            f"- 画面: {BT}{stall_event.get('screen')}{BT} / phase: {BT}{stall_event.get('phase')}{BT}",
            f"- 連続観測: {stall_event.get('observations')}回（上限 {stall_event.get('limit')}）",
            f"- うち入力計画あり: {stall_event.get('observations_with_input')}回（多い=入力無効クラス / 0または少数=入力 starvation クラス）",
            f"- 文面: {_md(stall_event.get('text'))}",
            '',
        ]
    if kind in ('brain_error', 'y_jump_stall', 'progress_stall', 'merchant_cards_unbought'):
        body += [
            ('### brain例外' if kind == 'brain_error'
             else '### 30分間の進捗なし' if kind == 'progress_stall'
             else '### 月の切り札未購入' if kind == 'merchant_cards_unbought'
             else '### 帰還Yジャンプの失敗'),
            '',
            f"- 署名: {fault.get('signature') or '不明'}",
            f"- 再発: {fault.get('count')}回 / 初回 {_clock(fault.get('first_at'))}"
            f" / 最終 {_clock(fault.get('last_at'))} / window {fault.get('window_s')}秒",
            f"- 詳細: {_md(fault.get('detail'))}",
            *([f"- 窓の進行: 月 {progress.get('month_start') or '不明'} → {progress.get('month_end') or '不明'}",
                f"- 窓の戦闘: {battles.get('started')} 開始 / 勝 {battles.get('wins')} / 敗 {battles.get('losses')} / 未分類 {battles.get('unclassified')}",
                f"- 窓内の月進行: {progress.get('months_advanced') if progress.get('months_advanced') is not None else '不明'}"]
              if kind == 'progress_stall' else []),
            *(["- 判定規則: 実測で全販売切り札が満タンと証明できる場合だけ起票を控える。"
               "切り札状態やラインナップが不明なら、その不明状態自体を直すべき欠陥なので起票を阻害しない。"]
              if kind == 'merchant_cards_unbought' else []),
            '',
        ]
    if stall:
        body += [
            '### コーナー停止',
            '',
            f"- 理由: {stall.get('reason')} / 無変化 {stall.get('unchanged_seconds')}秒"
            f" / actions {stall.get('actions_sent')} / phase {stall.get('phase') or '不明'}",
            f"- ラン: {stall.get('runtime_id')} / generation {stall.get('generation')}"
            f" / bot {stall.get('bot_version') or '不明'}",
            f"- 章/月: ch{stall.get('chapter')} {stall.get('month')}"
            f" / rotation_request_id {stall.get('rotation_request_id') or 'なし'}",
            f"- terminal evidence: {stall.get('terminal_evidence')}",
            *([f"- 無入力 owner: screen {silence.get('screen') or '不明'}"
               f" / phase {silence.get('phase') or '不明'}"
               f" / owners {silence.get('owners')}"
               f" / plan {silence.get('active_plan') or 'なし'}"]
              if (silence := stall.get('input_silence')) else []),
            '',
        ]
    if recall:
        body += [
            '### 帰還手段',
            '',
            f"- 選択: {recall.get('choice')} / 期待: 全体マップ（Y）で自軍城へ直接戻る",
            f"- 現在: {recall.get('current')} / move: {recall.get('move')}",
            f"- 将軍: {recall.get('general') or '不明'} / 帰還先: {recall.get('goal') or '不明'}"
            f" / 野営: {recall.get('camp')} / stage: {recall.get('stage') or '不明'}",
            f"- Yジャンプ: y_jumps {recall.get('y_jumps')} / y_jumped {recall.get('y_jumped')}",
            f"- 理由: {recall.get('reason') or '不明'}",
            '',
        ]
    if boss_month:
        body += [
            '### ボスフェーズ月次',
            '',
            f"- ボス: {boss_month.get('boss_name') or 'ボス'}"
            f" / 残り: {', '.join(boss_month.get('bosses') or [])}",
            f"- 月内ボス出撃: {boss_month.get('departures')}"
            f" / launch_events {boss_month.get('launch_events')}",
            f"- フェーズ開始: {boss_month.get('started_at')}"
            f" / 観測 {boss_month.get('observations')}回",
            f"- 月内フェーズ: {boss_month.get('in_month_s')}秒"
            f" / 観測 {boss_month.get('in_month_observations')}回"
            + ('' if boss_month.get('phase_sufficient')
               else '（出撃猶予不足・docich#5120）'),
            '',
        ]
    if chikujou:
        body += [
            '### 築城',
            '',
            f"- 結果: {chikujou.get('outcome')} / 決定: {BT}{chikujou.get('decision')}{BT}"
            f" / 月: {chikujou.get('month')}",
            f"- 所持金: {chikujou.get('gold')} / 必要残し: {chikujou.get('reserve')}"
            f" / 状態: {chikujou.get('shop_status')}",
            f"- 未試行の候補: {chikujou.get('staffed_candidates') or chikujou.get('candidates')}",
            f"- 試行済み: {chikujou.get('tried')} / 増築済み: {chikujou.get('upgrades')}",
            f"- 理由: {chikujou.get('reason') or '不明'}",
            *([f"- 保留: {_CHIKUJOU_HOLD_LABELS.get(chikujou['held_for'], chikujou['held_for'])}"
                '（卵/募集の未決で築城を開かない fail-closed 設計・docich#5045）']
               if chikujou.get('held_for') else []),
            *(['- 築城行の読取り: 不可（有限回の再観測後も未読・docich#5079/#5097）']
               if chikujou.get('menu_unreadable') else []),
            *(['- 築城資金の確認: 未完了（所持金または必要予約を有限回待っても未読・docich#5186）']
               if chikujou.get('affordability_unverified') else []),
            '',
        ]
        terminal = chikujou.get('terminal_diagnostic')
        if terminal:
            def joined(key):
                return ' / '.join(terminal.get(key) or []) or '不明'
            visible = joined('visible')
            seen = joined('seen')
            missing = joined('missing')
            unseen = joined('unseen')
            scrolls = terminal.get('scrolls')
            stalled = terminal.get('stalled')
            records = terminal.get('scroll_trace') or []
            body += [
                f"- 最終保留理由: {terminal.get('deviation_reason') or '不明'}"
                f" / {terminal.get('reason') or '不明'}",
                f"- 最終可視行: {visible} / scrolls: {scrolls if scrolls is not None else '不明'}"
                f" / stalled: {stalled if stalled is not None else '不明'}",
                f"- 選択/方向/方式: {terminal.get('selected') or '不明'}"
                f" / {terminal.get('direction') or '不明'} / {terminal.get('mode') or '不明'}",
                f"- 走査済み: {seen} / 未確認候補: {missing} / 一覧未出現: {unseen}",
                f"- スクロール証跡: {len(records)}件"
                + (f" / 最新: {records[-1].get('action') or '不明'}"
                   f" [{ ' / '.join(records[-1].get('visible') or []) or '不明'}]"
                   if records else ''),
                *[f"  - scroll: action={entry.get('action') or '不明'}"
                  f" direction={entry.get('direction') or '不明'}"
                  f" visible={entry.get('visible') or []}"
                  f" selected={entry.get('selected') or '不明'}"
                  for entry in records[-4:]],
                f"- 最終画面: {terminal.get('screen_kind') or '不明'}"
                f" / {terminal.get('text') or '文言なし'}",
            ]
        body.append('')
    if stay:
        body += [
            '### 野営放置',
            '',
            f"- 将軍: {stay.get('general')} / 継続: {stay.get('months')}ヶ月"
            f" / 初回: {stay.get('first_month')} ({stay.get('first_tick')})",
            f"- HP: {stay.get('hp')}/{stay.get('max_hp')} / 卵: {stay.get('egg')}"
            f" / 壊れ: {bool(stay.get('broken'))} / 状態: {stay.get('status_text') or '不明'}",
            f"- 城候補: {stay.get('castle_candidate') or '不明'}"
            f" / 最終観測tick: {stay.get('last_tick')}",
        ]
        recall_attempts = record.get('recall_attempts')
        if isinstance(recall_attempts, list) and recall_attempts:
            body.append('- 帰還の試行（直近30分）:')
            for attempt in recall_attempts[:5]:
                if isinstance(attempt, dict):
                    body.append(f"  - {attempt.get('decision') or '不明'}"
                                f" [{attempt.get('resulting_event') or '-'}]"
                                f": {attempt.get('reason') or '理由なし'}")
        else:
            body.append('- 帰還の試行（直近30分）: 記録なし——キューインすら起きていないか月またぎで窓外')
        body.append('')
    if sortie_cards:
        carried_observed = sortie_cards.get('carried_observed') is True
        body += [
            '### 切り札の非携行' if carried_observed else '### 切り札の携行未確認',
            '',
            f"- 将軍: {sortie_cards.get('general') or '不明'} / step: {sortie_cards.get('step') or '不明'}"
            f" / purpose: {sortie_cards.get('purpose') or '不明'}",
            f"- 出撃元: {sortie_cards.get('source') or '不明'}"
            f" / 対象: {sortie_cards.get('target') or '不明'}",
            f"- 在庫: {sortie_cards.get('inventory')} / 携行: {'なし' if carried_observed else '未確認'}"
            f" / 計画cards: {sortie_cards.get('planned_cards')}",
            *(["- 型: 計画はあるが実測kitが空（デプロイの選択・確認の失敗）"]
               if carried_observed and sortie_cards.get('planned_cards') else
               ["- 型: 計画が空（自動携行の対象・v1448 以降）"]
               if carried_observed else
               ["- 型: 出撃確認の実測レシートなし。非携行とは断定できず、自動Issue化しない"]),
            f"- 決定: {sortie_cards.get('decision')} / 理由: {sortie_cards.get('reason') or '不明'}",
        ]
        for entry in (sortie_cards.get('autocarry_empty') or [])[:3]:
            if entry.get('detail_missing'):
                body += ['- 出撃時の自動携行評価: 記録あり・detail なし（v2111 初期の帳簿）']
                continue
            skip = entry.get('skip_reasons')
            skip_text = ' / '.join(f"{name}:{why}" for name, why in sorted((skip or {}).items())) or 'なし'
            body += [
                f"- 出撃時の自動携行評価（{entry.get('path') or '不明'}）:"
                f" 在庫 {entry.get('stock')} / 除外理由 {skip_text}"
                f" / spent {entry.get('spent')} / dropped {entry.get('dropped')}"
                + (f" / fixed {entry.get('fixed')}" if entry.get('fixed') else ''),
            ]
        if not (sortie_cards.get('autocarry_empty') or []):
            body += [
                '- 出撃時の自動携行評価: 当月の記録に cards_autocarry_empty なし'
                '（出撃が窓の外・在庫なし・または経路未到達）',
            ]
        body.append('')
    if battle_menu:
        body += [
            '### 戦闘Bメニュー',
            '',
            f"- 将軍: {battle_menu.get('general') or '不明'} / step: {battle_menu.get('step') or '不明'}"
            f" / side: {battle_menu.get('side') or '不明'}",
            f"- 開閉: {battle_menu.get('opened_at')} → {battle_menu.get('closed_at')}"
            f"（{battle_menu.get('duration_s')}秒） / 実行: なし",
            f"- HP: ally {battle_menu.get('ally_hp')} / enemy {battle_menu.get('enemy_hp')}",
            f"- 閉じた決定: {battle_menu.get('close_decision')}"
            f" / 理由: {battle_menu.get('close_reason') or '不明'}",
            '',
        ]
    if battle and kind == 'boss_entry_eggs_unused':
        resource_names = _boss_entry_resource_names(battle.get('resources'))
        body += [
            f"### ボス突入で{resource_names}を使わず終了",
            '',
            f"- 将軍: {battle.get('general') or '不明'} / 卵 {battle.get('egg_uses')}個"
            f" ({battle.get('egg_source') or '不明'})",
            f"- {resource_names}の使用決定なしで {battle.get('observed_seconds')}秒 / 勝敗は未観測",
            _diag_frames_line(record),
            '',
        ]
    elif battle and kind == 'boss_entry_panel_unread':
        resource_names = _boss_entry_resource_names(battle.get('resources'))
        body += [
            '### ボス戦の画面を読めず終了',
            '',
            f"- 将軍: {battle.get('general') or '不明'} / 卵 {battle.get('egg_uses')}個"
            f" ({battle.get('egg_source') or '不明'})",
            f"- 戦闘の決定行 {battle.get('battle_rows')}件で敵名・HP・メニュー測定は一度も読めず"
            f" / {resource_names}の使用決定なしで {battle.get('observed_seconds')}秒 / 勝敗は未観測",
            f"- 資源温存の判断ミスではなくパネル未読が上位原因（diag frame を確認）",
            _diag_frames_line(record),
            '',
        ]
    elif battle and kind == 'blind_a_streak':
        body += [
            '### 読めない画面でAを連打',
            '',
            f"- phase: {battle.get('phase')} / 画面: {battle.get('screen_kind')}"
            f" / A {battle.get('a_presses')}回 {battle.get('streak_seconds')}秒"
            f" / 画面の種類は未特定",
            _diag_frames_line(record),
            '',
        ]
    elif battle:
        body += [
            '### 戦闘結果',
            '',
            f"- 結果: {battle.get('outcome')} / 決定: {BT}{battle.get('decision')}{BT}",
            f"- 将軍: {battle.get('general') or '不明'} / 敵: {battle.get('enemy') or '不明'}"
            f" / 城: {battle.get('castle') or '不明'} / side: {battle.get('side') or '不明'}",
            f"- HP: ally {battle.get('ally_hp')} / enemy {battle.get('enemy_hp')}",
            f"- 卵残数: {battle.get('egg_uses')} / 切り札: 選択 {battle.get('cards_selected')}"
            f" / 使用 {battle.get('cards_used')} / 残り {battle.get('cards_remaining')}"
            f" / pending {battle.get('card_pending')}",
            f"- 卵の証拠: 台帳のみ {bool(battle.get('egg_ledger_only'))} (egg_ledger_only)"
            f" / 台帳値 {battle.get('egg_uses_ledger')} (egg_uses_ledger)"
            f" / 選択 {battle.get('egg_selected')} (egg_selected)"
            f" / この戦闘の召喚 {bool(battle.get('egg_summon_seen'))} (egg_summon_seen)"
            f" / menu未読 {bool(battle.get('egg_menu_unread_seen'))} (egg_menu_unread_seen)"
            f" / menu使用不可 {bool(battle.get('egg_menu_unavailable_seen'))} (egg_menu_unavailable_seen)",
            # docich#7432: total_cap 救済再召喚がどのゲートで止まったかの内訳。
            # dying=False なら危険HP未計測、visible_row=False なら白行が
            # 見えず、last_resort_used=True なら戦闘1回枠を消費済み。
            *([f"- 救済再召喚のゲート: block {battle['egg_last_resort_gates'].get('block')}"
               f" / 危険HP計測 {battle['egg_last_resort_gates'].get('dying')}"
               f" / 白行可視 {battle['egg_last_resort_gates'].get('visible_row')}"
               f" / 枠消費済み {battle['egg_last_resort_gates'].get('last_resort_used')}"
               f" (egg_last_resort_gates)"]
              if isinstance(battle.get('egg_last_resort_gates'), dict) else []),
            f"- 結果の根拠: {battle.get('outcome_source') or '不明'} (outcome_source)",
            *([f"- 残資源（消費確定不能・署名未校正）: {battle.get('cards_unconfirmed_egg_drop')}"]
              if battle.get('cards_unconfirmed_egg_drop') else []),
            *([f"- 使用未分類（告知未校正）: {battle.get('cards_unclassified')}"]
              if battle.get('cards_unclassified') else []),
            *([f"- 消費未確認の使用試行: {battle.get('cards_attempted')}"]
              if battle.get('cards_attempted') else []),
            *([f"- 消費未確認の再選択: {battle.get('cards_spend_retry')}"]
              if battle.get('cards_spend_retry') else []),
            f"- 退却選択: {bool(battle.get('retreat_selected'))} / 理由: {battle.get('reason') or '不明'}",
            '',
        ]
    if sortie:
        body += [
            '### 出撃失敗 / キャンセル',
            '',
            f"- 結果: {sortie.get('outcome')} / 決定: {BT}{sortie.get('decision')}{BT}",
            f"- step: {sortie.get('step') or '不明'}",
            f"- 将軍: {sortie.get('general') or '不明'} / 出撃元: {sortie.get('source') or '不明'}"
            f" / 対象: {sortie.get('target') or '不明'} / 目的: {sortie.get('purpose') or '不明'}",
            f"- 理由: {sortie.get('reason') or '不明'} ({sortie.get('reason_code')})"
            f" / misses: {sortie.get('misses')}",
            *([f"- 城所有の変化（直近15分）: "
               + ' / '.join(
                   f"{row.get('decision')} {row.get('castle')}"
                   + (f"（キャンセル{abs(float(row['seconds_before_cancel'])):.0f}秒{'前' if float(row['seconds_before_cancel']) >= 0 else '後'}）"
                      if type(row.get('seconds_before_cancel')) in (int, float) else '')
                   for row in sortie['castle_events'])]
              if isinstance(sortie.get('castle_events'), list) and sortie['castle_events'] else []),
            '',
        ]
    if camp:
        body += [
            ('### 野営の崖離脱移動' if camp.get('escape_move') else '### キャンプ帰還'),
            '',
            f"- 結果: {camp.get('outcome')} / 決定: {BT}{camp.get('decision')}{BT}",
            f"- 将軍: {camp.get('general') or '不明'} / 野営: {camp.get('camp')} / 帰還先: {camp.get('castle') or '不明'}",
            f"- 理由: {camp.get('reason') or '不明'} ({camp.get('reason_code')})",
            f"- stage: {camp.get('stage') or '不明'} / steps: {camp.get('steps')}"
            f" / status: {camp.get('resulting_event') or '不明'}"
            f" / escape_move: {bool(camp.get('escape_move'))}"
            f" / target_cell: {camp.get('target_cell')}"
            f" / camp_world: {camp.get('camp_world')}"
            f" / boss_cell: {camp.get('boss_cell')}"
            f" / screen: {camp.get('screen') or '不明'}"
            f" / input_receipt_confirmed: {bool(camp.get('input_receipt_confirmed'))}"
            f" / picker_closed: {bool(camp.get('picker_closed'))}"
            f" / interrupted: {bool(camp.get('interrupted'))}",
            *([f"- Yジャンプ: attempt {camp['y_jump'].get('attempt')} / active {camp['y_jump'].get('active')}"
               f" / seen {camp['y_jump'].get('seen')} / moves {camp['y_jump'].get('moves')}"
               f" / wait {camp['y_jump'].get('wait')} / age {camp['y_jump'].get('age')}"
               f" / last_result {camp['y_jump'].get('last_result') or 'なし'}"]
              if isinstance(camp.get('y_jump'), dict) else []),
            *([f"- 砦観測: menu {camp.get('fort_menu_observations') or 0} / list {camp.get('fort_list_observations') or 0}"
               f" / status {camp.get('fort_status_observations') or 0} / status一致 {camp.get('fort_status_reads') or 0}",
               f"- 最終画面: {camp.get('screen') or '不明'} / 将軍照合 {camp.get('general') or '不明'} → {camp.get('observed_general') or '不明'}"
               f" / 文言: {_md(camp.get('screen_text') or 'なし')}"
               ] if any(camp.get(key) is not None for key in
                        ('fort_menu_observations', 'fort_list_observations', 'fort_status_observations')) else []),
            *([f"- 未分類画面: kind {BT}{camp.get('screen') or '不明'}{BT}"
               f" / 文言: {_md(camp.get('screen_text') or 'なし')}"]
              if camp.get('resulting_event') == 'unclassified_screen_closed'
              and not any(camp.get(key) is not None for key in
                          ('fort_menu_observations', 'fort_list_observations', 'fort_status_observations'))
              else []),
            '',
        ]
    if boss:
        body += [
            '### ボスフェーズ',
            '',
            f"- ボス: {boss.get('boss_name') or 'ボス'} / 対象: {', '.join(boss.get('bosses') or [])}",
            f"- 継続: {round(float(boss.get('observed_s') or 0), 1)}秒 / 観測 {boss.get('observations')}回"
            f" / max gap {round(float(boss.get('max_gap_s') or 0), 1)}秒",
            f"- ボス戦闘: {boss.get('battle_count')} / battle_start 全体: {boss.get('battle_starts')}",
            f"- ボスHP観測: {bool(boss.get('boss_hp_seen') or boss.get('boss_hp_history_count'))}"
            f" / 残りボス城: {', '.join(boss.get('bosses') or [])}",
            *([f"- 実測突入: {boss_entry.get('general') or '不明'} / {boss_entry.get('castle') or '不明'}"
                f" / 経過 {round(float(boss_entry.get('age_s') or 0), 1)}秒"
                f" / 待機上限 {boss_entry.get('grace_s')}秒"
                f" / source {boss_entry.get('source') or '不明'}"]
               if boss_entry else []),
            '',
        ]
    body.append('### 直前の決定' if (camp or sortie or battle or stay or chikujou or recall
                                     or stall or battle_menu or sortie_cards) else
                ('### ボスフェーズの決定' if kind in ('boss_month_zero_sortie',
                                                     'boss_month_zero_unverified')
                 else '### フェーズ中の決定' if kind == 'boss_phase_no_battle'
                 else '### 月内の決定'))
    body.append('')
    rows, filtered = _timeline(record)
    if filtered:
        body.append('定常的な保留（situation_held など）は決定内訳に集計し、ここでは省略する。')
        body.append('')
    body += [
        '| 時刻 | 決定 | step | 将軍 | 対象 | 理由 |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for row in rows:
        body.append(f"| {_clock(row.get('at'))} | {_cell(row.get('decision'))} | {_cell(row.get('chart_step'))} | {_md(row.get('general'))} | {_md(row.get('target'))} | {_reason_with_metric(row)} |")
    body += ['', '### 現在の計画' if (camp or sortie or battle or stay or chikujou or recall
                                     or stall or battle_menu or sortie_cards or boss_month
                                     or kind == 'boss_phase_no_battle')
             else '### 前月の計画', '',
             '| step | 状態 | 目的 | 出撃元 | 対象 | 将軍 |',
             '| --- | --- | --- | --- | --- | --- |']
    plan = record.get('plan') or {}
    orders = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    chart_orders = ((plan.get('chart_plan') or {}).get('orders') or [])
    detail = {row.get('step'): row for row in chart_orders if isinstance(row, dict)}
    for step, status in list(orders.items())[:30]:
        row = detail.get(step) or {}
        body.append(f"| {_cell(step)} | {_md(status)} | {_md(row.get('purpose'))} | {_md(row.get('source'))} | {_md(row.get('target'))} | {_md(row.get('general'))} |")
    body += ['', '### 世界状態', '']
    world = record.get('world') or {}
    body.append(f"- 所持金: {world.get('gold')}")
    body.append(f"- 奪取: {', '.join(world.get('captured') or []) or 'なし'}")
    body.append(f"- 失城: {', '.join(world.get('lost') or []) or 'なし'}")
    garrison = world.get('garrison') or {}
    body.append('- 在城: ' + (' / '.join(f"{castle}({len(names)})"
                                         for castle, names in garrison.items()) or '未確認'))
    in_flight = world.get('sorties') or {}
    if in_flight:
        body.append('- 行軍中: ' + ', '.join(
            f"{step}:{row.get('status')}({row.get('age_ticks')}t)"
            for step, row in list(in_flight.items())[:8]))
    body += ['', '### 決定内訳', '']
    counts = (record.get('decisions') or {}).get('counts') or {}
    body.append(' / '.join(f"{BT}{name}{BT}:{count}" for name, count in list(counts.items())[:20]))
    after = record.get('after') or {}
    if after:
        body += ['', '### 翌5分', '',
                 f"- 決定 {after.get('decisions')}件 / 出撃 {after.get('departures')}件 / 回復: {'yes' if after.get('recovered') else 'no'} / 初出撃まで {after.get('first_launch_seconds')}秒{'（early seal）' if after.get('early') else ''}"]
    body += ['', '### 証拠', '',
             f"- runtime: {BT}{(record.get('evidence') or {}).get('runtime_dir')}{BT}",
             f"- decisions: {BT}{(record.get('evidence') or {}).get('decisions')}{BT} / events: {BT}{(record.get('evidence') or {}).get('events')}{BT}",
             f"- frames: {BT}{(record.get('evidence') or {}).get('frames')}{BT}",
             f"- incident_id: {BT}{record.get('incident_id')}{BT}",
             '', '<details><summary>JSON</summary>', '',
             f"{BT * 3}json",
             json.dumps(record, ensure_ascii=False, sort_keys=True, indent=1)[:24000],
             f"{BT * 3}", '', '</details>']
    return '\n'.join(body)


def render_comment(record):
    """Compact recurrence comment for an existing open issue."""
    if record.get('kind') == 'soren_deadline_misplacement':
        event = record.get('soren_event') or {}
        actual = event.get('actual_new_piece') or {}
        lower = event.get('best_lower_alternative') or {}
        merge = event.get('best_merge_alternative') or {}
        alternative = ''
        if lower:
            alternative = f"安全x={lower.get('x')} top={lower.get('top_y')}"
        elif merge:
            alternative = f"併合x={merge.get('x')} top={merge.get('top_y')}"
        else:
            alternative = '代替詳細は本文JSON参照'
        return '\n'.join([
            *_issue_markers(record),
            '### 再発: 安全な配置先があるのにデッドライン超過へドロップ',
            '',
            f"- turn: {event.get('turn')} / x={event.get('decision_x')}"
            f" / piece type={actual.get('type')} / top={actual.get('top_y')}",
            f"- 発生: {_occurred_at(record.get('created_at')) or '不明'}",
            f"- 代替: {alternative}",
            f"- 検証: {event.get('verification') or '不明'}",
            f"- incident_id: {BT}{record.get('incident_id')}{BT}",
        ])
    if record.get('kind') == 'battle_card_at_hp1':
        battle = record.get('battle_event') or {}
        return '\n'.join([
            *_issue_markers(record),
            '### 再発: ボス戦以外の相手HP1で切り札を使用',
            '',
            f"- 札: {record.get('card')}",
            f"- 章: ch{record.get('chapter')} {record.get('month')}",
            f"- 戦闘: {battle.get('ally') or '不明'} vs {battle.get('enemy') or '不明'}"
            f" / 城: {battle.get('castle') or '不明'}",
            f"- 時刻: {_clock(battle.get('at'))}",
            f"- incident_id: {BT}{record.get('incident_id')}{BT}",
        ])
    if record.get('kind') == 'card_miss':
        battle = record.get('battle_event') or {}
        return '\n'.join([
            *_issue_markers(record),
            f"### 再発: 敵召喚獣戦/ボス戦で切り札未使用",
            '',
            f"- 札: {record.get('card')}",
            f"- 章: ch{record.get('chapter')} {record.get('month')}",
            f"- 戦闘: {battle.get('ally') or '不明'} vs {battle.get('enemy') or '不明'}"
            f" / 城: {battle.get('castle') or '不明'}",
            f"- 時刻: {_clock(battle.get('at'))}",
            f"- incident_id: {BT}{record.get('incident_id')}{BT}",
        ])
    fault = record.get('fault') or {}
    if record.get('kind') in ('brain_error', 'y_jump_stall', 'progress_stall', 'merchant_cards_unbought'):
        kind = record.get('kind')
        label = ('brain例外' if kind == 'brain_error'
                 else '30分間の進捗なし' if kind == 'progress_stall'
                 else '月の切り札未購入' if kind == 'merchant_cards_unbought'
                 else '帰還Yジャンプ失敗')
        return '\n'.join([
            *_issue_markers(record),
            f"### 再発: {label}",
            '',
            f"- 署名: {fault.get('signature') or '不明'}",
            f"- 章: ch{record.get('chapter')} {record.get('month') or ''}",
            f"- 再発: {fault.get('count')}回 / 初回 {_clock(fault.get('first_at'))}"
            f" / 最終 {_clock(fault.get('last_at'))}",
            f"- 詳細: {_md(fault.get('detail'))}",
            f"- incident_id: {BT}{record.get('incident_id')}{BT}",
        ])
    month = record.get('month_summary') or {}
    sorties = record.get('sorties') or {}
    labels = [SIGNAL_LABELS.get(name, name) for name in record.get('signals') or []]
    after = record.get('after') or {}
    boss = record.get('boss_phase') or {}
    lines = [
        *_issue_markers(record),
        f"### 再発: ch{record.get('chapter')} {record.get('month')}",
        '',
        f"- 判定: **{record.get('kind')}** ({BT}{record.get('confidence')}{BT})",
        f"- 出撃: 確定 {sorties.get('confirmed')} / 発射 {sorties.get('departures')}"
        f" / order_start {sorties.get('order_start')}",
        f"- シグナル: {' / '.join(labels) if labels else '未分類'}",
        f"- 月: 観測 {month.get('observations')}回 / {round(float(month.get('duration_s') or 0), 1)}秒"
        f" / max gap {round(float(month.get('max_gap_s') or 0), 1)}秒",
        f"- incident_id: {BT}{record.get('incident_id')}{BT}",
    ]
    camp = record.get('camp_event') or {}
    sortie = record.get('sortie_event') or {}
    battle = record.get('battle_event') or {}
    stay = record.get('camp_stay') or {}
    chikujou = record.get('chikujou_event') or {}
    recall = record.get('recall_event') or {}
    stall = record.get('corner_stall') or {}
    battle_menu = record.get('battle_menu') or {}
    sortie_cards = record.get('sortie_event') or {}
    boss_month = record.get('boss_month') or {}
    no_input = record.get('no_input_fallback') or {}
    if record.get('kind') == 'sortie_without_cards':
        lines.insert(5, f"- 切り札: 在庫 {sortie_cards.get('inventory')}"
                        f" / 携行なし / {sortie_cards.get('general') or '不明'}")
    elif record.get('kind') == 'battle_menu_wasted':
        lines.insert(5, f"- 戦闘Bメニュー: {battle_menu.get('duration_s')}秒"
                        f" / 実行なし / {battle_menu.get('general') or '不明'}"
                        f" / close {battle_menu.get('close_decision')}")
    elif record.get('kind') == 'corner_stalled':
        lines.insert(5, f"- 停止: {stall.get('reason')}"
                        f" / 無変化 {stall.get('unchanged_seconds')}秒"
                        f" / g{stall.get('generation')}")
    elif record.get('kind') == 'recall_kikan_selected':
        lines.insert(5, f"- 帰還: {recall.get('choice')} / goal {recall.get('goal')}"
                        f" / {recall.get('general') or '不明'}")
    elif record.get('kind') in ('boss_month_zero_sortie', 'boss_month_zero_unverified'):
        lines.insert(5, f"- ボス月次: {boss_month.get('departures')}"
                        f" / {boss_month.get('boss_name') or 'ボス'}")
    elif record.get('kind') in ('chikujou_available_at_end', 'chikujou_cancelled_with_resources'):
        lines.insert(5, f"- 築城: {chikujou.get('outcome')} / gold {chikujou.get('gold')}"
                        f" / reserve {chikujou.get('reserve')}"
                        f" / 候補 {chikujou.get('staffed_candidates')}"
                        + (f" / 保留 {chikujou.get('held_for')}" if chikujou.get('held_for') else '')
                        + (' / 資金確認未完了' if chikujou.get('affordability_unverified') else ''))
    elif record.get('kind') == 'camp_abandoned':
        lines.insert(5, f"- 野営: {stay.get('months')}ヶ月 / {stay.get('general')}"
                        f" / first {stay.get('first_tick')}")
    elif record.get('kind') == 'blind_a_streak':
        lines.insert(5, f"- 読めない画面でA連打: phase {battle.get('phase')} / 画面 {battle.get('screen_kind')}"
                        f" / {battle.get('a_presses')}回 {battle.get('streak_seconds')}秒"
                        f" / 画面の種類は未特定")
    elif record.get('kind') == 'no_input_fallback':
        lines.insert(5, f"- 画面: {no_input.get('screen') or '不明'} / phase {no_input.get('phase') or '不明'}"
                        f" / 無入力 {no_input.get('frozen_observations')}回")
    elif record.get('kind') == 'boss_entry_eggs_unused':
        resource_names = _boss_entry_resource_names(battle.get('resources'))
        lines.insert(5, f"- ボス突入: {battle.get('general') or '不明'} / 卵 {battle.get('egg_uses')}個"
                        f" ({battle.get('egg_source')}) / {resource_names}の使用決定なし"
                        f" {battle.get('observed_seconds')}秒 / 勝敗は未観測")
    elif record.get('kind') == 'boss_entry_panel_unread':
        resource_names = _boss_entry_resource_names(battle.get('resources'))
        lines.insert(5, f"- ボス突入: {battle.get('general') or '不明'} / 卵 {battle.get('egg_uses')}個"
                        f" ({battle.get('egg_source')}) / 戦闘行 {battle.get('battle_rows')}件で敵名・HP・メニュー測定も未読"
                        f" / {resource_names}の使用決定なし {battle.get('observed_seconds')}秒 / 勝敗は未観測")
    elif record.get('kind') in ('battle_retreat_with_resources', 'battle_loss_with_resources'):
        lines.insert(5, f"- 戦闘: {battle.get('outcome')} / 資源 {battle.get('resources')}"
                        f" / {battle.get('general') or '不明'}")
        lines.insert(6, f"- 卵の証拠: 台帳のみ {bool(battle.get('egg_ledger_only'))}"
                        f" (egg_ledger_only) / 台帳値 {battle.get('egg_uses_ledger')}"
                        f" (egg_uses_ledger) / 選択 {battle.get('egg_selected')}"
                        f" (egg_selected) / 結果の根拠"
                        f" {battle.get('outcome_source') or '不明'} (outcome_source)")
    elif record.get('kind') in ('sortie_failed', 'sortie_cancelled'):
        lines.insert(5, f"- 出撃: {sortie.get('outcome')} / {sortie.get('reason_code')}"
                        f" / {sortie.get('general') or sortie.get('step_local') or '不明'}")
    elif record.get('kind') in ('camp_recall_failed', 'camp_recall_cancelled',
                                'camp_recall_unconfirmed', 'camp_escape_move_unconfirmed'):
        label = '崖離脱' if camp.get('escape_move') else 'キャンプ'
        lines.insert(5, f"- {label}: {camp.get('outcome')} / {camp.get('reason_code')}"
                        f" / status {camp.get('resulting_event') or '不明'}"
                        f" / 将軍 {camp.get('general') or '不明'}")
    elif record.get('kind') == 'boss_phase_no_battle':
        lines.insert(5, f"- ボス: {boss.get('boss_name') or 'ボス'}"
                        f" / 継続 {round(float(boss.get('observed_s') or 0), 1)}秒")
    else:
        lines.insert(-1, f"- 翌5分: 出撃 {after.get('departures')}"
                         f" / 回復 {'yes' if after.get('recovered') else 'no'}")
    return '\n'.join(lines)


def _issue_title(record):
    kind = record.get('kind')
    if kind == 'soren_deadline_misplacement':
        event = record.get('soren_event') or {}
        turn = event.get('turn')
        where = f"turn{turn}" if turn is not None else 'turn不明'
        return f"[ソ連ゲーム] 安全な配置先があるのにデッドライン超過へドロップ ({where})"[:100]
    if kind == 'battle_card_at_hp1':
        battle = record.get('battle_event') or {}
        where = battle.get('enemy') or battle.get('castle') or '戦闘'
        return (f"[半熟英雄] ボス戦以外の相手HP1で切り札を使用: {record.get('card')} "
                f"(ch{record.get('chapter')} {where})")[:100]
    if kind == 'card_miss':
        battle = record.get('battle_event') or {}
        where = battle.get('castle') or battle.get('enemy') or '戦闘'
        return (f"[半熟英雄] 敵召喚獣戦/ボス戦で切り札未使用: {record.get('card')} "
                f"(ch{record.get('chapter')} {where})")[:100]
    if kind == 'sortie_without_cards':
        event = record.get('sortie_event') or {}
        who = event.get('general') or event.get('step') or '将軍不明'
        return (f"[半熟英雄] 切り札在庫があるのに非携行で出撃: ch{record.get('chapter')} {who}")[:100]
    if kind == 'sortie_kit_unconfirmed':
        event = record.get('sortie_event') or {}
        who = event.get('general') or event.get('step') or '将軍不明'
        return (f"[半熟英雄] 切り札の携行を確認できず: ch{record.get('chapter')} {who}")[:100]
    if kind == 'battle_menu_wasted':
        menu = record.get('battle_menu') or {}
        who = menu.get('general') or menu.get('step') or '将軍不明'
        return (f"[半熟英雄] 戦闘Bメニューを無駄に開閉: ch{record.get('chapter')} {who}")[:100]
    if kind == 'game_over':
        over = record.get('game_over') or {}
        runtime_id = over.get('runtime_id') or 'runtime不明'
        chapter = record.get('chapter')
        where = f"ch{chapter} " if type(chapter) is int else ''
        return (f"[半熟英雄] ゲームオーバー: {where}{runtime_id}")[:100]
    if kind == 'corner_stalled':
        stall = record.get('corner_stall') or {}
        label = ('画面停滞' if stall.get('reason') == 'screen_stalled' else '入力停滞')
        return (f"[半熟英雄] {label}でコーナー停止: ch{record.get('chapter')} "
                f"g{stall.get('generation')}")[:100]
    if kind == 'recall_kikan_selected':
        recall = record.get('recall_event') or {}
        who = recall.get('general') or recall.get('goal') or '将軍不明'
        return (f"[半熟英雄] 帰還で「きかん」を選択: ch{record.get('chapter')} {who}")[:100]
    if kind in ('boss_month_zero_sortie', 'boss_month_zero_unverified'):
        boss_month = record.get('boss_month') or {}
        boss = boss_month.get('boss_name') or 'ボス'
        return (f"[半熟英雄] ボスフェーズで月内ボス出撃ゼロ: ch{record.get('chapter')} "
                f"{boss}")[:100]
    if kind in ('chikujou_available_at_end', 'chikujou_cancelled_with_resources'):
        label = ('築城可能なまま月一終了' if kind == 'chikujou_available_at_end'
                 else '築城可能なのにキャンセル')
        event = record.get('chikujou_event') or {}
        return (f"[半熟英雄] {label}: ch{record.get('chapter')} {event.get('month') or ''}")[:100]
    if kind == 'camp_abandoned':
        stay = record.get('camp_stay') or {}
        return (f"[半熟英雄] 野営放置: ch{record.get('chapter')} "
                f"{stay.get('general') or '将軍不明'} ({stay.get('months')}ヶ月)")[:100]
    if kind == 'no_input_fallback':
        stall = record.get('no_input_fallback') or {}
        where = stall.get('screen') or '不明'
        phase = stall.get('phase') or '不明'
        return (f"[半熟英雄] 無入力停滞がフォールバックに到達: ch{record.get('chapter')} "
                f"{phase}/{where}")[:100]
    if kind == 'semantic_stall':
        stall = record.get('semantic_stall') or {}
        where = stall.get('screen') or '不明'
        phase = stall.get('phase') or '不明'
        return (f"[半熟英雄] 同一画面が停滞: ch{record.get('chapter')} "
                f"{phase}/{where}")[:100]
    if kind == 'blind_a_streak':
        battle = record.get('battle_event') or {}
        return (f"[半熟英雄] 読めない画面でAを連打: ch{record.get('chapter')} "
                f"{battle.get('phase') or '不明'}")[:100]
    if kind == 'boss_entry_eggs_unused':
        battle = record.get('battle_event') or {}
        who = battle.get('general') or battle.get('step') or '不明'
        resource_names = _boss_entry_resource_names(battle.get('resources'))
        return f"[半熟英雄] ボス戦で{resource_names}を使わず終了: ch{record.get('chapter')} {who}"[:100]
    if kind == 'boss_entry_panel_unread':
        battle = record.get('battle_event') or {}
        who = battle.get('general') or battle.get('step') or '不明'
        return f"[半熟英雄] ボス戦の画面を読めず終了: ch{record.get('chapter')} {who}"[:100]
    if kind in ('battle_retreat_with_resources', 'battle_loss_with_resources'):
        battle = record.get('battle_event') or {}
        resources = battle.get('resources') or []
        text = 'と'.join('卵' if name == 'egg' else '切り札' for name in resources) or '資源'
        label = f"{text}を残して{'敗北' if kind == 'battle_loss_with_resources' else '退却'}"
        who = battle.get('general') or battle.get('step') or '不明'
        return f"[半熟英雄] {label}: ch{record.get('chapter')} {who}"[:100]
    if kind in ('sortie_failed', 'sortie_cancelled'):
        sortie = record.get('sortie_event') or {}
        label = '出撃失敗' if kind == 'sortie_failed' else '出撃キャンセル'
        who = sortie.get('general') or sortie.get('step_local') or '不明'
        return f"[半熟英雄] {label}: ch{record.get('chapter')} {who}"[:100]
    if kind == 'camp_escape_move_unconfirmed':
        camp = record.get('camp_event') or {}
        where = ','.join(str(value) for value in (camp.get('camp') or [])) or '位置不明'
        return f"[半熟英雄] 野営の崖離脱移動未確認: ch{record.get('chapter')} {where}"[:100]
    if kind in ('camp_recall_failed', 'camp_recall_cancelled', 'camp_recall_unconfirmed'):
        camp = record.get('camp_event') or {}
        label = {'camp_recall_failed': 'キャンプ帰還失敗',
                 'camp_recall_cancelled': 'キャンプ帰還キャンセル',
                 'camp_recall_unconfirmed': 'キャンプ帰還未確認'}[kind]
        who = camp.get('general') or camp.get('castle') or '将軍不明'
        return f"[半熟英雄] {label}: ch{record.get('chapter')} {who}"[:100]
    if kind == 'boss_phase_no_battle':
        boss = (record.get('boss_phase') or {}).get('boss_name') or 'ボス'
        return f"[半熟英雄] ボスフェーズでボス戦闘ゼロ: ch{record.get('chapter')} {boss}"[:100]
    if kind == 'brain_error':
        fault = record.get('fault') or {}
        return (f"[半熟英雄] brain例外で入力停止が再発: ch{record.get('chapter')} "
                f"{fault.get('signature') or '不明'}")[:100]
    if kind == 'y_jump_stall':
        fault = record.get('fault') or {}
        return (f"[半熟英雄] 帰還Yジャンプ失敗が再発: ch{record.get('chapter')} "
                f"{fault.get('signature') or '不明'}")[:100]
    if kind == 'progress_stall':
        fault = record.get('fault') or {}
        return (f"[半熟英雄] 30分間 進捗なし: ch{record.get('chapter')} "
                f"{fault.get('signature') or '不明'}")[:100]
    if kind == 'merchant_cards_unbought':
        return (f"[半熟英雄] 資金十分なのに月の切り札購入なし: ch{record.get('chapter')} "
                f"{record.get('month') or ''}")[:100]
    label = PRIMARY_LABELS.get(record.get('signature'), '原因未分類')
    return f"{TITLE_PREFIX}: ch{record.get('chapter')} {label}"[:100]


class GhError(AuditError):
    pass


def _run_gh(args, *, gh=None):
    if gh is not None:
        result = gh(args)
        if isinstance(result, tuple):
            code, out, err = result
        else:
            code, out, err = 0, result or '', ''
        if code != 0:
            raise GhError((err or 'gh failed')[:200])
        return out
    if shutil.which('gh') is None:
        raise GhError('gh_not_found')
    proc = subprocess.run(['gh', *args], text=True, capture_output=True)
    if proc.returncode != 0:
        raise GhError((proc.stderr or '').strip()[:200] or 'gh_failed')
    return proc.stdout


def _gh_json(args, *, gh=None):
    raw = _run_gh(args, gh=gh)
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise GhError('gh_bad_json') from exc


def _secret_scanner():
    env = os.environ.get('AGENT_GUARDS')
    candidates = []
    if env:
        candidates.append(Path(env))
    try:
        root = Path(__file__).resolve().parents[3]
        candidates += [root.parent / 'agent-guards',
                       root.parent.parent / 'agent-guards',
                       root.parent.parent.parent / 'agent-guards',
                       # Vendored copy for the production VM timer; the
                       # workspace agent-guards above stays preferred.
                       root / 'ops' / 'vm_actions',
                       Path.cwd().parent / 'agent-guards',
                       Path.cwd() / 'agent-guards']
    except (IndexError, OSError):
        pass
    for directory in candidates:
        path = directory / 'secret_scan.py'
        if path.is_file():
            return path
    return None


def _scan_clean(path, *, scanner=None):
    if scanner is not None:
        return bool(scanner(path))
    script = _secret_scanner()
    if script is None:
        raise AuditError('secret_scan_unavailable')
    proc = subprocess.run([sys.executable, str(script), '--quiet', str(path)],
                          text=True, capture_output=True)
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    raise AuditError('secret_scan_failed')



STALE_ISSUE_MARKER = 'hanjuku-month-audit fingerprint='
STALE_RUN_RE = re.compile(r'ラン: `([^`]+)`')
STALE_CLOSE_COMMENT = (
    'この issue は旧ラン（{run}）の観測に基づくものです。'
    '現行ラン（{current}）では再現していないため、陳腐化として自動クローズしました。'
    '現行ランで同じ症状が出た場合は、新しい fingerprint で再度起票されます。'
)


def _issue_run(body):
    match = STALE_RUN_RE.search(body or '')
    return match.group(1) if match else None


def _issue_age_hours(created_at, now):
    if not isinstance(created_at, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(created_at.replace('Z', '+00:00'))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return None
    delta = dt.datetime.fromtimestamp(now, dt.timezone.utc) - stamp
    return delta.total_seconds() / 3600


def current_run_id(runtime):
    path = Path(runtime) / 'hanjuku_decisions.jsonl'
    try:
        with path.open(encoding='utf-8', errors='ignore') as stream:
            last = None
            for line in stream:
                if line.strip():
                    last = line
    except OSError:
        return None
    if not last:
        return None
    try:
        record = json.loads(last)
    except ValueError:
        return None
    decision_id = record.get('decision_id')
    if not isinstance(decision_id, str) or ':' not in decision_id:
        return None
    return decision_id.split(':', 1)[0]


def close_stale_issues(runtime, *, repo=DEFAULT_REPO, hours=24, limit=20, now=None, gh=None, dry_run=False):
    now = time.time() if now is None else float(now)
    current = current_run_id(runtime)
    if not current:
        return {'status': 'no_run'}
    issues = _issues(repo, gh=gh, state='open', fields='number,title,body,createdAt')
    closed = []
    for issue in issues:
        if len(closed) >= limit:
            break
        body = issue.get('body') or ''
        if STALE_ISSUE_MARKER not in body:
            continue
        run = _issue_run(body)
        if not run or run == current:
            continue
        age = _issue_age_hours(issue.get('createdAt'), now)
        if age is None or age < hours:
            continue
        number = issue.get('number')
        comment = STALE_CLOSE_COMMENT.format(run=run, current=current)
        if dry_run:
            closed.append({'number': number, 'run': run, 'dry_run': True})
            continue
        _run_gh(['issue', 'comment', str(number), '--repo', repo, '--body', comment], gh=gh)
        _run_gh(['issue', 'close', str(number), '--repo', repo], gh=gh)
        closed.append({'number': number, 'run': run})
    return {'status': 'closed' if closed else 'nothing', 'current_run': current, 'closed': closed}


def _gh_auth(gh=None):
    _run_gh(['auth', 'status'], gh=gh)


def _issues(repo, *, gh=None, state='open', search=None, fields=None):
    fields = fields or ('number,title,body' + (',state' if state != 'open' else ''))
    args = ['issue', 'list', '--repo', repo, '--state', state,
            '--limit', str(MAX_ISSUES), '--json', fields]
    if search:
        args += ['--search', search]
    data = _gh_json(args, gh=gh)
    return data if isinstance(data, list) else []


def _issue_comments(repo, number, *, gh=None):
    data = _gh_json(['issue', 'view', str(number), '--repo', repo,
                     '--json', 'comments'], gh=gh)
    comments = data.get('comments') if isinstance(data, dict) else None
    return comments if isinstance(comments, list) else []


def _find_issue(issues, fingerprint):
    marker = f'hanjuku-month-audit fingerprint={fingerprint}'
    for issue in issues:
        if marker in (issue.get('body') or ''):
            return issue
    return None


def _occurrence_present(comments, incident_id):
    marker = f'hanjuku-month-audit occurrence={incident_id}'
    return any(marker in (comment.get('body') or '') for comment in comments)


def file_issue(runtime, *, repo=DEFAULT_REPO, incident_id=None, dry_run=False,
               min_confidence='high', gh=None, scanner=None, now=None):
    """File or comment one sealed incident through gh; returns a result dict."""
    now = time.time() if now is None else float(now)
    if not dry_run and not runtime_issues_enabled(runtime, 'hanjuku-hero'):
        return {'status': 'disabled'}
    records = load_incidents(runtime)
    if incident_id:
        records = [row for row in records if row.get('incident_id') == incident_id]
    else:
        records = [row for row in records if row.get('auto_file') is True]
    order = {'high': 3, 'medium': 2, 'low': 1}
    records = [row for row in records
               if order.get(row.get('confidence'), 0) >= order.get(min_confidence, 3)]
    if not records:
        return {'status': 'no_incident'}
    record = records[-1]
    fingerprint = record.get('fingerprint')
    title = issue_title_for('hanjuku-hero', _issue_title(record))
    result = {'status': 'dry_run' if dry_run else 'unknown',
              'incident_id': record.get('incident_id'), 'fingerprint': fingerprint}
    if dry_run:
        result.update(title=title, body=render(record))
        return result
    _gh_auth(gh=gh)
    issues = _issues(repo, gh=gh)
    existing = _find_issue(issues, fingerprint)
    number = existing.get('number') if existing else None
    text = render_comment(record) if existing else render(record)
    if existing:
        comments = _issue_comments(repo, number, gh=gh)
        if _occurrence_present([existing, *comments], record.get('incident_id')):
            return {**result, 'status': 'already_commented', 'issue': number}
        # Only this bot's occurrence comments drive the cooldown. A human
        # comment inside the window must not delay the next auto-file. The
        # already_commented guard above deliberately stays unchanged: an
        # occurrence marker anywhere is still a duplicate.
        bot_comments = [comment for comment in comments
                        if 'hanjuku-month-audit occurrence='
                        in (comment.get('body') or '')]
        latest = max((comment.get('createdAt') or '' for comment in bot_comments),
                     default='')
        if latest:
            try:
                age = now - dt.datetime.fromisoformat(latest.replace('Z', '+00:00')).timestamp()
            except (TypeError, ValueError):
                age = None
            cooldown = COMMENT_COOLDOWN_BY_KIND.get(record.get('kind'),
                                                     COMMENT_COOLDOWN_SECONDS)
            if age is not None and 0 <= age < cooldown:
                return {**result, 'status': 'cooldown', 'issue': number}
    else:
        key = _month_key(record)
        if key is not None:
            candidates = _issues(repo, gh=gh, state='all', search=str(fingerprint))
            duplicate = _find_month_key_issue(candidates, key)
            if duplicate is not None:
                return {**result, 'status': 'duplicate_month',
                        'issue': duplicate.get('number'),
                        'month': key[1], 'first_tick': key[2]}
    with tempfile.NamedTemporaryFile('w', suffix='.md', delete=False,
                                     encoding='utf-8') as stream:
        stream.write(text)
        body_path = Path(stream.name)
    try:
        if not _scan_clean(body_path, scanner=scanner):
            raise AuditError('secret_scan_detected')
        if existing:
            out = _run_gh(['issue', 'comment', str(number), '--repo', repo,
                           '--body-file', str(body_path)], gh=gh)
            return {**result, 'status': 'commented', 'issue': number, 'url': out.strip()}
        out = _run_gh(['issue', 'create', '--repo', repo, '--title', title,
                       '--body-file', str(body_path), '--label', 'bug',
                       '--label', 'auto-generated'], gh=gh)
        return {**result, 'status': 'created', 'url': out.strip()}
    finally:
        try:
            body_path.unlink()
        except OSError:
            pass


def watch_once(state_dir, *, repo=DEFAULT_REPO, gh=None, scanner=None, now=None,
               dry_run=False, seen=None):
    """File new sealed incidents for every runtime under one state directory."""
    root = Path(state_dir) / 'runtimes'
    seen = seen if isinstance(seen, dict) else {}
    results = []
    try:
        if root.is_symlink() or not root.is_dir():
            return results
        entries = sorted(root.iterdir())
    except OSError:
        return results
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
            log = entry / f'{LOG_NAME}.jsonl'
            if log.is_symlink() or not log.is_file():
                continue
            stat = log.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if seen.get(str(entry)) == signature:
                continue
        except OSError:
            continue
        try:
            result = file_issue(entry, repo=repo, gh=gh, scanner=scanner,
                                now=now, dry_run=dry_run)
        except (AuditError, GhError, OSError) as exc:
            result = {'status': 'error', 'error': str(exc)}
        if result.get('status') not in ('error', 'cooldown'):
            seen[str(entry)] = signature
        if result.get('status') != 'no_incident':
            results.append({'runtime_id': entry.name, **result})
    return results


def watch(state_dir, *, repo=DEFAULT_REPO, interval=60.0, once=False, gh=None,
          scanner=None, dry_run=False):
    """Poll runtime audit logs and file new incidents; never starts a service."""
    seen = {}
    while True:
        now = time.time()
        for result in watch_once(state_dir, repo=repo, gh=gh, scanner=scanner,
                                 now=now, dry_run=dry_run, seen=seen):
            print(json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)
        if once:
            return 0
        time.sleep(max(5.0, float(interval)))


def _latest_pending(state):
    pending = state.get('pending') if isinstance(state, dict) else None
    return pending.get('incident') if isinstance(pending, dict) else None


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python3 -m docich.hanjuku.month_audit')
    parser.add_argument('--runtime', default=os.environ.get('HANJUKU_RUNTIME'),
                        help='Hanjuku runtime directory (default: HANJUKU_RUNTIME)')
    sub = parser.add_subparsers(dest='command', required=True)
    show = sub.add_parser('show')
    show.add_argument('--pending', action='store_true')
    sub.add_parser('list')
    render_cmd = sub.add_parser('render')
    render_cmd.add_argument('--incident')
    render_cmd.add_argument('--out')
    file_cmd = sub.add_parser('file')
    file_cmd.add_argument('--repo', default=DEFAULT_REPO)
    file_cmd.add_argument('--incident')
    file_cmd.add_argument('--dry-run', action='store_true')
    file_cmd.add_argument('--min-confidence', default='high', choices=('high', 'medium', 'low'))
    sub.add_parser('finalize')
    watch_cmd = sub.add_parser('watch')
    watch_cmd.add_argument('--state-dir')
    watch_cmd.add_argument('--repo', default=DEFAULT_REPO)
    watch_cmd.add_argument('--interval', type=float, default=60.0)
    watch_cmd.add_argument('--once', action='store_true')
    watch_cmd.add_argument('--dry-run', action='store_true')
    stale_cmd = sub.add_parser('stale-issues')
    stale_cmd.add_argument('--repo', default=DEFAULT_REPO)
    stale_cmd.add_argument('--hours', type=float, default=24.0)
    stale_cmd.add_argument('--limit', type=int, default=20)
    stale_cmd.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'watch':
        state_dir = args.state_dir
        if not state_dir and args.runtime:
            state_dir = str(Path(args.runtime).parent.parent)
        if not state_dir:
            state_dir = os.environ.get('HANJUKU_STATE_DIR')
        if not state_dir:
            parser.error('--state-dir, --runtime or HANJUKU_STATE_DIR is required')
        try:
            return watch(state_dir, repo=args.repo, interval=args.interval,
                         once=args.once, dry_run=args.dry_run)
        except (AuditError, GhError) as exc:
            print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
            return 2
    if args.command == 'stale-issues':
        if not args.runtime:
            parser.error('--runtime or HANJUKU_RUNTIME is required')
        try:
            result = close_stale_issues(Path(args.runtime), repo=args.repo,
                                       hours=args.hours, limit=args.limit,
                                       dry_run=args.dry_run)
        except (AuditError, GhError) as exc:
            print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if not args.runtime:
        parser.error('--runtime or HANJUKU_RUNTIME is required')
    runtime = Path(args.runtime)
    try:
        if args.command == 'show':
            state = _read_state(runtime)
            record = _latest_pending(state) if args.pending else None
            if record is None:
                records = load_incidents(runtime)
                record = records[-1] if records else None
            if record is None:
                print('no incident')
                return 1
            print(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2))
            return 0
        if args.command == 'list':
            for record in load_incidents(runtime):
                print(f"{record.get('incident_id')}\t{record.get('kind')}\t"
                      f"{record.get('confidence')}\tch{record.get('chapter')} {record.get('month')}\t"
                      f"confirmed={((record.get('sorties') or {}).get('confirmed'))}\t"
                      f"departures={((record.get('sorties') or {}).get('departures'))}")
            return 0
        if args.command == 'render':
            records = load_incidents(runtime)
            if args.incident:
                records = [row for row in records if row.get('incident_id') == args.incident]
            if not records:
                print('no incident', file=sys.stderr)
                return 1
            body = render(records[-1])
            if args.out:
                Path(args.out).write_text(body, encoding='utf-8')
            else:
                print(body)
            return 0
        if args.command == 'file':
            result = file_issue(runtime, repo=args.repo, incident_id=args.incident,
                                dry_run=args.dry_run, min_confidence=args.min_confidence)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
            return 0
        if args.command == 'finalize':
            state = _read_state(runtime)
            if not isinstance(state, dict) or not state.get('pending'):
                print('no pending')
                return 1
            _seal(runtime, state, time.time())
            print('sealed')
            return 0
    except (AuditError, GhError) as exc:
        print(json.dumps({'status': 'error', 'error': str(exc)}, ensure_ascii=False))
        return 2
    return 2


if __name__ == '__main__':
    raise SystemExit(main())