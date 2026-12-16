import os

from sandbox import aws, check, output


class Route:
    def __init__(self):
        run = os.environ['LAB_RUN']
        self.zone = output('zone_name').rstrip('.').lower() + '.'
        check(self.zone == f'arg{run}.release.local.', 'foreign hosted zone name')
        self.zone_id = output('zone_id')
        self.name = 'active.' + self.zone
        self.client = aws('route53')
        actual = self.client.get_hosted_zone(Id=self.zone_id)['HostedZone']['Name']
        check(actual.rstrip('.').lower() + '.' == self.zone, 'foreign hosted zone ID')

    def record(self):
        records = self.client.list_resource_record_sets(
            HostedZoneId=self.zone_id, StartRecordName=self.name,
            StartRecordType='CNAME', MaxItems='1')['ResourceRecordSets']
        if not records:
            return None
        record = records[0]
        if record['Name'].rstrip('.').lower() + '.' != self.name or record['Type'] != 'CNAME':
            return None
        return record

    def target(self):
        record = self.record()
        if record is None:
            return None
        check(set(record) <= {'Name', 'Type', 'TTL', 'ResourceRecords'}, 'unsupported route record')
        values = record['ResourceRecords']
        check(len(values) == 1, 'route must have one target')
        target = values[0]['Value'].rstrip('.').lower() + '.'
        for color in ('blue', 'green'):
            if target == color + '.' + self.zone:
                return color
        raise ValueError('route target is not an allowed workload')

    def write(self, color, action='UPSERT'):
        check(color in ('blue', 'green'), 'unsupported route target')
        record = {'Name': self.name, 'Type': 'CNAME', 'TTL': 30,
                  'ResourceRecords': [{'Value': color + '.' + self.zone}]}
        self.change(action, record)
        check(self.target() == color, 'route change was not read back')

    def change(self, action, record):
        self.client.change_resource_record_sets(
            HostedZoneId=self.zone_id,
            ChangeBatch={'Changes': [{'Action': action, 'ResourceRecordSet': record}]})
