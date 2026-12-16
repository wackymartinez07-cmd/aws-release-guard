import argparse
import fcntl
import json
import os
import signal
import time

from sandbox import WORK, check, event, request
from src.journal import FIXTURE, Journal
from src.process import stop_with_parent
from src.route import Route

PORTS = {'blue': 8101, 'green': 8102}


def probe(release_id, kind, color):
    started = time.monotonic()
    port = 8103 if kind in ('baseline', 'production', 'recovery') else PORTS[color]
    status = 0
    try:
        status, raw, _ = request('GET', f'http://127.0.0.1:{port}/health')
        response = json.loads(raw)
        good = status == 200 and response == {'color': color, 'response': FIXTURE['responses'][color]}
    except (OSError, ValueError):
        good = False
    observed_at = time.monotonic()
    event('probe', 'ok' if good else 'failed', started,
          release_id=release_id, kind=kind, target=color, status=status)
    return good, observed_at


def rollback(journal, route, state, started, reason):
    observed = route.target()
    route.write(state['previous'])
    good, verified_at = probe(state['release_id'], 'recovery', state['previous'])
    check(good, 'previous target is not healthy')
    finished = journal.finish(state, 'ROLLED_BACK')
    event('rollback', 'verified', started, release_id=state['release_id'], reason=reason,
          observed=observed, restored=finished['previous'], revision=finished['revision'],
          recovery_ms=round((verified_at - started) * 1000, 3))
    return finished


def recover(journal, route, state):
    if state['phase'] not in ('RUNNING', 'SWITCHING'):
        return state
    started = time.monotonic()
    observed = route.target()
    if state['phase'] == 'SWITCHING' or observed != state['previous']:
        return rollback(journal, route, state, started, 'restart')
    finished = journal.finish(state, 'REJECTED')
    event('release', 'rejected', started, release_id=state['release_id'], reason='interrupted-before-switch')
    return finished


def operate(release_id, desired, pause_after_switch=False):
    started = time.monotonic()
    with (WORK / 'controller.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            event('single_flight', 'busy', started, release_id=release_id)
            return 3
        journal, route = Journal(), Route()
        state = journal.read()
        if state is None:
            color = route.target()
            if color is None:
                route.write('blue', action='CREATE')
                color = 'blue'
            state = journal.initial(color)
        state = recover(journal, route, state)
        prior = state['history'].get(release_id)
        if prior is not None:
            if prior['target'] != desired:
                event('release', 'conflict', started, release_id=release_id)
                return 4
            event('release', 'replayed', started, release_id=release_id, prior_outcome=prior['outcome'])
            return {'COMPLETED': 0, 'REJECTED': 5, 'ROLLED_BACK': 6}[prior['outcome']]
        previous = route.target()
        check(previous in PORTS, 'missing active route')
        check(previous == (state['intended'] if state['phase'] == 'COMPLETED' else state['previous']),
              'route does not match the last durable decision')
        check(probe(release_id, 'baseline', previous)[0], 'previous production path is not healthy')
        state = journal.transition(state, release_id=release_id, phase='RUNNING',
                                   previous=previous, intended=desired)
        successes = sum(probe(release_id, 'canary', desired)[0] for _ in range(20))
        if successes != 20:
            journal.finish(state, 'REJECTED')
            event('release', 'rejected', started, release_id=release_id, successful_canaries=successes)
            return 5
        state = journal.transition(state, phase='SWITCHING')
        route.write(desired)
        if pause_after_switch:
            (WORK / 'switch-committed').write_text(release_id)
            signal.pause()
            raise RuntimeError('unexpected wakeup during crash injection')
        for _ in range(20):
            good, detected = probe(release_id, 'production', desired)
            if not good:
                rollback(journal, route, state, detected, 'production-probe')
                return 6
        state = journal.finish(state, 'COMPLETED')
        event('release', 'completed', started, release_id=release_id,
              target=desired, revision=state['revision'])
        return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('release_id')
    parser.add_argument('desired', choices=('blue', 'green'))
    parser.add_argument('--pause-after-switch', action='store_true')
    parser.add_argument('--parent', type=int)
    args = parser.parse_args()
    if args.parent is not None:
        stop_with_parent(args.parent)
    check(args.release_id and args.release_id != 'bootstrap', 'invalid release ID')
    raise SystemExit(operate(args.release_id, args.desired, args.pause_after_switch))


if __name__ == '__main__':
    main()
