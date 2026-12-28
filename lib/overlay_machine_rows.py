"""Preserve machine-readable overlay rows across terminal-width fitting.

The status dashboard is allowed to wrap human-readable rows for the narrow
terminal, but JSON/projection rows are consumed by broadcast code.  Truncating
one makes it invalid data rather than merely shorter text.  The HTML overlay
entry point installs this small adapter before rendering; keeping it beside the
other overlay helpers also keeps it deployable as broadcast UI rather than game
judgement code.
"""

MACHINE_ROW_PREFIXES = (
    '  投影余白:', '  余白占領記録:', '  余白駐留:', '  余白行軍:', '  余白出撃:', '  余白出撃意図:', '  余白交戦HP:',
    '  余白交戦兵数:', '  余白戦闘計画:', '  余白切り札:', '  余白戦闘判断:', '  余白卵対策:',
    '  余白進行:', '  余白判断:', '  余白進軍数:', '  余白帰還:', '  余白城座標:',
    '  出撃意図:', '  敵将軍:', '  味方将軍:', '  卵落:', '  切り札:', '  切り札在庫:',
    '  HANJUKU_EGG_JSON:', '  HANJUKU_MONSTER_JSON:',
)


def install_machine_row_preservation(status_dashboard):
    """Wrap ``status_dashboard.fit_dashboard_lines`` once, preserving data rows."""
    if getattr(status_dashboard, '_overlay_machine_rows_installed', False):
        return
    original_fit = status_dashboard.fit_dashboard_lines
    default_width = status_dashboard.W

    def fit_with_machine_rows(lines, width=default_width):
        fitted = original_fit(lines, width)
        return [line if line.startswith(MACHINE_ROW_PREFIXES) else fitted_line
                for line, fitted_line in zip(lines, fitted)]

    status_dashboard.fit_dashboard_lines = fit_with_machine_rows
    status_dashboard._overlay_machine_rows_installed = True
