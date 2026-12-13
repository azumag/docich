"""Chapter advance party: select on the upper list, verify the lower list.

SFC manual pp. 10-11/27 and the unedited SFC play video
https://www.youtube.com/watch?v=RMj5tDn7Ek8&t=1972s (32:52-32:57):
A adds a general to the lower panel; the third opens よろしいですか？.
This is a separate foreground transaction, never a merchant/event B fallback.
The g684 native frame measures names at x=48..104 and the pane's scrolling
arrow at x=112. Full selection/departure still needs live acceptance.
No planned key press creates a garrison/arrival receipt.
"""
from __future__ import annotations

from ... import hanjuku_reference as reference
# The party-screen readers live in the OS layer; re-exported for existing callers.
from ..os_layer.starter_view import NAME_LEFT, NAME_RIGHT, UPPER_ROW_Y, kind, rows  # noqa: F401

MAX_PICKS = 3
MAX_RETRIES = 3
NAV_WAIT = 6
NAV_PRESS_LIMIT = 9
STARTER_SCAN_MAX_STEPS = 48
STARTER_SEEK_MAX_STEPS = 48
# The chapter-end save and the advance party were 2-3 observations apart in
# both measured transitions; 600 observations (~15 min at 1.5 s) bounds a
# marker that never gets its party screen.
CHAPTER_END_SAVE_WINDOW = 600


def _record(mem, decision, **kwargs):
    from ..decision_log import _record as record
    record(mem, decision, chart_step='starter', **kwargs)


def _chapter_boss_finished(mem, chapter):
    """True when this chapter's boss is the battle in memory or already beaten."""
    from ... import hanjuku_chart as chart
    boss = chart.BOSSES.get(chapter)
    battle = mem.get('battle')
    if isinstance(battle, dict) and boss and battle.get('enemy') == boss:
        return True
    if mem.get('boss_defeated') == chapter:
        return True
    return chart.boss_castle(chapter) in (mem.get('captured') or ())


def _sortie_key(name, scan_index):
    """Owner strength order for advance-party candidates; smaller is stronger."""
    return reference.general_sortie_key(name, index=scan_index)


def _ordered_candidates(episode, upper):
    ordered = []
    for name in list(episode.get('scanned') or ()) + [w for _, _, w in upper]:
        if name not in ordered:
            ordered.append(name)
    return ordered


def _remember_scan(episode, page):
    scanned = episode.setdefault('scanned', [])
    for name in page:
        if name not in scanned:
            scanned.append(name)
    return scanned


def _scan_state(page, hand):
    return {'page': list(page), 'hand': list(hand)}


def _enter_next_chapter_after_save(mem):
    """Advance on the measured chapter-end save + advance-party pair.

    g1153 (2026-11-07) beat クイーン, answered the save prompt
    「セーブをしゅうりょうして…」 at 22:48:34 and got the advance party at
    22:48:37, but kept chapter 1 until the next month's HUD「2わ」at 22:56:20.
    The party selection therefore ran with chapter-1 coordinates and the owner
    saw the game sitting in 第2話 while the bot still thought 第1話 (report
    22:58). The same pair precedes chapter 3 in g1059 (2026-10-28 05:21:42 →
    05:21:45), where the にせヒーロー fight was still the battle memory.

    Fail-closed: only the measured prompt arms the marker (prompts.py), only
    this party screen consumes it, and only while the chapter's boss is the
    battle in memory / already finished. A refused save or a game-over
    restart party therefore cannot advance anything.
    """
    armed = mem.get('chapter_end_save')
    chapter = mem.get('chapter')
    if not isinstance(armed, dict):
        return
    if type(chapter) is not int:
        mem.pop('chapter_end_save', None)
        return
    tick, now = armed.get('tick'), mem.get('tick')
    if (armed.get('chapter') != chapter or not _chapter_boss_finished(mem, chapter)
            or type(tick) is not int or type(now) is not int
            or not 0 <= now - tick <= CHAPTER_END_SAVE_WINDOW):
        mem.pop('chapter_end_save', None)
        return
    mem.pop('chapter_end_save', None)
    from ..strategy.campaign import _enter_chapter
    _enter_chapter(mem, chapter + 1, evidence='chapter_end_save_party',
                   reason='章末セーブの確認直後に先発隊の選択が始まったため次章を確定し、前章の座標・出撃・購入状態を初期化')


