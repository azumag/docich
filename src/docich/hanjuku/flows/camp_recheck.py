"""Bounded named re-observation after a planned retreat, without inferred arrival.

The roster/SELECT/status route reuses the measured broken-egg repair UI.
No game/provider I/O lives here. Only the existing recall sender owns dispatch.
"""
from ..os_layer import roster as roster_receipts
from ... import hanjuku_chart as chart
from ...hanjuku_egg_stock import observed_uses
from ..state import egg_memory
from ..state.recall_phases import (CampRecheckStage, RecallStage,
                                   coerce_camp_recheck_stage, coerce_recall_stage,
                                   RecallVerificationStatus)
from ..state.regions import flow as _flow, journal as _journal, plan as _plan_region, owned_value, sorties as _sorties
from ..os_layer.screen import BATTLE_FOREGROUND_KINDS

RETRY_TICKS = 30
ATTEMPT_LIMIT = 3
READ_LIMIT = 3
STATUS_CLOSE_READ_LIMIT = 4
TEXT_GAP_LIMIT = 3               # unreadable text frames between two recall screens
ARRIVAL_READ_LIMIT = 3
RESEND_LIMIT = 3          # returns re-allowed for one general still seen camping
ARRIVAL_RETRY_TICKS = 120


def camp_state(mem):
    """The camp-recheck-owned session, migrating legacy mixed recall state."""
    store = _flow(mem)
    state = store.get('camp_recheck')
    if isinstance(state, dict):
        stage = state.get('stage')
        if isinstance(stage, str) and stage in {RecallStage.MENU, RecallStage.DEST, RecallStage.AWAIT_DISPATCH, RecallStage.AWAIT_DISPATCH_STALE}:
            store['recall'] = state
            store.pop('camp_recheck', None)
            return None
        return state
    legacy = store.get('recall')
    legacy_stage = legacy.get('stage') or '' if isinstance(legacy, dict) else ''
    if (isinstance(legacy, dict)
            and ((isinstance(legacy_stage, str) and legacy_stage.startswith('recheck_'))
                 or ((legacy.get('retreat_recheck') or legacy.get('anonymous_recheck'))
                     and not legacy_stage))):
        store['camp_recheck'] = legacy
        store.pop('recall', None)
        return legacy
    return None


def is_active(mem):
    return camp_state(mem) is not None


def active_owner_state(mem):
    state = camp_state(mem)
    if isinstance(state, dict):
        return state
    state = _flow(mem).get('recall')
    return state if isinstance(state, dict) else {}


def owns_recheck_ui(mem):
    """Is a named/anonymous recheck walking its own menus right now?

    Its stages are not the recall stages the router already protects, so a
    live castle jump used to answer the opened camp menu with [] until the
    status-panel close pressed B (g1754 2026-12-22 12:24:26).
    """
    stage = (camp_state(mem) or {}).get('stage')
    return isinstance(stage, str) and stage.startswith('recheck_')


def _pop_owner_state(mem, state):
    store = _flow(mem)
    if store.get('camp_recheck') is state:
        return store.pop('camp_recheck', None)
    if store.get('recall') is state:
        return store.pop('recall', None)
    return None


def _move_to_camp_recheck(mem, state):
    store = _flow(mem)
    if store.get('recall') is state:
        store.pop('recall', None)
    store['camp_recheck'] = state
    return state


def _move_to_recall(mem, state):
    store = _flow(mem)
    if store.get('camp_recheck') is state:
        store.pop('camp_recheck', None)
    store['recall'] = state
    return state


def _clean_name(name):
    return (isinstance(name, str) and 1 <= len(name) <= 32
            and '\ufffd' not in name and not any(ch.isspace() for ch in name))


_ALLOWED_KINDS = {
    CampRecheckStage.RECHECK_ROSTER_OPEN: {'main_menu', 'map', 'unknown'},
    CampRecheckStage.RECHECK_PICK: {'text', 'main_menu', 'unknown'},
    CampRecheckStage.RECHECK_ROSTER_READ: {'text', 'unknown'},
    CampRecheckStage.RECHECK_FOCUS: {'map', 'text', 'unknown'},
    CampRecheckStage.RECHECK_STATUS: {'text', 'map', 'unknown'},
    CampRecheckStage.RECHECK_READ: {'text', 'unknown'},
    CampRecheckStage.RECHECK_CLOSE: {'text', 'unknown'},
    RecallStage.MENU: {'text', 'unknown', 'castle_menu'},
    RecallStage.DEST: {'world_map', 'map_target', 'map', 'text', 'unknown'},
    RecallStage.Y_ROUTE: {'world_map', 'map_target', 'map', 'text', 'unknown'},
    RecallStage.AWAIT_DISPATCH: {'world_map', 'map_target', 'map', 'text', 'unknown'},
    # docich#5665: a dispatch wait whose proof window ran out demotes here;
    # the stale wait owns the same screens while it retries the proof.
    RecallStage.AWAIT_DISPATCH_STALE: {'world_map', 'map_target', 'map', 'text', 'unknown'},
}


def _new_owner(state):
    return isinstance(state, dict) and ('retreat_recheck' in state or 'anonymous_recheck' in state)


def _owner_shape(mem, state):
    stage, actor = state.get('stage'), state.get('general')
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    now, chapter = mem.get('tick'), mem.get('chapter')
    if (not isinstance(stage, str) or stage not in _ALLOWED_KINDS
            or type(state.get('steps')) is not int or state['steps'] < 0
            or type(now) is not int or now < 0 or type(chapter) is not int or chapter <= 0
            or (stage == CampRecheckStage.RECHECK_CLOSE and 'reads' not in state)
            or identity is None or any(type(state[key]) is not bool for key in
                                      ('retreat_recheck', 'anonymous_recheck', 'arrival_check_only') if key in state)
            or not (state.get('retreat_recheck') or state.get('anonymous_recheck'))):
        return False
    if any(key in state and (type(state[key]) is not int or not 0 <= state[key] <= limit)
           for key, limit in (('reads', STATUS_CLOSE_READ_LIMIT if stage == 'recheck_close' else READ_LIMIT),
                              ('scrolls', roster_receipts.MAX_GENERALS))):
        return False
    if state.get('retreat_recheck'):
        return (_clean_name(actor) and roster_receipts.run_identity(state.get('identity')) == identity
                and type(state.get('chapter')) is int and state['chapter'] == chapter
                and type(state.get('recheck_tick')) is int and 0 <= state['recheck_tick'] <= now)
    return (stage in {CampRecheckStage.RECHECK_STATUS, CampRecheckStage.RECHECK_READ,
                      CampRecheckStage.RECHECK_CLOSE, RecallStage.MENU, RecallStage.DEST,
                      RecallStage.Y_ROUTE, RecallStage.AWAIT_DISPATCH,
                      RecallStage.AWAIT_DISPATCH_STALE}
            and (_clean_name(actor) or actor is None and stage in {CampRecheckStage.RECHECK_STATUS, CampRecheckStage.RECHECK_READ})
            and roster_receipts.run_identity(state.get('anonymous_identity')) == identity
            and type(state.get('anonymous_chapter')) is int and state['anonymous_chapter'] == chapter)


def owns_dialog(screen, mem):
    state = active_owner_state(mem)
    return (_new_owner(state) and _owner_shape(mem, state) and isinstance(screen.kind, str)
            and screen.kind in _ALLOWED_KINDS[state['stage']])


def _new_episode(mem):
    identity, chapter, now = (roster_receipts.run_identity(mem.get('_run_identity')),
                              mem.get('chapter'), mem.get('tick'))
    if identity is None or type(chapter) is not int or chapter <= 0 or type(now) is not int or now < 0:
        return None
    old = _flow(mem).get('retreat_camp_episode') or {}
    serial = (old.get('serial') if isinstance(old, dict) and old.get('identity') == identity
              and type(old.get('chapter')) is int and old['chapter'] == chapter
              and type(old.get('serial')) is int and old['serial'] > 0 else 0)
    episode = {'identity': identity, 'chapter': chapter, 'serial': serial + 1, 'started_tick': now}
    _flow(mem)['retreat_camp_episode'] = dict(episode)
    return episode


def _valid_episode(mem, state):
    episode, current = state.get('camp_episode'), _flow(mem).get('retreat_camp_episode')
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    now, chapter = mem.get('tick'), mem.get('chapter')
    return (identity is not None and isinstance(episode, dict) and isinstance(current, dict)
            and roster_receipts.run_identity(episode.get('identity')) == identity
            and roster_receipts.run_identity(current.get('identity')) == identity
            and type(chapter) is int and chapter > 0
            and type(episode.get('chapter')) is int and episode['chapter'] == chapter
            and type(current.get('chapter')) is int and current['chapter'] == chapter
            and type(episode.get('serial')) is int and episode['serial'] > 0
            and type(current.get('serial')) is int and current['serial'] == episode['serial']
            and type(now) is int and type(episode.get('started_tick')) is int
            and type(current.get('started_tick')) is int
            and current['started_tick'] == episode['started_tick']
            and 0 <= episode['started_tick'] <= now)


def _camp_shape(proof):
    return (isinstance(proof, dict) and type(proof.get('schema')) is int and proof['schema'] == 1
            and roster_receipts.run_identity(proof.get('identity')) is not None
            and type(proof.get('chapter')) is int and proof['chapter'] > 0
            and type(proof.get('episode')) is int and proof['episode'] > 0
            and type(proof.get('episode_tick')) is int and type(proof.get('observed_tick')) is int
            and 0 <= proof['episode_tick'] <= proof['observed_tick']
            and proof.get('origin') in ('named_focus', 'anonymous_map_open', 'named_focus_occluded',
                                         'anonymous_occluded')
            and isinstance(proof.get('target'), list) and len(proof['target']) == 2
            and all(type(value) is int for value in proof['target'])
            and isinstance(proof.get('frame_sha256'), str) and len(proof['frame_sha256']) == 64
            and all(ch in '0123456789abcdef' for ch in proof['frame_sha256'])
            and isinstance(proof.get('roofs'), list))


def _valid_camp(mem, state):
    from .recall import RECALL_LIMIT
    if not isinstance(state, dict):
        return False
    proof = state.get('camp_observation')
    if not _camp_shape(proof) or not _valid_episode(mem, state):
        return False
    episode = state['camp_episode']
    return (roster_receipts.run_identity(proof['identity']) == episode['identity']
            and proof['chapter'] == episode['chapter'] and proof['episode'] == episode['serial']
            and proof['episode_tick'] == episode['started_tick']
            and proof['target'] == state.get('target')
            and proof['observed_tick'] <= mem['tick']
            and _proof_age(mem, state, proof['observed_tick']) <= RECALL_LIMIT)


