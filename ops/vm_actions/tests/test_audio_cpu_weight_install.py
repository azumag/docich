"""install_audio_cpu_weight.sh と audio_priority weight 拡張の配線・不変条件テスト。

cgroup v2 cpu.weight による音声経路保護(2026-12-21)の固定条件:
nice は leaf cgroup 内でしか効かず、scope 間の分配は cpu.weight の階層積だけが
決める(実機の対照実験で autogroup nice -15 が無効・weight 1000 で飢餓解消を確認済み)。
"""
import re
import stat
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
INSTALLER = ROOT / "ops/vm_actions/install_audio_cpu_weight.sh"
UNIT = ROOT / "ops/audio_priority/docich-audio-priority.service"
KEEPER = ROOT / "ops/audio_priority/priority.py"


class InstallerContractTests(unittest.TestCase):
    def setUp(self):
        self.text = INSTALLER.read_text(encoding="utf-8")

    def test_installer_is_fixed_shape_and_root_only(self):
        # 引数を取らず、外部入力でパス・weight・コマンドを組み立てない。
        self.assertIn('if [[ $# -ne 0 ]]', self.text)
        self.assertIn('run with sudo/root', self.text)
        self.assertNotIn('"$1"', self.text)
        self.assertNotIn('${1', self.text)

    def test_fixed_weights_match_the_reviewed_design(self):
        # soren-runtime(AIバースト源)は譲る側、encoder/user managerは守る側。
        # 関数引数を使わず、パスと weight をインライン固定で書く。
        self.assertIn('/etc/systemd/system/soren-runtime.service.d/cpu-weight.conf', self.text)
        self.assertIn('/etc/systemd/system/docich-stream.service.d/cpu-weight.conf', self.text)
        self.assertIn('/etc/systemd/system/user@${uid}.service.d/cpu-weight.conf', self.text)
        self.assertIn("printf '[Service]\\nCPUWeight=20\\n'", self.text)
        self.assertGreaterEqual(self.text.count("printf '[Service]\\nCPUWeight=1000\\n'"), 2)

    def test_every_write_is_verified_by_readback(self):
        self.assertIn('grep -Fxq "CPUWeight=20" /etc/systemd/system/soren-runtime.service.d/cpu-weight.conf', self.text)
        self.assertIn('grep -Fxq "CPUWeight=1000" /etc/systemd/system/docich-stream.service.d/cpu-weight.conf', self.text)
        self.assertIn('grep -Fxq "CPUWeight=1000" "/etc/systemd/system/user@${uid}.service.d/cpu-weight.conf"', self.text)
        for unit in ('soren-runtime.service', 'docich-stream.service', 'user@${uid}.service'):
            self.assertIn(f'systemctl show {unit} -p CPUWeight --value', self.text)
        self.assertIn('== "20"', self.text)
        self.assertGreaterEqual(self.text.count('== "1000"'), 2)

    def test_installer_refuses_a_control_groups_blocked_unit(self):
        # ProtectControlGroups=yes のままでは keeper の weight 書き込みが EROFS になる。
        self.assertIn('ProtectControlGroups', self.text)
        self.assertIn('exit 1', self.text)

    def test_installer_is_executable_and_syntax_valid(self):
        mode = INSTALLER.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, 'installer must be executable')
        self.assertTrue(self.text.startswith('#!/usr/bin/env bash'))
        self.assertIn('set -euo pipefail', self.text)

    def test_installer_never_weakens_account_or_membership(self):
        for bad in ('usermod', 'gpasswd', 'adduser', 'chmod 777', 'sudoers'):
            self.assertNotIn(bad, self.text)


class UnitContractTests(unittest.TestCase):
    def test_unit_dropped_protect_control_groups_with_documented_reason(self):
        unit = UNIT.read_text(encoding='utf-8')
        # cgroupfs への書き込みが必要なので外すが、理由と補償制御を unit 内に残す。
        self.assertNotRegex(unit, r'^ProtectControlGroups=yes\s*$')
        self.assertIn('ProtectControlGroups=yes は意図的に外す', unit)

    def test_unit_still_least_privilege(self):
        unit = UNIT.read_text(encoding='utf-8')
        self.assertIn('User=ubuntu', unit)
        self.assertIn('NoNewPrivileges=yes', unit)
        self.assertIn('ProtectSystem=strict', unit)
        self.assertIsNone(re.search(r'^User=root', unit, re.M))


class KeeperContractTests(unittest.TestCase):
    def test_keeper_scope_writes_are_strictly_bounded(self):
        keeper = KEEPER.read_text(encoding='utf-8')
        # weight を上げる方向だけ・厳密パス検証・所有者確認・readback検証。
        self.assertIn('if current >= weight:', keeper)
        self.assertIn('valid_scope_path', keeper)
        self.assertIn('st_uid != uid', keeper)
        self.assertIn('readback != weight', keeper)
        # 検証パターンは所有者UIDの tmux-spawn scope に限定される。
        self.assertIn('tmux-spawn-', keeper)
        self.assertIn('app\\.slice', keeper)

    def test_keeper_scope_weight_default_and_cli_bounds(self):
        keeper = KEEPER.read_text(encoding='utf-8')
        self.assertIn('SCOPE_WEIGHT_DEFAULT = 1000', keeper)
        self.assertIn('--scope-weight', keeper)
        self.assertIn('0 <= args.scope_weight <= 10000', keeper)


if __name__ == '__main__':
    unittest.main()
