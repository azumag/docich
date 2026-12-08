"""戦略層: chapter progression and castle-label normalisation.

Detects chapter changes from observed castles and generals, resets
chapter-scoped state and repairs legacy home-castle labels.
"""
from __future__ import annotations
import unicodedata
from ..state.regions import (world as _world, plan as _plan_region,
                             chapter_scoped_keys, flow as _flow)
from ..state.house_phases import MONTH_SCAN_RESUME_PHASES

from ... import hanjuku_chart as chart
from ...hanjuku_egg_reference import general_debut_chapter
from ..decision_log import _record
from ..os_layer.readers import STATUS_NAMES
from . import card_census as _card_census


# Chapter-lifetime region dicts physically live under these flat names
# (the journal region is run lifetime and is never reset here).
_CHAPTER_REGION_DICTS = ('world', 'plan', 'flow')


# Schema-driven reset set (docich#3991): 章遷移で消えるキーの正本は
# state/regions.py の KEY_OWNERSHIP (lifetime='chapter'/'procedure') に一元化した。
# ここへ手でキーを足すのではなく、寿命を regions.py で宣言する。
# 'world'/'plan'/'flow' は領域 dict が章寿命で物理的にこのフラット名に実体化する
# ため対象に含める ('journal' はラン寿命で消さない)。
CHAPTER_SCOPE_KEYS = tuple(sorted(
    set(_CHAPTER_REGION_DICTS) | chapter_scoped_keys()))



def _reset_chapter_scope(mem):
    """Drop the route/plan state that belongs to one measured chapter."""
    for key in CHAPTER_SCOPE_KEYS:
        mem.pop(key, None)


def _enter_chapter(mem, chapter, *, reason, evidence=None):
    previous = mem.get('chapter')
    house = _flow(mem).get('house')
    month_scan = (dict(house) if isinstance(house, dict) and house.get('level_only')
                  and house.get('phase') in MONTH_SCAN_RESUME_PHASES else None)
    from ..os_layer.roster import fresh
    previous_roster = fresh(mem)
    if previous_roster and previous_roster.get('complete') is True:
        mem['recruit_payroll_pending'] = list(previous_roster['names'])
    # Route state belongs to the measured map of one chapter. Keep
    # run-wide counters/name evidence, never carry coordinates/orders.
    # country_income / country_wages are last observations (owner 2026-11-04):
    # keep them until the next country-status read rewrites them, instead of
    # blanking 現在収入 / 総賃金.
    _reset_chapter_scope(mem)
    mem['chapter'] = chapter
    # S3: the chapter reset above drops ``card_stock`` (chapter lifetime), so
    # the field inventory of the new chapter is unknown. Book the full read;
    # the first free map after the month's actions performs it.
    _card_census.book(mem, 'chapter_start')
    if month_scan is not None:
        month_scan['chapter'] = chapter
        _flow(mem)['house'] = month_scan
    mem['chapter_evidence'] = evidence or 'header'
    mem['variant'] = 'chart' if chart.orders(chapter) else 'chart_unavailable'
    _record(mem, 'chapter_seen', previous_stage=previous,
            observed_metric={'chapter': chapter, **({'evidence': evidence} if evidence else {})},
            resulting_stage=chapter,
            reason=reason)


def finish_chapter(mem, *, reason='starter party departed for the next chapter'):
    """Clear the finished chapter's execution state before the next is measured.

    The starter party appears only between chapters. Keeping the old orders let
    a chapter-4 site sortie start after the chapter-end save (g1163 2026-11-09
    04:04, two minutes before the chapter was observed). The new chapter number
    is still measured later; this only drops what cannot run any more.
    """
    _reset_chapter_scope(mem)
    mem['chapter_transition_pending'] = True
    _record(mem, 'chapter_scope_cleared',
            observed_metric={'chapter': mem.get('chapter')}, reason=reason)


