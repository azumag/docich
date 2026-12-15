"""台帳を全量で読み直す予約 (``card_census_due``) の所有。

``card_stock`` は「フィールドの在庫」の台帳で、bot が自分で起こした購入・
携行だけでは動かない場面 (章の始め、セーブ状態の読み込み、runtime の世代
交代、ゲームオーバー、商人の上限拒否、``ledger_drift``) では、ゲームと mem
が食い違いうる。そのときだけ台帳を未知に戻し、フィールドの
X→「きりふだ」一覧を末尾まで読む予約を置く (owner 2026-11-22)。

**bot の起動・ホットロード・デプロイでは予約しない。** 半熟は稼働中の
デプロイでホットロードされ、main には1時間に約10件のマージが入る。その
たびに台帳を消すと、購入に使われる前に台帳が消える。エミュが動き続けて
いる限り、ゲームと mem は食い違わない。予約は「ゲーム側の状態が動いた」
と分かる処理だけが置く (呼び出し元は repo の grep で列挙できる):

- ``strategy.campaign._enter_chapter``     章の始め (``card_stock`` は
  ``_reset_chapter_scope`` が章スコープごと消す)
- ``hanjuku_resume.restore``               セーブ状態の読み込み (rollback /
  recover)。復元後の policy は新規 dict なので台帳は最初から未知。
- ``orchestrator._decide_impl``            runtime の世代交代
  (``survey_run_identity`` の変化) とゲームオーバー後のタイトル復帰
- ``flows.shop._holding_limit_step``       商人の所持上限の拒否
- ``strategy.kit._note_ledger_drift``      読みと台帳の食い違い
- ``strategy.card_census.note_ledger_version``
  台帳の意味が v1356/S3 で変わったことの1回だけの移行。旧規則で作られた
  ``card_stock`` を持つ policy の最初の観測で印 (``card_ledger_v``) を立て、
  理由 ``ledger_migration`` を予約する。台帳は消さない (全量の読みが上書き
  する)。印が付いた後のホットロード・デプロイでは予約しない。v3 (#4988)
  では、旧版で付いた「一覧に入る前の中止」込みの章無効
  (``card_census_disabled`` / ``card_census_abort_prev``) も1回だけ消す。

予約の中身::

    _flow(mem)['card_census_due'] = {
        'reason': 最後に予約した理由,
        'reasons': [...],           # 予約の履歴 (重複しない)
        'month': '9-50' | None,     # 最初に予約した月 (overdue の基準)
        'tick': <予約時の mem['tick']>,
        'wait_key': (...),          # 直近に記録した待ち (同じ待ちを繰り返さない)
    }

完了 (全量の読みが成功) したら ``flows.card_census`` が ``clear`` する。
中止した月は ``_flow(mem)['card_census_abort']``、章で2回続けて中止したら
``_flow(mem)['card_census_disabled']`` が止める。
"""
from __future__ import annotations

from ..state.regions import flow as _flow

from ..decision_log import _record

# The ledger semantics this policy writes: purchases and carried cards move
# the field stock, a complete field-list read overwrites it, and an unknown
# kind is never bought. A policy written before this version kept the stock
# from an older rule (purchases invisible, unknown kinds as 0), and a hotload
# cannot repair it because no reservation fires there. The first observation
# without the marker books one full read instead; ``card_stock`` is kept until
# that read overwrites it (owner 2026-11-22).
#
# v3 (#4988): the v2 census disabled a chapter after two aborts, and the first
# of those was a pre-list ``interrupted`` read that the generic all-generals B
# caused. A policy that carries such a disable is given the one retry the
# broken count denied it: the migration clears ``card_census_disabled`` and
# ``card_census_abort_prev`` (never ``card_stock``) and books the read once.
CARD_LEDGER_VERSION = 3


def note_ledger_version(mem):
    """Stamp the ledger version; book a one-time full read for an old ledger.

    A policy needs the migration when it already carries a ``card_stock``, or
    when a v2 chapter disable has to be undone even after the ledger itself was
    dropped (the #4988 bug cleared both). A fresh/restored policy has neither,
    so it is stamped on the observation that first has one. Returns True when
    this observation booked the migration read. A policy that already has the
    marker never books again, so a hotload/deploy of the same runtime is not a
    reason to drop a usable ledger.
    """
    if mem.get('card_ledger_v') == CARD_LEDGER_VERSION:
        return False
    disabled = isinstance(_flow(mem).get('card_census_disabled'), dict)
    if not isinstance(mem.get('card_stock'), dict) and not disabled:
        return False
    # #4988 v3: undo the pre-list strike and the chapter disable exactly once.
    _flow(mem).pop('card_census_disabled', None)
    _flow(mem).pop('card_census_abort_prev', None)
    mem['card_ledger_v'] = CARD_LEDGER_VERSION
    book(mem, 'ledger_migration')
    return True


