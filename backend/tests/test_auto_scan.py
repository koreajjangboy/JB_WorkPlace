"""자동 스캔: 간격마다 반복하고, 한 번 실패해도 멈추지 않는다."""

import importlib

import pytest

from jb_workplace.config import get_settings

main = importlib.import_module("jb_workplace.main")  # 패키지의 main 함수와 이름이 겹친다


class Stop(BaseException):
    pass


def _use_interval(monkeypatch, minutes):
    settings = get_settings().model_copy(update={"scan_interval_minutes": minutes})
    monkeypatch.setattr(main, "get_settings", lambda: settings)


def test_scan_repeats_and_survives_a_failure(monkeypatch):
    _use_interval(monkeypatch, 10)
    scans, sleeps = [], []

    def scan():
        scans.append(1)
        if len(scans) == 1:
            raise RuntimeError("DB 연결 끊김")

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise Stop

    monkeypatch.setattr(main, "run_scan", scan)
    monkeypatch.setattr(main.time, "sleep", sleep)
    with pytest.raises(Stop):
        main._scan_forever()
    assert len(scans) == 3
    assert sleeps == [600, 600, 600]


def test_zero_interval_scans_only_once(monkeypatch):
    _use_interval(monkeypatch, 0)
    scans = []
    monkeypatch.setattr(main, "run_scan", lambda: scans.append(1))
    main._scan_forever()
    assert scans == [1]
