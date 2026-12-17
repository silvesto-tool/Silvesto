"""Repeated activation must not attach the same log file twice."""
import logging

import pytest

from tradinglib import logging_config as lgc


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    logger = logging.getLogger()
    before, level, disabled = list(logger.handlers), logger.level, logger.disabled
    yield logger
    for handler in [h for h in logger.handlers if h not in before]:
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(level)
    logger.disabled = disabled


def test_relative_logfile_is_attached_once(root, tmp_path):
    for name in ('app.log', 'app.log', str(tmp_path / 'app.log')):
        lgc.configure_logging(to_console=False, logfile=name)
    logging.getLogger('x').warning('only once')
    assert (tmp_path / 'app.log').read_text().count('only once') == 1


def test_two_different_logfiles_both_get_the_line(root, tmp_path):
    lgc.configure_logging(to_console=False, logfile='a.log')
    lgc.configure_logging(to_console=False, logfile='b.log')
    logging.getLogger('x').warning('both')
    assert all('both' in (tmp_path / n).read_text() for n in ('a.log', 'b.log'))
