# AWS release guard: the switch that never finished

[Portfolio](https://github.com/wackymartinez07-cmd/cloud-sre-index) · [Runbook](runbook.md) · [Drill](src/drill.py) · [Tests](tests/test_release.py) · [Recorded checks](https://github.com/wackymartinez07-cmd/cloud-sre-index/blob/main/verification.json)

The catalog service is answering on green. The deployment controller has just died. DynamoDB still says `SWITCHING`, and the last verified release was blue. **Would you finish the rollout or roll it back?**

This controller restores blue and checks a routed response before it accepts another release. The test kills the process after the route changes, when the journal alone can no longer tell you where traffic goes.

![A 19-of-20 canary stays on blue. A routed 503 and a controller crash each trigger a verified rollback.](architecture/run.png)

## Run locally

Use Linux x86-64, Python 3.11+, rootless Podman with user namespaces and delegated cgroup v2, and access to public dependencies. You need read access to both repositories, but no cloud account or existing cluster. Start in an empty parent directory:

```sh
git clone https://github.com/wackymartinez07-cmd/cloud-sre-index.git
git clone https://github.com/wackymartinez07-cmd/aws-release-guard.git
cd cloud-sre-index
./lab prepare aws-release-guard
./lab demo aws-release-guard
./lab verify aws-release-guard
```

Already have the [operator](https://github.com/wackymartinez07-cmd/cloud-sre-index#requirements)? Clone only the missing repository alongside it. Run one cluster drill at a time. Each `demo` or `verify` creates a fresh kind cluster, checks network isolation and removes the cluster at the end. The screenshot shows selected events from a local demo.

## Three failures, two rollbacks

| What fails | What the controller can prove | Decision |
|---|---|---|
| The twentieth canary returns 503 | The active record still points to blue | Reject green without switching |
| All canaries pass, but the first routed request returns 503 | The route moved and the new path failed | Restore blue and probe it |
| The controller dies after switching to green | The journal has a previous target but no completed decision | Read both stores, recover blue and finish the journal entry |

A clean promotion needs **20 successful canaries and 20 successful routed probes**. The [controller](src/controller.py) records the release ID, previous target and intended target in a [revision-checked journal](src/journal.py). Replaying a completed release must not change the route or run probes again. A competing release cannot take over a switch in progress.

Look for `canary-rejected`, `post-switch-rolled-back` and `crash-recovered` in the case events. Only the last two increment `release_rollbacks_total`. Verification compares `release_probes_total` with the trace and looks for missing committed decisions. The local `recovery_ms` interval ends at the first verified good routed response.

## Local architecture

Two [HTTP workers](src/worker.py) serve [synthetic catalog responses](fixtures/workload.json). The [router](src/router.py) reads the [Route 53 record](https://github.com/floci-io/floci/blob/2.6.0/docs/services/route53.md) through the emulator API and maps just two known names to loopback ports. [DynamoDB](https://github.com/floci-io/floci/blob/2.6.0/docs/services/dynamodb.md) holds the journal. Crossplane reconciles the workload and its scenario ConfigMap; it does not make release decisions.

![A local router maps the active CNAME to blue or green. A separate journal records the decision.](architecture/local.svg)

[OpenTofu](infra/main.tf) · [Crossplane composition](platform/composition.yaml) · [Diagram source](architecture/local.architecture.json) · [Interactive HTML](architecture/local.html)

## Production design — not deployed

Keep DNS stable and switch the ALB target group instead. Test and production listeners let the controller probe ECS Fargate tasks before cutover. CloudWatch alarms can trigger rollback, at the cost of running both task sets during the bake window. The local router does not exercise resolver caches, ALB draining, a distributed lock or an Availability Zone failure.

<details>
<summary>View the production architecture</summary>

![Route 53 fronts an ALB with separate blue and green ECS target groups in two Availability Zones.](architecture/production.svg)

[Diagram source](architecture/production.architecture.json) · [Interactive HTML](architecture/production.html)

</details>

Open the HTML files from the local checkout. The [runbook](runbook.md) covers escalation, recovery targets and the risks that remain.
