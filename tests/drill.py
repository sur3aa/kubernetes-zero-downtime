"""Causes trouble on a real cluster while customers are using the shop, and counts who was let down.

    python tests/drill.py update     one of: update, bad-release, maintenance, power-cut, hang, spread, broken, locks

Each kind of trouble runs with the settings in deploy/, then again with one setting taken out.
It fails if a customer is dropped with the settings, and also if none is dropped without them:
then the setting isn't doing what this project says it does.
"""
import json
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).parent.parent
URL = "http://shop.shop.svc.cluster.local/"


def kubectl(*args, give=None, check=True, timeout=120):
    done = subprocess.run(["kubectl", *args], input=give, text=True, capture_output=True, timeout=timeout)
    if check and done.returncode:
        raise SystemExit(f"kubectl {' '.join(args)}\n{done.stdout}{done.stderr}")
    return done


def container(things):
    return things["Deployment"]["spec"]["template"]["spec"]["containers"][0]


# ---- settings to take out, one at a time
def no_readiness(t): del container(t)["readinessProbe"]
def no_pause(t): del container(t)["lifecycle"]
def no_liveness(t): del container(t)["livenessProbe"]
def no_probes(t): no_readiness(t), no_liveness(t)
def stop_then_start(t): t["Deployment"]["spec"]["strategy"] = {"type": "Recreate"}
def no_budget(t): del t["PodDisruptionBudget"]


def spread_with_old_copies(t):
    del t["Deployment"]["spec"]["template"]["spec"]["topologySpreadConstraints"][0]["matchLabelKeys"]


def same_server(t):
    """Close the other servers while the copies are being placed. The power cut opens them again."""
    for server in workers()[1:]:
        kubectl("cordon", server)


def wait_five_minutes(t): del t["Deployment"]["spec"]["template"]["spec"]["tolerations"]
def protect_broken_copies(t): del t["PodDisruptionBudget"]["spec"]["unhealthyPodEvictionPolicy"]


def one_copy(t):
    t["Deployment"]["spec"]["replicas"] = 1
    del t["PodDisruptionBudget"]


def install(change=None):
    """A fresh shop with the settings in deploy/, minus whatever `change` takes out."""
    kubectl("delete", "namespace", "shop", "--ignore-not-found", "--wait")
    things, text = {}, kubectl("create", "--dry-run=client", "-o", "json", "-k", str(ROOT / "deploy")).stdout.strip()
    while text:  # kubectl prints one JSON object after another
        thing, end = json.JSONDecoder().raw_decode(text)
        things[thing["kind"]], text = thing, text[end:].strip()
    if change:
        change(things)
    for kind in ("Namespace", "Deployment", "Service", "PodDisruptionBudget", "NetworkPolicy"):
        if kind in things:
            kubectl("apply", "-f", "-", give=json.dumps(things[kind]))
    kubectl("-n", "shop", "rollout", "status", "deployment/shop", "--timeout=90s")
    time.sleep(7)  # without a readiness probe, "ready" comes before the app has warmed up
    return things


def workers():
    return kubectl("get", "nodes", "-l", "!node-role.kubernetes.io/control-plane", "-o", "name").stdout.replace("node/", "").split()


def shop_pods():
    return json.loads(kubectl("-n", "shop", "get", "pods", "-l", "app=shop", "-o", "json").stdout)["items"]


# ---- the trouble
def update():
    kubectl("-n", "shop", "set", "env", "deployment/shop", "VERSION=2")
    kubectl("-n", "shop", "rollout", "status", "deployment/shop", "--timeout=90s")


def bad_release():
    kubectl("-n", "shop", "set", "env", "deployment/shop", "VERSION=2", "FAULT=errors")
    went = kubectl("-n", "shop", "rollout", "status", "deployment/shop", "--timeout=60s", check=False)
    print("    Kubernetes said:", (went.stderr or went.stdout).strip().splitlines()[-1])
    kubectl("-n", "shop", "rollout", "undo", "deployment/shop")
    # "rollout status" can repeat the failure we just undid, so look at the copies themselves.
    for _ in range(90):
        shop = json.loads(kubectl("-n", "shop", "get", "deployment", "shop", "-o", "json").stdout)
        now, wanted = shop["status"], shop["spec"]["replicas"]
        if now.get("observedGeneration") == shop["metadata"]["generation"] and now.get("updatedReplicas") == now.get("availableReplicas") == now.get("replicas") == wanted:
            return
        time.sleep(1)
    raise SystemExit("The old version didn't come back.")


def one_server():
    where = shop_pods()[0]["spec"]["nodeName"]
    kubectl("drain", where, "--ignore-daemonsets", "--delete-emptydir-data", "--timeout=60s")
    kubectl("-n", "shop", "rollout", "status", "deployment/shop", "--timeout=90s")


