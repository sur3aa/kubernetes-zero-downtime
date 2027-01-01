# Kubernetes without downtime

[![tests](https://github.com/sur3aa/kubernetes-zero-downtime/actions/workflows/tests.yml/badge.svg)](https://github.com/sur3aa/kubernetes-zero-downtime/actions/workflows/tests.yml)

![How many requests fail, with the settings and without them](img/results.png)

A small web shop on Kubernetes, and a test that causes trouble while customers are using it. It counts every request that fails. Then it takes one setting out and causes the same trouble again, to see whether that setting was doing anything.

It runs with every push, on a real four-server cluster that GitHub builds with [kind](https://kind.sigs.k8s.io) and throws away.

## Results

Twelve customers ask for a page over and over, and never retry. These are from [one run](https://github.com/sur3aa/kubernetes-zero-downtime/actions/runs/53115352283), and the counts change a little each time.

| What happens | As set up | With something taken out |
| --- | --- | --- |
| A new version goes out | 0 of 2,830 failed | No readiness probe: **213** of 2,809<br>No pause before stopping: **27** of 2,720 |
| A version that only gives errors goes out | 0 of 4,956 failed | No readiness probe: **285** of 4,944<br>Stop the old, then start the new: **339** of 3,196 |
| One server is taken away | 0 of 2,136 failed | Only one copy: **54** of 2,049 |
| Every server is emptied at once | 0 of 4,018 failed | No disruption budget: **447** of 1,491 |
| One copy gets stuck | 18 of 2,467 failed | No probes: **238** of 950 |

Emptying every server at once isn't made safe: Kubernetes refuses to take the last two copies, and the maintenance has to wait.

The script undoes the broken version as soon as the rollout ends. In real life it would go on failing until somebody noticed.

The settings are in [`deploy/`](deploy), with a comment on each one that matters. The trouble is in [`tests/drill.py`](tests/drill.py).

## What surprised me

**Kubernetes called a broken release a success.** Without a readiness probe, it said `successfully rolled out` for a version that answered every request with an error. It only knew that the program had started. With the probe, the new version never got a customer, the old one kept working, and the rollout was reported as failed.

**A clean shutdown still drops people.** The app finishes what it's doing before it stops, and requests failed anyway. When a copy is told to stop, the other servers need a moment to hear about it, and they keep sending it customers until they do. Five seconds of carrying on as normal fixes that. It's the `preStop` line.

**Nothing makes a stuck copy free.** Kubernetes has to notice first, so a few requests fail whatever you do. Readiness takes the copy away from customers within seconds, and liveness restarts it later. The test allows up to 60 failures there, and none anywhere else.

## Who can talk to what

| Check | Result |
| --- | --- |
| A customer can reach the shop | Yes |
| A pod from another namespace can't | Timed out |
| The shop can't call out to the internet | Timed out |
| A pod that wants to run as root is refused | Refused by Pod Security |
| The app can't write to its disk, not even `/tmp` | Read-only file system |
| Without the network rule, the stranger gets in | It does, so the rule is what stops it |

## Try it

You need Docker, kind, kubectl and Python.

```bash
kind create cluster --config tests/cluster.yaml --wait 120s
docker build -t shop:local app && kind load docker-image shop:local
kubectl apply -f tests/customers.yaml
python tests/drill.py update    # or bad-release, maintenance, hang, locks
```

It deletes and recreates a namespace called `shop`, so don't point it at a cluster you care about. `kind delete cluster` removes everything.

## What this doesn't show

- The four servers are containers on one machine. There are no real network faults, and it hasn't run on EKS, AKS or GKE.
- Servers are emptied politely, the way maintenance does it. A server that loses power is different: Kubernetes takes far longer to notice.
- The shop has no database. Changing a database's layout during an update is a harder problem than this one.
