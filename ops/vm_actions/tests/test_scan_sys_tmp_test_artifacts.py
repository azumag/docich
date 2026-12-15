import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCANNER = ROOT / 'ops/vm_actions/scan_sys_tmp_test_artifacts.py'


def sparse_file(path, size):
    with open(path, 'wb') as handle:
        handle.seek(size - 1)
        handle.write(b'\0')


def age(path, days):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


class ScanSysTmpTestArtifactsTest(unittest.TestCase):
    def run_scanner(self, *args):
        return subprocess.run(
            [sys.executable, str(SCANNER), *map(str, args)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)

    def test_scan_outputs_only_owned_idle_fixed_shape_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            overflow = root / 'devin-overflows-1001'
            old = overflow / 'shell-old'
            recent = overflow / 'shell-recent'
            small = overflow / 'shell-small'
            direct = root / 'vmops-gw-old'
            for path in (old, recent, small):
                path.mkdir(parents=True)
            direct.mkdir()
            sparse_file(old / 'content.txt', 70000)
            sparse_file(recent / 'content.txt', 70000)
            sparse_file(small / 'content.txt', 10)
            (direct / 'data.bin').write_text('x')
            for path in (old, small, direct):
                for child in path.iterdir():
                    age(child, 3)
                age(path, 3)
            malformed_direct = root / 'vmops-gw-'
            malformed_overflow = root / 'devin-overflows-'
            malformed_child = malformed_overflow / 'shell-old'
            malformed_child.mkdir(parents=True)
            malformed_direct.mkdir()
            sparse_file(malformed_child / 'content.txt', 70000)
            for path in (malformed_child / 'content.txt', malformed_child, malformed_overflow, malformed_direct):
                age(path, 3)

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(old), os.path.realpath(small), os.path.realpath(direct)})

    def test_scan_reproducible_dirs_require_seven_idle_days(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            old_sudachi = root / 'sudachi-venv'
            old_pytest = root / 'pytest-9-venv-docich6802'
            recent_docich = root / 'docich-pr6268-inspect'
            rescue = root / 'worktree-rescue-20261206'
            for path, days in ((old_sudachi, 8), (old_pytest, 8), (recent_docich, 3), (rescue, 10)):
                path.mkdir()
                data = path / 'data.bin'
                data.write_text('x')
                age(data, days)
                age(path, days)

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(set(result.stdout.splitlines()), {
                os.path.realpath(old_sudachi), os.path.realpath(old_pytest)})

    def test_scan_rejects_recent_nested_file(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            candidate = root / 'devin-overflows-1001' / 'shell-old'
            nested = candidate / 'nested'
            nested.mkdir(parents=True)
            sparse_file(candidate / 'content.txt', 70000)
            (nested / 'fresh').write_text('x')
            stamp = time.time() - 3 * 86400
            os.utime(candidate / 'content.txt', (stamp, stamp))
            os.utime(nested, (stamp, stamp))
            os.utime(candidate, (stamp, stamp))

            result = self.run_scanner('--sys-tmp', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '')

    @unittest.skipUnless(os.path.isdir('/proc'), 'refs mode requires Linux procfs')
    def test_refs_outputs_candidate_referenced_by_process_cwd(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            candidate = root / 'vmops-gw-cwdinuse'
            idle = root / 'vmops-gw-idle'
            candidate.mkdir()
            idle.mkdir()
            proc = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(30)'],
                cwd=str(candidate), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
            deadline = time.time() + 5
            expected = os.path.realpath(candidate)
            while time.time() < deadline:
                try:
                    cwd = os.readlink(f'/proc/{proc.pid}/cwd')
                except OSError:
                    cwd = ''
                if cwd == expected:
                    break
                time.sleep(0.05)
            else:
                self.fail('child process did not expose candidate cwd')

            result = subprocess.run(
                ['sudo', '-n', sys.executable, str(SCANNER), '--sys-tmp', str(root),
                 '--refs', str(candidate), str(idle)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [os.path.realpath(candidate)])


    @unittest.skipUnless(os.path.isdir('/proc'), 'scan-ready mode requires Linux procfs')
    def test_scan_ready_filters_process_cwd_reference(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            referenced = root / 'vmops-gw-cwdinuse'
            idle = root / 'vmops-gw-idle'
            for path in (referenced, idle):
                path.mkdir()
                data = path / 'data.bin'
                data.write_text('x')
                age(data, 3)
                age(path, 3)
            proc = subprocess.Popen(
                [sys.executable, '-c', 'import time; time.sleep(30)'],
                cwd=str(referenced), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(lambda: proc.poll() is None and (proc.kill(), proc.wait()))
            deadline = time.time() + 5
            expected = os.path.realpath(referenced)
            while time.time() < deadline:
                try:
                    cwd = os.readlink(f'/proc/{proc.pid}/cwd')
                except OSError:
                    cwd = ''
                if cwd == expected:
                    break
                time.sleep(0.05)
            else:
                self.fail('child process did not expose candidate cwd')

            result = subprocess.run(
                ['sudo', '-n', sys.executable, str(SCANNER), '--sys-tmp', str(root),
                 '--scan-ready', '--owner-uid', str(os.geteuid())],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), [os.path.realpath(idle)])

    def test_refs_rejects_shape_outside_fixed_allowlist(self):
        with tempfile.TemporaryDirectory() as td:
            result = self.run_scanner('--sys-tmp', td, '--refs', Path(td) / 'unrelated')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, '')


if __name__ == '__main__':
    unittest.main()
