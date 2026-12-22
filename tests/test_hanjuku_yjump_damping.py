"""Y-jump halves hold gain on axis overshoot so fast cursors converge (#4853).

Live g1190-ch1v4 ch9 (42-9..42-10): a 2.65 px/frame world-map cursor caused
``_y_jump_step`` to bounce +26.5 <-> -26.5 (left+up 333ms/167ms <-> right+down
333ms/167ms) for all 64 moves and fail with ``y_jump_failed`` /
``y_jump_unreachable``.
"""
from docich.hanjuku.os_layer import navigation as nav


def test_y_jump_overshoot_halves_gain_and_converges_instead_of_oscillating(monkeypatch):
    goal_world = (568, 212)  # goal view = (568/8 + 63, 212/8 + 47.5) = (134.0, 74.0)
    ox, oy = nav.Y_JUMP_OFFSET[9]
    goal_view = [goal_world[0] / 8 + ox, goal_world[1] / 8 + oy]
    pos = [goal_view[0] - 26.5, goal_view[1] - 10.5]  # (107.5, 63.5)
    speed_x, speed_y = 2.65, 2.10  # fast cursor that used to 2-cycle forever

    monkeypatch.setattr(nav, 'boss_probe_cell', lambda mem, goal, step=None: goal_world)
    monkeypatch.setattr(nav, 'world_cursor', lambda frame, chapter=None: tuple(pos))
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})

    class DummyFrame:
        def __init__(self, idx):
            self._idx = idx
        def digest(self):
            return f'frame-{self._idx}'

    mem = {
        'chapter': 9,
        'tick': 100,
        '_records': [],
        'y_jump': {'goal': 'ボス', 'mode': 'target', 'step': 'A:1:M1', 'wait': 0, 'moves': 0},
    }

    confirmed = False
    for step_idx in range(12):
        acts = nav._y_jump_step(mem, DummyFrame(step_idx))
        if any(r['decision'] == 'y_jump_confirm' for r in mem['_records']):
            confirmed = True
            break
        assert not any(r['decision'] == 'y_jump_failed' for r in mem['_records'])
        for act in acts:
            frames = round(act['hold_ms'] * 60 / 1000)
            btn = act['buttons'][0]
            if btn == 'right':
                pos[0] += frames * speed_x
            elif btn == 'left':
                pos[0] -= frames * speed_x
            elif btn == 'down':
                pos[1] += frames * speed_y
            elif btn == 'up':
                pos[1] -= frames * speed_y

    assert confirmed, f'Expected y_jump_confirm within 12 moves, got pos={pos}, goal={goal_view}'
    assert not any(r['decision'] == 'y_jump_failed' for r in mem['_records'])


def test_close_jump_lands_without_one_frame_roundtrip(monkeypatch):
    goal_world = (568, 212)
    ox, oy = nav.Y_JUMP_OFFSET[9]
    goal_view = [goal_world[0] / 8 + ox, goal_world[1] / 8 + oy]
    pos = [goal_view[0] - 10.0, goal_view[1]]

    monkeypatch.setattr(nav, '_jump_goal_cell', lambda mem, jump, chapter: goal_world)
    monkeypatch.setattr(nav, 'world_cursor', lambda frame, chapter=None: tuple(pos))
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})

    class DummyFrame:
        def __init__(self, idx):
            self._idx = idx

        def digest(self):
            return f'frame-{self._idx}'

    mem = {
        'chapter': 9,
        'tick': 100,
        '_records': [],
        'y_jump': {'goal': 'オシロガ', 'mode': 'target', 'step': 'A:1:M1', 'wait': 0, 'moves': 0},
    }
    actions = nav._y_jump_step(mem, DummyFrame(0))
    assert len(actions) == 1 and actions[0]['buttons'] == ['right']
    frames = round(actions[0]['hold_ms'] * 60 / 1000)
    assert frames > 1
    pos[0] += frames * 0.5

    confirmed = nav._y_jump_step(mem, DummyFrame(1))
    assert confirmed == [nav.pad('a')]
    assert any(r['decision'] == 'y_jump_confirm' and r['observed_metric']['moves'] == 1
               for r in mem['_records'])


def test_y_jump_damping_only_scales_overshooting_axis(monkeypatch):
    goal_world = (568, 212)
    ox, oy = nav.Y_JUMP_OFFSET[9]
    goal_view = [goal_world[0] / 8 + ox, goal_world[1] / 8 + oy]
    # X overshoots (+20 -> -10), Y moves monotonically (+20 -> +12)
    positions = iter([
        (goal_view[0] - 20.0, goal_view[1] - 20.0),
        (goal_view[0] + 10.0, goal_view[1] - 12.0),
    ])

    monkeypatch.setattr(nav, 'boss_probe_cell', lambda mem, goal, step=None: goal_world)
    monkeypatch.setattr(nav, 'world_cursor', lambda frame, chapter=None: next(positions))
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})

    class DummyFrame:
        def __init__(self, idx):
            self._idx = idx
        def digest(self):
            return f'frame-{self._idx}'

    mem = {
        'chapter': 9,
        'tick': 100,
        '_records': [],
        'y_jump': {'goal': 'ボス', 'mode': 'target', 'step': 'A:1:M1', 'wait': 0, 'moves': 0},
    }
    nav._y_jump_step(mem, DummyFrame(0))
    assert mem['y_jump']['axis_scale'] == [1.0, 1.0]
    nav._y_jump_step(mem, DummyFrame(1))
    assert mem['y_jump']['axis_scale'] == [0.5, 1.0]