def every_server():
    done = kubectl("drain", *workers(), "--ignore-daemonsets", "--delete-emptydir-data", "--timeout=25s", check=False)
    refused = [line for line in done.stderr.splitlines() if "disruption budget" in line]
    print("    Kubernetes said:", refused[0].split("): ")[-1].split("retry after 5s: ")[-1].strip() if refused else "all three servers emptied")
    time.sleep(5)


def power_cut():
    """No goodbye: the server is there, and then it isn't. In kind, a server is a Docker container.

    Returns how long it took to have three working copies again, or None."""
    dead, back = shop_pods()[0]["spec"]["nodeName"], None
    for server in workers():
        kubectl("uncordon", server)
    subprocess.run(["docker", "kill", dead], check=True, capture_output=True)
    began = time.monotonic()
    while time.monotonic() - began < 110:
        working = [p for p in shop_pods() if p["spec"].get("nodeName") != dead and "deletionTimestamp" not in p["metadata"]
                   and any(c["type"] == "Ready" and c["status"] == "True" for c in p["status"].get("conditions", []))]
        if back is None and len(working) >= 3:
            back = round(time.monotonic() - began)
        time.sleep(1)
    print("    Three working copies again after", f"{back} s" if back else "more than 110 s")
    return back


def hang():
    address = shop_pods()[0]["status"]["podIP"]
    kubectl("-n", "customers", "exec", "customers", "--", "python", "-c",
            f"import urllib.request as u; u.urlopen('http://{address}:8080/hang', timeout=5)")
    time.sleep(40)


NOTHING = 0
def survived(seen): return seen["failed"] < seen["asked"] * 0.15 and seen["returned"] is not None
# name: (trouble, seconds of customers, most failures allowed with the settings, or a rule, {what is taken out: how})
DRILLS = {
    "update": [(update, "A new version", 60, NOTHING, {"no readiness probe": no_readiness, "no pause before stopping": no_pause})],
    "bad-release": [(bad_release, "A release that only gives errors", 105, NOTHING, {"no readiness probe": no_readiness, "stop the old, then start the new": stop_then_start})],
    "maintenance": [(one_server, "One server taken away", 45, NOTHING, {"only one copy": one_copy}),
                    (every_server, "Every server taken away at once", 85, NOTHING, {"no disruption budget": no_budget})],
    # Nobody can be told about a power cut, so the requests sent to that copy fail until Kubernetes notices.
    "power-cut": [(power_cut, "One server loses power", 130, survived, {"every copy on that server": same_server, "the usual five-minute wait": wait_five_minutes})],
    # A stuck copy can't be noticed instantly, so this one has a limit instead of zero.
    "hang": [(hang, "One copy gets stuck", 55, 60, {"no probes": no_probes})],
}


def measure(trouble, seconds):
    """Customers arrive, five seconds later the trouble starts, and they stay until after it ends."""
    customers = subprocess.Popen(["kubectl", "-n", "customers", "exec", "customers", "--", "python", "/app/customers.py", URL, str(seconds), "12"],
                                 stdout=subprocess.PIPE, text=True)
    time.sleep(5)
    began = time.monotonic()
    returned = trouble()
    took = time.monotonic() - began
    seen = {**json.loads(customers.communicate(timeout=seconds + 60)[0]), "returned": returned}
    if took + 5 > seconds:
        raise SystemExit(f"The customers left after {seconds} s but the trouble took {took:.0f} s, so this proves nothing.")
    for server in workers():
        subprocess.run(["docker", "start", server], check=True, capture_output=True)  # does nothing if it's running
        kubectl("uncordon", server)
    kubectl("wait", "--for=condition=Ready", "node", "--all", "--timeout=90s")
    return seen


def allowed(seen, limit):
    return limit(seen) if callable(limit) else seen["failed"] <= limit


def describe(seen):
    why = ", ".join(f"{n} {reason}" for reason, n in seen["why"].items()) or "nobody was dropped"
    return f"{seen['failed']} of {seen['asked']} failed ({why})" + (f", from {seen['first']} s to {seen['last']} s" if seen["failed"] else "")


def why(done):
    """The error itself, without kubectl's own last line."""
    lines = [line for line in done.stderr.strip().splitlines() if "command terminated" not in line]
    return lines[-1] if lines else done.stdout.strip()