def observe_chapter_castle(mem, castle):
    """Advance the chapter on a castle name that only the next chapter has.

    The month header reads 「2ねん5のつき」 (year, month) and never shows the
    chapter, so the header branch never fired: g421 beat クイーン at 14:41,
    fought at アルマムーン from 14:47 and navigated chapter 2 with chapter 1
    coordinates for 80 minutes (every Y jump and roof check missed).
    A name absent from this chapter and present in the next one is proof.
    """
    chapter = mem.get('chapter') or 0
    # A running memory with no chapter yet (a restart that cleared the state,
    # a fresh start) still needs its chapter: a unique castle name is proof on
    # its own. A bare scratch dict (tests, one-off calls) keeps the old rule.
    running = (mem.get('resume_chapter_pending') is True
               or type(mem.get('tick')) is int or isinstance(mem.get('journal'), dict))
    # あるまむーん (hiragana) is chapter 8's own home castle label in the chart
    # and exists in no other chapter, so it is proof; the katakana アルマムーン
    # is every other chapter's home castle and stays excluded.
    if (not chapter and running and castle
            and castle not in {'アルマムーン', 'ほんじょう', 'ボス'}):
        # A restored party picker has no chapter label. Resolve from a fresh
        # full castle name unique across all chapters, never from the old bot.
        matches = [n for n, names in chart.CASTLE_NAMES.items()
                   if castle in names or castle in {STATUS_NAMES.get(x, x) for x in names}]
        if len(matches) == 1:
            mem.pop('resume_chapter_pending', None)
            _enter_chapter(mem, matches[0], evidence=castle,
                           reason='再開後の実城名が一つの章だけに存在するため章を確定する')
        return
    if not castle or not chapter:
        return
    here = set(chart.CASTLE_NAMES.get(chapter, ())) | {chart.home_castle(chapter), chart.boss_castle(chapter)}
    # The home castle is アルマムーン in every chapter (あるまむーん in 8), and the
    # chart now labels it the same way, so it can never read as "only the next
    # chapter has it" (g436 21:33: a defense of アルマムーン in chapter 1 advanced
    # the bot to chapter 2 cells and parked the cursor at sea).
    here |= {STATUS_NAMES.get(label, label) for label in here}
    if castle in here:
        return
    nxt = chapter + 1
    if castle in chart.CASTLE_NAMES.get(nxt, ()) or castle == chart.home_castle(nxt):
        _enter_chapter(mem, nxt, evidence=castle,
                       reason='次章にしかない城名を確認したため章を進め、前章の座標・出撃・購入状態を初期化')


def observe_chapter_general(mem, general):
    """Advance the chapter on an enemy general that only later chapters have.

    g454 08:24: どうし defeated クイーン, but the bot stayed on chapter 1 while
    ピオーネ and ヘラ (char.csv 話=2) attacked its castles. No chapter-2 castle
    name ever appeared, so ``observe_chapter_castle`` had no evidence and the
    bot navigated chapter 1 coordinates for 30+ minutes. The battle panel's
    enemy general is a chapter fact; a debut chapter later than the bot's
    current one proves the game advanced.
    """
    chapter = mem.get('chapter') or 0
    debut = general_debut_chapter(general)
    if not chapter or debut is None or debut <= chapter:
        return
    # The immediate next chapter's roster is proof by itself; a further jump
    # (a missed transition) needs this chapter's boss defeated as context.
    if debut != chapter + 1 and mem.get('boss_defeated') != chapter:
        return
    _enter_chapter(mem, debut, evidence=general,
                   reason='次章以降に初登場する敵将軍を確認したため章を進め、前章の座標・出撃・購入状態を初期化')



def _width_key(name):
    """Width-folded comparison key for a castle name (NFKC + space/dash strip).

    The game screen writes half-width ``!``/``?`` where the chart spells the
    full-width ``！``/``？`` (docich#6479: イデ! vs イデ！). NFKC folds both to
    the same ASCII form; spaces and the long-vowel mark are stripped the same
    way flows/map.py's ``_castle_key`` does, so every spelling of one castle
    compares equal.
    """
    if not isinstance(name, str):
        return ''
    return (unicodedata.normalize('NFKC', name)
            .replace(' ', '').replace('　', '').replace('ー', ''))


