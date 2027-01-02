# Kubernetes without downtime

[![tests](https://github.com/sur3aa/kubernetes-zero-downtime/actions/workflows/tests.yml/badge.svg)](https://github.com/sur3aa/kubernetes-zero-downtime/actions/workflows/tests.yml)

![How many requests fail, with the settings and without them](img/results.png)

A small web shop on Kubernetes, and a test that causes trouble while customers are using it. It counts every request that fails. Then it takes one setting out and causes the same trouble again, to see whether that setting was doing anything.

It runs with every push, on a real four-server cluster that GitHub builds with [kind](https://kind.sigs.k8s.io) and throws away.

## Results

Twelve customers ask for a page over and over, and never retry. These are from [one run](https://github.com/sur3aa/kubernetes-zero-downtime/actions/runs/53236952763), and the counts change a little each time.

| What happens | As set up | With something taken out |
| --- | --- | --- |
| A new version goes out | 0 of 2,844 failed | No readiness probe: **225** of 2,837<br>No pause before stopping: **43** of 2,672 |
| A version that only gives errors goes out | 0 of 4,956 failed | No readiness probe: **273** of 4,968<br>Stop the old, then start the new: **328** of 3,194 |
| One server is taken away | 0 of 2,136 failed | Only one copy: **49** of 2,089 |
| Every server is emptied at once | 0 of 4,032 failed | No disruption budget: **440** of 1,484 |
| One copy gets stuck | 16 of 2,492 failed | No probes: **236** of 954 |
| One server loses power | 321 of 4,432 failed | Every copy on that server: **537** of 2,597 |

Emptying every server at once isn't made safe: Kubernetes refuses to take the last two copies, and the maintenance has to wait.

A power cut can't be free, because the dead server doesn't say goodbye. Kubernetes took 40 to 50 seconds to notice, and a third of the customers were sent to a dead copy until then. Three working copies were back after 83 seconds. With the usual settings Kubernetes waits five minutes before it replaces them.

Two more checks don't involve customers:

| Check | As set up | With the setting taken out |
| --- | --- | --- |
| Where the three copies are after each of 8 updates | Three servers, every time | Two servers, after 4 of the 8 |
| Emptying a server while every copy is broken | Works | Refused until somebody fixes the shop |

The script undoes the broken version as soon as the rollout ends. In real life it would go on failing until somebody noticed.

The settings are in [`deploy/`](deploy), with a comment on each one that matters. The trouble is in [`tests/drill.py`](tests/drill.py).

## What surprised me

**Kubernetes called a broken release a success.** Without a readiness probe, it said `successfully rolled out` for a version that answered every request with an error. It only knew that the program had started. With the probe, the new version never got a customer, the old one kept working, and the rollout was reported as failed.

**A clean shutdown still drops people.** The app finishes what it's doing before it stops, and requests failed anyway. When a copy is told to stop, the other servers need a moment to hear about it, and they keep sending it customers until they do. Five seconds of carrying on as normal fixes that. It's the `preStop` line.

**Nothing makes a stuck copy free.** Kubernetes has to notice first, so a few requests fail whatever you do. Readiness takes the copy away from customers within seconds, and liveness restarts it later. The test allows up to 60 failures there. Updates and maintenance aren't allowed any.

**An update can undo the spreading.** The copies were told to stay on different servers, and after an update two of them often shared one. Kubernetes was counting the old copies as well, and they were about to leave. `matchLabelKeys` makes it count only the new ones. This was wrong here until v1.1.0.

**Some requests failed long after the dead server was gone.** Linux remembers where it sent a connection, and it kept those notes for two minutes. A customer who happened to reuse the same port was sent to the dead copy again. I recorded the port of each failure in [one run](https://github.com/sur3aa/kubernetes-zero-downtime/actions/runs/53236490561). In its second minute there were 54, and all 54 had an old note pointing to the dead copy. No setting in `deploy/` changes that. These customers never retry. One that did would get a new port.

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
python tests/drill.py update    # or bad-release, maintenance, power-cut, hang, spread, broken, locks
```

It deletes and recreates a namespace called `shop`, so don't point it at a cluster you care about. `kind delete cluster` removes everything.

## What this doesn't show

- The four servers are containers on one machine. There are no real network faults, and it hasn't run on EKS, AKS or GKE.
- The power cut is a killed container. The network between the servers never fails.
- The shop has no database. Changing a database's layout during an update is a harder problem than this one.
