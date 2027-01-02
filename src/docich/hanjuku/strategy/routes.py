"""Chapter-three castle relays using the existing chart's castle-to-castle legs.

This is not a terrain detector. A nearby castle is not proof that a straight
march can cross the cliffs. Keep the chart's legs, stop inside owned castles,
and read the actual roster before forwarding a reinforcement. A chart leg may
be retraced to an owned castle to bring a rear garrison back toward the front.
"""
from ..state.lifecycle import SortieStatus, transition_sortie_status
from ..state.regions import world as _world, sorties as _sorties, plan as _plan_region
from collections import deque

from ... import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust
from ..os_layer import world as _os_world
from ..os_layer.world import SORTIE_BUSY_TICKS


def _owned(mem):
    """Read the current ownership binding from the OS layer.

    ``corridor`` imports this module lazily, so binding ``world._owned`` at
    module import can capture a temporary test/facade replacement forever.
    Resolve the binding when ownership is read instead.
    """
    return _os_world._owned(mem)


# Owner 2026-11-23: confirmation-only sortie-window probes were opening too
# often and blocking progress.  Back off to ~5 minutes between probes of the
# same castle (200 observations at 1.5 s).
PROBE_INTERVAL = 200
ROSTER_FRESH_TICKS = 200         # a same-month complete list needs no second probe inside this window
ROAD_ARRIVAL_PROBE_DELAY = 200   # ch9 road hop arrives well before SORTIE_BUSY_TICKS (800)


def note_roster_fresh(mem, castle, roster):
    """Mark a complete live general-list read as fresh evidence for ``castle``."""
    if not isinstance(castle, str) or not castle or not isinstance(roster, list):
        return
    _world(mem).setdefault('garrison_fresh', {})[castle] = {
        'month': mem.get('month'), 'tick': int(mem.get('tick') or 0),
        'roster': list(roster)}


def invalidate_roster_freshness(mem, *castles):
    """Drop measured-roster freshness after a state-changing sortie/recruit event."""
    fresh = _world(mem).get('garrison_fresh')
    if not isinstance(fresh, dict):
        return
    for castle in castles:
        if isinstance(castle, str) and castle:
            fresh.pop(castle, None)


def roster_fresh(mem, castle, *, within=ROSTER_FRESH_TICKS):
    """Whether ``castle``'s complete roster is recent, same-month and untouched.

    Movement/bookkeeping writes mutate ``world.garrison`` away from the
    measured snapshot; recruitment and capture paths pop that roster.  Either
    makes the freshness row mismatch.  An outstanding roster-read request also
    wins over freshness because it records a later arrival/capture event.
    """
    row = (_world(mem).get('garrison_fresh') or {}).get(castle)
    if not isinstance(row, dict) or row.get('month') != mem.get('month'):
        return False
    tick, now = row.get('tick'), mem.get('tick')
    if type(tick) is not int or type(now) is not int or not 0 <= now - tick < within:
        return False
    current = (_world(mem).get('garrison') or {}).get(castle)
    if not isinstance(current, list) or current != row.get('roster'):
        return False
    due = roster_read_due(mem)
    return castle not in due


ROAD_CHAPTERS = frozenset({3, 9})     # marches follow a road table, not a straight line


def is_road(chapter) -> bool:
    return chapter in ROAD_CHAPTERS


# owner 2026-11-27: 第1話で間に城があるため直接行軍できない組。
CHAPTER1_BLOCKED_LEGS = frozenset({
    ('アルマムーン', 'スペンソニア'),
})
# owner 2026-11-30: 第8話では、あるまむーん から えど・しまばら・ひめじ へは
# 間に城があるため直接行軍できない（攻撃・奪还・移動のいずれも）。
CHAPTER8_BLOCKED_LEGS = frozenset({
    ('あるまむーん', 'えど'),
    ('あるまむーん', 'しまばら'),
    ('あるまむーん', 'ひめじ'),
})


def _both(*pairs):
    """Each castle pair in both directions."""
    return frozenset(leg for a, b in pairs for leg in ((a, b), (b, a)))


# owner 2026-12-11: 第12話では、アルマムーン から バラタリア・ラグナグ・
# ファンゴル・ディランダ へは直接行けない（攻撃・奪還・移動のいずれも）。
# 実測でも 本城→ディランダ の行軍は間のヘリオポリスで止まった（2026-11-24）。
CHAPTER12_HOME_BLOCKED_LEGS = frozenset({
    ('アルマムーン', 'バラタリア'),
    ('アルマムーン', 'ラグナグ'),
    ('アルマムーン', 'ファンゴル'),
    ('アルマムーン', 'ディランダ'),
})
# 第12話: 間の障害物で直接行軍できない組（往復とも）。
CHAPTER12_TERRAIN_BLOCKED_LEGS = _both(
    ('ブラックランド', 'アファニア'),
    ('ワフェルダ', 'ヘリオポリス'),
)
# 第12話: 一直線上（経由城まで 20px 以内）に他の城がある組（往復とも）。
CHAPTER12_LINE_BLOCKED_LEGS = _both(
    ('ユーフォニア', 'ラグナグ'),
    ('アトランテ', 'バラタリア'),
    ('ユーフォニア', 'アトランテ'),
    ('ファンゴル', 'ラグナグ'),
    ('ディランダ', 'バラタリア'),
)
CHAPTER12_BLOCKED_LEGS = (CHAPTER12_HOME_BLOCKED_LEGS
                          | CHAPTER12_TERRAIN_BLOCKED_LEGS
                          | CHAPTER12_LINE_BLOCKED_LEGS)
# 第12話のチャートにはファンゴルへの注文が無く、中継経路（path）が引けない
# （#5981 と同じ停滞になる）。城配置は左右対称（x≈63 を軸に 48↔78, 42↔84,
# 32↔94, 12↔114）で、主人公の実測 leg ヘリオポリス→ディランダ（12-A3）の鏡像に
# あたる アファニア→ファンゴル を推定 leg として足す。同じく 12-K5
# アファニア→ユーフォニア の鏡像 ヘリオポリス→アトランテ も足す。どちらも実測ではない。
# アルマムーン→ユーフォニア/アトランテ は塞いでいないので直行できるが、leg には
# 足さない（ファンゴルへの最短経路が 2 本になり一意でなくなる）。
CHAPTER12_INFERRED_LEGS = frozenset({
    ('アファニア', 'ファンゴル'),
    ('ヘリオポリス', 'アトランテ'),
})
# 直行できない組だけを塞ぎ、他の leg は自由な章（第8話は本城からの 3 組、
# 第12話は本城からの 4 組と城どうしの障害物・一直線の組）。各 leg は個別に
# 判定し、経由城からのリレーは今までどおり許す。
DIRECT_BLOCKED_LEGS = {
    8: CHAPTER8_BLOCKED_LEGS,
    12: CHAPTER12_BLOCKED_LEGS,
}

# Owner 2026-11-27 (#5751): 第12話では主人公の城（本城）に主人公含め3人を残す。
# 計画層（replan）と実行ゲート（orders._ready）が同じ残留数を判定できるよう、
# ここを正本にする。第11・12話では主人公の確認済み位置に応じて source_keep が
# 動く（主人公が本城に居る/不明なら本城3、ハブ在城またはハブ移動中ならハブ3、
# 主人公が他城へ移った後の本城は1）。
HERO_GUARD_CHAPTERS = frozenset({11, 12})
HERO_CASTLE_KEEP = 3
HERO_SORTIE_MIN = HERO_CASTLE_KEEP + 1
CH12_HOME_KEEP = HERO_CASTLE_KEEP
HERO_SEQUENCE_MOVE_RETRY_LIMIT = 2   # 護衛/主人公移動は月内2回まで再試行できる


def hero_confirmed_castle(mem, owned=None):
    """主人公の居城を正の証拠だけから返す。証拠がなければ None。

    ``orders._hero_station`` が使ってきた証拠規則の正本:
    完全な将軍一覧、失効していない ``hero_post``、owned な城へ着いた/
    期限切れになった主人公ソーティ。どれも無いときに本城へ推測で倒れない
    ことが、ハブ移動シーケンスの安全側判定に必要なのでここで分離する。
    """
    from ..os_layer.world import NAME
    if owned is None:
        owned = _owned(mem)
    world = _world(mem)
    garrison = world.get('garrison') or {}
    ticks = world.get('garrison_tick') or {}
    now = int(mem.get('tick') or 0)
    unknown = set(world.get('general_location_unknown') or ())
    sorties = _sorties(mem) or {}
    evidence = []
    for castle in owned:
        names = garrison.get(castle)
        if isinstance(names, list) and NAME in names:
            tick = ticks[castle] if type(ticks.get(castle)) is int else now
            evidence.append((tick, 2, castle))
    hero_sorties = [
        row for row in sorties.values()
        if isinstance(row, dict) and row.get('general') == NAME and type(row.get('tick')) is int
    ]
    post = mem.get('hero_post')
    if (NAME not in unknown and isinstance(post, dict)
            and post.get('castle') in owned and type(post.get('tick')) is int):
        castle = post['castle']
        names = garrison.get(castle)
        superseded_by_list = (isinstance(names, list) and NAME not in names
                              and type(ticks.get(castle)) is int
                              and ticks[castle] >= post['tick'])
        superseded_by_departure = any(row['tick'] > post['tick'] for row in hero_sorties)
        if not superseded_by_list and not superseded_by_departure:
            evidence.append((post['tick'], 1, castle))
    for sortie in hero_sorties:
        if sortie.get('target') in owned and sortie.get('status') in ('arrived', 'overdue'):
            evidence.append((sortie['tick'], 0, sortie['target']))
    return max(evidence)[2] if evidence else None


