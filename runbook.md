# Release guard runbook

## Detect

A rise in `release_rollbacks_total` means a switched release failed a routed probe or an interrupted switch was recovered. `release_probes_total` counts baseline, canary, production-path and recovery probes; it is not an error counter. Read the structured `probe`, `journal`, `rollback` and `case` events to distinguish a 19/20 canary rejection from a post-switch 503 or restart. The route and journal are the source of truth, not the counter alone.

## Triage

1. Read the active CNAME from the owned Route 53 zone. It must be the blue or green name in that zone. A foreign or missing target is not a usable route.
2. Read the service's DynamoDB journal consistently. Compare `phase`, `revision`, `release_id`, `previous` and `intended` with the route. `SWITCHING` means the last decision has not been finalized. A changed revision means a stale controller must not write.
3. Inspect the probe events for the release ID. A canary needs 20 successes before switching. A production-path failure requires rollback; an ordinary completed release has 20 successful routed probes. Do not put release IDs into metric labels.

## Mitigate and verify

The local controller serializes one release at a time. On restart it reads the journal and route, restores `previous` for an interrupted switch, and requires a successful routed response before marking that release rolled back. A bad canary is rejected without switching. Do not force a new switch around a failed recovery; investigate the previous workload first.

Verify the active CNAME and a successful response from its expected workload, then re-read the journal and its release history. Confirm a replay did not change the revision or target. Compare `release_probes_total` with the probe events and `release_rollbacks_total` with verified rollback events and durable rollback outcomes. `recovery_ms` is the local interval from detection to the first verified good response; `lost_committed` counts observed completed decisions missing from the journal. Neither is a production SLO result.

If the previous workload is also unhealthy, the route or journal cannot be read, or the record and durable decision disagree outside an interrupted switch, stop new releases and escalate to the service owner. Preserve the event sequence and journal revision without copying credentials or private state into a public report.

## Production design — not deployed

Route 53 directs clients to an ALB. Its production and test listeners send traffic to separate blue and green target groups, each backed by ECS Fargate tasks in private subnets in two Availability Zones. Use TLS at the ingress and authenticated, least-privilege service identities. Separate the task role from the deployment role; neither should have broader permissions than its job requires. Enable DynamoDB point-in-time recovery for the release journal and test restoration.

The deployment controller owns the ALB traffic switch and uses CloudWatch alarms plus test and production checks to stop or roll back a release. DNS remains the stable entry point: reading DNS for every request would not model resolver caches, and TTL-based cutovers cannot provide the same controlled traffic switch. Keep both task sets running during the bake window, which can require roughly double application capacity and additional cost. Alert on failed releases, rollback failures and journal/controller health; route alerts to an on-call operator.

Design objectives, not measured local results: **99.9% monthly good responses**, **five-minute rollback RTO**, and **no lost committed release decisions**. Use a distributed, fenced single-flight mechanism and a durable decision/outbox strategy in production; the local file lock and bounded single-item history are only suitable for this disposable exercise. A real deployment must also test cross-AZ failure, alarm quality, target draining, task capacity and restoration from the journal. Those risks are not exercised by the emulator.