def canonical_castle_name(mem, name):
    """The chapter chart's canonical spelling for a castle name variant.

    Identity for a name already in the chart; resolves ``STATUS_NAMES``
    aliases first, then width variants (half/full-width ``!``/``?``). Unknown
    names are returned unchanged so no observation is ever invented.
    """
    if not isinstance(name, str) or not name:
        return name
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    if name in cells:
        return name
    alias = next((label for label, real in STATUS_NAMES.items()
                  if real == name and label in cells), None)
    if alias is not None:
        return alias
    key = _width_key(name)
    hit = next((c for c in cells if _width_key(c) == key), None)
    if hit is not None:
        return hit
    return next((c for c in (chart.CASTLE_NAMES.get(chapter) or ()) if _width_key(c) == key), name)


def normalize_castle_names(mem):
    """Fold width-split castle keys in run state into the canonical chart name.

    docich#6479/#6483: the OCR read half-width イデ! while the chart says
    イデ！, so ``captured``/``garrison``/``house_eggs``/``general_statuses``
    split one castle in two. The merge is idempotent and never loses members:
    list values are unioned (canonical entry first), numeric values keep the
    max, and a nonempty variant value wins over an empty canonical one.
    """
    canon = lambda n: canonical_castle_name(mem, n) if isinstance(n, str) else n
    changed = False
    for key in ('captured', 'lost'):
        vals = mem.get(key)
        if isinstance(vals, list):
            out = []
            for v in vals:
                c = canon(v)
                if c not in out:
                    out.append(c)
            if out != vals:
                mem[key] = out
                changed = True

    def merge_map(mapping):
        nonlocal changed
        if not isinstance(mapping, dict):
            return
        for k in list(mapping.keys()):
            if not isinstance(k, str):
                continue
            c = canon(k)
            if c == k:
                continue
            v = mapping.pop(k)
            if c in mapping:
                old = mapping[c]
                if isinstance(old, list) and isinstance(v, list):
                    merged = list(old)
                    for x in v:
                        if x not in merged:
                            merged.append(x)
                    mapping[c] = merged
                elif isinstance(old, (int, float)) and isinstance(v, (int, float)):
                    mapping[c] = max(old, v)
                elif (isinstance(old, dict) and isinstance(v, dict)
                      and type(old.get('tick')) is int and type(v.get('tick')) is int):
                    if v['tick'] > old['tick']:
                        mapping[c] = v
                elif old in (None, [], {}, '') and v not in (None, [], {}, ''):
                    mapping[c] = v
                # otherwise the canonical entry already holds the better value
            else:
                mapping[c] = v
            changed = True

    world = _world(mem)

    def merge_roster_group(roster_key, tick_keys):
        """Fold split roster keys while keeping the chosen roster and its timestamps aligned."""
        nonlocal changed
        rosters = world.get(roster_key)
        if not isinstance(rosters, dict):
            for tk in tick_keys:
                merge_map(world.get(tk))
            return
        primary_ticks = world.get(tick_keys[0]) if tick_keys else None
        for k in list(rosters.keys()):
            if not isinstance(k, str):
                continue
            c = canon(k)
            if c == k:
                continue
            v = rosters.pop(k)
            elsewhere = {g for ok, gs in rosters.items()
                         if canon(ok) != c and isinstance(gs, list) for g in gs}
            k_ticks = {tk: world[tk].pop(k) for tk in tick_keys
                       if isinstance(world.get(tk), dict) and k in world[tk]}
            if c in rosters:
                old = rosters[c]
                c_tick = primary_ticks.get(c) if isinstance(primary_ticks, dict) else None
                k_tick = k_ticks.get(tick_keys[0]) if tick_keys else None
                old_nonempty = isinstance(old, list) and len(old) > 0
                v_nonempty = isinstance(v, list) and len(v) > 0
                if old_nonempty and not v_nonempty:
                    # Keep the canonical non-empty roster and its own timestamps.
                    pass
                elif v_nonempty and not old_nonempty:
                    rosters[c] = [x for x in v if x not in elsewhere]
                    for tk, tv in k_ticks.items():
                        world[tk][c] = tv
                elif old_nonempty and v_nonempty:
                    if type(c_tick) is int and type(k_tick) is int and k_tick != c_tick:
                        if k_tick > c_tick:
                            rosters[c] = [x for x in v if x not in elsewhere]
                            for tk, tv in k_ticks.items():
                                world[tk][c] = tv
                        else:
                            rosters[c] = [x for x in old if x not in elsewhere]
                    else:
                        merged = [x for x in old if x not in elsewhere]
                        for x in v:
                            if x not in merged and x not in elsewhere:
                                merged.append(x)
                        rosters[c] = merged
                        for tk, tv in k_ticks.items():
                            cur_t = world[tk].get(c)
                            if isinstance(cur_t, (int, float)) and isinstance(tv, (int, float)):
                                world[tk][c] = max(cur_t, tv)
                            elif cur_t is None:
                                world[tk][c] = tv
                else:
                    if old is None and v is not None:
                        rosters[c] = v
                    for tk, tv in k_ticks.items():
                        cur_t = world[tk].get(c)
                        if isinstance(cur_t, (int, float)) and isinstance(tv, (int, float)):
                            world[tk][c] = max(cur_t, tv)
                        elif cur_t is None:
                            world[tk][c] = tv
            else:
                rosters[c] = ([x for x in v if x not in elsewhere]
                              if isinstance(v, list) else v)
                for tk, tv in k_ticks.items():
                    world[tk][c] = tv
            changed = True
        for tk in tick_keys:
            merge_map(world.get(tk))

    merge_roster_group('garrison', ('garrison_tick', 'garrison_observed_at'))
    merge_roster_group('garrison_partial', ('garrison_partial_tick',))
    merge_map(world.get('castle_level'))
    for key in ('roster_read_due', 'route_probe_read_tick', 'castle_ownership',
                'castle_income', 'castle_defenders', 'owner_streak',
                'world_flags', 'world_map_flags'):
        merge_map(mem.get(key))

    # Reconcile any overlap if one variant was in ``captured`` and the other in ``lost``.
    cap_list = mem.get('captured')
    lost_list = mem.get('lost')
    if isinstance(cap_list, list) and isinstance(lost_list, list):
        overlap = set(cap_list) & set(lost_list)
        if overlap:
            ownership = mem.get('castle_ownership') if isinstance(mem.get('castle_ownership'), dict) else {}
            enemy_owned = {c for c in overlap
                           if isinstance(ownership.get(c), dict) and ownership[c].get('owner') == 'enemy'}
            own_owned = overlap - enemy_owned
            if enemy_owned:
                mem['captured'] = [c for c in cap_list if c not in enemy_owned]
            if own_owned:
                mem['lost'] = [c for c in lost_list if c not in own_owned]
            changed = True
    def fold_fields(rows, fields):
        nonlocal changed
        if not isinstance(rows, dict):
            return
        for row in rows.values():
            if not isinstance(row, dict):
                continue
            for f in fields:
                v = row.get(f)
                c = canon(v)
                if isinstance(v, str) and c != v:
                    row[f] = c
                    changed = True

    fold_fields(world.get('sorties'), ('source', 'target', 'planned_target', 'transit_to'))
    fold_fields(world.get('launched_orders'), ('source', 'target'))
    fold_fields(world.get('castle_location_pending'), ('castle',))

    plan = _plan_region(mem)
    overrides = plan.get('source_override')
    if isinstance(overrides, dict):
        for step, src in list(overrides.items()):
            if isinstance(src, str):
                c = canon(src)
                if c != src:
                    overrides[step] = c
                    changed = True

    eggs = mem.get('house_eggs')
    if isinstance(eggs, dict):
        for info in eggs.values():
            if isinstance(info, dict) and isinstance(info.get('castle'), str):
                c = canon(info['castle'])
                if c != info['castle']:
                    info['castle'] = c
                    changed = True
    statuses = mem.get('general_statuses')
    if isinstance(statuses, dict):
        raw_rows = statuses.get('statuses')
        iter_rows = (raw_rows.values() if isinstance(raw_rows, dict)
                     else raw_rows if isinstance(raw_rows, list) else ())
        for row in iter_rows:
            if isinstance(row, dict) and isinstance(row.get('castle'), str):
                c = canon(row['castle'])
                if c != row['castle']:
                    row['castle'] = c
                    changed = True
    post_month = (_flow(mem).get('post_month_status') or {}).get('statuses')
    if isinstance(post_month, dict):
        for row in post_month.values():
            if isinstance(row, dict) and isinstance(row.get('castle'), str):
                c = canon(row['castle'])
                if c != row['castle']:
                    row['castle'] = c
                    changed = True
    if changed:
        _record(mem, 'castle_names_normalized',
                reason='城名の半角/全角の揺れで分裂した状態を章の正準名へ統合した')
    return changed

