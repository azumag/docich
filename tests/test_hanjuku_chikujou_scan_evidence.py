"""docich#5993: keep the chikujou scan evidence that explains a lost build."""
from docich.hanjuku import month_audit as A


def _hold(**metric):
    return {"decision": "chikujou_held", "month": "21-11",
            "deviation_reason": "castle_scan_exhausted",
            "reason": "築城一覧を端まで往復しても未試行候補行を確認できないため、城を推測して確定せず戻る",
            "observed_metric": metric}


def _scroll(index, visible, selected, direction="down", action="down"):
    return {"decision": "chikujou_scroll", "month": "21-11",
            "observed_metric": {"visible": visible, "selected": selected,
                                "direction": direction, "action": action,
                                "scrolls": index}}


def test_the_terminal_diagnostic_keeps_seen_missing_and_selection():
    rows = [
        _hold(visible=["しらかわ", "おだわら", "ながはま", "まつやま"],
              selected="しらかわ", seen=["しらかわ", "おだわら"],
              missing=["いちじょうだに"], direction="down", mode="scan",
              action="down", scrolls=36, stalled=0, input_episodes=0),
    ]
    diagnostic = A._chikujou_terminal_diagnostic(rows, "21-11")
    assert diagnostic["seen"] == ["しらかわ", "おだわら"]
    assert diagnostic["missing"] == ["いちじょうだに"]
    assert diagnostic["selected"] == "しらかわ"
    assert diagnostic["direction"] == "down"
    assert diagnostic["mode"] == "scan"
    assert diagnostic["input_episodes"] == 0


def test_the_terminal_diagnostic_keeps_a_bounded_scroll_trace():
    rows = [_scroll(i, ["しらかわ", "おだわら", "ながはま", "まつやま"],
                    "しらかわ") for i in range(1, 12)]
    rows.append(_hold(visible=["しらかわ"], selected="しらかわ", seen=["しらかわ"]))
    diagnostic = A._chikujou_terminal_diagnostic(rows, "21-11")
    trace = diagnostic["scroll_trace"]
    assert len(trace) == 8
    # The trace stays in observation order (oldest first) and is bounded.
    assert [row["scrolls"] for row in trace] == [4, 5, 6, 7, 8, 9, 10, 11]
    assert trace[0]["visible"] == ["しらかわ", "おだわら", "ながはま", "まつやま"]


def test_another_month_scroll_does_not_enter_the_trace():
    rows = [{"decision": "chikujou_scroll", "month": "21-10",
             "observed_metric": {"visible": ["あるまむーん"], "selected": "あるまむーん"}},
            _hold(visible=["しらかわ"], selected="しらかわ")]
    diagnostic = A._chikujou_terminal_diagnostic(rows, "21-11")
    assert "scroll_trace" not in diagnostic


def test_no_hold_means_no_diagnostic():
    assert A._chikujou_terminal_diagnostic([_scroll(1, ["しらかわ"], "しらかわ")], "21-11") is None


def test_a_month_sub_abort_surfaces_the_bounded_scan_state():
    rows = [
        _scroll(1, ["ワフェルダ", "ブラックランド", "ユーフォニア", "アトランテ"],
                "アトランテ"),
        {"decision": "month_sub_abort", "month": "21-11",
         "reason": "月一の未測定画面が上限回数で終わらないためBで離脱",
         "observed_metric": {
             "text": "どのしろをぞうちくなさいますか?",
             "build_scroll": {"schema": 3, "direction": "down", "mode": "scan",
                              "presses": 48, "same": 1, "since_new_row": 3,
                              "input_episodes": 0, "wait": 0,
                              "end_down": False, "end_up": True,
                              "catalog_unreliable": True,
                              "seen_keys": ["ワフェルダ"],
                              "seen": ["ワフェルダ"]}}},
    ]
    diagnostic = A._chikujou_terminal_diagnostic(rows, "21-11")
    assert diagnostic["deviation_reason"] == "month_sub_abort_scan_incomplete"
    assert diagnostic["scrolls"] == 48
    assert diagnostic["stalled"] == 1
    assert diagnostic["since_new_row"] == 3
    assert diagnostic["end_up"] is True
    assert diagnostic["end_down"] is False
    assert diagnostic["catalog_unreliable"] is True
    assert diagnostic["seen"] == ["ワフェルダ"]
    assert diagnostic["text"].endswith("なさいますか?")
    assert len(diagnostic["scroll_trace"]) == 1