def _scripted_jump(monkeypatch, residuals_x):
    goal_world = (568, 212)
    ox, oy = nav.Y_JUMP_OFFSET[9]
    goal_view = [goal_world[0] / 8 + ox, goal_world[1] / 8 + oy]
    positions = iter([(goal_view[0] - r, goal_view[1]) for r in residuals_x])
    monkeypatch.setattr(nav, '_jump_goal_cell', lambda mem, jump, chapter: goal_world)
    monkeypatch.setattr(nav, 'world_cursor', lambda frame, chapter=None: next(positions))
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})

    class DummyFrame:
        def __init__(self, idx):
            self._idx = idx

        def digest(self):
            return f'frame-{self._idx}'

    mem = {
        'chapter': 9,
        'tick': 100,
        '_records': [],
        'y_jump': {'goal': 'オシロガ', 'mode': 'target', 'step': 'A:1:M1', 'wait': 0, 'moves': 0},
    }
    return mem, DummyFrame


def _decisions(mem, name):
    return [r for r in mem['_records'] if r['decision'] == name]


def test_castle_jump_past_move_limit_confirms_while_residual_falls(monkeypatch):
    # The residual falls every move but slowly: at the base limit (8) it is
    # still 7px out.  Cutting off there would close and reopen the Y view;
    # the progress grace keeps this jump alive until it lands.
    residuals = [20, 18, 16, 14, 12, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1.5, 0.5]
    mem, frame_cls = _scripted_jump(monkeypatch, residuals)
    for idx in range(len(residuals)):
        nav._y_jump_step(mem, frame_cls(idx))
        if _decisions(mem, 'y_jump_confirm'):
            break
    confirmed = _decisions(mem, 'y_jump_confirm')
    assert confirmed, 'jump must confirm past the base move limit while closing in'
    assert not _decisions(mem, 'y_jump_failed')
    assert confirmed[-1]['observed_metric']['moves'] >= nav.Y_JUMP_MOVES


def test_castle_jump_plateau_still_fails_at_the_base_move_limit(monkeypatch):
    # Residual falls twice then plateaus far out: no recent progress, so the
    # grace lapses and the jump fails at the ordinary limit (no extension).
    residuals = [20, 15, 10] + [10] * 10
    mem, frame_cls = _scripted_jump(monkeypatch, residuals)
    for idx in range(len(residuals)):
        nav._y_jump_step(mem, frame_cls(idx))
        if _decisions(mem, 'y_jump_failed'):
            break
    failed = _decisions(mem, 'y_jump_failed')
    assert failed, 'a stalled jump must still fail'
    assert failed[-1]['observed_metric']['moves'] == nav.Y_JUMP_MOVES
    assert not _decisions(mem, 'y_jump_confirm')


def test_jump_without_prior_progress_evidence_does_not_gain_grace(monkeypatch):
    # A hotloaded pre-v1975 jump has no best-residual ledger.  Its first
    # observation is not proof of progress, so the ordinary cap still applies.
    mem, frame_cls = _scripted_jump(monkeypatch, [20])
    mem['y_jump']['moves'] = nav.Y_JUMP_MOVES
    nav._y_jump_step(mem, frame_cls(0))
    assert _decisions(mem, 'y_jump_failed')
    assert not _decisions(mem, 'y_jump_confirm')


def test_a_halved_axis_does_not_lengthen_the_other_one(monkeypatch):
    goal_world = (568, 212)
    ox, oy = nav.Y_JUMP_OFFSET[9]
    pos = (goal_world[0] / 8 + ox - 20, goal_world[1] / 8 + oy - 50)
    monkeypatch.setattr(nav, '_jump_goal_cell', lambda mem, jump, chapter: goal_world)
    monkeypatch.setattr(nav, 'world_cursor', lambda frame, chapter=None: pos)
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})

    class DummyFrame:
        def digest(self):
            return 'frame'

    for scale in (1.0, 0.5, 0.01):
        mem = {'chapter': 9, 'tick': 100, '_records': [],
               'y_jump': {'goal': 'ボス', 'mode': 'target', 'step': 'A:1:M1', 'wait': 0,
                          'moves': 0, 'axis_scale': [scale, 1.0]}}
        moved = 0
        for act in nav._y_jump_step(mem, DummyFrame()):
            if 'down' in act['buttons']:
                moved += nav._screen_motion_px(round(act['hold_ms'] * 60 / 1000)) / 2
        assert 46 <= moved <= 50
