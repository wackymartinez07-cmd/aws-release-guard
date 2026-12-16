import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager

from sandbox import WORK, check, event, metrics, poll, request
from src.journal import FIXTURE, Journal
from src.route import Route


def events():
    path = WORK / 'events.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def publish_metrics(report=False):
    started = time.monotonic()
    rows = events()
    values = {'release_probes_total': sum(row['phase'] == 'probe' for row in rows),
              'release_rollbacks_total': sum(row['phase'] == 'rollback' and row['outcome'] == 'verified'
                                             for row in rows)}
    metrics(values)
    if report:
        event('signals', 'observed', started, **values)


def command(module, *args, expect=0):
    result = subprocess.run([sys.executable, '-m', module, *map(str, args)],
                            stdout=subprocess.DEVNULL, timeout=90)
    check(result.returncode == expect, f'{module} exit {result.returncode}, expected {expect}')


def controller(release_id, target, expect=0):
    command('src.controller', release_id, target, '--parent', os.getpid(), expect=expect)
    publish_metrics()


def fault(action, *args):
    command('src.fault', action, *args)


def response(color):
    status, raw, _ = request('GET', 'http://127.0.0.1:8103/health')
    check(status == 200 and json.loads(raw) == {'color': color, 'response': FIXTURE['responses'][color]},
          f'production route did not serve {color}')


def recovery_ms(release_id):
    matches = [row for row in events() if row['phase'] == 'rollback'
               and row['outcome'] == 'verified' and row['release_id'] == release_id]
    check(len(matches) == 1, 'missing or duplicate rollback observation')
    return matches[0]['recovery_ms']


@contextmanager
def workloads():
    children = []
    try:
        for module, args, port in (('src.worker', ('blue',), 8101),
                                   ('src.worker', ('green',), 8102),
                                   ('src.router', (), 8103)):
            child = subprocess.Popen([sys.executable, '-m', module, *args, '--parent', str(os.getpid())],
                                     stdout=subprocess.DEVNULL)
            children.append(child)

            def ready():
                check(child.poll() is None, f'{module} stopped before readiness')
                try:
                    return request('GET', f'http://127.0.0.1:{port}/ready')[0] == 200
                except OSError:
                    return False

            poll(ready, timeout=15, interval=0.1)
        yield
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in reversed(children):
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        (WORK / 'green-fault.json').unlink(missing_ok=True)
        (WORK / 'switch-committed').unlink(missing_ok=True)


def ensure_blue(journal, route):
    state = journal.read()
    if state is None:
        controller('incident-bootstrap', 'blue')
    elif route.target() == 'green':
        controller('incident-baseline', 'blue')
    check(route.target() == 'blue', 'could not establish the blue baseline')
    response('blue')


def healthy():
    started = time.monotonic()
    with workloads():
        journal, route = Journal(), Route()
        controller('healthy-promotion', 'green')
        state = journal.read()
        check(route.target() == 'green' and state['history']['healthy-promotion']['outcome'] == 'COMPLETED',
              'healthy promotion not durable')
        response('green')
        probe_count = sum(row['phase'] == 'probe' for row in events())
        controller('healthy-promotion', 'green')
        check(journal.read() == state and route.target() == 'green', 'completed replay changed state')
        check(sum(row['phase'] == 'probe' for row in events()) == probe_count, 'completed replay ran probes')
        event('case', 'healthy-promotion-verified', started, revision=state['revision'],
              previous='blue', target='green')
        integrity(journal)
        publish_metrics(report=True)