def hero_station(mem, owned=None):
    """主人公の居城。正の証拠が無いときだけ従来互換で本城を返す。"""
    return (hero_confirmed_castle(mem, owned)
            or chart.home_castle(mem.get('chapter') or 0))


def _hero_hub_endpoints(mem):
    chapter = mem.get('chapter') or 0
    if chapter not in HERO_GUARD_CHAPTERS:
        return None
    home = chart.home_castle(chapter)
    hub = chart.hero_hub(chapter)
    if not isinstance(home, str) or not isinstance(hub, str) or home == hub:
        return None
    return chapter, home, hub


def _sequence_target(mem, step, row):
    if not isinstance(row, dict):
        return None
    return row.get('target') or _reserved_move_target(mem, step, row)


def _sequence_rows(mem, home, hub, candidates=()):
    """本城→ハブ移動の候補行を計画・発進snapshot・今回候補から集める。"""
    rows = []
    plan = _plan_region(mem)
    stored = ((plan.get('chart_plan') or {}).get('orders') or ())
    interim = (mem.get('chart_adjust') or {}).get('interim_order')
    launched = (_world(mem).get('launched_orders') or {}).values()
    for row in (*stored, interim, *launched, *(candidates or ())):
        if not isinstance(row, dict):
            continue
        if (row.get('purpose') not in (None, 'move') or row.get('source') != home
                or row.get('target') != hub or row.get('general') in (None, chart.HERO)):
            continue
        rows.append(row)
    return rows


def _matching_sequence_sorties(mem, home, hub, general):
    out = []
    for step, sortie in (_sorties(mem) or {}).items():
        if not isinstance(sortie, dict) or sortie.get('general') != general:
            continue
        if sortie.get('source') not in (None, home):
            continue
        if _sequence_target(mem, step, sortie) != hub:
            continue
        if (sortie.get('purpose') or 'move') != 'move':
            continue
        tick = sortie.get('tick')
        out.append((tick if type(tick) is int else -1, step, sortie))
    out.sort(key=lambda row: (row[0], row[1]))
    return [row[-1] for row in out]


def hero_hub_marching(mem, hub=None):
    """主人公がハブへ向かう移動として発進済み/行軍中か。"""
    from ..os_layer.world import NAME
    chapter = mem.get('chapter') or 0
    hub = hub or chart.hero_hub(chapter)
    if not hub:
        return False
    live = {'launched', 'launched_unconfirmed', 'en_route', 'overdue'}
    for step, sortie in (_sorties(mem) or {}).items():
        if (isinstance(sortie, dict) and sortie.get('general') == NAME
                and sortie.get('status') in live
                and _sequence_target(mem, step, sortie) == hub
                and (sortie.get('purpose') or 'move') == 'move'):
            return True
    status = _plan_region(mem).get('orders') or {}
    rows = list(((_plan_region(mem).get('chart_plan') or {}).get('orders') or ()))
    rows.extend((_world(mem).get('launched_orders') or {}).values())
    return any(isinstance(row, dict) and row.get('general') == NAME
               and row.get('target') == hub and row.get('purpose') in (None, 'move')
               and status.get(row.get('step')) in ('launched', 'launched_unconfirmed')
               for row in rows)


def _latest_roster_tick(mem, castle):
    """Newest complete/partial roster observation tick for ``castle``."""
    world = _world(mem)
    ticks = []
    for key in ('garrison_tick', 'garrison_partial_tick'):
        tick = (world.get(key) or {}).get(castle)
        if type(tick) is int:
            ticks.append(tick)
    return max(ticks) if ticks else None


