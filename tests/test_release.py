import json
import os

from sandbox import WORK, aws, output, request
from src import drill


def independent_state():
    zone = output('zone_name').rstrip('.').lower() + '.'
    record = aws('route53').list_resource_record_sets(
        HostedZoneId=output('zone_id'), StartRecordName='active.' + zone,
        StartRecordType='CNAME', MaxItems='1')['ResourceRecordSets']
    item = aws('dynamodb').get_item(TableName=output('table_name'),
                                    Key={'service': {'S': 'catalog'}}, ConsistentRead=True).get('Item')
    return zone, record, item


def probes(rows, release_id, kind):
    return [row for row in rows if row['phase'] == 'probe'
            and row['release_id'] == release_id and row['kind'] == kind]


def test_release_guard_against_live_services():
    phase = os.environ['LAB_PHASE']
    assert phase in ('healthy', 'incident')
    (drill.healthy if phase == 'healthy' else drill.incident)()

    zone, records, item = independent_state()
    assert item is not None
    history = json.loads(item['history']['S'])
    expected_color = 'green' if phase == 'healthy' else 'blue'
    assert records[0]['Name'].rstrip('.').lower() + '.' == 'active.' + zone
    assert records[0]['Type'] == 'CNAME'
    values = records[0]['ResourceRecords']
    assert len(values) == 1 and values[0]['Value'].rstrip('.').lower() == expected_color + '.' + zone.rstrip('.')
    rows = [json.loads(line) for line in (WORK / 'events.jsonl').read_text().splitlines()]
    assert all({'project', 'scenario', 'phase', 'outcome', 'elapsed_ms'} <= row.keys() for row in rows)
    assert all(row['project'] == 'aws-release-guard' and row['elapsed_ms'] >= 0 for row in rows)
    revisions = [row['revision'] for row in rows if row['phase'] == 'journal']
    assert revisions == list(range(revisions[-1] + 1))
    assert int(item['revision']['N']) == revisions[-1]

    if phase == 'healthy':
        assert history['healthy-promotion']['outcome'] == 'COMPLETED'
        baseline = probes(rows, 'healthy-promotion', 'baseline')
        assert len(baseline) == 1 and baseline[0]['target'] == 'blue' and baseline[0]['status'] == 200
        for kind in ('canary', 'production'):
            samples = probes(rows, 'healthy-promotion', kind)
            assert len(samples) == 20 and all(p['status'] == 200 and p['outcome'] == 'ok' for p in samples)
        assert any(row['phase'] == 'release' and row['outcome'] == 'replayed'
                   and row['release_id'] == 'healthy-promotion' for row in rows)
    else:
        assert {key: history[key]['outcome'] for key in
                ('incident-canary', 'incident-post-switch', 'incident-crash', 'incident-final', 'incident-later')} == {
                    'incident-canary': 'REJECTED', 'incident-post-switch': 'ROLLED_BACK',
                    'incident-crash': 'ROLLED_BACK', 'incident-final': 'COMPLETED',
                    'incident-later': 'COMPLETED'}
        assert 'incident-conflict' not in history
        canaries = probes(rows, 'incident-canary', 'canary')
        assert len(canaries) == 20
        assert [p['status'] for p in canaries] == [200] * 19 + [503]
        assert not probes(rows, 'incident-canary', 'production')
        switched_canaries = probes(rows, 'incident-post-switch', 'canary')
        assert len(switched_canaries) == 20 and all(p['status'] == 200 and p['outcome'] == 'ok'
                                                     for p in switched_canaries)
        assert [p['status'] for p in probes(rows, 'incident-post-switch', 'production')] == [503]
        assert [p['status'] for p in probes(rows, 'incident-post-switch', 'recovery')] == [200]
        crash_canaries = probes(rows, 'incident-crash', 'canary')
        assert len(crash_canaries) == 20 and all(p['status'] == 200 and p['outcome'] == 'ok'
                                                  for p in crash_canaries)
        assert not probes(rows, 'incident-crash', 'production')
        assert [p['status'] for p in probes(rows, 'incident-crash', 'recovery')] == [200]
        assert any(row['phase'] == 'single_flight' and row['outcome'] == 'busy'
                   and row['release_id'] == 'incident-conflict' for row in rows)
        assert any(row['phase'] == 'case' and row['outcome'] == 'foreign-target-refused'
                   and row['status'] == 503 for row in rows)
        assert any(row['phase'] == 'case' and row['outcome'] == 'post-switch-rolled-back'
                   and row['failed_status'] == 503 and row['target'] == 'blue' for row in rows)
        assert any(row['phase'] == 'case' and row['outcome'] == 'crash-recovered'
                   and row['exit_signal'] == 'SIGKILL' and row['switched_target'] == 'green'
                   and row['target'] == 'blue' for row in rows)
        assert any(row['phase'] == 'case' and row['outcome'] == 'replay-and-stale-write-refused'
                   and row['stale_revision'] < row['current_revision'] for row in rows)
        for release_id in ('incident-final', 'incident-later'):
            for kind in ('canary', 'production'):
                samples = probes(rows, release_id, kind)
                assert len(samples) == 20 and all(p['status'] == 200 and p['outcome'] == 'ok' for p in samples)
        recoveries = [row for row in rows if row['phase'] == 'rollback' and row['outcome'] == 'verified']
        assert {row['reason'] for row in recoveries} == {'restart', 'production-probe'}
        assert all(row['recovery_ms'] >= 0 and row['restored'] == 'blue' for row in recoveries)
        assert any(row['phase'] == 'integrity' and row['outcome'] == 'verified'
                   and row['lost_committed'] == 0 for row in rows)

    status, raw, _ = request('GET', 'http://127.0.0.1:8080/metrics')
    assert status == 200
    values = {name: int(value) for name, value in (line.split() for line in raw.decode().splitlines())}
    assert values == {
        'release_probes_total': sum(row['phase'] == 'probe' for row in rows),
        'release_rollbacks_total': sum(row['phase'] == 'rollback' and row['outcome'] == 'verified' for row in rows),
    }
    assert values['release_rollbacks_total'] == sum(value['outcome'] == 'ROLLED_BACK' for value in history.values())

    if phase == 'incident':
        drill.cleanup()
        _, remaining, removed = independent_state()
        assert not remaining or remaining[0]['Name'].rstrip('.').lower() + '.' != 'active.' + zone
        assert removed is None
        drill.cleanup()