def _observe_camp(screen, mem, frame, state, origin):
    from .recall import RECALL_ARRIVE_PX
    from ..os_layer.readers import _cursor
    from ..os_layer.readers import castle_roofs, own_camps
    if screen.kind != 'map' or frame is None or not _valid_episode(mem, state):
        return None
    cursor = _cursor(screen)
    under = [camp for camp in own_camps(frame) if not camp.get('clipped') and cursor
             and all(abs(camp['target'][axis] - cursor[axis]) <= RECALL_ARRIVE_PX for axis in (0, 1))]
    if len(under) != 1 or list(under[0]['target']) != state.get('target'):
        return None
    roofs = sorted([r['kind'], *r['target']] for r in castle_roofs(frame))
    episode = state['camp_episode']
    return {'schema': 1, 'identity': episode['identity'], 'chapter': episode['chapter'],
            'episode': episode['serial'], 'episode_tick': episode['started_tick'],
            'observed_tick': mem['tick'], 'origin': origin, 'target': list(under[0]['target']),
            'frame_sha256': frame.digest(), 'roofs': roofs if len(roofs) >= 2 else []}


def _occluded_receipt(mem, frame, state, origin):
    """Bind the camp menu an occluded A opened to this episode's target."""
    from ..os_layer.pixels import Frame
    from ..os_layer.readers import castle_roofs
    target = state.get('target')
    if not target or not isinstance(frame, Frame):
        return None
    roofs, episode = sorted([r['kind'], *r['target']] for r in castle_roofs(frame)), state['camp_episode']
    return {'schema': 1, 'identity': episode['identity'], 'chapter': episode['chapter'],
            'episode': episode['serial'], 'episode_tick': episode['started_tick'],
            'observed_tick': mem['tick'], 'origin': origin, 'target': list(target),
            'frame_sha256': frame.digest(), 'roofs': roofs if len(roofs) >= 2 else []}


def _valid_status(mem, state):
    from .recall import RECALL_LIMIT
    proof = state.get('named_status')
    if not _valid_camp(mem, state) or not isinstance(proof, dict):
        return False
    camp, episode = state['camp_observation'], state['camp_episode']
    return (type(proof.get('schema')) is int and proof['schema'] == 1
            and _clean_name(proof.get('general')) and proof['general'] == state.get('general')
            and type(proof.get('hp')) is int and proof['hp'] > 0
            and roster_receipts.run_identity(proof.get('identity')) == episode['identity']
            and type(proof.get('chapter')) is int and proof['chapter'] == episode['chapter']
            and type(proof.get('episode')) is int and proof['episode'] == episode['serial']
            and proof.get('camp_frame_sha256') == camp['frame_sha256']
            and type(proof.get('camp_observed_tick')) is int and proof['camp_observed_tick'] == camp['observed_tick']
            and type(proof.get('tick')) is int and camp['observed_tick'] <= proof['tick'] <= mem['tick']
            and _proof_age(mem, state, proof['tick']) <= RECALL_LIMIT)


def _valid_scope(mem, *, include_paused_wave=False):
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    queue, valid = _flow(mem).get('retreat_rechecks'), {}
    chapter, now = mem.get('chapter'), mem.get('tick')
    statuses = {RecallVerificationStatus.NEEDS_OBSERVATION, RecallVerificationStatus.DISPATCH_UNCONFIRMED, RecallVerificationStatus.ARRIVAL_UNCONFIRMED,
                RecallVerificationStatus.ANONYMOUS_RECHECK_EXHAUSTED}
    if chapter == 9 and (mem.get('boss_wave_generals') or {}) and not include_paused_wave:
        # While boss waves are in flight the field belongs to the boss plan:
        # the 30-camp recheck queue kept the active boss step waiting for
        # minutes (live g1288 2026-11-20 08:09-08:25). Leave the queue intact
        # and resume it when the wave list empties; deferring is not losing
        # the named observations.
        return {}
    if (identity is not None and type(chapter) is int and chapter > 0
            and type(now) is int and now >= 0 and isinstance(queue, dict)):
        for name, row in queue.items():
            if len(valid) >= roster_receipts.MAX_GENERALS:
                break
            # Chapter 9's boss waves own their generals until the boss dies:
            # a named recheck would recall them to a castle and drop them from
            # boss_wave_generals while the pursuit still needs them (live g1288
            # 2026-11-20 08:09: カシス/グレナデン/コンポート/ピオーネ were queued
            # behind 30 other camps and the active boss order waited).
            if chapter == 9 and name in (mem.get('boss_wave_generals') or {}):
                continue
            if (not _clean_name(name) or not isinstance(row, dict)
                    or roster_receipts.run_identity(row.get('identity')) != identity
                    or type(row.get('chapter')) is not int or row['chapter'] != chapter
                    or any(type(row.get(key)) is not int or row[key] < 0
                           for key in ('tick', 'retry_after', 'attempts'))
                    or row['tick'] > now or row['retry_after'] < row['tick']
                    or row['attempts'] > ATTEMPT_LIMIT or not isinstance(row.get('status'), str)
                    or row['status'] not in statuses):
                continue
            clean = {**row, 'identity': identity}
            observed = row.get('camp_observation')
            if observed is not None and not _camp_shape(observed):
                clean.pop('camp_observation', None)  # discard malformed suppression, never restore facts
            valid[name] = clean
    return valid


def _scope(mem):
    if mem.get('chapter') == 9 and (mem.get('boss_wave_generals') or {}):
        return {}
    valid = _valid_scope(mem)
    if valid:
        _flow(mem)['retreat_rechecks'] = valid
    else:
        _flow(mem).pop('retreat_rechecks', None)
        _flow(mem).pop('retreat_anonymous_budget', None)
    return valid


def _invalidate(mem, reason, actor=None, *, new_game=False):
    from ..decision_log import _record
    queue = _scope(mem)
    if new_game:
        mem.pop('camp_status_seen', None)
    elif actor is None and isinstance(mem.get('camp_status_seen'), dict):
        # A changed roster drops every row, so the next status read of a
        # general still camped has to queue him again.
        mem['camp_status_seen']['actors'] = {}
    raw_state = camp_state(mem) or _flow(mem).get('recall')
    state = raw_state if isinstance(raw_state, dict) else {}
    affected = bool(queue) if actor is None else actor in queue
    if actor is None:
        _flow(mem).pop('retreat_rechecks', None)
    else:
        queue.pop(actor, None)
        if not queue:
            _flow(mem).pop('retreat_rechecks', None)
    if affected or actor is None:
        _flow(mem).pop('retreat_anonymous_budget', None)
    drop_ui = (bool(raw_state) and (new_game or not isinstance(raw_state, dict)
                                  or state.get('retreat_recheck') or state.get('anonymous_recheck'))
               and (actor is None or state.get('general') in (None, actor)))
    recall = _flow(mem).get('recall')
    relay_aimed = isinstance(recall, dict) and recall.get('relay')
    if drop_ui and not relay_aimed:
        # A camp recall that already re-aimed itself at the back-half relay
        # owns the episode (#4533): the anonymous/named recheck deferring used
        # to clear it one observation later (live 2026-11-18 10:01:31), so the
        # picker B never reached the camp menu and the relay never started.
        _pop_owner_state(mem, state)
    if affected or drop_ui:
        _record(mem, 'retreat_recheck_invalidated', chart_step=None, general=actor,
                resulting_event='intent_invalidated_location_unconfirmed', reason=reason)


def observe_departure(mem, actor, started_tick):
    """A newly observed departure ends this actor's completed camp episode.

    Call only after receipt, never from a plan or the A-side en_route cache.
    An old pending departure cannot replenish a later camp search budget.
    """
    from ..decision_log import _record
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    chapter, now = mem.get('chapter'), mem.get('tick')
    seen = mem.get('camp_status_seen')
    if (not _clean_name(actor) or identity is None or type(chapter) is not int or chapter <= 0
            or type(now) is not int or type(started_tick) is not int
            or not isinstance(seen, dict)
            or seen.get('scope') != {'identity': identity, 'chapter': chapter}
            or not isinstance(seen.get('actors'), dict)):
        return
    old = seen['actors'].get(actor)
    if (not isinstance(old, dict) or type(old.get('tick')) is not int
            or not 0 <= old['tick'] < started_tick <= now):
        return
    _invalidate(mem, '本人の新しい出発を観測したため前任務の在営再確認を終了', actor)
    seen['actors'].pop(actor)
    verification = _flow(mem).get('recall_verification') or {}
    if (isinstance(verification, dict) and verification.get('general') == actor
            and roster_receipts.run_identity(verification.get('identity')) == identity
            and verification.get('chapter') == chapter):
        verification['status'] = RecallVerificationStatus.SUPERSEDED_BY_DEPARTURE
    _record(mem, 'camp_status_episode_departed', general=actor,
            observed_metric={'started_tick': started_tick},
            reason='本人の新しい出発を実観測。前任務と同じHP・卵でも次の在営を再確認できる')


def observe_bound_departure(mem, step, fallback_actor=None):
    """Treat a sortie bound by measured arrival as departure evidence too.

    ``strategy.orders`` owns the order bookkeeping but must not import this
    flow module.  The flow that measured the entry calls here after binding;
    an entry can only exist after that sortie actually departed, even when the
    departure frame itself was hidden behind the march/battle transition.
    """
    if not isinstance(step, str) or not step:
        return
    row = _sorties(mem).get(step) or {}
    observe_departure(mem, row.get('general') or fallback_actor, row.get('tick'))


def departure_requested(mem, actor, started_tick):
    """The target A arms a short observation, not a new camp episode yet."""
    seen = mem.get('camp_status_seen') or {}
    scope = {'identity': roster_receipts.run_identity(mem.get('_run_identity')), 'chapter': mem.get('chapter')}
    actors = seen.get('actors') if isinstance(seen, dict) and seen.get('scope') == scope else None
    old = actors.get(actor) if isinstance(actors, dict) and _clean_name(actor) else None
    now = mem.get('tick')
    if (isinstance(old, dict) and type(old.get('tick')) is int and type(now) is int
            and type(started_tick) is int and 0 <= old['tick'] < started_tick <= now):
        old['departure_pending'] = {'tick': started_tick, 'requested_tick': now, 'reads': 0}