def _navigation(mem, episode, move, label, hand, selected, *, screen=None):
    signature = [label, list(hand)]
    nav = episode.get('nav') or {}
    if nav.get('signature') != signature:
        nav = {'signature': signature, 'presses': 0, 'burst': 0, 'waits': 0}
    episode['nav'] = nav
    if nav['presses'] >= NAV_PRESS_LIMIT:
        _record(mem, 'starter_navigation_stalled', observed_metric={'selected': selected},
                reason='先発隊カーソルが動かないため入力を保留して再観測する')
        return []
    # Intro animation may ignore initial arrows. Retry only arrows after a
    # short wait, within a total budget; never cancel the party with B.
    if nav['burst'] >= MAX_RETRIES:
        nav['waits'] += 1
        if nav['waits'] <= NAV_WAIT:
            return []
        nav.update(burst=0, waits=0)
    actions = [move]
    if screen is not None:
        from ..os_layer.commands import starter_list_batch
        limit = min(MAX_RETRIES - nav['burst'], NAV_PRESS_LIMIT - nav['presses'])
        actions = starter_list_batch(screen, label, limit=limit) or actions
    count = sum(action.get('type') == 'pad' for action in actions)
    nav['presses'] += count
    nav['burst'] += count
    _record(mem, 'starter_navigation', observed_metric={'selected': selected},
            reason='実先発隊カーソルから選択・不足拒否の項目へ移動する')
    return actions


def _seek_offscreen_target(mem, episode, target_name, ordered, upper, hand, selected):
    """Bounded one-row scroll toward a scanned target outside the four-row page."""
    from ..os_layer.commands import pad
    page = [w for _, _, w in upper]
    if target_name not in ordered:
        episode['attempts'][target_name] = episode['attempts'].get(target_name, 0) + 1
        episode.pop('seek', None)
        _record(mem, 'starter_target_missing', general=target_name,
                observed_metric={'selected': selected},
                reason='走査済みの目標将軍が一覧順から消えたため次点候補へ進む')
        return []
    target_idx = ordered.index(target_name)
    visible_indices = [ordered.index(w) for w in page if w in ordered]
    if not visible_indices or min(visible_indices) < target_idx < max(visible_indices):
        episode['attempts'][target_name] = episode['attempts'].get(target_name, 0) + 1
        episode.pop('seek', None)
        _record(mem, 'starter_target_missing', general=target_name,
                observed_metric={'selected': selected, 'visible': page},
                reason='目標将軍が現在の一覧ギャップ内にだけ見えるため無限シークを避けて次点候補へ進む')
        return []
    base_direction = 'up' if target_idx < min(visible_indices) else 'down'
    prior = episode.get('seek') or {}
    reversed_once = (isinstance(prior.get('signature'), list)
                     and prior['signature'][0] == target_name and bool(prior.get('reversed')))
    direction = ('down' if base_direction == 'up' else 'up') if reversed_once else base_direction
    signature = [target_name, direction]
    seek = prior
    if seek.get('signature') != signature:
        seek = {'signature': signature, 'steps': 0, 'same': 0, 'last': None,
                'reversed': reversed_once}
    current = _scan_state(page, hand)
    seek['same'] = seek.get('same', 0) + 1 if seek.get('last') == current else 0
    seek['last'] = current
    seek['steps'] = seek.get('steps', 0) + 1
    episode['seek'] = seek
    if seek['same'] >= 2 or seek['steps'] > STARTER_SEEK_MAX_STEPS:
        if not seek.get('reversed'):
            reverse = 'up' if direction == 'down' else 'down'
            episode['seek'] = {'signature': [target_name, reverse], 'steps': 0, 'same': 0,
                               'last': current, 'reversed': True}
            _record(mem, 'starter_seek_reverse', general=target_name,
                    observed_metric={'selected': selected, 'direction': reverse},
                    reason='目標将軍へのスクロールが進まないため一度だけ逆方向へ切り替える')
            return [pad(reverse)]
        episode['attempts'][target_name] = MAX_RETRIES
        episode.pop('seek', None)
        _record(mem, 'starter_seek_stalled', general=target_name,
                observed_metric={'selected': selected, 'direction': direction},
                reason='目標将軍への双方向スクロールが進まないため無限ループを避けて次点候補へ進む')
        return []
    _record(mem, 'starter_seek', general=target_name,
            observed_metric={'selected': selected, 'direction': direction},
            reason='走査済みの強い目標将軍が4行枠外にあるため表示位置までスクロールする')
    return [pad(direction)]