def _castle_label(mem, name):
    """The chart label for a castle name read from a message.

    The chart uses the game's own names, so this is the identity unless
    ``STATUS_NAMES`` holds a genuine alias; it existed because chapter 1's
    home castle was read as アルマムーン while the chart said ほんじょう.
    """
    return canonical_castle_name(mem, name)


def _repair_home_name_chapter(mem):
    """Undo the chapter 2 switch that only a defense of アルマムーン caused (v44-v60).

    Chapter entries now keep their evidence; a chapter 2 memory without it
    predates this fix, and the only such live game (g436, 21:33) was still
    in chapter 1. Its route state is reset for chapter 1 once.
    """
    # Only a game that v60 already saw in chapter 1 (its one-time repair flag)
    # and that then entered chapter 2 without recorded evidence.
    if ((mem.get('chapter') or 0) != 2 or 'chapter_evidence' in mem
            or not mem.get('home_alias_repaired')):
        return
    mem['chapter_evidence'] = 'reverted_home_name'
    _enter_chapter(mem, 1, evidence='reverted_home_name',
                   reason='本城の実名アルマムーンを次章の証拠と誤認して第2章にしていたため第1章へ戻す')
    mem['chapter_evidence'] = 'reverted_home_name'


def _repair_home_alias_failures(mem):
    """Undo order failures caused by the home castle chart/screen name check (v53-v59).

    g436 (21:19): the status check refused chapter 1's home castle as a
    mismatch three times per order and failed 1-A1, 1-V1, 1-C1... before any
    of them left. Orders from the home castle that failed without ever
    launching go back to pending once.
    """
    if mem.get('home_alias_repaired') or (mem.get('chapter') or 0) != 1:
        return
    mem['home_alias_repaired'] = True
    status = _plan_region(mem).get('orders') or {}
    launched = _world(mem).get('launched_orders') or {}
    home = chart.home_castle(1)
    restored = []
    for order in chart.orders(1):
        step = order['step']
        if status.get(step) == 'failed' and order['source'] == home and step not in launched:
            status.pop(step, None)
            (mem.get('source_miss') or {}).pop(step, None)
            for key in ('source_override', 'general_override'):
                (_plan_region(mem).get(key) or {}).pop(step, None)
            restored.append(step)
    if restored:
        _plan_region(mem)['active'] = None
        _record(mem, 'orders_restored', observed_metric=restored,
                reason='本城の城名確認の誤判定（旧チャートラベルと画面実名の不一致）で失敗扱いになった指示を未実行に戻す')