def hero_hub_sequence(mem, owned=None, *, candidates=()):
    """第11・12話の本城→ハブ護衛シーケンスの確認状態を更新して返す。

    護衛は、ハブ在城・本城→ハブの confirmed live/arrived ソーティ・
    launched 注文を「発進確認済み」、計画上の pending と発進未確認を
    「未発進」、negative sortie/帰還/肯定証拠のない terminal 注文を
    「失敗」として数える。移動完了を閉じた汎用 failed 注文より、ハブ在城や
    arrived/overdue の肯定証拠を優先する。失敗は月内の再試行上限まで
    再利用でき、月が替わったときは前月の terminal 注文を新しい失敗と
    区別して清算する。章違い・ハブ喪失・主人公のハブ在城確認で簿記を
    無効化する。戻り値は一覧化した状態で、内部簿記そのものではない。
    """
    endpoints = _hero_hub_endpoints(mem)
    empty = {'active': False, 'confirmed': [], 'pending': [], 'unlaunched': [],
             'failed': [], 'failed_blocked': [], 'unconfirmed': [],
             'confirmed_count': 0, 'hero_marching': False, 'in_progress': False}
    if endpoints is None:
        mem.pop('hero_hub_sequence', None)
        return dict(empty)
    chapter, home, hub = endpoints
    if owned is None:
        owned = _owned(mem)
    confirmed_hero = hero_confirmed_castle(mem, owned)
    if hub not in owned or confirmed_hero == hub:
        mem.pop('hero_hub_sequence', None)
        return {**empty, 'home': home, 'hub': hub,
                'hero_marching': hero_hub_marching(mem, hub)}

    now = int(mem.get('tick') or 0)
    month = mem.get('month')
    book = mem.get('hero_hub_sequence')
    if not isinstance(book, dict) or book.get('chapter') != chapter:
        book = {'chapter': chapter, 'home': home, 'hub': hub, 'month': month,
                'escorts': {}}
    if book.get('home') != home or book.get('hub') != hub:
        book = {'chapter': chapter, 'home': home, 'hub': hub, 'month': month,
                'escorts': {}}
    escorts = book.setdefault('escorts', {})
    if not isinstance(escorts, dict):
        escorts = book['escorts'] = {}
    ignored_failures = book.setdefault('ignored_failures', {})
    if not isinstance(ignored_failures, dict):
        ignored_failures = book['ignored_failures'] = {}
    if 'month' not in book:
        book['month'] = month
    elif book.get('month') != month:
        old_month = book.get('month')
        for general, entry in list(escorts.items()):
            if not isinstance(entry, dict):
                continue
            if entry.get('state') == 'failed':
                ignored_failures[general] = {
                    'step': entry.get('failed_step') or entry.get('step'),
                    'failed_month': entry.get('failed_month', old_month)}
                escorts.pop(general, None)
            else:
                entry.pop('failure_count', None)
                entry.pop('failed_month', None)
                entry.pop('failed_step', None)
        book['month'] = month

    rows = _sequence_rows(mem, home, hub, candidates)
    flagged = [row for row in rows if row.get('hero_escort_move') is True]
    tracked = {row.get('general') for row in flagged}
    tracked |= set(escorts)
    rows = [row for row in rows if row.get('general') in tracked]
    rows_by_general = {}
    for row in rows:
        general = row.get('general')
        if isinstance(general, str):
            rows_by_general.setdefault(general, row)

    status = _plan_region(mem).get('orders') or {}
    hub_roster = set(sender_roster(mem, hub) or ())
    world = _world(mem)
    raw_full_home = (world.get('garrison') or {}).get(home)
    home_full = set(raw_full_home) if isinstance(raw_full_home, (list, tuple)) else set()
    home_full_tick = (world.get('garrison_tick') or {}).get(home)
    raw_partial_home = (world.get('garrison_partial') or {}).get(home)
    home_partial = set(raw_partial_home) if isinstance(raw_partial_home, (list, tuple)) else set()
    home_partial_tick = (world.get('garrison_partial_tick') or {}).get(home)
    positive_sortie = {'launched', 'en_route', 'arrived', 'overdue'}
    negative = {'cancelled', 'closed', 'recalled', 'arrived_house', 'redirected_house'}
    terminal_order = {'failed', 'closed', 'cancelled'}

    for general, row in rows_by_general.items():
        entry = escorts.setdefault(general, {})
        entry['step'] = row.get('step') or entry.get('step')
        entry.setdefault('first_seen', now)
        entry['updated'] = now

    for general in list(escorts):
        row = rows_by_general.get(general)
        entry = escorts.get(general)
        if not isinstance(entry, dict):
            entry = escorts[general] = {}
        keys = []
        for key in ((row or {}).get('step'), entry.get('step'),
                    (row or {}).get('local_step')):
            if isinstance(key, str) and key not in keys:
                keys.append(key)
        state = None
        state_key = keys[0] if keys else None
        for key in keys:
            if key in status:
                state = status.get(key)
                state_key = key
                break
        order_terminal = state in terminal_order
        order_positive = state == 'launched'
        order_unconfirmed = state == 'launched_unconfirmed'

        sorties = _matching_sequence_sorties(mem, home, hub, general)
        latest = sorties[-1] if sorties else {}
        latest_status = latest.get('status') if isinstance(latest, dict) else None
        negative_sortie = latest_status in negative
        positive = (general in hub_roster or order_positive
                    or latest_status in positive_sortie)
        unconfirmed = (order_unconfirmed or latest_status == 'launched_unconfirmed')
        confirmed = entry.get('state') == 'confirmed' or positive
        confirmed_at = entry.get('confirmed_at')
        if confirmed and type(confirmed_at) is not int:
            confirmed_at = entry['confirmed_at'] = now
        returned_home = bool(
            confirmed and type(confirmed_at) is int and (
                (general in home_full and type(home_full_tick) is int
                 and home_full_tick > confirmed_at)
                or (general in home_partial and type(home_partial_tick) is int
                    and home_partial_tick > confirmed_at)
            ))

        ignored_terminal = False
        ignored = ignored_failures.get(general)
        if isinstance(ignored, dict):
            if order_terminal and ignored.get('step') == state_key:
                ignored_terminal = True
            elif not order_terminal:
                ignored_failures.pop(general, None)

        failed = negative_sortie or returned_home
        if not failed and not confirmed and order_terminal and not ignored_terminal:
            failed = True

        if failed:
            if entry.get('state') != 'failed':
                entry['failure_count'] = int(entry.get('failure_count') or 0) + 1
            entry['state'] = 'failed'
            entry['failed_at'] = now
            entry['failed_month'] = month
            entry['failed_step'] = state_key
            entry.pop('confirmed_at', None)
        elif confirmed:
            entry['state'] = 'confirmed'
            entry.pop('failed_month', None)
            entry.pop('failed_step', None)
        elif ignored_terminal:
            escorts.pop(general, None)
            continue
        elif row is not None:
            entry['state'] = 'pending'
            entry['unconfirmed'] = bool(unconfirmed)
        elif entry.get('state') not in ('confirmed', 'failed'):
            escorts.pop(general, None)
            continue
        entry['updated'] = now

    if len(ignored_failures) > 32:
        for key in list(ignored_failures)[:-32]:
            ignored_failures.pop(key, None)
    if escorts or rows_by_general:
        mem['hero_hub_sequence'] = book
    else:
        mem.pop('hero_hub_sequence', None)
    confirmed_names = [g for g, row in escorts.items()
                       if isinstance(row, dict) and row.get('state') == 'confirmed']
    pending = [g for g, row in escorts.items()
               if isinstance(row, dict) and row.get('state') == 'pending']
    failed_names = [g for g, row in escorts.items()
                    if isinstance(row, dict) and row.get('state') == 'failed']
    failed_blocked = [g for g, row in escorts.items()
                      if isinstance(row, dict) and row.get('state') == 'failed'
                      and int(row.get('failure_count') or 1) >= HERO_SEQUENCE_MOVE_RETRY_LIMIT]
    unconfirmed = [g for g, row in escorts.items()
                   if isinstance(row, dict) and row.get('state') == 'pending'
                   and row.get('unconfirmed') is True]
    marching = hero_hub_marching(mem, hub)
    return {'active': bool(mem.get('hero_hub_sequence')), 'home': home, 'hub': hub,
            'confirmed': confirmed_names, 'pending': pending, 'unlaunched': list(pending),
            'failed': failed_names, 'failed_blocked': failed_blocked,
            'unconfirmed': unconfirmed,
            'confirmed_count': len(set(confirmed_names)),
            'hero_marching': marching,
            'in_progress': bool(confirmed_names or unconfirmed or marching)}


def hero_hub_sequence_in_progress(mem, owned=None):
    """ハブを3名残しに切り替える護衛/主人公移動が進行中か。"""
    return hero_hub_sequence(mem, owned).get('in_progress') is True


def source_unlisted(mem, source):
    """Whether a full castle-list scroll proved this source row absent.

    ``castle_jump_unlisted`` records the negative measurement for the rest of
    the chapter.  It is stronger than the step-scoped failure suppression: a
    source that is not in the castle list cannot open its roster or launch a
    sortie, so rebuilding the same source after ``PLAN_STALE_TICKS`` only
    repeats the same bounded failure.
    """
    rows = mem.get('castle_unlisted_sources')
    return isinstance(rows, dict) and isinstance(source, str) and source in rows


def source_keep(mem, source):
    """Residents a source castle must keep after its sends in one plan.

    第11・12話だけ、主人公の確認済み位置で本城/ハブの残留数を動かす。
    主人公が本城に居るか居場所不明なら本城は安全側の3名。主人公が他城へ
    移ったと確認できた後の本城は1名。ハブは主人公在城、または護衛発進/
    主人公行軍でハブ移動シーケンスが進行中なら3名。それ以外は従来どおり
    sender_min - 1（guard_free の章は0）。
    """
    chapter = mem.get('chapter') or 0
    if chapter in HERO_GUARD_CHAPTERS:
        home = chart.home_castle(chapter)
        hub = chart.hero_hub(chapter)
        if source == home:
            confirmed = hero_confirmed_castle(mem)
            return HERO_CASTLE_KEEP if confirmed in (None, home) else 1
        if source == hub:
            confirmed = hero_confirmed_castle(mem)
            if confirmed == hub or hero_hub_sequence_in_progress(mem):
                return HERO_CASTLE_KEEP
            return 1
    return max(0, chart.sender_min(chapter) - 1)


def hero_home_guard_wait(mem):
    """主人公が本城で少数守備のまま出撃を待っているだけの状態か。

    issue 自動発行の抑止にだけ使う狭い判定: 第11・12話、主人公の本城在城が
    正の証拠で確認でき、本城名簿が読め、その一意人数が主人公を含め1〜3名。
    居場所不明・ハブ/他城在城・4名以上・名簿未読では抑止しない。
    """
    chapter = mem.get('chapter') or 0
    if chapter not in HERO_GUARD_CHAPTERS:
        return False
    home = chart.home_castle(chapter)
    if hero_confirmed_castle(mem) != home:
        return False
    roster = sender_roster(mem, home)
    if not isinstance(roster, list):
        return False
    uniq = {name for name in roster if isinstance(name, str)}
    return 1 <= len(uniq) <= HERO_CASTLE_KEEP


def sender_roster(mem, castle, garrison=None):
    """第11・12話の送出判定に使う在城名簿（計画層と実行ゲートの共通正本）。

    計画層（``replan._sender_residents``）と実行ゲート（``orders._ready`` の
    本城残留判定）はこの関数だけを呼び、同じ人数で判定する。

    1ページ読み（``garrison_partial``）は在城の下限にすぎない。載っている者は
    居るが、載っていない者が去ったことは示さない（画面外の行にいるだけかも
    しれない）。出発は ``orders._garrison_move`` が完全読みからも除くので、
    完全読みより新しい1ページ読みは完全読みに足す（和集合）。完全読みの方が
    新しければ完全読みだけ、完全読みが無ければ1ページ読みを下限として使う。
    他城の完全読みに載っている者は数えない。1ページ読みにしか無い名前は
    ``replan._partial_residents`` と同じく常に除く。完全読みの名前は、その
    他城の読みの方が新しいときに除く（刻みの無い読みは現在の tick 扱い）。

    2026-12-15 本番 g1639 第12話: 本城アルマムーンの一覧を最後まで読んで
    18〜20名を記録した直後、名指しの将軍で止まった1ページ読み（4名）が
    「新しい読み」として完全読みを置き換えた。その将軍が出発すると3名
    （CH12_HOME_KEEP）と判定され、以後の本城発の注文は ch12_home_keep_three
    で全て保留された。出撃と補強は、ハブのヘリオポリスと前線の城から
    抜かれ続けた。
    """
    world = _world(mem)
    if garrison is None:
        garrison = world.get('garrison') or {}
    if not isinstance(garrison, dict):
        garrison = {}
    now = int(mem.get('tick') or 0)
    ticks = world.get('garrison_tick') or {}

    def read_tick(name):
        tick = ticks.get(name)
        return tick if type(tick) is int else now

    others = {c: set(m) for c, m in garrison.items()
              if c != castle and isinstance(m, (list, tuple))}
    raw_page = (world.get('garrison_partial') or {}).get(castle)
    page = [g for g in dict.fromkeys(raw_page if isinstance(raw_page, list) else ())
            if isinstance(g, str) and not any(g in members for members in others.values())]
    full = garrison.get(castle)
    if not isinstance(full, (list, tuple)):
        return page or None
    since = read_tick(castle)
    names = [g for g in dict.fromkeys(full)
             if not any(g in members and read_tick(other) > since
                        for other, members in others.items())]
    page_tick = (world.get('garrison_partial_tick') or {}).get(castle)
    full_tick = ticks.get(castle)
    if page and type(page_tick) is int and (type(full_tick) is not int or page_tick > full_tick):
        names += [g for g in page if g not in names]
    return names