def observe_departure_return(screen, mem):
    """A target marker must disappear into the field after the requested A.

    Three unknown fade readings are allowed. An unchanged picker or another
    foreground never proves departure. This receipt creates no arrival facts.
    """
    seen = mem.get('camp_status_seen') or {}
    scope = {'identity': roster_receipts.run_identity(mem.get('_run_identity')), 'chapter': mem.get('chapter')}
    actors = seen.get('actors') if isinstance(seen, dict) and seen.get('scope') == scope else None
    if scope['identity'] is None or not isinstance(actors, dict):
        return
    for actor, old in list(actors.items()):
        pending = old.pop('departure_pending', None) if isinstance(old, dict) else None
        if (not isinstance(pending, dict) or type(pending.get('reads')) is not int
                or not 0 <= pending['reads'] <= 3 or type(pending.get('requested_tick')) is not int
                or type(mem.get('tick')) is not int or not 0 <= mem['tick'] - pending['requested_tick'] <= 4):
            continue
        if screen.kind == 'map' and not mem.get('battle'):
            observe_departure(mem, actor, pending.get('tick'))
        elif screen.kind == 'unknown' and pending['reads'] < 3:
            old['departure_pending'] = {**pending, 'reads': pending['reads'] + 1}


def observe_camp_status(screen, mem):
    """A current named camp status requests SELECT-based discovery, not a location.

    Repeated status pixels never refresh a pending intent or its budgets.
    Keep a bounded actor episode after completion too. Only a new observed
    departure releases it; HP/egg changes alone do not replenish any budget.
    """
    from . import house
    from ..decision_log import _record
    if screen.kind != 'text' or mem.get('battle'):
        return
    info = house.general_status(screen)
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    now, chapter = mem.get('tick'), mem.get('chapter')
    header_chapter = (screen.header or {}).get('chapter')
    main_panel = info and any(r.y == 39 and r.span(24, 88).strip() == info['general']
                             and r.span(88, 136) == 'しょうぐん' for r in screen.lines)
    if (not main_panel or identity is None
            or type(now) is not int or now < 0 or type(chapter) is not int or chapter <= 0
            or type(header_chapter) is not int or header_chapter != chapter
            or not _clean_name(info['general'])):
        return
    actor = info['general']
    owner = _flow(mem).get('recall') or _flow(mem).get('house') or {}
    if isinstance(owner, dict) and owner.get('general') not in (None, actor):
        return  # another actor's requested status cannot adopt this page
    house.observe_hero_repair_status(info, mem)
    if type(info.get('hp')) is not int or info['hp'] <= 0:
        return
    scope = {'identity': identity, 'chapter': chapter}
    seen = mem.get('camp_status_seen')
    if not isinstance(seen, dict) or seen.get('scope') != scope:
        if info.get('camp_observed') is not True:
            return
        seen = mem['camp_status_seen'] = {'scope': scope, 'actors': {}}
    actors = seen.get('actors')
    if not isinstance(actors, dict):
        return  # malformed saved suppression must not reset into permission
    old = actors.get(actor)
    location = house.location_row(screen)
    if old is not None and location == 'しろのなかにいます':
        # Upgrade old list-shaped saved signatures only through a new receipt.
        if isinstance(old, list):
            old = actors[actor] = {'signature': old, 'tick': now}
        if isinstance(old, dict) and type(old.get('tick')) is int and old['tick'] <= now:
            old['castle_tick'] = now
    elif isinstance(old, dict) and location in house.MARCH_LOCATIONS:
        castle_tick = old.get('castle_tick')
        if (type(castle_tick) is int and type(old.get('tick')) is int
                and 0 <= old['tick'] <= castle_tick < now):
            observe_departure(mem, actor, now)
    if info.get('camp_observed') is not True:
        return
    queue = _scope(mem)
    if actor not in queue and len(queue) >= roster_receipts.MAX_GENERALS:
        return
    if actor in actors or len(actors) >= roster_receipts.MAX_GENERALS:
        return
    actors[actor] = {'signature': [info[key] for key in ('hp', 'max_hp', 'egg', 'uses', 'broken')],
                     'tick': now}
    if actor in queue:
        return
    verification = _flow(mem).get('recall_verification') or {}
    if (isinstance(verification, dict) and verification.get('general') == actor
            and verification.get('input_sent') is True
            and verification.get('status') in (RecallVerificationStatus.ARRIVAL_UNCONFIRMED, RecallVerificationStatus.DISPATCH_UNCONFIRMED,
                                               RecallVerificationStatus.DISPATCHED)
            and roster_receipts.run_identity(verification.get('identity')) == identity
            and type(verification.get('chapter')) is int and verification['chapter'] == chapter):
        return
    queue[actor] = {'identity': identity, 'chapter': chapter, 'tick': now, 'attempts': 0,
                    'retry_after': now, 'status': RecallVerificationStatus.NEEDS_OBSERVATION, 'trigger': 'observed_camp_status'}
    _flow(mem)['retreat_rechecks'] = queue
    _record(mem, 'camp_status_recall_pending', general=actor,
            resulting_event='camp_observed_position_unconfirmed',
            reason='本人ステータスの在営を確認。位置を推定せず実名簿の本人SELECTから現在tentを探す')


def capture(mem, battle):
    """A selected retreat and surviving named actor justify checking, not camp facts."""
    from ..decision_log import _record
    actor, hp = battle.get('ally'), battle.get('ally_hp')
    if _clean_name(actor) and type(hp) is int and hp == 0:
        _invalidate(mem, '本人の後続HP0観測で古い退却intentを無効化。死亡や所在は断定しない', actor)
        return
    selected = (battle.get('hero_retreat') or {}).get('selected')
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    if (battle.get('side') != 'attack' or type(selected) is not int or selected <= 0
            or type(hp) is not int or hp <= 0 or not _clean_name(actor)
            or identity is None or type(mem.get('chapter')) is not int or mem['chapter'] <= 0
            or type(mem.get('tick')) is not int):
        return
    queue = _scope(mem)
    if actor not in queue and len(queue) >= roster_receipts.MAX_GENERALS:
        return
    queue[actor] = {'identity': identity, 'chapter': mem['chapter'], 'tick': mem['tick'],
                    'attempts': 0, 'retry_after': mem['tick'], 'status': RecallVerificationStatus.NEEDS_OBSERVATION,
                    'trigger': 'planned_retreat_selection'}
    _flow(mem)['retreat_rechecks'] = queue
    _record(mem, 'retreat_recheck_pending', chart_step=None, general=actor,
            resulting_event='location_unconfirmed',
            reason='生存する本人の退却選択を記録し、野営化や帰還を断定せず所在を再確認する')


def track_dispatched_arrival(mem, actor, verification):
    """Keep a dispatched-but-unconfirmed recall observable until the roster read lands.

    docich#6022: a monthly recall/boss_move task whose dispatch was accepted
    but whose arrival was never confirmed used to complete silently — the
    ``release_for_task`` row drop plus the ``observe_camp_status`` dispatch
    skip left no queue row, so the bounded ``arrival_check_only`` roster read
    had no owner and the general stayed camped for months. The row borrows
    the live ``recall_verification`` as its ``_arrival_request`` proof, so it
    only enables reads; it never resends the return A.
    """
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    chapter, now = mem.get('chapter'), mem.get('tick')
    if (not _clean_name(actor) or not isinstance(verification, dict)
            or identity is None
            or type(chapter) is not int or chapter <= 0
            or type(now) is not int or now < 0):
        return False
    queue = _scope(mem)
    if actor in queue:
        return True
    if len(queue) >= roster_receipts.MAX_GENERALS:
        return False
    requested = verification.get('requested_tick')
    tick = requested if type(requested) is int and 0 <= requested <= now else now
    queue[actor] = {'identity': identity, 'chapter': chapter, 'tick': tick,
                    'attempts': 0, 'retry_after': now,
                    'status': RecallVerificationStatus.ARRIVAL_UNCONFIRMED,
                    'trigger': 'task_recall_arrival'}
    _flow(mem)['retreat_rechecks'] = queue
    return True


def release_for_task(mem, actor):
    """An explicit monthly task owns this actor; drop a stale recheck row.

    The recheck queue exists for a retreat whose location was never confirmed.
    A monthly recall/boss_move is a stronger, explicit instruction for the same
    general, so its camp menu must not be converted into another bounded
    re-observation (live g1342 2026-11-24 23:41: キッシュ's boss_move was
    consumed with B because the queue row had already spent all three
    attempts). Returns whether a row was removed.
    """
    queue = _flow(mem).get('retreat_rechecks')
    if not isinstance(queue, dict) or actor not in queue:
        return False
    queue.pop(actor, None)
    if not queue:
        _flow(mem).pop('retreat_rechecks', None)
        _flow(mem).pop('retreat_anonymous_budget', None)
    return True


def _defer(mem, state, reason, *, status=RecallVerificationStatus.NEEDS_OBSERVATION, metric=None):
    from ..decision_log import _record
    actor = state.get('general') if isinstance(state, dict) and _clean_name(state.get('general')) else None
    row = _scope(mem).get(actor)
    if row is not None:
        row.update(status=status, retry_after=mem['tick'] + RETRY_TICKS)
        if state.get('arrival_check_only'):
            row.update(status=RecallVerificationStatus.ARRIVAL_UNCONFIRMED, retry_after=mem['tick'] + ARRIVAL_RETRY_TICKS)
        if _valid_camp(mem, state):
            row['camp_observation'] = state['camp_observation']
    recall = _flow(mem).get('recall')
    discarded = False
    if isinstance(state, dict) and (_flow(mem).get('camp_recheck') is state or _new_owner(state)):
        _pop_owner_state(mem, state)
        discarded = True
    elif not (isinstance(recall, dict) and recall.get('relay')):
        _flow(mem).pop('recall', None)
        discarded = True
    if discarded and (mem.get('y_jump') or {}).get('step') == 'RECALL':
        mem.pop('y_jump', None)  # orphaned recall jumps must not keep a dead owner
    mem['uncertain'] = True
    _record(mem, 'retreat_recheck_unconfirmed', chart_step=None, general=actor,
            resulting_event=status, reason=reason,
            **({'observed_metric': metric} if metric else {}))


def _wait(mem, state, reason, *, close=False, metric=None):
    from ..os_layer.commands import pad
    state['reads'] = state.get('reads', 0) + 1
    if state['reads'] < READ_LIMIT:
        return []
    _defer(mem, state, reason, metric=metric)
    return [pad('b')] if close else []


def _set_probe_stage(probe, stage):
    probe['stage'] = coerce_camp_recheck_stage(stage)
    return probe