def step(screen, mem, frame):
    from ..os_layer.commands import menu_to, pad
    from ..os_layer.screen import find_hand
    seen = kind(screen)
    if seen is not None:
        _enter_next_chapter_after_save(mem)
    episode = mem.get('starter_party')
    if episode and (episode.get('run_identity') != mem.get('_run_identity')
                    or episode.get('chapter') != mem.get('chapter')):
        mem.pop('starter_party', None)
        episode = None
    if seen is None:
        if (episode and not episode.get('confirm_sent')
                and screen.kind in {'text', 'unknown', 'yes_no', 'shop_list'}):
            _record(mem, 'starter_unread', reason='先発隊の選択途中の未読画面を再観測し、既定入力で出発しない')
            return []
        if episode and episode.get('confirm_sent') and screen.kind not in {'unknown', 'transition'}:
            _record(mem, 'starter_departed_observed',
                    observed_metric={'selected': episode.get('selected'), 'screen': screen.kind},
                    reason='先発隊の確定後に別画面へ遷移したことを確認。次章の在城・到着は別途実測する')
            mem.pop('starter_party', None)
            # The starter party only appears between chapters. Drop the
            # finished chapter's orders and route state now: keeping them let
            # one chapter-4 site sortie start after the chapter-end save and
            # before the next chapter was measured (g1163 2026-11-09 04:04).
            from ..strategy import campaign
            campaign.finish_chapter(mem)
        return None
    identity = mem.get('_run_identity')
    if not episode or episode.get('run_identity') != identity or episode.get('chapter') != mem.get('chapter'):
        episode = mem['starter_party'] = {'run_identity': identity, 'chapter': mem.get('chapter'),
                                        'selected': [], 'attempts': {}, 'waits': 0}
    lower = rows(screen, selected=True)
    upper = rows(screen)
    selected = [w for _, _, w in lower] if lower is not None else None
    if selected is not None:
        if episode.get('selected') != selected:
            _record(mem, 'starter_selected_observed', observed_metric={'selected': selected},
                    reason='下側の実先発隊欄から選択済みの将軍を確認する')
        episode['selected'] = selected
    if seen == 'starter_confirm':
        label = 'うむッ!' if selected is not None and len(selected) == MAX_PICKS else 'いかんッ!'
        positions = [(x, line.y) for line in screen.lines for x, w in line.spans()
                     if w in ('うむッ!', 'いかんッ!') and line.y >= 176]
        if len(positions) != 2:
            return []
        screen.hand = find_hand(frame, option_positions=positions)
        move = menu_to(screen, label)
        if move is None:
            return []
        if move != 'here':
            return _navigation(mem, episode, move, label, screen.hand, selected)
        episode.pop('nav', None)
        episode['confirm_sent'] = label == 'うむッ!'
        _record(mem, 'starter_confirm' if episode['confirm_sent'] else 'starter_underfilled_rejected',
                observed_metric={'selected': selected}, expected_metric={'count': MAX_PICKS},
                reason='実先発隊3人を確認して出発を確定する' if episode['confirm_sent']
                       else '先発隊3人を確認できないため選択画面に戻る')
        return [pad('a')]
    if lower is None or upper is None:
        _record(mem, 'starter_unread', reason='先発隊の実名・人数を読み直し、未読のまま章を進めない')
        return []
    if len(selected) == MAX_PICKS:
        return []  # the game itself opens its final confirmation
    screen.hand = find_hand(frame, option_positions=[(NAME_LEFT, y) for y in UPPER_ROW_Y])
    if screen.hand is None:
        return []
    page = [w for _, _, w in upper]
    scanned = _remember_scan(episode, page)
    if not episode.get('scan_done'):
        if len(upper) + len(selected) < 4:
            episode['scan_done'] = True
            _record(mem, 'starter_scan_complete', observed_metric={'count': len(scanned)},
                    reason='上側4行枠が埋まらずスクロール先がないため全候補の確認を完了する')
        else:
            if episode.get('first_page') is None:
                episode['first_page'] = list(page)
            current = _scan_state(page, screen.hand)
            episode['scan_same'] = (episode.get('scan_same', 0) + 1
                                    if episode.get('scan_last') == current else 0)
            episode['scan_last'] = current
            scan_steps = episode.get('scan_steps', 0)
            bottom = scan_steps > 0 and episode['scan_same'] >= 2
            wrapped = (scan_steps >= 2 and page == episode['first_page']
                       and len(scanned) > len(episode['first_page']))
            bounded = scan_steps >= STARTER_SCAN_MAX_STEPS
            if bottom or wrapped or bounded:
                episode['scan_done'] = True
                _record(mem, 'starter_scan_complete',
                        observed_metric={'count': len(scanned), 'steps': scan_steps,
                                         'finish': ('bottom' if bottom else
                                                    'wrap' if wrapped else 'bounded')},
                        reason='先発隊一覧の下端・ラップアラウンド・有界ガードを確認し全候補の走査を完了する')
            else:
                episode['scan_steps'] = scan_steps + 1
                _record(mem, 'starter_scan', observed_metric={'count': len(scanned)},
                        reason='初期表示の4人だけでなく先発隊一覧全体を走査する')
                return [pad('down')]
    pending = episode.get('pending')
    if pending:
        if pending in selected:
            episode.pop('pending', None)
            episode['waits'] = 0
        else:
            episode['waits'] += 1
            if episode['waits'] < 3:
                return []
            episode.pop('pending', None)
            episode['waits'] = 0
    ordered = _ordered_candidates(episode, upper)
    choices = [name for name in ordered
               if name not in selected and episode['attempts'].get(name, 0) < MAX_RETRIES]
    if not choices:
        _record(mem, 'starter_unread', observed_metric={'selected': selected},
                reason='選択可能な実将軍を確認できないため0人・不足人数での出発を保留する')
        return []
    target_name = min(choices, key=lambda name: _sortie_key(name, ordered.index(name)))
    target = next((r for r in upper if r[2] == target_name), None)
    if target is None:
        return _seek_offscreen_target(mem, episode, target_name, ordered, upper,
                                      screen.hand, selected)
    episode.pop('seek', None)
    # Limit navigation to this upper pane: the same selected name below must
    # never be treated as an available row or toggled back out.
    from dataclasses import replace
    upper_screen = replace(screen, lines=[l for l in screen.lines if 32 <= l.y < 112])
    move = menu_to(upper_screen, target[2])
    if move is None:
        return []
    if move != 'here':
        return _navigation(mem, episode, move, target[2], screen.hand, selected, screen=screen)
    episode.pop('nav', None)
    episode['pending'] = target[2]
    episode['attempts'][target[2]] = episode['attempts'].get(target[2], 0) + 1
    _record(mem, 'starter_select', general=target[2], observed_metric={'selected': selected},
            reason='上側の実一覧で先発将軍を選び、次の画面で下側への追加を確認する')
    return [pad('a')]