# ボスへ一直線に行けない城（間にジョンリギ/スペンソニアがある）。
CHAPTER1_BOSS_BLOCKED_SOURCES = frozenset({'アルマムーン', 'ナキューメラ', 'ジョンリギ'})
# owner 2026-12-16: 第4話のマラコビア↔ビクトリアは間にアルマムーンがあるため
# 直行できない。移動はアルマムーン経由のリレーにする。
CHAPTER4_BLOCKED_CASTLE_LEGS = _both(('マラコビア', 'ビクトリア'))
# owner 2026-12-16: 第4話は対角の城から反対側の四季王城へも直接行けない
# （間にアルマムーンと他の城がある）。通常城への移動は塞がない。
CHAPTER4_BLOCKED_BOSS_LEGS = frozenset({
    ('アルカ', '四季王城(南東)'),
    ('ネクスドリア', '四季王城(北西)'),
    ('ミヒラギアン', '四季王城(北東)'),
    ('フヌイヌム', '四季王城(南西)'),
})

# owner 2026-11-28: 第4話もアルマムーンから各ボス（四季王城 x4）へは直接つながらず、
# 必ず他の城を経由する。
# owner 2026-12-09: 第10話のボスへ直接出撃できる城は限られる。
# owner 2026-12-10: ファルゲも直接は行けないので除外し、
# アルマムーン・トルストリアの2城だけ。
# owner 2026-12-14: トルストリアも除外し、アルマムーンのみから出撃する
# （トルストリアは CHAPTER10_BOSS_BLOCKED_SOURCES に入り、集結経路で
# ピランドリア経由アルマムーンへ集まる）。
CHAPTER10_BOSS_SOURCES = ('アルマムーン',)
CHAPTER10_BOSS_BLOCKED_SOURCES = frozenset(
    castle for castle in chart.CASTLE_NAMES[10]
    if castle not in CHAPTER10_BOSS_SOURCES and not chart.is_boss_castle(castle)
)

# Chapter 10 (owner 2026-11-25): the north-west cliffs leave only these
# measured approaches. ジュアム↔ファルゲ/トルストリア crosses the wall and is
# not a legal direct march in either direction (owner 2026-12-20).
CHAPTER10_APPROACH = {
    'ジュアム': ('ケントルム', 'カロナック'),
    'ケントルム': ('ファルゲ', 'コッカーニュ'),
    'カロナック': ('カルカル', 'トルストリア'),
}
# Owner-measured impassable pairs. ファルゲ/トルストリア→ジュアム was
# reported blocked by the obstacle on 2026-12-20; the same terrain blocks the
# reverse march. アルマムーン→ジュアム is the older 2026-11-25 observation.
CHAPTER10_TERRAIN_BLOCKED_LEGS = _both(
    ('ジュアム', 'ファルゲ'),
    ('ジュアム', 'トルストリア'),
    ('ジュアム', 'アルマムーン'),
)

# Castle pairs (both directions) a rear general may walk on the way to a boss
# source.  These are transfer/gather legs, not a licence to attack across the
# rest of the map; direct attack permission stays with CHAPTER10_APPROACH.
CHAPTER10_GATHER_LEGS = (
    ('ジュアム', 'カロナック'), ('ジュアム', 'ケントルム'),
    ('ケントルム', 'ファルゲ'), ('ケントルム', 'コッカーニュ'),
    ('カロナック', 'トルストリア'), ('カロナック', 'カルカル'),
    ('ファルゲ', 'アルマムーン'),
    ('コッカーニュ', 'マカリア'),
    ('マカリア', 'アルマムーン'), ('ピランドリア', 'アルマムーン'),
    ('ピランドリア', 'トルストリア'), ('カルカル', 'トルストリア'),
)


def _chapter10_attack_allowed(source, target):
    """The measured attack-source gate for chapter 10's cliff-bound castles.

    The target-side rule is the long-standing planner rule: ジュアム attacks
    start only at ケントルム/カロナック, ケントルム only at
    ファルゲ/コッカーニュ, and カロナック only at カルカル/トルストリア.
    Separately measured wall-crossing pairs stay blocked in both directions;
    no other castle pair is newly inferred here.
    """
    if target in CHAPTER10_APPROACH:
        return source in CHAPTER10_APPROACH[target]
    return (source, target) not in CHAPTER10_TERRAIN_BLOCKED_LEGS


def _chapter10_transfer_allowed(source, target):
    """Direct transfer gate for the measured ジュアム wall crossings.

    Other chapter-10 movement legs keep their previous behaviour.  In
    particular ジュアム→ケントルム is a valid gather/transfer leg even though
    it is not an attack source for the initial ケントルム capture route.
    """
    return (source, target) not in CHAPTER10_TERRAIN_BLOCKED_LEGS


BOSS_BLOCKED_SOURCES = {
    1: CHAPTER1_BOSS_BLOCKED_SOURCES,
    # 第2話でグロンからボス城へ直接行けない。
    2: frozenset({'グロン'}),
    4: frozenset({'アルマムーン'}),
    10: CHAPTER10_BOSS_BLOCKED_SOURCES,
}


def legs(chapter):
    if chapter == 9:
        # One winding road: a march goes to the adjacent castle, both ways
        # (a lost castle is retaken from either neighbour).
        road = chart.corridor(9)
        return {pair for a, b in zip(road, road[1:]) for pair in ((a, b), (b, a))}
    if chapter == 1:
        # owner 2026-11-27: 第1話は城同士が一直線でつながっていない。チャートの実測
        # leg だけが攻撃可能（アルマムーン→スペンソニア は不可、ジョンリギ経由）。
        # ボスも スペンソニア→けっかい のみ（アルマムーン/ジョンリギからは不可）。
        # ボス leg（スペンソニア→けっかい）も含める: 行軍経路の探索（path）が
        # ボス到達を必要とする。ボスの可否は allowed() 側で判定する。
        return {(o['source'], o['target']) for o in chart.measured_orders(1)}
    if chapter == 8:
        # owner 2026-12-01 (#5981): the measured castle-to-castle legs give the
        # relay staging a graph — あるまむーん's spares walk to しらかわ /
        # いちじょうだに / ながはま and the next hop attacks えど / しまばら /
        # ひめじ. The three direct legs stay refused in allowed()/order_allowed().
        return {(o['source'], o['target']) for o in chart.measured_orders(8)
                if not chart.is_boss_castle(o['target'])}
    if chapter == 12:
        # owner 2026-12-11: same as chapter 8 — the relay staging needs a graph
        # so the spares at アルマムーン walk to ワフェルダ / ブラックランド (and on
        # through アファニア / ヘリオポリス) before attacking バラタリア / ラグナグ /
        # ファンゴル / ディランダ. Every leg in CHAPTER12_BLOCKED_LEGS (from
        # home and between castles) stays refused in allowed()/order_allowed().
        cells = chart.castles(12)
        return ({(o['source'], o['target']) for o in chart.measured_orders(12)
                 if not chart.is_boss_castle(o['target'])}
                | {(a, b) for a, b in CHAPTER12_INFERRED_LEGS if a in cells and b in cells})
    if chapter == 4:
        # owner 2026-12-16: the measured non-boss legs give the relay graph.
        # In particular ビクトリア→マラコビア is not direct; once アルマムーン
        # is owned, path() can ride the reverse leg into it and continue from
        # the hub. The blocked pair itself is refused in allowed()/transfer_allowed().
        return {(o['source'], o['target']) for o in chart.measured_orders(4)
                if not chart.is_boss_castle(o['target'])}
    return {(o['source'], o['target']) for o in chart.measured_orders(chapter)
            if not chart.is_boss_castle(o['target'])} if chapter == 3 else set()


def legs_constrained(chapter):
    """Whether this chapter castle-to-castle legs are constrained."""
    return is_road(chapter) or chapter in (1, 4, 10) or chapter in DIRECT_BLOCKED_LEGS