def _advance(state, stage):
    if isinstance(stage, CampRecheckStage) or (isinstance(stage, str) and stage.startswith('recheck_')):
        stage = coerce_camp_recheck_stage(stage)
    else:
        stage = coerce_recall_stage(stage)
    state.update(stage=stage, steps=0, reads=0)


def _observe_egg(mem, info):
    """Store only a verified named panel's real quantity; never derive a zero."""
    from ..decision_log import _record
    actor, uses, egg = info['general'], info.get('uses'), info.get('egg')
    if observed_uses(uses) is None or not _clean_name(egg):
        return
    counts, types = mem.setdefault('egg_uses', {}), mem.setdefault('egg_types', {})
    changed = counts.get(actor) != uses or types.get(actor) != egg
    counts[actor], types[actor] = uses, egg
    # #4415: a camp re-check is a dated observation, not an unstamped mirror.
    egg_memory.observe(mem, actor, egg=egg, uses=uses, present=True,
                       source=egg_memory.CAMP)
    if isinstance(mem.get('egg_recheck'), list):
        mem['egg_recheck'] = [name for name in mem['egg_recheck'] if name != actor]
    if changed:
        # Do not leave an older complete roster's egg row silently reusable.
        roster_receipts.dirty_status(mem, [actor], fields=('egg',))
        _record(mem, 'egg_uses_seen', chart_step=None, general=actor, egg=egg,
                observed_metric=uses, reason='本人と現在tentのfield statusで実卵数量を確認。消費や回復は推測しない')


def _named_step(screen, mem, frame, state):
    from ..decision_log import _record
    from .recall import RECALL_ARRIVE_PX, RECALL_LIMIT, _observe_recall_origin
    from ..os_layer.commands import menu_move, menu_to, move_actions, pad
    from ..os_layer.readers import _cursor, castle_roofs, is_camp_menu, is_fort_menu
    from ..os_layer.readers import own_camps
    from ..os_layer.pixels import Frame
    from ..os_layer.world import NAME
    from . import house
    from .recall import enter_fort
    stage, actor = state['stage'], state.get('general')
    if stage in {CampRecheckStage.RECHECK_ROSTER_OPEN, CampRecheckStage.RECHECK_PICK,
                  CampRecheckStage.RECHECK_ROSTER_READ, CampRecheckStage.RECHECK_FOCUS} and not _valid_episode(mem, state):
        _defer(mem, state, '本人focusのUI episodeを確認できず旧状態では操作しない')
        return [pad('b')] if screen.kind in ('text', 'main_menu', 'world_map', 'map_target') else []
    if stage in {CampRecheckStage.RECHECK_STATUS, CampRecheckStage.RECHECK_READ} and is_fort_menu(screen):
        # A 砦 menu (しゅつげき/こうかん) is its own proof of what was opened, and
        # its members are read from that menu, not from the camp image. Requiring
        # the tent receipt here pressed B and left the dome: g1133 2026-11-04
        # 15:21:03 opened the 砦 with the cursor covering it, and the receipt
        # could not be bound on that frame.
        return _hand_over_to_fort(screen, mem, state, frame, enter_fort)
    if (stage == CampRecheckStage.RECHECK_STATUS and state.get('anonymous_recheck')
            and state.get('occluded_enter') and state.get('camp_observation') is None
            and _valid_episode(mem, state)):
        # The cursor covered the tent, so the frame that pressed A had no tent
        # to bind. The menu that A opened is the evidence; the field status
        # still names the occupant (g1754 2026-12-22 19:20, 20:48: every
        # occluded opening was closed again and the general stayed out).
        if not is_camp_menu(screen):
            return _wait(mem, state, '遮蔽した野営のメニューを確認できない')
        state['camp_observation'] = _occluded_receipt(mem, frame, state, 'anonymous_occluded')
    if stage in {CampRecheckStage.RECHECK_STATUS, CampRecheckStage.RECHECK_READ} and not _valid_camp(mem, state):
        _defer(mem, state, '同run・同UI episodeの現在tent receiptを確認できず数量や帰還を更新しない')
        return [pad('b')] if screen.kind in ('text', 'world_map', 'map_target') else []
    if screen.kind == 'unknown':
        return _wait(mem, state, '未知前景では旧背景のmenuを選択しない')
    state['steps'] = state['steps'] + 1
    if state['steps'] > RECALL_LIMIT:
        _defer(mem, state, '本人再確認の観測上限に達したため古いUI位置では操作しない')
        return [pad('b')] if screen.kind in ('main_menu', 'text', 'world_map', 'map_target') else []
    if stage == 'recheck_roster_open':
        if screen.kind == 'main_menu':
            move = menu_move(screen, 'しょうぐん')
            if move is not None:
                if move == 'here':
                    _advance(state, 'recheck_pick')
                return [pad('a')] if move == 'here' else move_actions(move)
        return _wait(mem, state, '将軍メニューの実カーソルを確認できない', close=screen.kind == 'main_menu')
    if stage == 'recheck_pick':
        names = house.roster(screen)
        if names is None:
            return _wait(mem, state, '本人選択の名簿または実カーソルを確認できない',
                         close='Aボタンでステータスひょうじ' in screen.text)
        if actor not in names:
            state['scrolls'] = state.get('scrolls', 0) + 1
            if state['scrolls'] > roster_receipts.MAX_GENERALS:
                _defer(mem, state, '有限の名簿確認で本人が見つからない')
                return [pad('b')]
            return [pad('down')]
        move = menu_move(screen, actor)
        if move == 'here':
            if state.get('arrival_check_only'):
                _advance(state, 'recheck_roster_read')
                return [pad('a')]  # current named status, not SELECT/camp inference
            _advance(state, 'recheck_focus')
            return [pad('select')]  # roster SELECT focuses the selected named general
        return move_actions(move) if move else _wait(mem, state, '本人の実カーソルを確認できない', close=True)
    if stage == 'recheck_roster_read':
        info = house.general_status(screen)
        main_panel = (info is not None and any(line.y == 39
            and line.span(24, 88).strip() == actor
            and line.span(88, 136) == 'しょうぐん' for line in screen.lines))
        if not main_panel or info['general'] != actor:
            return _wait(mem, state, '帰還後の本人の現名簿ステータスが未確認', close=True)
        if type(info.get('hp')) is not int or info['hp'] < 0:
            return _wait(mem, state, '帰還後の本人HPが未確認', close=True)
        # Issue #3194 (36): one deliberate open, counted once on the confirmed read.
        house._tally_status_open(mem, 'recall', info)
        if info['hp'] == 0:
            _invalidate(mem, '帰還後再確認で本人HP0を観測。死亡や到着は断定しない', actor)
            return [pad('b')]
        if info.get('location') == 'castle' and info.get('location_observed') is True:
            observation = {'identity': state['identity'], 'chapter': state['chapter'],
                           'general': actor, 'hp': info['hp'], 'tick': mem['tick'],
                           'location': 'castle', 'destination_confirmed': False}
            verification = _flow(mem).get('recall_verification') or {}
            if verification.get('general') == actor:
                _flow(mem)['recall_verification'] = {**verification, 'status': RecallVerificationStatus.IN_CASTLE_OBSERVED,
                                              'observation': observation}
                goal = verification.get('goal')
                blocked = _flow(mem).get('camp_recall_blocked')
                if isinstance(blocked, dict) and isinstance(goal, str):
                    blocked.pop(goal, None)   # the recall into this castle arrived
            _invalidate(mem, '本人の現在ステータスで城内を観測し再帰還のintentを終了', actor)
            _record(mem, 'recall_in_castle_observed', chart_step=None, general=actor,
                    observed_metric=observation, resulting_event='in_castle_destination_unconfirmed',
                    reason='本人の実ステータスで城内を確認。指定城到着や帰還成立とは断定せず再指示を終了')
            return [pad('b')]
        if info.get('camp_observed') is True:
            row = _scope(mem).get(actor)
            if row is not None:
                _release_stale_request(mem, actor, row, _arrival_request(mem, actor, row))
        _defer(mem, state, '本人の城内を確認できず帰還成立とはしない。帰還Aは再送せず後で再観測',
               status=RecallVerificationStatus.ARRIVAL_UNCONFIRMED)
        return [pad('b')]
    if stage == 'recheck_focus':
        cursor = _cursor(screen)
        if state.get('occluded_probe'):
            # The bounded A probe answered: a camp menu under the focus cursor
            # means the cursor sprite covered the tent. Bind that spot and the
            # frame the menu opened on as this episode's camp receipt — the
            # field status read still proves the occupant's name afterward.
            if is_fort_menu(screen):
                # A 砦 under the focus is the same proof of the opened
                # location the normal recheck_status path accepts — the
                # general is garrisoning a fort, not camping (g1190 93-1:
                # every occluded probe opened a fort menu and deferred).
                return _hand_over_to_fort(screen, mem, state, frame, enter_fort)
            if not is_camp_menu(screen):
                # The menu takes a frame to render after the A press; give
                # it one bounded extra frame before discarding the probe.
                state['probe_reads'] = int(state.get('probe_reads') or 0) + 1
                if state['probe_reads'] < 2:
                    return []
                _defer(mem, state, '遮蔽プローブで野営メニューが開かず現在tentを確認できない')
                return []
            episode = state.get('camp_episode') if _valid_episode(mem, state) else None
            spot = state.get('target')
            if not spot or not isinstance(frame, Frame) or episode is None:
                _defer(mem, state, '遮蔽野営の位置・frame・episodeを束縛できず選択しない')
                return []
            state['camp_observation'] = _occluded_receipt(mem, frame, state, 'named_focus_occluded')
            if not _valid_camp(mem, state):
                _defer(mem, state, '遮蔽野営のreceiptを同episodeで束縛できず選択しない')
                return []
            _advance(state, 'recheck_status')
            move = menu_move(screen, 'ステータス')
            return ([pad('a')] if move == 'here' else move_actions(move) if move
                    else _wait(mem, state, 'ステータス項目の実カーソルを確認できない', close=True))
        camps = own_camps(frame) if frame is not None and screen.kind == 'map' else []
        under = [camp for camp in camps if not camp.get('clipped') and cursor
                 and all(abs(camp['target'][axis] - cursor[axis]) <= RECALL_ARRIVE_PX
                         for axis in (0, 1))]
        if len(under) != 1:
            # The SELECT focus lands the cursor on the named camp and the
            # cursor sprite can cover the whole tent (owner 2026-11-04:
            # キャンプにカーソルが重なると野営画像を失い — the same gap the
            # recall flow's RECALL_OCCLUDED_PX path covers). g1190: every
            # camped general failed this check on every pass while the tent
            # sat under the cursor; neighbour camps within 4px of the focus
            # fail the same way (under>1). Probe once per focus with A: a
            # camp menu or a fort menu names the occupant itself, anything
            # else is a bounded miss, and the field status read still proves
            # the named general or defers.
            if (cursor and screen.kind == 'map'
                    and _valid_episode(mem, state) and state.get('reads', 0) >= 2):
                state['occluded_probe'] = True
                state['target'] = list(cursor)   # the map cursor covered the camp
                _record(mem, 'camp_focus_occluded_probe', chart_step=None, general=actor,
                        observed_metric={'cursor': list(cursor), 'under': len(under)},
                        reason='本人focusのカーソルが野営を覆い画像を失っているため、有界のA一回でメニューを開き現在tentを確認する')
                return [pad('a')]
            return _wait(mem, state, '本人focus後の現在tentとcursorが一致せず決定しない')
        state['target'] = list(under[0]['target'])
        _observe_recall_origin(screen, mem, frame, state)
        state['camp_observation'] = _observe_camp(screen, mem, frame, state, 'named_focus')
        if not _valid_camp(mem, state):
            _defer(mem, state, '現在tentと同episodeを束縛できず選択しない')
            return []
        _advance(state, 'recheck_status')
        return [pad('a')]
    if stage == 'recheck_status':
        if is_fort_menu(screen):
            # The 砦 has no ステータス row: the status panel comes with the
            # sortie itself, so the named row ends here and the sortie runs.
            return _hand_over_to_fort(screen, mem, state, frame, enter_fort)
        if not is_camp_menu(screen):
            return _wait(mem, state, '本人の野営ステータスメニューを確認できない')
        move = menu_move(screen, 'ステータス')
        if move == 'here':
            _advance(state, 'recheck_read')
            return [pad('a')]
        return move_actions(move) if move else _wait(mem, state, 'ステータス項目の実カーソルを確認できない', close=True)
    if stage == 'recheck_read':
        info = house.general_status(screen)
        if info is None:
            return _wait(mem, state, '本人ステータスの読取りが未確認', close='しょうぐん' in screen.text)
        field_panel = any(line.y == 31 and line.span(16, 80).strip() == info['general']
                          and line.span(80, 128) == 'しょうぐん' for line in screen.lines)
        if not field_panel:
            _defer(mem, state, '校正済みの部隊field status構造を確認できず場所のfallbackを使わない')
            return [pad('b')]
        if state.get('hero') and info['general'] != NAME:
            _defer(mem, state, '主人公focusと実ステータスの本人が異なるため操作しない')
            return [pad('b')]
        if not state.get('anonymous_recheck') and info['general'] != actor:
            _defer(mem, state, '指定本人と実ステータスが異なるため数量や帰還を更新しない')
            return [pad('b')]
        if info.get('hp') is None and info.get('location') != 'castle':
            # An unread HP row is a panel still being drawn, not a mismatch.
            # Re-read it before anything below counts this open or spends an
            # anonymous actor's attempt; those run once, on the confirmed read.
            _observe_egg(mem, info)
            return _wait(mem, state, '本人ステータスのHPが未確認', close=True,
                         metric={key: info.get(key) for key in ('general', 'hp', 'max_hp', 'location')})
        # Issue #3194 (36): one deliberate open, counted once on the confirmed read.
        house._tally_status_open(mem, 'recall', info)
        house.observe_hero_repair_status(info, mem, in_camp=True)
        if info.get('location') != 'castle':
            _observe_egg(mem, info)  # a blocked return must not discard an actual zero
        if type(info.get('hp')) is int and info['hp'] == 0:
            _invalidate(mem, '現在tentの本人HP0を実観測し生存帰還intentを無効化。死亡や到着は断定しない', info['general'])
            return [pad('b')]
        if state.get('anonymous_recheck'):
            # A changed view does not identify a camp. Read its real occupant
            # before allowing it to bypass a named actor's exhausted budget.
            actor = state['general'] = info['general']
            row = _scope(mem).get(actor)
            if row is not None:
                request = _arrival_request(mem, actor, row)
                # The field panel prints no location sentence: its y=151 row is the
                # map behind it. The tent menu that opened it is the evidence.
                if (info.get('location') != 'castle' and not info.get('carry_waiting')
                        and not any(phrase in screen.text for phrase in house.MARCH_LOCATIONS)
                        and _release_stale_request(mem, actor, row, request)):
                    request = None
                sent = request is not None
                # ``retry_after`` paces searching for the tent; this read just
                # found it, under the cursor. Refusing here pushed the retry out
                # on every pass (g1097 07:28, グレナデン reopened 30 times).
                if sent or row['attempts'] >= ATTEMPT_LIMIT:
                    _defer(mem, state, '実本人が帰還送信済みまたは予算上限のため帰還Aを再送しない',
                           status=RecallVerificationStatus.ARRIVAL_UNCONFIRMED if sent else row['status'])
                    # A roofless animated view defeats the same-view suppression.
                    from .recall import LOST_CAMP_RETRY_TICKS, _arm_recall_skip
                    _arm_recall_skip(mem, state, LOST_CAMP_RETRY_TICKS)
                    return [pad('b')]
                row['attempts'] += 1
                state.update(retreat_recheck=True, identity=row['identity'], chapter=row['chapter'],
                             recheck_tick=row['tick'])
        if (info['general'] != actor or type(info.get('hp')) is not int or info['hp'] <= 0
                or info.get('location') == 'castle'):
            _defer(mem, state, '本人・生存HP・観測した野営との整合を確認できず帰還を決定しない',
                   metric={key: info.get(key) for key in ('general', 'hp', 'max_hp', 'location')})
            return [pad('b')]
        camp, episode = state['camp_observation'], state['camp_episode']
        state['named_status'] = {'schema': 1, 'general': actor, 'hp': info['hp'], 'tick': mem['tick'],
                                 'identity': episode['identity'], 'chapter': episode['chapter'],
                                 'episode': episode['serial'], 'camp_frame_sha256': camp['frame_sha256'],
                                 'camp_observed_tick': camp['observed_tick']}
        _advance(state, 'recheck_close')
        _record(mem, 'retreat_recheck_status', chart_step=None, general=actor,
                observed_metric=state['named_status'],
                resulting_event='named_camp_observed',
                reason='現tentを選択した後の本人ステータスと生存HPを確認。回復や到着は未確認')
        return [pad('b')]
    return None


