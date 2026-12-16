import argparse
import json

from sandbox import WORK, check
from src.route import Route


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('green-failure', 'clear', 'foreign-target'))
    parser.add_argument('--after', type=int, default=0)
    args = parser.parse_args()
    fault = WORK / 'green-fault.json'
    if args.action == 'green-failure':
        check(args.after >= 0, 'failure count must be nonnegative')
        temporary = fault.with_suffix('.tmp')
        temporary.write_text(json.dumps({'remaining': args.after + 1}))
        temporary.replace(fault)
    elif args.action == 'clear':
        fault.unlink(missing_ok=True)
    else:
        route = Route()
        route.change('UPSERT', {'Name': route.name, 'Type': 'CNAME', 'TTL': 30,
                                'ResourceRecords': [{'Value': 'foreign.' + route.zone}]})


if __name__ == '__main__':
    main()
