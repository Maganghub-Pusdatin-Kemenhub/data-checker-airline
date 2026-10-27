"""Behavioral evidence for complete timing and the monthly extraction boundary."""
from datetime import date
import json
from unittest.mock import Mock

import httpx
import pytest

from etl_trace import Trace, TimedConnection, span
from ingest import hubnet_client
from pipeline import rows, reports
from db import write
import worker


def test_trace_covers_domain_payloads_and_failure_without_values(tmp_path, make_frame):
    with pytest.raises(RuntimeError), Trace(tmp_path, '2026-08') as trace:
        with span('attempt'):
            checked = rows.build(make_frame())
            report = reports.build(checked)
            payload = write.payloads(checked, report, 'synthetic-run')
            assert len(payload[0]) == 1
            with span('failed.action'):
                raise RuntimeError('SECRET not for the log')
    raw = trace.path.read_text()
    events = [json.loads(line) for line in raw.splitlines()]
    assert 'SECRET' not in raw
    names = {e['operation'] for e in events}
    assert {'pipeline.rows.build', 'domain.spec_rules.evaluate', 'domain.labels.classify',
            'domain.findings.build', 'domain.findings.build_valid', 'db.write.payloads'} <= names
    assert any('f_warn_pcf_zero' in name for name in names)
    ids = {e['span_id'] for e in events}
    assert all(e['parent_span_id'] is None or e['parent_span_id'] in ids for e in events)
    assert all(e['duration_ms'] >= 0 and e.get('self_ms', 0) <= e['duration_ms'] for e in events)
    assert next(e for e in events if e['operation']=='failed.action')['status']=='error'
    assert events[-1]['status']=='error' and events[-1]['logging_ms']>=0
    assert events[-1]['started_at_utc'] < events[-1]['finished_at_utc']


def test_every_sql_batch_commit_and_cleanup_is_timed(tmp_path):
    cursor = Mock()
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    conn = Mock()
    conn.cursor.return_value = cursor
    with Trace(tmp_path, '2026-08') as trace:
        c = TimedConnection(conn)
        with c.cursor() as cur:
            cur.executemany('INSERT INTO flags VALUES (%s)', [('SECRET',)])
            cur.executemany('INSERT INTO flags VALUES (%s)', [('SECRET',)])
        conn.commit.side_effect = ConnectionError('SECRET')
        with pytest.raises(ConnectionError):
            c.commit()
        c.rollback()
        c.close()
    raw = trace.path.read_text()
    events = [json.loads(line) for line in raw.splitlines()]
    batches = [e for e in events if e['operation']=='sql.insert.flags']
    assert [e['batch_no'] for e in batches]==[1,2]
    assert all(e['count']==1 for e in batches)
    assert {'sql.commit','sql.rollback','sql.connection.close'} <= {e['operation'] for e in events}
    assert next(e for e in events if e['operation']=='sql.commit')['status']=='error'
    assert 'SECRET' not in raw


def test_connection_failure_is_traced_before_run_id(tmp_path):
    def broken():
        raise ConnectionError('SECRET')
    with pytest.raises(ConnectionError), Trace(tmp_path, '2026-08') as trace:
        worker.run(date(2026,8,1), lambda: pytest.fail('Must not load'), connect=broken)
    events = [json.loads(line) for line in trace.path.read_text().splitlines()]
    assert events[0]['operation']=='mysql.connect' and events[0]['status']=='error'
    assert all(e['run_id'] is None for e in events)


def test_monthly_transfer_truncation_never_becomes_partial_success(monkeypatch):
    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield b'[{"id":"partial"}'
            raise httpx.RemoteProtocolError('truncated')
    calls=[]
    def handler(request):
        calls.append(request)
        assert request.content == b'month=2026-08'
        return httpx.Response(200, stream=Broken())
    monkeypatch.setattr(hubnet_client,'_client',lambda: httpx.Client(
        base_url='http://synthetic.test', transport=httpx.MockTransport(handler)))
    with pytest.raises(httpx.RemoteProtocolError):
        hubnet_client.fetch_month('2026-08')
    assert len(calls)==1  # No retry against the legacy pagination contract.