def _hand_over_to_fort(screen, mem, state, frame, enter_fort):
    from ..decision_log import _record
    from .recall import _camp_recall_step
    actor = state.get('general') if not state.get('anonymous_recheck') else None
    recall = {'stage': RecallStage.MENU, 'steps': 0, 'target': state.get('target'), 'camp_kind': 'dome'}
    for key in ('origin', 'origin_source'):
        if key in state:
            recall[key] = state[key]
    if _clean_name(actor):
        recall['fort_actor'] = actor
        _scope(mem).pop(actor, None)
        # If this sortie fails the next status read queues him again; a
        # successful one reads しんぐんちゅうです and stays out of the queue.
        ((mem.get('camp_status_seen') or {}).get('actors') or {}).pop(actor, None)
    _pop_owner_state(mem, state)
    _flow(mem)['recall'] = recall
    enter_fort(mem, recall)
    _record(mem, 'retreat_recheck_fort', chart_step=None, general=actor,
            observed_metric={'camp': recall['target']}, resulting_event='fort_menu_observed',
            reason='現在の野営が砦のメニューを開いたため、本人再確認から砦のしゅつげきへ引き継ぐ')
    return _camp_recall_step(screen, mem, frame)


def _status_close_step(screen, mem, state):
    """B is a request; observe the real unit menu before choosing return."""
    from ..decision_log import _record
    from ..os_layer.commands import pad
    from ..os_layer.readers import is_camp_menu
    from . import house
    if not _valid_status(mem, state):
        panel = house.general_status(screen) if screen.kind == 'text' else None
        _defer(mem, state, 'status閉鎖待ちの本人・現在tent・episodeを確認できず帰還しない')
        if is_camp_menu(screen) or panel:
            return [pad('b')]
        return [] if screen.kind == 'unknown' else None
    if is_camp_menu(screen):
        _record(mem, 'retreat_recheck_status_closed', general=state['general'],
                observed_metric={'reads': state['reads']}, resulting_event='unit_menu_observed',
                reason='現在の部隊メニューを観測してstatus閉鎖を確認。帰還先や到着は未確認')
        _advance(state, 'menu')
        _move_to_recall(mem, state)
        return None
    if screen.kind != 'unknown':
        info = house.general_status(screen)
        field_panel = info and any(line.y == 31 and line.span(16, 80).strip() == info['general']
                                   and line.span(80, 128) == 'しょうぐん' for line in screen.lines)
        if field_panel and info['general'] == state['general'] and type(info.get('hp')) is int and info['hp'] == 0:
            _invalidate(mem, 'status閉鎖待ちで本人HP0を観測。死亡や到着を断定せず帰還intentを終了', state['general'])
            return [pad('b')]
        if screen.kind == 'text' and (info is None or (
                field_panel and info['general'] == state['general'] and info.get('hp') is None)):
            # The status fades out over the camp menu, and one frame between
            # them reads as neither. g1754 2026-12-22 13:02:22 dropped a proven
            # general there; the camp menu was back on the next frame.
            state['reads'] += 1
            if state['reads'] < STATUS_CLOSE_READ_LIMIT:
                return []
            _defer(mem, state, 'status閉鎖を有限観測で確認できないため再確認予算を保って保留')
            return [pad('b')] if info else None
        if (not field_panel or info['general'] != state['general']
                or type(info.get('hp')) is not int or info['hp'] != state['named_status']['hp']):
            _defer(mem, state, '閉鎖待ち中に本人status以外を観測したため旧UIを再利用しない')
            return [pad('b')] if field_panel else None
    state['reads'] += 1
    if state['reads'] >= STATUS_CLOSE_READ_LIMIT:
        _defer(mem, state, 'status閉鎖を有限観測で確認できないため再確認予算を保って保留')
        return [pad('b')] if screen.kind in ('text', 'world_map', 'map_target') else []
    if state['reads'] == 2 and screen.kind == 'text':
        _record(mem, 'retreat_recheck_status_close_retry', general=state['general'],
                resulting_event='close_requested_not_observed',
                reason='同じ本人statusが残るためBを一度だけ再提案。閉鎖観測の上限は延ばさない')
        return [pad('b')]
    return []