def allowed(mem, source, target):
    chapter = mem.get('chapter')
    if chapter == 10 and not chart.is_boss_castle(target):
        return _chapter10_attack_allowed(source, target)
    if chapter in DIRECT_BLOCKED_LEGS:
        # owner 2026-11-30: あるまむーん から えど/しまばら/ひめじ は直行できない。
        # owner 2026-12-11: 第12話も アルマムーン から バラタリア/ラグナグ/
        # ファンゴル/ディランダ は直行できない。第12話は城どうしでも障害物・
        # 一直線の組が往復とも直行できない。
        # 経由城（しらかわ・いちじょうだに・おだわら 等）へは今までどおり行ける。
        return (source, target) not in DIRECT_BLOCKED_LEGS[chapter]
    if chapter == 9:
        return (chart.is_boss_castle(target) or (source, target) in legs(9))
    if chapter in BOSS_BLOCKED_SOURCES:
        # owner 2026-11-27: 第1話で「間に城があるため直接行けない」leg だけを塞ぐ。
        # owner 2026-12-06: ボス城への到達不可は章ごとの BOSS_BLOCKED_SOURCES で
        # 一元判定し、第2話グロン・第4話アルマムーンも同じ gate を通す。
        if chapter == 1 and (source, target) in CHAPTER1_BLOCKED_LEGS:
            return False
        if chapter == 4 and (source, target) in CHAPTER4_BLOCKED_CASTLE_LEGS:
            return False
        if chapter == 4 and (source, target) in CHAPTER4_BLOCKED_BOSS_LEGS:
            return False
        if chart.is_boss_castle(target):
            return source not in BOSS_BLOCKED_SOURCES[chapter]
        return True
    return (chapter != 3 or chart.is_boss_castle(target)
            or (source, target) in legs(3)
            or (target in _owned(mem) and (target, source) in legs(3)))


def transfer_allowed(mem, source, target):
    """Whether a transfer (move) may march from source to target.

    owner 2026-11-27: 攻撃と移動で第1話の扱いを分ける。攻撃・奪還は実測 leg のみ
    （allowed）だが、自城への将軍移動は所有城を経由する relay を許す。
    """
    if mem.get('chapter') == 10 and not chart.is_boss_castle(target):
        return _chapter10_transfer_allowed(source, target)
    if mem.get('chapter') in DIRECT_BLOCKED_LEGS:
        # owner 2026-11-30: 直行の移動は禁止するが、しらかわ→えど のような
        # 経由城からのリレーはそのまま許す（各 leg は個別に判定される）。
        # 第12話（owner 2026-12-11）も同じ扱いで、塞ぐ組は攻撃と共通。
        return (source, target) not in DIRECT_BLOCKED_LEGS[mem.get('chapter')]
    if mem.get('chapter') == 4 and (source, target) in CHAPTER4_BLOCKED_CASTLE_LEGS:
        return False
    if mem.get('chapter') == 1:
        # owner 2026-12-06: 第1話の移動も攻撃と同じ直接 leg だけを使う。
        # アルマムーン→スペンソニア のような直行は経路があっても禁止し、
        # 中継は route の各1ホップを個別の移動として計画する。
        return allowed(mem, source, target)
    return True


def transfer_hop(mem, source, target, owned):
    """The transfer destination for one order: direct, or the first relay hop."""
    if transfer_allowed(mem, source, target):
        return target
    route = path(mem, source, target, owned)
    if route and len(route) > 1 and transfer_allowed(mem, source, route[1]):
        return route[1]
    return None


def move_leg(mem, source, target, owned=None):
    """A chapter 9 transfer may ride the owned road past relay castles.

    docich#3952 (measured 2026-11-11 22:2x-23:0x): relaying every rear general
    one hop at a time delivered ~1 general per 5 minutes to the front, so the
    front never held a squad and オオキク's defender recovered between attacks
    (18 -> 34 -> 44). A direct march along owned road castles is a legal move
    leg on this chapter (the road is the only traversable path anyway), so a
    transfer's leg is the adjacent hop ``allowed`` already permits *or* any
    route whose intermediate castles are all ours (``path`` proves that); one
    enemy castle on the way falls back to the plain one-hop leg.
    """
    if allowed(mem, source, target):
        return True
    if mem.get('chapter') != 9:
        return False
    if owned is None:
        owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    if source not in owned or target not in owned:
        return False
    return path(mem, source, target, owned) is not None


def order_allowed(mem, order, source):
    owned = _owned(mem)
    target = order.get('target')
    if (source and target and source == target
            and order.get('source_probe') is not True
            and order.get('roster_probe') is not True):
        return False
    # An adopted attack must still target an enemy castle at the moment it
    # commits, even in chapters without a measured road graph. A stale plan
    # cannot turn a newly captured castle into an attack.
    if order.get('purpose') == 'attack' and (
            source not in owned
            or (target in owned and not chart.is_boss_castle(target))):
        # owner 2026-12-06: the boss castle exempts the owned-target guard —
        # the unbeaten boss is attacked by design even while its cell sits in
        # the captured list (speedrun chart fixtures capture every castle),
        # and boss_open/boss_victories already gate those waves.
        return False
    if mem.get('chapter') in DIRECT_BLOCKED_LEGS:
        # owner 2026-11-30: 攻撃・奪還は allowed、移動は transfer_allowed で判定する。
        # 第12話（owner 2026-12-11）も同じで、城どうしの塞ぐ組もここで拒否する。
        if order.get('purpose') == 'move':
            return transfer_allowed(mem, source, target) or allowed(mem, source, target)
        return allowed(mem, source, target)
    if mem.get('chapter') in BOSS_BLOCKED_SOURCES:
        # roster probe は一覧を開くだけで行軍しないため常に許す。ボス城への
        # 注文だけ章ごとの blocked source を適用し、他城への移動・攻撃は変えない。
        if order.get('roster_probe') is True:
            return True
        if chart.is_boss_castle(target):
            return allowed(mem, source, target)
        if mem.get('chapter') in (1, 4, 10):
            if order.get('purpose') == 'move':
                return transfer_allowed(mem, source, target)
            return allowed(mem, source, target)
    if not is_road(mem.get('chapter')):
        return True
    if source not in owned:
        return False
    if chart.is_boss_castle(target):
        return True
    if order.get('purpose') == 'move':
        # Owner 2026-11-16: chapter 9's road only carries a march to the
        # castle before it — a transfer aimed past a neighbour is absorbed by
        # the castle between and never arrives (タオ→オシロガ over サヌト
        # settled as move_overdue after 1400+ ticks). A move's leg is the
        # adjacent hop only; the N-2→N-1→N relay rides successive orders.
        return (target in owned and allowed(mem, source, target))
    return allowed(mem, source, target)


def path(mem, source, target, owned):
    """Intermediate castles must be ours; never march through an enemy town."""
    if mem.get('chapter') == 10:
        # This is a relay graph, not direct attack permission: every
        # intermediate castle must be owned, and the final attack gate remains
        # allowed()/order_allowed().  Without it a blocked direct transfer had
        # no legal ファルゲ→ケントルム→ジュアム relay.
        graph = set(_both(*CHAPTER10_GATHER_LEGS))
    else:
        graph = legs(mem.get('chapter'))
    # Retrace an existing segment only into our own castle; this is a return
    # along the same terrain, never a new diagonal attack on an enemy castle.
    graph |= {(b, a) for a, b in graph if a in owned}
    cells = chart.castles(mem.get('chapter'))
    queue = deque([(source,)])
    seen = {source}
    while queue:
        route = queue.popleft()
        for a, b in sorted(graph):
            if a != route[-1] or b in seen or b not in cells:
                continue
            if b == target:
                return (*route, b)
            if b in owned:
                seen.add(b)
                queue.append((*route, b))
    return None


def _move_general_matches(order, sortie) -> bool:
    """True when ``sortie`` carried out ``order`` despite cursor/substitute picks."""
    planned = order.get('general')
    actual = sortie.get('general')
    if planned == actual or planned in (None, chart_adjust.PROBE_GENERAL):
        return True
    binding = order.get('departure_binding')
    if isinstance(binding, dict) and binding.get('general') == actual:
        return True
    evidence = sortie.get('evidence')
    return (isinstance(evidence, dict)
            and evidence.get('actual_general') == actual
            and evidence.get('planned_general') == planned)


