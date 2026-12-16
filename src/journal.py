import json
import os
from pathlib import Path
import time

from sandbox import aws, check, event, output

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / 'fixtures/workload.json').read_text())
SERVICE = FIXTURE['service']


class Journal:
    def __init__(self):
        self.table = output('table_name')
        check(self.table == f"arg{os.environ['LAB_RUN']}-journal", 'foreign journal table')
        self.client = aws('dynamodb')

    def read(self):
        item = self.client.get_item(TableName=self.table, Key={'service': {'S': SERVICE}},
                                    ConsistentRead=True).get('Item')
        if item is None:
            return None
        return {'service': item['service']['S'], 'revision': int(item['revision']['N']),
                'release_id': item['release_id']['S'], 'phase': item['phase']['S'],
                'previous': item['previous']['S'], 'intended': item['intended']['S'],
                'history': json.loads(item['history']['S'])}

    def write(self, before, after):
        started = time.monotonic()
        if before is None:
            check(after['revision'] == 0, 'initial revision must be zero')
            condition = 'attribute_not_exists(#key)'
            names = {'#key': 'service'}
            values = {}
        else:
            check(after['revision'] == before['revision'] + 1, 'revision must increase by one')
            condition = '#rev = :rev AND #rid = :rid AND #phase = :phase'
            names = {'#rev': 'revision', '#rid': 'release_id', '#phase': 'phase'}
            values = {':rev': {'N': str(before['revision'])},
                      ':rid': {'S': before['release_id']}, ':phase': {'S': before['phase']}}
        item = {key: {'S': after[key]} for key in ('service', 'release_id', 'phase', 'previous', 'intended')}
        item['revision'] = {'N': str(after['revision'])}
        item['history'] = {'S': json.dumps(after['history'], sort_keys=True, separators=(',', ':'))}
        options = {'ExpressionAttributeValues': values} if values else {}
        self.client.put_item(TableName=self.table, Item=item, ConditionExpression=condition,
                             ExpressionAttributeNames=names, **options)
        check(self.read() == after, 'journal write was not read back')
        event('journal', after['phase'], started, release_id=after['release_id'], revision=after['revision'])
        return after

    def initial(self, color):
        state = {'service': SERVICE, 'revision': 0, 'release_id': 'bootstrap', 'phase': 'READY',
                 'previous': color, 'intended': color, 'history': {}}
        return self.write(None, state)

    def transition(self, state, **changes):
        next_state = {**state, **changes, 'revision': state['revision'] + 1}
        return self.write(state, next_state)

    def finish(self, state, outcome):
        history = dict(state['history'])
        history[state['release_id']] = {'target': state['intended'], 'outcome': outcome,
                                        'revision': state['revision'] + 1}
        return self.transition(state, phase=outcome, history=history)