def _battle_covers_picker(screen, mem, state):
    """A fight over the いどう picker hides it; the game puts it back afterwards.

    g1754 2026-12-22 20:46, 20:58, 22:33: each named return was dropped the
    moment a fight cut in. At 20:59:07 the picker was there again, and with no
    owner it went to an unrelated sortie. Keep the return, unless the fight is
    that general's own: his tent, and with it the picker, may be gone.
    """
    from ..os_layer.world import NAME
    from .recall import RECALL_HOLD_TICK_LIMIT
    battle, tick = mem.get('battle'), mem.get('tick')
    if (not _new_owner(state) or state.get('stage') != RecallStage.DEST
            or _flow(mem).get('month_sub') or type(tick) is not int
            or not (battle or screen.kind in BATTLE_FOREGROUND_KINDS)):
        return False
    heroes = (NAME, 'しゅじんこう')
    ally, general = (battle.get('ally') if isinstance(battle, dict) else None), state.get('general')
    if ally and (ally == general or (ally in heroes and general in heroes)):
        return False
    if state.get('covered_tick') != tick:
        # The fight does not age the proof of who stands in this tent.
        state.update(covered_tick=tick, covered_ticks=int(state.get('covered_ticks') or 0) + 1,
                     battle_return=True)      # a plain field afterwards is a lost いどう
    return state['covered_ticks'] <= RECALL_HOLD_TICK_LIMIT


def _proof_age(mem, state, tick):
    return max(0, mem['tick'] - tick - int(state.get('covered_ticks') or 0))


def interrupt(screen, mem):
    """Invalidate named UI proof before another foreground can consume input."""
    if screen.kind == 'name_entry':
        _invalidate(mem, '新しい名前入力画面を確認し古い退却intentを新ゲームへ持ち越さない', new_game=True)
        return True
    if 'がはいかにくわわった!' in screen.text.replace('！', '!'):
        _invalidate(mem, '加入の実表示で名簿が変わったため古い退却intentを再利用しない')
        return True
    raw_state = camp_state(mem)
    legacy_recheck = _flow(mem).get('recall')
    if raw_state is None and isinstance(legacy_recheck, dict) and isinstance(legacy_recheck.get('stage'), str) and legacy_recheck.get('stage').startswith('recheck_'):
        raw_state = camp_state(mem)
    if raw_state is None and legacy_recheck is not None and not isinstance(legacy_recheck, dict):
        _flow(mem).pop('recall', None)
        return False
    if raw_state is not None and not isinstance(raw_state, dict):
        _defer(mem, {}, '再確認のactive state型が不正なため操作権限を破棄')
        return True
    if _new_owner(raw_state) and not _owner_shape(mem, raw_state):
        _defer(mem, raw_state, '再確認の本人・stage・tickの型またはscopeが不正なため操作権限を破棄')
        return True
    recall_state = _flow(mem).get('recall')
    state = raw_state or (recall_state if isinstance(recall_state, dict) else {})
    if _battle_covers_picker(screen, mem, state):
        return False
    if (state.get('retreat_recheck') or state.get('anonymous_recheck')) and (
            mem.get('battle') or screen.kind in BATTLE_FOREGROUND_KINDS or _flow(mem).get('month_sub') or not owns_dialog(screen, mem)):
        general, tick = state.get('general'), mem.get('tick')
        row = _scope(mem).get(general) if isinstance(general, str) else None
        if (isinstance(row, dict) and type(tick) is int
                and type(row.get('retry_after')) is int
                and tick < row['retry_after']):
            # This screen never carries the named general's own UI and the
            # defer clock has already moved past it: do not take the
            # foreground. g1190 2026-11-18 11:12-11:13: 19 defers on one
            # castle menu kept the month flow from leaving the menu while the
            # hub stayed enemy (447 observations, 3132 holds).
            return False
        _defer(mem, state, '戦闘や別メニューの割込みで本人UIを失ったため再観測へ戻す')
        return True
    return False


def _visible_camps(mem, frame, queue, *, suppress_ready=False):
    from .recall import RECALL_ARRIVE_PX
    from ..os_layer.readers import castle_roofs, own_camps
    if not queue:
        return None  # leave the existing anonymous FSM and its read budget unchanged
    camps = own_camps(frame) if frame is not None else []
    if not camps:
        return camps
    roofs = sorted([r['kind'], *r['target']] for r in castle_roofs(frame))
    for actor, row in queue.items():
        observed = row.get('camp_observation') or {}
        target = observed.get('target')
        # No durable camp ID is inferred from a screen coordinate. Suppress
        # only the same unchanged image or a view with two unchanged roofs.
        same_view = (observed.get('frame_sha256') == frame.digest()
                     or bool(observed.get('roofs')) and observed['roofs'] == roofs)
        if target and same_view and (suppress_ready or _arrival_request(mem, actor, row) is not None
                                     or mem['tick'] < row['retry_after'] or row['attempts'] >= ATTEMPT_LIMIT):
            camps = [camp for camp in camps if any(
                abs(camp['target'][axis] - target[axis]) > RECALL_ARRIVE_PX for axis in (0, 1))]
    return camps


def recall_ready(mem, frame):
    """Would the recall act on this idle map frame? Never changes its budgets."""
    from .recall import _filter_recall_skip
    from ..os_layer.readers import own_camps
    if frame is None or _flow(mem).get('recall'):
        return False
    queue = _scope(mem)
    # The same condition that starts a named search in ``_step_flow``: a row it
    # would not start must not hold a survey back.
    if not any(_flow(mem).get(key) for key in PROBE_FLOW_KEYS) and not any(
            owned_value(mem, key) for key in PROBE_BUSY_KEYS) and not _plan_region(mem).get('attack') and any(
            row['attempts'] < ATTEMPT_LIMIT and mem['tick'] >= row['retry_after']
            and _arrival_request(mem, name, row) is None for name, row in queue.items()):
        return True
    if queue and _anonymous_budget(mem, queue)['reads'] >= roster_receipts.MAX_GENERALS:
        return False
    camps = _visible_camps(mem, frame, queue) if queue else own_camps(frame)
    return bool(_filter_recall_skip(mem, camps))


def _anonymous_budget(mem, queue):
    key = {'identity': roster_receipts.run_identity(mem.get('_run_identity')), 'chapter': mem.get('chapter'),
           'pending': sorted([name, row['tick']] for name, row in queue.items())}
    budget = _flow(mem).get('retreat_anonymous_budget') or {}
    if not isinstance(budget, dict) or budget.get('key') != key:
        budget = _flow(mem)['retreat_anonymous_budget'] = {'key': key, 'reads': 0}
    if type(budget.get('reads')) is not int or not 0 <= budget['reads'] <= roster_receipts.MAX_GENERALS:
        budget['reads'] = roster_receipts.MAX_GENERALS  # malformed budgets fail closed, never reset into permission
    return budget


def _arrival_request(mem, actor, row):
    """A scoped actual dispatch permits bounded reads, never another return A."""
    proof = row.get('arrival_request', _flow(mem).get('recall_verification'))
    identity = roster_receipts.run_identity(mem.get('_run_identity'))
    if (not isinstance(proof, dict) or identity is None
            or proof.get('input_sent') is not True
            or proof.get('status') not in (RecallVerificationStatus.ARRIVAL_UNCONFIRMED, RecallVerificationStatus.DISPATCHED)
            or proof.get('general') != actor
            or roster_receipts.run_identity(proof.get('identity')) != identity
            or type(proof.get('chapter')) is not int or proof['chapter'] != mem.get('chapter')
            or type(proof.get('requested_tick')) is not int
            or not row['tick'] <= proof['requested_tick'] <= mem['tick']
            # A released send is over: the global record still holds it, and
            # binding it again would release it again without any new send.
            or proof['requested_tick'] <= (row['released_tick'] if type(row.get('released_tick')) is int else -1)):
        return None
    trace = proof.get('request_trace')
    if (not isinstance(trace, dict) or roster_receipts.run_identity(trace) != identity
            or not isinstance(trace.get('decision_id'), str)
            or not trace['decision_id'].startswith(f"{identity['runtime_id']}:{identity['generation']}:")
            or not trace['decision_id'].rsplit(':', 1)[-1].isdigit()
            or not isinstance(trace.get('frame_sha256'), str) or len(trace['frame_sha256']) != 64
            or any(c not in '0123456789abcdef' for c in trace['frame_sha256'])):
        return None
    return {k: proof[k] for k in ('identity', 'chapter', 'general', 'input_sent',
                                 'status', 'requested_tick', 'request_trace')}


def _release_stale_request(mem, actor, row, request):
    """Allow a new return for a general seen camping long after the last one.

    A marching general reads しんぐんちゅうです; standing in a tent this long
    after the send means the return never took effect or stopped on the way
    (g1754 2026-12-22 20:07: refused as already sent, out until 20:43).
    """
    from ..decision_log import _record
    resends = row['resends'] if type(row.get('resends')) is int else 0
    if (request is None or resends >= RESEND_LIMIT
            or mem['tick'] - request['requested_tick'] < ARRIVAL_RETRY_TICKS):
        return False
    row.update(arrival_request=None, arrival_reads=0, attempts=0, resends=resends + 1,
               released_tick=request['requested_tick'])
    _record(mem, 'camp_recall_resend', chart_step=None, general=actor,
            observed_metric={'requested_tick': request['requested_tick'], 'resend': resends + 1,
                             'age': mem['tick'] - request['requested_tick']},
            reason='帰還を送ってから時間がたっても本人が野営にいると実ステータスで確認したため、帰還を出し直せるようにする')
    return True


def step(screen, mem, frame, existing):
    if interrupt(screen, mem):
        return [] if mem.get('battle') and screen.kind == 'map' else None
    if (screen.kind != 'world_map'
            and _battle_covers_picker(screen, mem, _flow(mem).get('recall'))):
        # Combat owns its screens. The record outlives the fight by one frame:
        # hold that frame, or the sortie code cancels the restored picker.
        return [] if screen.kind in ('map', 'map_target') else None
    # An in-progress probe keeps its own yield rules. Otherwise the existing flow decides first.
    in_probe = mem.get('camp_hp_probe') is not None
    if in_probe:
        probe = camp_hp_probe_step(screen, mem, frame)
        if probe is not None:
            return probe
    actions = _step_flow(screen, mem, frame, existing)
    # [] means the flow consumed this frame and chose no input, so the probe must not inject into it.
    # Only a flow that has no opinion (None) leaves the frame open for an idle probe start.
    if actions is not None or in_probe:
        return actions
    return camp_hp_probe_step(screen, mem, frame)