def _moves_into(mem, castle):
    """Unconfirmed transfers sent into ``castle`` along a chart leg.

    An 'overdue' move is still a dispatch that was sent here and whose
    arrival was never read: g1097 2026-11-02 drained five generals into
    アイアイエー because the overdue march relaunch popped
    ``launched_orders`` and the sortie stopped counting as an unread
    dispatch, so the next plan moved somebody else into the same castle.
    The purpose lives on the sortie itself (written at launch) so the
    check survives the snapshot's removal.
    """
    now = int(mem.get('tick') or 0)
    for step, sortie in _sorties(mem).items():
        if not isinstance(sortie, dict):
            continue
        order = (_world(mem).get('launched_orders') or {}).get(step) or {}
        purpose = order.get('purpose') or sortie.get('purpose')
        tick = sortie.get('tick')
        target = _reserved_move_target(mem, step, sortie)
        if (purpose == 'move' and sortie.get('status') in ('en_route', 'overdue')
                and (not order
                     or (order.get('source') == sortie.get('source')
                         and order.get('target') == target
                         and _move_general_matches(order, sortie)))
                and target == castle and sortie.get('source') != castle
                and move_leg(mem, sortie.get('source'), castle)
                and type(tick) is int and 0 <= now - tick):
            yield step, sortie


def incoming(mem, castle):
    """Transfers whose general still counts as marching (the busy window)."""
    now = int(mem.get('tick') or 0)
    return [(step, sortie) for step, sortie in _moves_into(mem, castle)
            if now - sortie['tick'] < SORTIE_BUSY_TICKS]


def unread_dispatches(mem, castle):
    """Transfers sent into ``castle`` after its list was last read, of any age.

    The busy window bounds how long a *general* counts as marching; it must
    not bound whether the castle's list may be opened. No screen reports a
    transfer's arrival, so a castle recorded empty stays empty until its own
    list is read (g1075 2026-10-29: moves kept going to グリン, recorded
    empty and never reread once each move left the busy window, so the only
    leg to the lost リグア stayed closed with the interim retake waiting).
    """
    last = (mem.get('route_probe_read_tick') or {}).get(castle)
    return [(step, sortie) for step, sortie in _moves_into(mem, castle)
            if last is None or sortie['tick'] > int(last)]


def _reserved_move_target(mem, step, sortie):
    """宛先の解決規則は orders._sortie_reserved_target と同一にする。

    本番の launched_unconfirmed は target=None で書かれ（flows/map.py）、宛先は
    launched_orders[step] の snapshot に入る。フィールド証拠で en_route/overdue
    へ進んでもその行は埋め戻されないため、move では同じ snapshot を引く。
    """
    if sortie.get('target'):
        return sortie['target']
    order = ((_world(mem).get('launched_orders') or {}).get(step) or {})
    if (sortie.get('status') == 'launched_unconfirmed'
            or (order.get('purpose') or sortie.get('purpose')) == 'move'):
        return order.get('target') or sortie.get('planned_target')
    return None


def unconfirmed_move_count(mem, castle, *, exclude_hero=False):
    """Transfers into ``castle`` whose arrival is not yet roster-confirmed.

    ``unread_dispatches``（未読の en_route/overdue）に、まだ発射確認も取れて
    いない launched_unconfirmed を加える（step で重複除去）。押し出しの宛先
    見込み人数（実測在城 + 未確認転送 + 今計画の予約）から上限超過を防ぐために
    使う。overdue は宛先名簿を読むまで残り続けるため、見込みが上限に達したら
    まず名簿を読むこと（到着プローブ）が先になるよう、呼び出し側は上限で止める。
    """
    steps = {step for step, sortie in unread_dispatches(mem, castle)
             if not exclude_hero or sortie.get('general') != chart.HERO}
    now = int(mem.get('tick') or 0)
    for step, sortie in _sorties(mem).items():
        if not isinstance(sortie, dict) or step in steps:
            continue
        if sortie.get('status') != 'launched_unconfirmed':
            continue
        if _reserved_move_target(mem, step, sortie) != castle:
            continue
        order = (_world(mem).get('launched_orders') or {}).get(step) or {}
        if (order.get('purpose') or sortie.get('purpose')) != 'move':
            continue
        tick = sortie.get('tick')
        if type(tick) is not int or not 0 <= now - tick < SORTIE_BUSY_TICKS:
            continue
        if exclude_hero and sortie.get('general') == chart.HERO:
            continue
        steps.add(step)
    return len(steps)


def arrival_probe_due(mem, castle, *, cooldown=False):
    """Transfers sent into ``castle`` have left the busy window and its list was
    not read since: that list is the only receipt of their arrival.

    g1097 2026-11-03 (chapter 5): アイアイエー was recorded empty from a reading
    26k ticks old while 14 moves had gone there. No list was ever opened, so the
    generals who stood there never sortied. ``cooldown`` spaces the probe
    *orders* a candidate builder mints; the order already running is not
    affected (``_source_list_open`` calls without it).
    """
    now = int(mem.get('tick') or 0)
    unread = unread_dispatches(mem, castle)
    if not unread:
        return False
    if incoming(mem, castle):
        # Non-road chapters wait until every in-flight move leaves the busy
        # window (#3515 / #2841 contract). In a road chapter (ch9), hops are
        # short and follow-up moves run back-to-back, so waiting for incoming()
        # to drain hides already-arrived units at the front castle (#4851).
        last_read = (mem.get('route_probe_read_tick') or {}).get(castle)
        road_ready = (
            is_road(mem.get('chapter'))
            and (last_read is None or now - int(last_read) >= PROBE_INTERVAL)
            and any(now - sortie['tick'] >= ROAD_ARRIVAL_PROBE_DELAY
                    or sortie.get('status') == 'overdue'
                    for _, sortie in unread)
        )
        if not road_ready:
            return False
    if cooldown:
        asked = (mem.get('arrival_probe_tick') or {}).get(castle)
        return asked is None or now - int(asked) >= PROBE_INTERVAL
    return True


def probe_due(mem, castle):
    """A dispatched transfer permits opening a list, never guessing arrival."""
    if not is_road(mem.get('chapter')):
        return arrival_probe_due(mem, castle)
    now = int(mem.get('tick') or 0)
    last = (mem.get('route_probe_read_tick') or {}).get(castle)
    return (bool(incoming(mem, castle) or unread_dispatches(mem, castle))
            and (last is None or now - int(last) >= PROBE_INTERVAL))


# A recall's destination read is due only this long; an old entry must not
# keep minting an unbudgeted probe (the read pops only a complete roster).
ROSTER_READ_DUE_TTL = 900


def roster_read_due(mem):
    """Castles whose roster read has come due, keyed by their due tick.

    ``roster_read_due[castle]`` stores the read's *due time* — a recall lands
    after its walking delay — not the request tick, so an entry counts only
    once ``tick <= now``. An entry past ``ROSTER_READ_DUE_TTL`` is stale: the
    read pops a due only on a complete roster, so an old one would keep an
    unbudgeted probe in front of every plan. It is dropped here for every
    chapter, not just chapter 9's corridor (docich#5127).
    """
    now = int(mem.get('tick') or 0)
    raw = mem.get('roster_read_due') or {}
    for castle, tick in list(raw.items()):
        if type(tick) is not int or now - tick > ROSTER_READ_DUE_TTL:
            raw.pop(castle, None)          # stale past due: drop, never re-read
    return {castle: tick for castle, tick in raw.items() if tick <= now}


def _remember_residents(mem, castle, names):
    """Mark the generals standing in a read roster as resident in that castle.

    The monthly recall queue and the sortie planner read each general's
    individual status row, not the castle roster. A recalled camper who walks
    home appears in the destination list (the recall's arrival receipt) while
    his row still says 'camp', so the next month recalled him again
    (g1190 2026-11-17: オレガノ/ユイートル had been camp-recall targets for
    many months). The roster is authoritative for residency.
    """
    statuses = (mem.get('general_statuses') or {}).get('statuses')
    if not isinstance(statuses, dict) or not isinstance(names, (list, tuple)):
        return
    from ..decision_log import _record
    now = int(mem.get('tick') or 0)
    moved = []
    for name in names:
        row = statuses.get(name)
        if not isinstance(row, dict):
            continue
        if row.get('location') == 'castle' and row.get('castle') == castle:
            continue
        row.update(location='castle', castle=castle, location_observed=True, tick=now)
        moved.append(name)
    if moved:
        _record(mem, 'roster_resident_confirmed', castle=castle,
                observed_metric={'residents': list(names)[:12], 'moved': moved[:12]},
                reason='実一覧に居た将軍を在城として更新し、帰還済みの野営を再対象にしない')


def observed_roster(mem, castle, names):
    # Every chapter: chapter 4 recorded ビクトリア empty, never read it, and
    # sent five moves there (g1075 2026-10-29, #3037).
    mem.setdefault('route_probe_read_tick', {})[castle] = int(mem.get('tick') or 0)
    settle_listed_arrivals(mem, castle, names)
    _remember_residents(mem, castle, names)


