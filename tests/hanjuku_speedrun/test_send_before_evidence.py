"""The button goes out before the evidence work, and the audit reads only its window."""
import importlib.util
import json
from pathlib import Path
import random
from unittest import mock

from docich.hanjuku_speedrun.hanjuku import month_audit

BOT = Path(__file__).resolve().parents[2] / 'brains' / 'hanjuku_speedrun' / 'bot.py'
_spec = importlib.util.spec_from_file_location('speedrun_bot_send_first', BOT)
bot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bot)


def decided(respond, order, interim=None):
    state = {'policy': {}}
    step = lambda name: (lambda *a, **k: order.append(name))

    def ask(_runtime, current, _meta):
        order.append('interim')
        if interim:
            current['chart_interim_answer'] = interim
    frame = mock.Mock()
    frame.resized.return_value = frame
    frame.digest.return_value = 'd'
    obs = {'game': 'hanjuku-speedrun', 'screenshot': 's.png',
           'meta': {'runtime_dir': str(bot.ROOT / 'run' / 'runtimes' / 'x')}}
    with mock.patch.multiple(
            bot, read_png=mock.Mock(return_value=frame), recall_input_receipts=mock.Mock(return_value=None),
            card_scroll_receipt=mock.Mock(return_value=None), departure_input_receipt=mock.Mock(return_value=None),
            overtaken_frames=mock.Mock(return_value=[]), overtaken_confirm=mock.Mock(return_value=None),
            decide=mock.Mock(return_value=([{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}], state)),
            persist=step('persist'), atomic_write_json=step('state'), publish_adjust_request=step('request'),
            ask_interim=ask), \
            mock.patch.object(bot.state_budget, 'load_state', return_value={}), \
            mock.patch.object(bot.hanjuku_resume, 'inherit_running_chapter'), \
            mock.patch.object(bot.hanjuku_experience, 'load', return_value={}), \
            mock.patch.object(bot.hanjuku_chart_adjust, 'load', return_value=None), \
            mock.patch.object(bot.rta_hook, 'observe', step('rta')), \
            mock.patch.object(bot.month_audit, 'observe', step('audit')), \
            mock.patch.object(bot.fault_issue, 'note_decision_faults', step('faults')):
        return bot.decide_observation(obs, respond)


def test_the_answer_follows_the_memory_and_precedes_the_evidence():
    order, sent = [], []
    payload, code, _ = decided(lambda p: (order.append('SEND'), sent.append(p)), order)
    assert code == 0 and sent == [payload] and payload['actions'][0]['buttons'] == ['a']
    assert order == ['persist', 'state', 'SEND', 'rta', 'audit', 'request', 'interim', 'faults']


def test_an_interim_answer_after_the_send_is_still_stored():
    order = []
    decided(None, order, interim={'seq': 1})
    assert order[-2:] == ['faults', 'state']


def test_the_windowed_reader_returns_what_a_full_read_returns(tmp_path, monkeypatch):
    rng, rows, at = random.Random(4), [], 1000.0
    for number in range(4000):
        at += rng.choice([0, 0, .3, 1.1])
        rows.append({'event': rng.choice(['decision', 'action_plan']), 'at': at, 'decision': f'd{number}',
                     'runtime_id': rng.choice([None, 'g1', 'g2']), 'reason': '城' * rng.randrange(80)})
    dump = lambda part: ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in part)
    (tmp_path / 'hanjuku_decisions.previous.jsonl').write_text(dump(rows[:3900]), encoding='utf-8')
    (tmp_path / 'hanjuku_decisions.jsonl').write_text(dump(rows[3900:]) + '{"torn', encoding='utf-8')
    for since in (at - 5, at - 120, at - 900, 0):
        want = [r for r in rows if r['event'] == 'decision' and r['at'] >= since and r['runtime_id'] in (None, 'g1')]
        assert month_audit._read_decisions(tmp_path, since, at, {'runtime_id': 'g1'}) == want
    parsed = []
    real = json.loads
    monkeypatch.setattr(month_audit.json, 'loads', lambda text: parsed.append(1) or real(text))
    month_audit._read_decisions(tmp_path, at - 120, at, None)
    assert len(parsed) < 700