def _visible_cliff_straggler_camps(mem, screen, frame, camps=None):
    """Visible chapter-9 camps measurably west of the cliff wall.

    The boss-wave deferral must not run before the tent detector: a west-side
    straggler is precisely the camp nobody in the wave will serve. Reuse the
    recall flow's fresh two-roof cursor measurement; when that measurement is
    unavailable the safe old deferral remains.
    """
    if screen.kind != 'map' or frame is None:
        return []
    from ..os_layer.readers import _cursor, castle_roofs, own_camps
    from ..os_layer.screen import Frame
    from ..os_layer.world import observed_cursor_cell
    from .recall import _camp_inside_roof, _camp_world_cell, _filter_recall_skip
    cursor = _cursor(screen)
    origin = observed_cursor_cell(screen, mem, frame)
    if cursor is None or origin is None:
        return []
    if camps is None:
        camps = own_camps(frame)
    camps = _filter_recall_skip(mem, camps)
    if isinstance(frame, Frame):
        roofs = castle_roofs(frame)
        camps = [camp for camp in camps if not _camp_inside_roof(camp, roofs)]
    stragglers = []
    for camp in camps:
        camp_world = _camp_world_cell(cursor, origin, camp.get('target'))
        if (isinstance(camp_world, (list, tuple)) and len(camp_world) == 2
                and not chart.ch9_boss_approachable(camp_world)):
            stragglers.append(camp)
    return stragglers


def _step_flow(screen, mem, frame, existing):
    """Keep named observation retries separate from the anonymous camp cooldown."""
    from .map import world_map_step
    from ..os_layer.commands import pad
    from ..os_layer.readers import is_camp_menu, is_fort_menu
    queue = _scope(mem)
    state = camp_state(mem) or _flow(mem).get('recall') or {}
    named = bool(state.get('retreat_recheck'))
    if named and (state.get('general') not in queue
                  or state.get('identity') != queue[state['general']]['identity']
                  or state.get('chapter') != queue[state['general']]['chapter']
                  or state.get('recheck_tick') != queue[state['general']]['tick']):
        _pop_owner_state(mem, state)
        return [pad('b')] if (is_camp_menu(screen) or screen.kind in ('world_map', 'map_target')) else None
    # Boss waves with a measured cell outrank an ordinary field-camp recall:
    # the recall walks the cursor to a tent and opens menus for a minute while
    # the waves camp (live g1288 2026-11-20 09:10: recall true, five waves,
    # boss_pursuit could not own the map). Leave the general camped; the
    # boss pursuit can send him at the boss. Hero/boss/retry recalls keep
    # their own routes.
    from .boss_pursuit import wave_active
    wave_in_flight = (mem.get('chapter') == 9 and wave_active(mem)
                      and isinstance(mem.get('boss_cell'), dict))
    straggler_camps = []
    straggler_targets = set()
    if wave_in_flight and not state:
        # The wave pauses the named recheck queue without deleting it. Use
        # that paused queue only to suppress the west-side exception; it must
        # not start named work while boss pursuit owns the field.
        paused_queue = _valid_scope(mem, include_paused_wave=True)
        suppressed_camps = _visible_camps(mem, frame, paused_queue, suppress_ready=True)
        straggler_camps = _visible_cliff_straggler_camps(
            mem, screen, frame, suppressed_camps)
        straggler_targets = {tuple(camp.get('target') or ()) for camp in straggler_camps
                             if camp.get('target')}
    # A camp west of the cliff can never be a boss-wave general: nobody else
    # serves it while the wave flies, so it is recalled instead of deferred.
    camp_world = state.get('camp_world')
    cliff_straggler = (mem.get('chapter') == 9
                       and isinstance(camp_world, (list, tuple)) and len(camp_world) == 2
                       and not chart.ch9_boss_approachable(camp_world))
    if (wave_in_flight and state and not named and not state.get('boss')
            and not state.get('hero') and cliff_straggler):
        state['cliff_straggler_recall'] = True
        if not state.get('relay_straggler_noted'):
            from ..decision_log import _record
            state['relay_straggler_noted'] = True
            _record(mem, 'camp_recall_relay_straggler',
                    observed_metric={'camp': state.get('target'),
                                     'camp_world': list(camp_world)},
                    reason='崖の西の野営はボス波の将軍ではないため、ボス波の飛行中も帰還を続ける')
    elif (wave_in_flight and state and not named and not state.get('boss')
          and not state.get('hero')):
        from ..decision_log import _record
        from .recall import _arm_recall_skip
        # Arm the ordinary failed-camp hold; without it the next map frame
        # re-detects the same tent and the deferral loops two observations at
        # a time (live g1288 2026-11-20 09:4x).
        _arm_recall_skip(mem, state)
        _flow(mem).pop('recall', None)
        _record(mem, 'camp_recall_deferred_for_boss',
                observed_metric={'camp': state.get('target'), 'stage': state.get('stage')},
                reason='ボス波が飛んでいるため野営帰還を保留し、フィールドをボス追撃へ明け渡す')
        return [pad('b')] if (is_camp_menu(screen) or is_fort_menu(screen)
                              or screen.kind in ('world_map', 'map_target')) else None
    if not state and wave_in_flight and not straggler_camps:
        # Do not start a new field-camp recall while boss waves are in flight:
        # the tent detector would re-create the state the gate above just
        # deferred (live g1288 2026-11-20 10:0x: camp_found/deferred repeated
        # on every map frame, so boss_pursuit never owned the field). A camp
        # already measurable west of the cliff is the exception: it is not a
        # wave general, so recall detection gets this frame instead.
        return None
    if (not state and screen.kind == 'map' and frame is not None
            and not any(owned_value(mem, key) for key in ('battle', 'month_sub', 'house', 'y_jump'))
            and not _plan_region(mem).get('attack')
            and not _flow(mem).get('sortie_attempt')):
        arrival_actor = next((name for name, row in queue.items()
            if _arrival_request(mem, name, row) is not None
            and type(row.get('arrival_reads', 0)) is int
            and 0 <= row.get('arrival_reads', 0) < ARRIVAL_READ_LIMIT
            and mem['tick'] >= row['retry_after']), None)
        actor = arrival_actor or next((name for name, row in queue.items() if row['attempts'] < ATTEMPT_LIMIT
                      and _arrival_request(mem, name, row) is None
                      and mem['tick'] >= row['retry_after']), None)
        if actor is not None:
            if arrival_actor:
                queue[actor]['arrival_request'] = _arrival_request(mem, actor, queue[actor])
                queue[actor]['arrival_reads'] = queue[actor].get('arrival_reads', 0) + 1
                from ..decision_log import _record
                _record(mem, 'recall_arrival_status_started', chart_step=None, general=actor,
                        observed_metric={'check_number': queue[actor]['arrival_reads'],
                                         'request_trace': queue[actor]['arrival_request']['request_trace']},
                        resulting_event='read_planned_location_unconfirmed',
                        reason='帰還Aの同run送信記録をもとに本人状態を再読する。帰還Aは再送しない')
            else:
                queue[actor]['attempts'] += 1
            _flow(mem)['camp_recheck'] = {'stage': CampRecheckStage.RECHECK_ROSTER_OPEN, 'steps': 0, 'general': actor,
                             'arrival_check_only': arrival_actor is not None,
                             'retreat_recheck': True, 'identity': queue[actor]['identity'],
                             'chapter': queue[actor]['chapter'], 'recheck_tick': queue[actor]['tick'],
                             'camp_episode': _new_episode(mem)}
            return [pad('x')]
    # Old saved state moved straight to menu after proposing B. Migrate only
    # that untouched phase; a previously operated menu cannot regain a budget.
    if (state.get('stage') == RecallStage.MENU and state.get('steps') == 0 and state.get('reads') == 0
            and _new_owner(state) and _valid_status(mem, state) and not is_camp_menu(screen)):
        state['stage'] = CampRecheckStage.RECHECK_CLOSE
    if state.get('stage') == CampRecheckStage.RECHECK_CLOSE:
        actions = _status_close_step(screen, mem, state)
        if actions is not None or state['stage'] != RecallStage.MENU:
            return actions
    if not named:
        if state.get('hero') and not _new_owner(state):
            # The independent emergency hero return owns its measured unit UI;
            # an unrelated retreat queue must not adopt or delay that rescue.
            return world_map_step(screen, mem, frame) if screen.kind == 'world_map' else existing(screen, mem, frame)
        budget = _anonymous_budget(mem, queue) if queue else None
        if not state and budget is not None and budget['reads'] >= roster_receipts.MAX_GENERALS:
            return None  # unknown camps stay unknown; ordinary map work is not starved
        # A 砦 (dome) has no ステータス row to read: its generals and their status
        # come from the sortie route. Converting it into the anonymous status
        # recheck therefore fails on the receipt and closes the menu, so the
        # recall keeps the 砦 route (which also tolerates a menu still fading in).
        if (state and queue and state['stage'] == RecallStage.MENU and not state.get('named_status')
                and state.get('camp_kind') != 'dome'
                and not state.get('task_recall')):
            if budget['reads'] >= roster_receipts.MAX_GENERALS:
                _defer(mem, state, '未知の匿名camp追加観測の有限予算に達したため帰還を確定しない',
                       status=RecallVerificationStatus.ANONYMOUS_RECHECK_EXHAUSTED)
                return [pad('b')] if (is_camp_menu(screen) or screen.kind in ('world_map', 'map_target')) else []
            budget['reads'] += 1
            state.update(anonymous_recheck=True, anonymous_identity=roster_receipts.run_identity(mem.get('_run_identity')),
                         anonymous_chapter=mem.get('chapter'))
            _move_to_camp_recheck(mem, state)
            _advance(state, CampRecheckStage.RECHECK_STATUS)
        if state.get('anonymous_recheck') and (state.get('anonymous_identity') != roster_receipts.run_identity(mem.get('_run_identity'))
                                               or state.get('anonymous_chapter') != mem.get('chapter')):
            _pop_owner_state(mem, state)
            return [pad('b')] if (is_camp_menu(screen) or screen.kind in ('world_map', 'map_target')) else None
        if state.get('anonymous_recheck') and state['stage'].startswith('recheck_'):
            return _named_step(screen, mem, frame, state)
        if state.get('anonymous_recheck'):
            if not _valid_status(mem, state) or state.get('general') in queue:
                _defer(mem, state, '匿名campの現在tent・本人status・episodeが一致せず帰還Aを送らない')
                return [pad('b')] if is_camp_menu(screen) or screen.kind in ('world_map', 'map_target') else []
            if (screen.kind == 'unknown'
                    and state['stage'] not in {RecallStage.AWAIT_DISPATCH, RecallStage.AWAIT_DISPATCH_STALE}):
                return _wait(mem, state, '未知前景では帰還menuを選択しない')
        visible_camps = _visible_camps(mem, frame, queue)
        if straggler_camps:
            # The west-side exception licenses only the west-side camps. Pass
            # those candidates through the same queue/view suppression as an
            # ordinary recall; an east camp must not ride the exception merely
            # because it is closer to the cursor.
            source = visible_camps if visible_camps is not None else straggler_camps
            visible_camps = [camp for camp in source
                             if tuple(camp.get('target') or ()) in straggler_targets]
        actions = (world_map_step(screen, mem, frame) if screen.kind == 'world_map'
                   else existing(screen, mem, frame, observed_camps=visible_camps))
        current = _flow(mem).get('recall') or {}
        if straggler_targets and tuple(current.get('target') or ()) in straggler_targets:
            current['cliff_straggler_recall'] = True
        if queue and current.get('stage') == RecallStage.MENU and screen.kind == 'map' and actions == [pad('a')]:
            current['camp_episode'] = _new_episode(mem)
            current['camp_observation'] = _observe_camp(screen, mem, frame, current, 'anonymous_map_open')
        return actions
    if screen.kind == 'text' and state['stage'] not in {CampRecheckStage.RECHECK_READ, CampRecheckStage.RECHECK_ROSTER_READ} and not (
            is_camp_menu(screen) or is_fort_menu(screen) or 'Aボタンでステータスひょうじ' in screen.text):
        gap = state['text_gap'] = int(state.get('text_gap') or 0) + 1
        from . import house
        if (state['stage'] in {RecallStage.MENU, RecallStage.DEST} and gap < TEXT_GAP_LIMIT
                and house.general_status(screen) is None):
            # The camp menu is fading. A real message outlasts this, and a
            # readable status panel is a different screen, not a fade.
            return []
        _defer(mem, state, '別のtext表示で本人UIを失ったため通常の表示処理へ戻す')
        return None
    state.pop('text_gap', None)
    if state['stage'].startswith('recheck_'):
        return _named_step(screen, mem, frame, state)
    if not _valid_status(mem, state):
        _defer(mem, state, '同run・同UI episodeの現在tentと本人statusがなく帰還入力を確定しない')
        return [pad('b')] if is_camp_menu(screen) or screen.kind in ('world_map', 'map_target') else []
    if (screen.kind == 'unknown'
            and state['stage'] not in {RecallStage.AWAIT_DISPATCH, RecallStage.AWAIT_DISPATCH_STALE}):
        from .recall import view_closing
        if view_closing(mem, state):
            return []       # our own Y is fading the whole map out
        return _wait(mem, state, '未知前景では帰還menuを選択しない')
    # #4881: 帰還は「きかん」(Rピッカー)ではなく「いどう」→ map_target →
    # 自軍城屋根またはYジャンプ(RECALL)で確定するため、dest の map_target を
    # ここで無条件キャンセルせず recall.py の dest 処理へ委ねる。
    skip_before = _flow(mem).get('recall_skip')
    actions = (world_map_step(screen, mem, frame) if screen.kind == 'world_map'
               else existing(screen, mem, frame))
    job = (_flow(mem).get('post_month_status') or {}).get('job') or {}
    if (job.get('from_recall') and job.get('name') == state.get('general')
            and not _flow(mem).get('recall')):
        return actions  # the monthly task reads the castle this recall opened
    if not _flow(mem).get('recall'):
        # Preserve only a pre-existing anonymous cooldown; this named failure
        # must never put all other camps on a new 400-observation hold.
        if skip_before is None:
            _flow(mem).pop('recall_skip', None)
        else:
            _flow(mem)['recall_skip'] = skip_before
        verification = _flow(mem).get('recall_verification') or {}
        status = verification.get('status') if verification.get('general') == state['general'] else None
        row = _scope(mem).get(state['general'])
        if row is not None:
            request = _arrival_request(mem, state['general'], {**row, 'arrival_request': verification})
            if request is not None and row.get('arrival_request') != request:
                row.update(arrival_request=request, arrival_reads=0)
        # RecallVerificationStatus.DISPATCHED falls through to needs_observation on purpose: that is
        # the status _recheck_due starts the arrival X-probe from.
        _defer(mem, state, '操作の有限終了後も本人の到着は未確認として再観測へ残す',
               status=status if status in (RecallVerificationStatus.ARRIVAL_UNCONFIRMED, RecallVerificationStatus.DISPATCH_UNCONFIRMED)
               else RecallVerificationStatus.NEEDS_OBSERVATION)
    return actions