def settle_listed_arrivals(mem, castle, names):
    """End the transfers into ``castle`` whose general its live list shows."""
    # The busy window bounds "still marching", not arrival evidence: an
    # overdue move's general standing in this list is arrival observed.
    overdue = [(step, sortie) for step, sortie in _moves_into(mem, castle)
               if sortie.get('status') == 'overdue']
    for step, sortie in [*incoming(mem, castle), *overdue]:
        if sortie.get('general') in names:
            transition_sortie_status(sortie, SortieStatus.ARRIVED,
                                             reason='roster_arrival_observed', strict=True)
            from ..decision_log import _record
            _record(mem, 'sortie_move_arrival_observed', chart_step=step,
                    general=sortie['general'], castle=castle,
                    reason='中継城の実一覧で移動した本人を確認し、次の出撃の前提を更新')


# ---------------------------------------------------------------------------
# Chapter 12 boss staging (owner 2026-11-24).
#
# A boss march straight from the home castle is absorbed by the castle on the
# line (measured: the hero sent home -> ディランダ stopped inside ヘリオポリス)
# or camps on the way, and every wave from home ended ``boss_sortie_overdue``.
# The chart's own boss source (12-B1; owner 2026-12-11: ヘリオポリス, no longer
# ディランダ) is where the assault starts: the hero walks the chart's relay first
# (a castle never sends its last general, so each hop needs a companion), the
# other generals follow, and only then do boss waves leave from that castle.
# The gathering is bounded: without progress for ``STAGING_MAX_TICKS`` it is
# abandoned and the old behaviour returns, until the hero is seen there.
# ---------------------------------------------------------------------------
STAGING_MAX_TICKS = 6000             # one relay hop measured 560..5000 ticks launch->roster (battles on the road)
STAGING_MAX_TOTAL = 24000            # hard cap from the start, whatever progress is claimed
# Owner 2026-12-14: 追従は3名ではボス波の供給が直列化し、本城に将軍が滞留する。
# 集結城に既にいる守備将軍もこの枠に数える（at_stage）。主人公+6名の計7名は
# 名簿がスクロールせず読める範囲（GENERAL_LIST_ROWS=8 未満）であり、同時に
# ボス波6口分の予備とその補充を1計画に載せられる。
STAGING_FOLLOWERS = 6          # generals besides the hero to gather at the staging castle
STAGING_MAX_REVERTS = 3
STAGING_PHASES = ('gathering', 'ready')


def _staging_book(mem, chapter):
    book = mem.get('boss_staging')
    if not isinstance(book, dict) or book.get('chapter') != chapter:
        book = mem['boss_staging'] = {'chapter': chapter, 'phase': 'idle', 'since': None,
                                      'reverts': 0}
    return book


def staging_phase(mem):
    """'gathering' | 'ready' while a chapter's boss staging governs boss sorties."""
    chapter = mem.get('chapter') or 0
    if chart.boss_staging(chapter) is None:
        return None
    book = mem.get('boss_staging')
    if not isinstance(book, dict) or book.get('chapter') != chapter:
        return None
    return book.get('phase') if book.get('phase') in STAGING_PHASES else None


def _staging_note(mem, kind, reason, **observed):
    from ..decision_log import _record
    _record(mem, kind, chart_step=None, strategy_variant='boss_staging',
            observed_metric=observed or None, reason=reason)


def staging_arm(mem):
    """Start the staging once the boss is open and the relay castles are ours."""
    chapter = mem.get('chapter') or 0
    spec = chart.boss_staging(chapter)
    if spec is None:
        return None
    book = _staging_book(mem, chapter)
    if book['phase'] not in ('idle', 'abandoned'):
        return book['phase']
    owned = _owned(mem)
    if any(c not in owned for c in spec['path']):
        return book['phase']
    now = int(mem.get('tick') or 0)
    if book['phase'] == 'abandoned':
        # Abandoning stops a hero who cannot get there. Once he is seen standing
        # in the staging castle there is nothing left to give up.
        sighted = _hero_sighted(mem, spec['castle'], whole=True)
        if (sighted is None
                or _hero_elsewhere(mem, book, spec['castle'])):
            return 'abandoned'
        book.update(phase='ready', since=now, started=now, reverts=0)
        book.pop('left_by', None)
        _staging_note(mem, 'boss_staging_resumed',
                      '主人公が拠点にいることを確認したため、打ち切った拠点からのボス出撃を再開する',
                      castle=spec['castle'], sighted_tick=sighted)
        return 'ready'
    book.update(phase='gathering', since=now, started=now)
    _staging_note(mem, 'boss_staging_started',
                  'ボス出撃を拠点へ集結してから出す（主人公が先に中継城を進み、他の将軍が追従する）',
                  castle=spec['castle'], path=list(spec['path']))
    return 'gathering'


def _staging_abandon(mem, book, reason, **observed):
    book['phase'] = 'abandoned'
    _staging_note(mem, 'boss_staging_abandoned',
                  f'{reason}。従来のボス出撃に戻す', **observed)
    return 'abandoned'


def _hero_status_tick(mem, castle):
    """Tick of the hero's newest own-status reading when it names ``castle``.

    Only a reading of this run and chapter that nothing has unsettled since: a
    fight or a departure marks his location dirty, a newer reading elsewhere
    replaces it, and a castle copied from an old roster was not observed.
    """
    from ..os_layer.roster import run_identity
    from ..os_layer.world import NAME
    from ..state.regions import flow
    newest, unsettled, voided = None, False, -1
    for book in (mem.get('general_statuses'), flow(mem).get('post_month_status')):
        rows = book.get('statuses') if isinstance(book, dict) else None
        row = rows.get(NAME) if isinstance(rows, dict) else None
        scope = book.get('scope') if isinstance(book, dict) else None
        if (not isinstance(row, dict) or type(row.get('tick')) is not int
                or not isinstance(scope, (list, tuple)) or not scope
                or scope[0] != mem.get('chapter')
                or book.get('identity') != run_identity(mem.get('_run_identity'))):
            continue
        dirty = book.get('dirty') or ()
        # Only one of the two books says which fields a battle unsettled.
        fields = dirty.get(NAME) if isinstance(dirty, dict) else (
            ('location',) if NAME in dirty else ())
        moved = 'location' in (fields or ())
        # The newer reading decides; at the same tick the unsettled one does.
        if newest is None or (row['tick'], moved) > (newest['tick'], unsettled):
            newest, unsettled = row, moved
        # A battle during the walk marks only the kept book, whatever the row
        # ticks say: it voids every reading that is not newer than the battle.
        if moved and isinstance(dirty, dict):
            stamp = (book.get('location_dirty_tick') or {}).get(NAME)
            voided = stamp if type(stamp) is int else float('inf')
    if (newest is None or unsettled or newest['tick'] <= voided or newest.get('location') != 'castle'
            or newest.get('castle') != castle or newest.get('castle_pending')
            or newest.get('castle_evidence') == 'previous_named_roster'):
        return None
    return newest['tick']


def _hero_sighted(mem, castle, whole=False):
    """Tick of the newest sighting of the hero in ``castle``, else None.

    A list page is a lower bound of the residents, so naming him is proof he
    stood there, and so is his own status panel. The sighting holds until he is
    ordered out or a newer whole read omits him. ``whole`` also accepts the
    castle's complete list, held to the same contradictions as any page.
    """
    from ..os_layer.world import NAME, _en_route
    world = _world(mem)
    page = (world.get('garrison_partial_tick') or {}).get(castle)
    if NAME not in ((world.get('garrison_partial') or {}).get(castle) or ()):
        page = None
    listed = None
    if whole and NAME in ((world.get('garrison') or {}).get(castle) or ()):
        listed = (world.get('garrison_tick') or {}).get(castle)
    tick = max((t for t in (page, listed, _hero_status_tick(mem, castle)) if type(t) is int),
               default=None)
    if (tick is None or NAME in _en_route(mem)[0]
            or NAME in (world.get('general_location_unknown') or ())):
        return None
    if any(other != castle and isinstance(names, list) and NAME in names
           for other, names in (world.get('garrison') or {}).items()):
        return None
    # A newer sighting in another castle, on a page or as his booked post.
    pages = world.get('garrison_partial_tick') or {}
    if any(other != castle and isinstance(names, list) and NAME in names
           and type(pages.get(other)) is int and pages[other] >= tick
           for other, names in (world.get('garrison_partial') or {}).items()):
        return None
    post = mem.get('hero_post')
    if (isinstance(post, dict) and post.get('castle') not in (None, castle)
            and type(post.get('tick')) is int and post['tick'] >= tick):
        return None
    if any(isinstance(sortie, dict) and sortie.get('general') == NAME
           and (type(sortie.get('tick')) is not int or sortie['tick'] >= tick)
           for sortie in (_sorties(mem) or {}).values()):
        return None
    read = (world.get('garrison_tick') or {}).get(castle)
    if type(read) is int and read >= tick and NAME not in ((world.get('garrison') or {}).get(castle) or ()):
        return None
    return tick