def locks():
    """The rules about who may talk to the shop, and what may run beside it."""
    install()
    ask = ["python", "-c", f"import urllib.request as u; print(u.urlopen('{URL}', timeout=4).status)"]
    friend = kubectl("-n", "customers", "exec", "customers", "--", *ask, check=False)
    stranger = kubectl("-n", "strangers", "exec", "stranger", "--", *ask, check=False)
    call_out = kubectl("-n", "shop", "exec", "deployment/shop", "--", "python", "-c",
                       "import socket; socket.create_connection(('1.1.1.1', 443), 4); print('connected')", check=False)
    root = kubectl("-n", "shop", "run", "root", "--image=shop:local", "--overrides",
                   json.dumps({"spec": {"containers": [{"name": "root", "image": "shop:local", "securityContext": {"runAsUser": 0}}]}}), check=False)
    write = kubectl("-n", "shop", "exec", "deployment/shop", "--", "python", "-c", "open('/tmp/x', 'w')", check=False)
    kubectl("-n", "shop", "delete", "networkpolicy", "shop")
    time.sleep(5)
    without = kubectl("-n", "strangers", "exec", "stranger", "--", *ask, check=False)
    return [
        ("A customer can reach the shop", friend.stdout.strip() == "200", friend.stdout.strip()),
        ("A pod from elsewhere can't", "200" not in stranger.stdout and "timed out" in stranger.stderr, why(stranger)),
        ("The shop can't call out to the internet", "connected" not in call_out.stdout and "timed out" in call_out.stderr.lower(), why(call_out)),
        ("A pod that wants to be root is refused", root.returncode != 0 and "violates PodSecurity" in root.stderr, root.stderr.strip()[:110]),
        ("The app can't write to its disk, not even /tmp", "Read-only file system" in write.stderr, why(write)),
        ("Without the network rule, the stranger gets in", without.stdout.strip() == "200", without.stdout.strip()),
    ]


def spread():
    """Losing one server must never mean losing two copies, so look where they are after each update."""
    found = []
    for change in (None, spread_with_old_copies):
        install(change)
        servers = []
        for version in range(2, 10):
            kubectl("-n", "shop", "set", "env", "deployment/shop", f"VERSION={version}")
            kubectl("-n", "shop", "rollout", "status", "deployment/shop", "--timeout=90s")
            servers.append(len({p["spec"]["nodeName"] for p in shop_pods() if "deletionTimestamp" not in p["metadata"]}))
        found.append(servers)
    good, old = found
    return [
        ("After each of 8 updates, the 3 copies are on 3 servers", set(good) == {3}, f"servers used: {good}"),
        ("Counting old copies as well, two end up together", min(old) < 3, f"servers used: {old}"),
    ]


def broken():
    """Every copy is broken, and a server needs maintenance. Nobody is being served, so nothing is lost by moving one."""
    found = []
    for change in (None, protect_broken_copies):
        install(change)
        kubectl("-n", "shop", "patch", "deployment", "shop", "-p", '{"spec": {"strategy": {"type": "Recreate", "rollingUpdate": null}}}')
        kubectl("-n", "shop", "set", "env", "deployment/shop", "FAULT=errors")
        for _ in range(60):
            pods = shop_pods()
            if len(pods) == 3 and all(p["status"]["phase"] == "Running" and {"name": "FAULT", "value": "errors"} in p["spec"]["containers"][0]["env"] for p in pods):
                break
            time.sleep(1)
        else:
            raise SystemExit("The broken copies never started, so this proves nothing.")
        where = pods[0]["spec"]["nodeName"]
        done = kubectl("drain", where, "--ignore-daemonsets", "--delete-emptydir-data", "--timeout=40s", check=False)
        kubectl("uncordon", where)
        found.append(done)
    good, old = found
    return [
        ("With every copy broken, a server can still be emptied", good.returncode == 0, good.stdout.strip().splitlines()[-1]),
        ("Protecting broken copies too, it can't", old.returncode != 0 and "disruption budget" in old.stderr, why(old)[:160]),
    ]


CHECKS = {"locks": locks, "spread": spread, "broken": broken}


def main(name):
    rows, ok = [], True
    if name in CHECKS:
        for what, passed, detail in CHECKS[name]():
            ok &= passed
            print("pass" if passed else "FAIL", "|", what, "|", detail, flush=True)
            rows.append({"what": what, "passed": passed})
    else:
        for trouble, title, seconds, limit, changes in DRILLS[name]:
            for label, change in [("as in deploy/", None), *changes.items()]:
                print(f"{title}, {label}", flush=True)
                install(change)
                seen = measure(trouble, seconds)
                passed = allowed(seen, limit) == (change is None)
                ok &= passed
                print("   ", "pass" if passed else "FAIL", "|", describe(seen), flush=True)
                rows.append({"trouble": title, "settings": label, "passed": passed, **seen})
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / f"{name}.json").write_text(json.dumps(rows, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
