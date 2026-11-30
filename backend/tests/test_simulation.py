"""Behavioral tests for month derivation and durable scheduler reconciliation."""
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from store import read
from fastapi.testclient import TestClient


def module(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / 'dev' / (name + '.py'))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def test_derive_short_month_preserves_identity_offsets_and_source():
    generate = module('shift_export_months')
    second = int(datetime(2026, 8, 30, tzinfo=timezone.utc).timestamp())
    rows = [{'FLT_DATE': '2026-08-30T00:00:00.000', 'id': '403.ZX1.' + str(second),
             'ref_id': str((second + 86400) * 1000), 'PASSANGER': 4},
            {'FLT_DATE': '2026-08-31', 'id': '403.ZX2.' + str(second + 86400),
             'ref_id': (second + 172800) * 1000}]
    original = json.dumps(rows)
    june = generate.derive(rows, '2026-06')
    july = generate.derive(rows, '2026-07')
    assert len(june) == 1 and len(july) == 2
    assert june[0]['FLT_DATE'] == '2026-06-30T00:00:00.000'
    assert int(june[0]['ref_id']) // 1000 - int(june[0]['id'].split('.')[-1]) == 86400
    assert json.dumps(rows) == original
    assert generate.derive(rows, '2026-06') == june
    with pytest.raises(ValueError, match='tidak dikenali'):
        generate.derive([{**rows[0], 'id': 'unknown'}], '2026-06')


def test_shift_export_months_works_across_years():
    shift = module('shift_export_months')
    jan_ts = int(datetime(2025, 1, 31, tzinfo=timezone.utc).timestamp())
    rows = [{'FLT_DATE': '2025-01-31T00:00:00.000', 'id': '403.ZX1.' + str(jan_ts), 'ref_id': (jan_ts + 60) * 1000}]
    assert shift._prior_months('2025-01', 2) == ('2024-11', '2024-12')
    dec = shift.derive(rows, '2024-12')
    assert len(dec) == 1 and dec[0]['FLT_DATE'] == '2024-12-31T00:00:00.000'