# Stage 1 ships OFF (DSH 2026-10-31 approval). Stage 2 flips it in its own commit;
# revert = set back to False. A read-only observation: it records HP, never changes a decision.
CAMP_HP_PROBE_ENABLED = True
CAMP_HP_PROBE_LIMIT = 2  # per retreat: one baseline read plus one change check
# 'sortie_attempt' lives in the flow region (state/regions.py); checks
# that use PROBE_BUSY_KEYS must also consult _flow(mem) via PROBE_FLOW_KEYS.
PROBE_BUSY_KEYS = ('battle', 'month_sub', 'house', 'y_jump')
PROBE_FLOW_KEYS = ('sortie_attempt',)


def _camp_under_cursor(screen, frame):
    """The single own camp under the real map cursor, as its target tuple, else None."""
    from .recall import RECALL_ARRIVE_PX
    from ..os_layer.readers import _cursor, own_camps
    cursor = _cursor(screen)
    under = [camp for camp in own_camps(frame) if not camp.get('clipped') and cursor
             and all(abs(camp['target'][axis] - cursor[axis]) <= RECALL_ARRIVE_PX for axis in (0, 1))]
    return tuple(under[0]['target']) if len(under) == 1 else None


def _probe_abort(mem):
    # An aborted probe spends its whole budget for this retreat: no retry in the same camp.
    probe = mem.pop('camp_hp_probe', None) or {}
    if 'key' in probe:
        counts = mem.get('camp_hp_probe_counts') or {}
        mem['camp_hp_probe_counts'] = {**counts, probe['key']: CAMP_HP_PROBE_LIMIT}
    return None


def _recheck_due(mem):
    return any(row['status'] == RecallVerificationStatus.NEEDS_OBSERVATION and row['retry_after'] <= mem['tick']
               and row['attempts'] < ATTEMPT_LIMIT for row in _scope(mem).values())


def camp_hp_probe_step(screen, mem, frame):
    """Read the camped general's HP from the camp status menu while idle.

    Only the route named rechecks already use (map a -> ステータス a -> b, b).
    Returns None whenever it does not act, so existing flows keep their inputs.
    Any unexpected screen drops the probe and hands the frame back to the old logic.
    """
    from ..decision_log import _record
    from ..os_layer.commands import menu_move, menu_to, move_actions, pad
    from ..os_layer.readers import is_camp_menu
    from . import house
    if not CAMP_HP_PROBE_ENABLED:
        mem.pop('camp_hp_probe', None)
        return None
    probe = mem.get('camp_hp_probe')
    if probe is None:
        if (_flow(mem).get('recall') or screen.kind != 'map' or frame is None
            or _plan_region(mem).get('attack')
            or any(owned_value(mem, k) for k in PROBE_BUSY_KEYS) or any(_flow(mem).get(k) for k in PROBE_FLOW_KEYS)):
            return None
        if _flow(mem).get('recall_skip') or _flow(mem).get('recall_skip_target'):
            return None  # the flow is deliberately holding this camp in backoff; never enter it
        if _recheck_due(mem):
            return None  # a due retreat recheck always goes first (boundary condition 2)
        queue = _scope(mem)
        target = _camp_under_cursor(screen, frame)
        counts = mem.get('camp_hp_probe_counts') or {}
        actor = next((name for name, row in queue.items()
                      if target is not None and (row.get('camp_observation') or {}).get('target') == list(target)
                      and counts.get(f"{name}:{row['tick']}", 0) < CAMP_HP_PROBE_LIMIT), None)
        if actor is None:
            return None
        key = f"{actor}:{queue[actor]['tick']}"
        mem['camp_hp_probe_counts'] = {**counts, key: counts.get(key, 0) + 1}
        mem['camp_hp_probe'] = {'stage': CampRecheckStage.PROBE_MENU, 'general': actor, 'key': key, 'steps': 0}
        return [pad('a')]
    # Yield mid-probe as well: a recall or a due retreat recheck that appears now takes the frame.
    if (_flow(mem).get('recall') or _recheck_due(mem) or _plan_region(mem).get('attack')
            or any(owned_value(mem, k) for k in PROBE_BUSY_KEYS)
            or any(_flow(mem).get(k) for k in PROBE_FLOW_KEYS)):
        return _probe_abort(mem)
    probe['steps'] = probe.get('steps', 0) + 1
    if probe['steps'] > 6:
        return _probe_abort(mem)
    actor = probe['general']
    if probe['stage'] == CampRecheckStage.PROBE_MENU:
        if not is_camp_menu(screen):
            return _probe_abort(mem)
        move = menu_move(screen, 'ステータス')
        if move is None:
            return _probe_abort(mem)
        if move == 'here':
            _set_probe_stage(probe, 'read')
            return [pad('a')]
        return move_actions(move)
    if probe['stage'] == 'read':
        info = house.general_status(screen)
        main_panel = info is not None and any(line.y == 39 and line.span(24, 88).strip() == actor
                                              and line.span(88, 136) == 'しょうぐん' for line in screen.lines)
        if not main_panel or info['general'] != actor or type(info.get('hp')) is not int or info['hp'] < 0:
            return _probe_abort(mem)
        # Issue #3194 (36): one deliberate open, counted once on the confirmed read.
        house._tally_status_open(mem, 'camp_probe', info)
        _record(mem, 'camp_hp_observation', chart_step=None, general=actor,
                observed_metric={'hp': info['hp'], 'max_hp': info.get('max_hp'), 'tick': mem['tick'],
                                 'read': mem['camp_hp_probe_counts'][probe['key']]},
                resulting_event='camp_hp_observed',
                reason='野営中の本人HPを状態画面で読み取り記録。HPによる挙動変更はしない')
        _set_probe_stage(probe, 'exit_menu')
        return [pad('b')]
    if probe['stage'] == 'exit_menu':
        if not is_camp_menu(screen):
            return _probe_abort(mem)
        _set_probe_stage(probe, 'exit_map')
        return [pad('b')]
    mem.pop('camp_hp_probe', None)
    return None