def incident():
    started = time.monotonic()
    with workloads():
        journal, route = Journal(), Route()
        ensure_blue(journal, route)

        fault('foreign-target')
        foreign = route.record()['ResourceRecords']
        check(len(foreign) == 1 and foreign[0]['Value'].rstrip('.').lower() == 'foreign.' + route.zone.rstrip('.'),
              'foreign route fault was not installed')
        status, _, _ = request('GET', 'http://127.0.0.1:8103/health')
        check(status == 503, 'router accepted an unknown target')
        route.write('blue')
        response('blue')
        event('case', 'foreign-target-refused', started, status=status)

        fault('green-failure', '--after', 19)
        controller('incident-canary', 'green', expect=5)
        state = journal.read()
        check(route.target() == 'blue' and state['history']['incident-canary']['outcome'] == 'REJECTED',
              'failed canary moved traffic')
        response('blue')
        canaries = [row for row in events() if row['phase'] == 'probe'
                    and row['release_id'] == 'incident-canary' and row['kind'] == 'canary']
        successes = sum(row['outcome'] == 'ok' for row in canaries)
        check(len(canaries) == 20 and successes == 19 and canaries[-1]['status'] == 503,
              'canary fault did not produce 19/20')
        event('case', 'canary-rejected', started, revision=state['revision'],
              target='blue', successful_canaries=successes, canaries=len(canaries))

        fault('green-failure', '--after', 20)
        controller('incident-post-switch', 'green', expect=6)
        state = journal.read()
        check(route.target() == 'blue' and state['history']['incident-post-switch']['outcome'] == 'ROLLED_BACK',
              'post-switch failure did not roll back')
        response('blue')
        failed_probes = [row for row in events() if row['phase'] == 'probe'
                         and row['release_id'] == 'incident-post-switch' and row['kind'] == 'production']
        check(len(failed_probes) == 1 and failed_probes[0]['status'] == 503,
              'post-switch 503 was not observed')
        event('case', 'post-switch-rolled-back', started, revision=state['revision'],
              target='blue', failed_status=failed_probes[0]['status'],
              recovery_ms=recovery_ms('incident-post-switch'))

        marker = WORK / 'switch-committed'
        marker.unlink(missing_ok=True)
        child = subprocess.Popen([sys.executable, '-m', 'src.controller', 'incident-crash', 'green',
                                  '--pause-after-switch', '--parent', str(os.getpid())],
                                 stdout=subprocess.DEVNULL)
        try:
            def switched():
                check(child.poll() is None, 'controller exited before switch checkpoint')
                return marker.exists() and marker.read_text() == 'incident-crash'

            poll(switched, timeout=60, interval=0.05)
            state = journal.read()
            check(state['phase'] == 'SWITCHING' and state['release_id'] == 'incident-crash'
                  and state['previous'] == 'blue' and state['intended'] == 'green', 'bad switch checkpoint')
            check(route.target() == 'green', 'switch was not applied before crash')
            response('green')
            controller('incident-conflict', 'blue', expect=3)
            check(journal.read() == state and route.target() == 'green', 'competing controller changed the release')
            child.send_signal(signal.SIGKILL)
            check(child.wait(timeout=5) == -signal.SIGKILL, 'controller was not killed')
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            marker.unlink(missing_ok=True)
        controller('incident-crash', 'green', expect=6)
        state = journal.read()
        check(route.target() == 'blue' and state['history']['incident-crash']['outcome'] == 'ROLLED_BACK',
              'restart did not conservatively recover')
        response('blue')
        event('case', 'crash-recovered', started, revision=state['revision'], exit_signal='SIGKILL',
              switched_target='green', target='blue', recovery_ms=recovery_ms('incident-crash'))

        controller('incident-final', 'green')
        stale = journal.read()
        check(route.target() == 'green' and stale['history']['incident-final']['outcome'] == 'COMPLETED',
              'new release failed after recovery')
        response('green')
        count = sum(row['phase'] == 'probe' for row in events())
        controller('incident-final', 'green')
        check(journal.read() == stale and sum(row['phase'] == 'probe' for row in events()) == count,
              'immediate replay was not idempotent')
        controller('incident-later', 'blue')
        current = journal.read()
        check(route.target() == 'blue', 'later release did not complete')
        controller('incident-final', 'green')
        controller('incident-final', 'blue', expect=4)
        check(journal.read() == current and route.target() == 'blue', 'old or conflicting ID changed state')
        try:
            journal.write(stale, {**stale, 'revision': stale['revision'] + 1})
        except journal.client.exceptions.ConditionalCheckFailedException:
            pass
        else:
            raise AssertionError('stale journal revision was accepted')
        check(journal.read() == current, 'stale write changed durable state')
        response('blue')
        event('case', 'replay-and-stale-write-refused', started,
              stale_revision=stale['revision'], current_revision=current['revision'])
        integrity(journal)
        publish_metrics(report=True)


def integrity(journal):
    started = time.monotonic()
    rows = events()
    observed = {row['release_id'] for row in rows
                if row['phase'] == 'release' and row['outcome'] == 'completed'}
    durable = {key for key, value in journal.read()['history'].items() if value['outcome'] == 'COMPLETED'}
    missing = observed - durable
    check(not missing, 'observed committed release decision is missing from journal')
    event('integrity', 'verified', started, committed=len(observed), lost_committed=len(missing))


def cleanup():
    with (WORK / 'controller.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('release controller is active; refusing cleanup')
        route = Route()
        record = route.record()
        if record is not None:
            route.change('DELETE', record)
            check(route.record() is None, 'active route was not removed')
        journal = Journal()
        journal.client.delete_item(TableName=journal.table, Key={'service': {'S': FIXTURE['service']}})
        check(journal.read() is None, 'release journal was not removed')
        for name in ('green-fault.json', 'green-fault.tmp', 'switch-committed'):
            (WORK / name).unlink(missing_ok=True)


def main():
    check(len(sys.argv) == 2 and sys.argv[1] in ('healthy', 'incident'), 'choose healthy or incident')
    os.environ['LAB_PHASE'] = sys.argv[1]
    (healthy if sys.argv[1] == 'healthy' else incident)()


if __name__ == '__main__':
    main()
