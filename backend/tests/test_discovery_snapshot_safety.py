"""Local repository discovery must not follow aliases or open special files."""
import asyncio
import os
from pathlib import Path

import pytest

from intelligence.algorithms.discovery.service import discover_repository


def _discover(root, changed=()):
    return asyncio.run(discover_repository(root, 'project', 'revision', changed))


def test_internal_file_and_directory_symlinks_are_not_discovered(tmp_path):
    folder = tmp_path / 'src'
    folder.mkdir()
    (folder / 'real.py').write_text('def real(): return 1\n', encoding='utf-8')
    try:
        (tmp_path / 'alias.py').symlink_to(folder / 'real.py')
        (tmp_path / 'alias_dir').symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip('Symlink creation unavailable on this platform')
    report = _discover(tmp_path, ['alias.py', 'alias_dir/real.py'])
    assert {f.path for f in report.functions} == {'src/real.py'}
    assert report.status == 'partial'
    assert {d.get('path') for d in report.diagnostics if d['kind'] == 'source_symlink'} == {
        'alias.py', 'alias_dir', 'alias_dir/real.py',
    }


def test_symlink_cycle_is_reported_without_aborting_snapshot(tmp_path):
    (tmp_path / 'ok.py').write_text('def ok(): return 1\n', encoding='utf-8')
    cycle = tmp_path / 'cycle.py'
    try:
        cycle.symlink_to(cycle)
    except (OSError, NotImplementedError):
        pytest.skip('Symlink creation unavailable on this platform')
    report = _discover(tmp_path)
    assert {f.path for f in report.functions} == {'ok.py'}
    assert report.status == 'partial'
    assert {'path': 'cycle.py', 'kind': 'source_symlink'} in report.diagnostics


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='FIFO creation is POSIX-only')
def test_special_source_is_rejected_before_open(tmp_path, monkeypatch):
    (tmp_path / 'ok.py').write_text('def ok(): return 1\n', encoding='utf-8')
    fifo = tmp_path / 'pipe.py'
    os.mkfifo(fifo)
    original = Path.open
    def guarded_open(self, *args, **kwargs):
        assert self != fifo, 'Discovery attempted to open a FIFO'
        return original(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', guarded_open)
    report = _discover(tmp_path)
    assert {f.path for f in report.functions} == {'ok.py'}
    assert report.status == 'partial'
    assert {'path': 'pipe.py', 'kind': 'source_not_regular'} in report.diagnostics


def test_unrequested_symlink_directory_is_disclosed(tmp_path):
    folder = tmp_path / 'src'
    folder.mkdir()
    (folder / 'real.py').write_text('def real(): return 1\n', encoding='utf-8')
    try:
        (tmp_path / 'alias_dir').symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip('Symlink creation unavailable on this platform')
    report = _discover(tmp_path)
    assert {f.path for f in report.functions} == {'src/real.py'}
    assert report.status == 'partial'
    assert {'path': 'alias_dir', 'kind': 'source_symlink'} in report.diagnostics