def _hero_left_staging(mem, book, stage, roster):
    """Evidence that the hero is no longer in the staging castle, else None.

    A list that was read and does not name him is evidence. A list that is
    merely unread is not: every month a recruit joins the hero's castle, so
    ``flows/month`` drops that castle's list to have it read again. Counting
    the gap as an absence sent the staging back to ``gathering`` after each
    recruiting month, which discarded every planned boss wave, and the fourth
    time abandoned the staging for the rest of the chapter (g1754 2026-12-22
    15-10, g1742 14-12). While unread, only a positive sighting elsewhere counts.
    """
    from ..os_layer.world import NAME, _en_route
    if isinstance(roster, list):
        if NAME in roster:
            return None
        # The monthly status sweep rebuilds a dropped list one confirmed general
        # at a time (post_month_status._assign), so a list without the hero is an
        # absence only when a whole read of it is newer than his last sighting.
        # g1754 2026-12-22 14:38: the sweep booked ギー alone and stopped every
        # boss wave while the hero stood there.
        read = (_world(mem).get('garrison_tick') or {}).get(stage)
        # g1754 2026-12-22 17:05: a cancelled sortie booked マカデミア alone, two
        # seconds after the hero's own status panel had named this castle.
        seen = max(int(book.get('since') or 0), _hero_sighted(mem, stage) or 0)
        if type(read) is int and read > seen:
            return 'roster'
    return _hero_elsewhere(mem, book, stage)


def _hero_elsewhere(mem, book, stage):
    """Positive evidence that puts the hero outside ``stage``, else None."""
    from ..os_layer.world import NAME, _en_route
    if NAME in _en_route(mem)[0]:
        return 'marching'
    if NAME in (_world(mem).get('general_location_unknown') or ()):
        return 'location_unknown'
    for castle, names in (_world(mem).get('garrison') or {}).items():
        if castle != stage and isinstance(names, list) and NAME in names:
            return 'other_roster'
    post = mem.get('hero_post')
    if (isinstance(post, dict) and post.get('castle') not in (None, stage)
            and type(post.get('tick')) is int
            and post['tick'] > int(book.get('since') or 0)):
        return 'status_post'
    return None


def staging_update(mem):
    """Advance gathering -> ready, revert, or abandon; returns the phase."""
    chapter = mem.get('chapter') or 0
    spec = chart.boss_staging(chapter)
    if spec is None or staging_phase(mem) is None:
        return staging_phase(mem)
    book = _staging_book(mem, chapter)
    now = int(mem.get('tick') or 0)
    owned = _owned(mem)
    stage = spec['castle']
    lost = [c for c in spec['path'] if c not in owned]
    if lost:
        return _staging_abandon(mem, book, '拠点または中継城を失った', lost=lost)
    roster = (_world(mem).get('garrison') or {}).get(stage)
    from ..os_layer.world import NAME
    paged = _hero_sighted(mem, stage)
    if isinstance(roster, list) and NAME not in roster and paged is not None:
        # He was seen there after the last whole read, so this list was pieced
        # together from single names. Unread, the next order reads everyone.
        _world(mem)['garrison'].pop(stage)
        roster = None
    ready = (isinstance(roster, list) and NAME in roster) or paged is not None
    if ready and book['phase'] == 'gathering':
        if (book.pop('left_by', 'roster') == 'roster' and paged is not None
                and book.get('reverts') and paged < int(book.get('since') or 0)):
            # He never left after this older page: the last list-only revert was false.
            book['reverts'] = int(book['reverts']) - 1
        book.update(phase='ready', since=now)
        _staging_note(mem, 'boss_staging_ready',
                      '拠点の将軍一覧に主人公を確認したため、拠点からボス出撃を始める（追従の将軍は拠点へ集め続ける）',
                      castle=stage, roster=list(roster or ())[:10], paged_tick=paged)
    elif book['phase'] == 'ready' and (left := _hero_left_staging(mem, book, stage, roster)):
        book['reverts'] = int(book.get('reverts') or 0) + 1
        book['left_by'] = left
        _staging_note(mem, 'boss_staging_reverted',
                      '主人公が拠点を離れた証拠があるため、ボス出撃を止めて集結へ戻す',
                      castle=stage, evidence=left, reverts=book['reverts'])
        if book['reverts'] > STAGING_MAX_REVERTS:
            return _staging_abandon(mem, book, '拠点の将軍一覧に主人公が繰り返し確認できない',
                                    reverts=book['reverts'])
        book.update(phase='gathering', since=now)
    if book['phase'] == 'ready':
        # The hero stands there: the gathering is over and the bounds below, which
        # stop a march that never arrives, no longer apply. Falling back would
        # only send the waves from castles whose road never reached the boss.
        return 'ready'
    progress = int(book.get('since') or now)
    # Each hop of the hero along the relay is progress (a march takes ~1000
    # ticks and its arrival is only read from the destination's list).
    here = hero_castle(mem, spec['path'])
    if here is not None and here != book.get('hero_at'):
        book.update(hero_at=here, hero_tick=now)
    progress = max(progress, int(book.get('hero_tick') or 0))
    # A march along the relay that left after the last progress counts too:
    # the hero's (or a follower's) launch is the staging working, even while
    # its arrival is still unread.
    for sortie in (_sorties(mem) or {}).values():
        if (isinstance(sortie, dict) and sortie.get('source') in spec['path']
                and sortie.get('target') in spec['path'][1:]
                and type(sortie.get('tick')) is int and sortie['tick'] <= now):
            progress = max(progress, sortie['tick'])
    if now - int(book.get('started') or now) > STAGING_MAX_TOTAL:
        return _staging_abandon(mem, book, f'開始から{STAGING_MAX_TOTAL}tick以内に拠点へ集結できない',
                                phase=book['phase'], waited=now - int(book.get('started') or now))
    if now - progress > STAGING_MAX_TICKS:
        return _staging_abandon(mem, book, f'{book["phase"]}のまま{STAGING_MAX_TICKS}tick進まない',
                                phase=book['phase'], waited=now - progress)
    return book['phase']


def staging_blocks(mem, order, source):
    """True when the staging forbids this boss sortie from ``source``.

    While gathering no boss wave leaves anywhere; once ready only the staging
    castle sends. A read-only roster probe never marches, so it is not blocked.
    """
    if not chart.is_boss_castle(order.get('target')) or order.get('purpose') == 'move':
        return False
    phase = staging_phase(mem)
    if phase is None or order.get('roster_probe') is True:
        return False
    if phase == 'gathering':
        return True
    return source != chart.boss_staging(mem.get('chapter') or 0)['castle']


def hero_castle(mem, path):
    """The relay castle the newest evidence puts the hero in, else None.

    A launched move's target counts as his castle once it is no longer
    marching (arrival is confirmed by the next list read, which replaces this
    estimate); a roster or the monthly status that is newer wins.
    """
    from ..os_layer.world import NAME
    world = _world(mem)
    evidence = []
    garrison = world.get('garrison') or {}
    post = mem.get('hero_post')
    if isinstance(post, dict) and post.get('castle') in path and type(post.get('tick')) is int:
        # The monthly status names his castle as of its own tick; a roster
        # that no longer lists him there supersedes it (e2e 2026-11-25: the
        # arrival was booked in the destination's list while the post still
        # said アルマムーン, so the next hop was never planned).
        listed = garrison.get(post['castle'])
        if not (isinstance(listed, list) and NAME not in listed):
            evidence.append((post['tick'], 1, post['castle']))
    ticks = world.get('garrison_tick') or {}
    for castle in path:
        names = garrison.get(castle)
        if isinstance(names, list) and NAME in names:
            # A list booked without a read has no tick of its own; rank it by
            # the current tick so it competes with the other evidence.
            evidence.append((ticks[castle] if type(ticks.get(castle)) is int
                             else int(mem.get('tick') or 0), 2, castle))
    for sortie in (_sorties(mem) or {}).values():
        if (isinstance(sortie, dict) and sortie.get('general') == NAME
                and sortie.get('target') in path and type(sortie.get('tick')) is int
                and sortie.get('status') in ('arrived', 'overdue')):
            evidence.append((sortie['tick'], 0, sortie['target']))
    best = max(evidence)[2] if evidence else None
    # The staging only ever walks him forward: a partial roster that does not
    # list him, or a stale status post, must not send the plan back (e2e
    # 2026-11-25: hero_at fell from ブラックランド to アルマムーン mid-march).
    book = mem.get('boss_staging')
    prior = book.get('hero_at') if isinstance(book, dict) and book.get('chapter') == mem.get('chapter') else None
    if prior in path and (best is None or path.index(prior) > path.index(best)):
        return prior
    return best