@pytest.fixture
def simulation(tmp_path, monkeypatch):
    m = module('simulation')
    monkeypatch.setattr(m, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(m, 'CONFIG', tmp_path / 'config.json')
    monkeypatch.setattr(m, 'STATE', tmp_path / 'state.json')
    m.save(m.CONFIG, {'revision': 'v1', 'mode': 'rotate', 'month': None,
                     'sources': {v: v for v in ('2026-06', '2026-07', '2026-08')}})
    return m


def test_rotation_modes_and_revision_reset(simulation, monkeypatch):
    m = simulation
    monkeypatch.setattr(m, 'status', lambda r, month: ({'status': 'published'}, None))
    for index, month in enumerate(('2026-06', '2026-07', '2026-08', '2026-06')):
        assert m.tick() == 0
        assert json.loads((m.DIRECTORY / 'ticks.jsonl').read_text().splitlines()[-1])['month'] == month
    settings = m.load(m.CONFIG)
    settings.update(mode='latest', revision='v2')
    m.save(m.CONFIG, settings)
    assert m.tick() == 0
    assert json.loads((m.DIRECTORY / 'ticks.jsonl').read_text().splitlines()[-1])['month'] == '2026-08'
    settings.update(mode='custom', month='2026-07', revision='v3')
    m.save(m.CONFIG, settings)
    assert m.tick() == 0
    assert json.loads((m.DIRECTORY / 'ticks.jsonl').read_text().splitlines()[-1])['month'] == '2026-07'


def test_uncertain_run_reuses_uuid_and_failed_run_retries_same_month(simulation, monkeypatch):
    m = simulation
    execute = Mock(return_value=1)
    monkeypatch.setattr(m.trigger_etl, 'execute', execute)
    monkeypatch.setattr(m, 'status', lambda *args: (None, 'unreachable'))
    assert m.tick() == 1
    first = m.load(m.STATE)['pending']
    assert m.tick() == 1
    assert m.load(m.STATE)['pending'] == first
    execute.assert_not_called()
    monkeypatch.setattr(m, 'status', lambda *args: ({'status': 'failed'}, None))
    assert m.tick() == 1
    assert m.load(m.STATE)['pending'] is None
    monkeypatch.setattr(m, 'status', lambda *args: (None, 'missing'))
    assert m.tick() == 1
    next_attempt = m.load(m.STATE)['pending']
    assert next_attempt['month'] == first['month']
    assert next_attempt['run_id'] != first['run_id']
    assert execute.call_args.kwargs['run_id'] == next_attempt['run_id']


def test_running_pending_is_reconciled_before_mode_change(simulation, monkeypatch):
    m = simulation
    monkeypatch.setattr(m, 'status', lambda *args: (None, 'unreachable'))
    m.tick()
    first = m.load(m.STATE)['pending']
    settings = m.load(m.CONFIG)
    settings.update(mode='latest', revision='v2')
    m.save(m.CONFIG, settings)
    calls = []
    def status(run, month):
        calls.append((run, month))
        return {'status': 'published'}, None
    monkeypatch.setattr(m, 'status', status)
    m.tick()
    assert calls[-1] == (first['run_id'], '2026-06')
    m.tick()
    assert calls[-1][1] == '2026-08'


def test_split_schedule_advances_on_ingest_without_waiting_for_publication(simulation, monkeypatch):
    m = simulation
    monkeypatch.setattr(m.connection, 'split_enabled', lambda: True)
    values = iter([(None, 'missing'), ({'status': 'ingested'}, None)])
    monkeypatch.setattr(m, 'status', lambda *args: next(values))
    execute = Mock(return_value=0)
    monkeypatch.setattr(m.trigger_etl, 'execute', execute)
    assert m.tick() == 0
    assert execute.call_args.kwargs['wait_for_publication'] is False
    assert m.load(m.STATE)['pending'] is None
    assert m.load(m.STATE)['index'] == 1
    event = json.loads((m.DIRECTORY / 'ticks.jsonl').read_text().splitlines()[-1])
    assert event['status'] == 'ingested'


def test_replaced_result_is_410_for_all_payload_routes(monkeypatch):
    from api.app import app
    from api import reports as report_service
    def replaced(*args, **kwargs):
        raise read.ReplacedReport('Hasil diganti.')
    for name in ('overview', 'findings', 'flight'):
        monkeypatch.setattr(read, name, replaced)
    monkeypatch.setattr(report_service, '_latest', replaced)
    with TestClient(app) as client:
        for path in ('/api/overview?month=2026-08', '/api/findings?month=2026-08',
                     '/api/kpis?month=2026-08',
                     '/api/flights/1?month=2026-08&run_id=00000000-0000-4000-8000-000000000001'):
            response = client.get(path)
            assert response.status_code == 410
            assert response.json()['code'] == 'RESULT_REPLACED'


def test_backup_tables_for_role_includes_legacy_db2_detail_tables_when_present(monkeypatch):
    backup = module('verify_mysql_backup')
    existing_sets = [
        [('runs',), ('flights',), ('flags',), ('nationality_entries',), ('summaries',), ('builder_checkpoints',)],
        [('runs',), ('flights',), ('summaries',), ('builder_checkpoints',)],
    ]
    monkeypatch.setattr(backup.write, 'execute', lambda conn, sql: existing_sets.pop(0))

    assert backup.tables_for_role(object(), 'dashboard_writer', split=True) == (
        'runs', 'flights', 'nationality_entries', 'flags', 'summaries', 'builder_checkpoints',
    )
    assert backup.tables_for_role(object(), 'dashboard_writer', split=True) == (
        'runs', 'flights', 'summaries', 'builder_checkpoints',
    )
    assert backup.tables_for_role(object(), 'source', split=True) == ('source_runs', 'source_records')


def test_shift_hubnet_names(tmp_path):
    shift = module('shift_export_months')
    second = int(datetime(2026, 8, 15, tzinfo=timezone.utc).timestamp())
    source = tmp_path / 'hubnet_2026-08.json'
    source.write_text(json.dumps([
        {'FLT_DATE': '2026-08-15', 'id': '403.ZX1.' + str(second), 'ref_id': second * 1000},
    ]), encoding='utf-8')

    shift.generate(source, tmp_path)
    assert (tmp_path / 'hubnet_2026-06.json').is_file()
    assert (tmp_path / 'hubnet_2026-07.json').is_file()


def test_configure_discovers_months_dynamically(tmp_path, monkeypatch):
    m = module('simulation')
    monkeypatch.setattr(m, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(m, 'CONFIG', tmp_path / 'config.json')
    monkeypatch.setattr(m, 'STATE', tmp_path / 'state.json')
    data_dir = tmp_path / 'data'
    data_dir.mkdir()
    for month in ('2026-04', '2026-05'):
        (data_dir / f'hubnet_{month}.json').write_text('[]', encoding='utf-8')
    monkeypatch.setattr(m.config, 'DATA_FILE', data_dir / 'hubnet_2026-05.json')

    result = m.configure('rotate')
    assert sorted(result['sources']) == ['2026-04', '2026-05']