def month_index(month):
    """'9-50' -> 9*12+50. None for anything that is not a measured month."""
    if not isinstance(month, str):
        return None
    year, _, number = month.partition('-')
    if not year.isdigit() or not number.isdigit():
        return None
    year, number = int(year), int(number)
    if year <= 0 or not 1 <= number <= 12:
        return None
    return year * 12 + number


def due(mem):
    """The pending reservation dict, or None."""
    value = _flow(mem).get('card_census_due')
    return value if isinstance(value, dict) else None


def ledger_satisfied(mem):
    """Whether the field-stock ledger is fully measured and has no open doubt.

    Purchases and carries update individual entries exactly, so they do not by
    themselves make a complete ledger stale.  The full-read reservation is
    still needed when a kind is absent (unmeasured), a merchant refusal only
    inferred 99 (``card_stock_inferred_full``), or a purchase/carry ended as
    UNSEEN (``card_bought_unseen``).
    """
    stock = mem.get('card_stock')
    if not isinstance(stock, dict):
        return False
    from .kit import CARD_IDS
    if any(type(stock.get(card)) is not int or stock.get(card) < 0 for card in CARD_IDS):
        return False
    if mem.get('card_bought_unseen'):
        return False
    if mem.get('card_stock_inferred_full'):
        return False
    return True


def book(mem, reason, *, month=None, tick=None):
    """Reserve a full read. Keeps the earliest booked month for ``overdue``.

    An existing reservation keeps its first month; the latest reason wins so
    the log names the event that most recently made the ledger untrustworthy.
    """
    if not isinstance(reason, str) or not reason:
        return None
    current = due(mem)
    if month is None:
        month = mem.get('month')
    if not isinstance(month, str):
        month = None
    if current is None:
        current = {'reason': reason, 'reasons': [reason], 'month': month,
                   'tick': tick if type(tick) is int else mem.get('tick'),
                   'wait_key': None}
        _flow(mem)['card_census_due'] = current
        return current
    current['reason'] = reason
    reasons = current.get('reasons')
    reasons = reasons if isinstance(reasons, list) else []
    if reason not in reasons:
        reasons.append(reason)
    current['reasons'] = reasons
    if current.get('month') is None and month is not None:
        current['month'] = month
    if not isinstance(current.get('tick'), int):
        current['tick'] = tick if type(tick) is int else mem.get('tick')
    return current


def _chapter_disabled(mem):
    value = _flow(mem).get('card_census_disabled')
    return isinstance(value, dict) and value.get('chapter') == mem.get('chapter')


def demand(mem, reason='unknown_priority_stock'):
    """Book a full read because a planner cannot know a usable kind's stock.

    Owner 2026-11-29: a priority card with no ledger key must not stay unknown
    for a whole chapter. The existing census is the cheapest proven read (X →
    「きりふだ」, one full scroll), so this only asks for it earlier/again.

    A chapter disabled by two aborted reads is re-armed at most once per
    measured month: the same-month no-retry marker (``card_census_abort``)
    still stands, and the read's own observation/menu bounds are unchanged,
    so this cannot become an every-observation loop. A successful read clears
    the reservation; the next unknown kind books a new one.
    """
    if not isinstance(reason, str) or not reason:
        return None
    if ledger_satisfied(mem):
        return None       # exact purchase/carry ledger updates need no full reread
    disabled = _flow(mem).get('card_census_disabled')
    if _chapter_disabled(mem):
        month = mem.get('month')
        if _flow(mem).get('card_census_rearm') != month:
            _flow(mem).pop('card_census_disabled', None)
            _flow(mem).pop('card_census_abort_prev', None)
            _flow(mem)['card_census_rearm'] = month
            _record(mem, 'card_census_rearmed', observed_metric={
                'reason': reason, 'month': month, 'disabled': dict(disabled)},
                reason='未観測の優先札が残るため、章で無効になったきりふだ全量読みを同じ月に一度だけ再武装する')
    return book(mem, reason)


def clear(mem):
    """The full read succeeded (or the reservation was withdrawn)."""
    _flow(mem).pop('card_census_due', None)


def forget_ledger(mem):
    """The game may be a different state than the ledger: make stock unknown.

    Only the two card ledgers move. Everything else in ``card_stock``'s
    neighbourhood (``card_zero_at_start`` etc.) belongs to a sortie procedure
    that the caller's event already invalidates.
    """
    mem.pop('card_stock', None)
    mem.pop('card_bought_unseen', None)
    _flow(mem).pop('card_census', None)
    return True
