import json
import shlex
import os
import time

members = [node1, node2, node3]
ims.wait_for_unit("multi-user.target")
assert ims.succeed("sha256sum $(command -v ikun)").split()[0] == artifact_hashes["ikun"]
print("VERIFIED rebuilt iKUN client", flush=True)
fault_target=members[int(os.environ["KUN_LAB_FAULT_NODE"])-1]
healthy=[n for n in members if n is not fault_target]
for n in members + [ims]:
    n.wait_for_unit("multi-user.target")
    n.succeed("ip -4 addr show dev eth1")
    if n is not ims:
        for name, unit, sha in [
            ("surreal", "lab-surreal", artifact_hashes["surreal-tikv"]),
            ("kun", "lab-kun", artifact_hashes["kun"])
        ]:
            cmd = "systemctl show -p ExecStart --value "+unit
            path=n.succeed(cmd).split("path=",1)[1].split()[0].rstrip(";")
            assert path.startswith("/nix/store/") and path.endswith("/bin/"+name),path
            assert n.succeed("sha256sum "+shlex.quote(path)).split()[0]==sha
        print("VERIFIED both binaries from newly signed local closure",n.hostname,flush=True)

def parallel_start(service, nodes):
    for n in nodes:
        n.succeed(f"systemctl start --no-block {service}")

for n in members:
    n.succeed("systemctl show --value -p Environment lab-surreal | grep -qw SURREAL_NODE_MEMBERSHIP_REFRESH_INTERVAL=1s")
    for service in ("lab-surreal","lab-kun"):
        assert n.succeed("systemctl show -p RestartUSec --value "+service).strip()=="5s"
        assert n.succeed("systemctl show -p StartLimitBurst --value "+service).strip()=="10"
    cmd=n.succeed("systemctl cat lab-vip | sed -n 's/^ExecStart=//p'").strip()
    cfg=cmd.split("--use-file=",1)[1]
    n.succeed("grep -qw nopreempt "+shlex.quote(cfg))
print("PASS: membership, restart pacing and VRRP policies loaded from installed closure",flush=True)
parallel_start("lab-pd", members)
node1.wait_until_succeeds("pd-ctl -u http://192.168.90.1:2379 member | jq -e '.members | length == 3'", timeout=70)
saved_dropins={n.index:{} for n in members}
saved_vrrp={}
parallel_start("lab-tikv", members)
node1.wait_until_succeeds("pd-ctl -u http://192.168.90.1:2379 region | jq -e '.regions | length > 0 and all(.[]; [.peers[] | select((.role_name // \"Voter\") == \"Voter\") | .store_id] | unique | length == 3)'", timeout=120)
print("PASS: all extant Regions had three distinct voting peers")

parallel_start("lab-surreal", members)
for n in members:
    n.wait_until_succeeds("surreal is-ready --endpoint http://127.0.0.1:8000", timeout=75)
node1.succeed("surreal import --endpoint http://127.0.0.1:8000 --namespace kun --database cluster_lab /etc/kun-lab/extension.surql")
parallel_start("lab-kun", members)
for n in members:
    n.wait_until_succeeds("test \"$(curl -fsS -m 3 http://127.0.0.1:10584/health/ready)\" = ready", timeout=90)
fault_target.succeed("systemctl start --no-block lab-vip")
fault_target.wait_until_succeeds("ip -4 addr show dev eth1 | grep -q '192.168.90.100/'",30)
parallel_start("lab-vip",healthy)
vip = "http://192.168.90.100:10584"
def wait_vip():
    ims.wait_until_succeeds(f"test \"$(curl -fsS -m 3 {vip}/health/ready)\" = ready", timeout=50)
wait_vip()

def reject_physical(node):
    cmd=f"curl -sS --connect-timeout 2 -m 3 http://{node.ip}:10584/health/live"
    ret,out=ims.execute(cmd,8)
    assert ret==7,(node.hostname,ret,out)
    print("PASS: physical KUN ingress rejected",node.hostname,flush=True)

for n in members:
    n.wait_for_unit("nftables.service")
    reject_physical(n)

def owner():
    owners = [n for n in members if n.execute("ip -4 addr show dev eth1 | grep -q '192.168.90.100/'")[0] == 0]
    assert len(owners) == 1, owners
    return owners[0]

def ikun(*args):
    return "timeout 30s ikun " + shlex.join(args)

ims.succeed(ikun("fabricate", "--directory", "/tmp/lab-curves", "--n-battery", "6"))
def battery(i, predict=False):
    b = {"barcode": "proof-predict" if predict else f"proof-ref-{i}",
         "formation_path": f"/tmp/lab-curves/formation_{i}.csv"}
    if not predict:
        b["grading_path"] = f"/tmp/lab-curves/grading_{i}.csv"
    return ["--battery", json.dumps(b)]

def predict():
    result = ims.succeed(ikun("predict", vip, "cluster-proof", "42.5", *battery(5, True)))
    rows = json.loads(result)
    if isinstance(rows, dict):
        rows = [rows]
    assert len(rows) == 1 and rows[0]["barcode"] == "proof-predict" and isinstance(rows[0]["capacity"], (int, float)) and rows[0]["ng_type"] is None, rows
    return rows[0]["capacity"]

def vectors(node, count):
    sql = "RETURN { LET $rows = (SELECT raw_features, embeddings FROM `store-cluster-proof`); LET $f = (SELECT VALUE { median: median, iqr: iqr } FROM ONLY scaling_factors:['cluster-proof']); RETURN array::len($rows) = " + str(count) + " AND $rows.embeddings = ext::ost::compute_embeddings($rows.raw_features, $f); };"
    q = "printf '%s\\n' " + shlex.quote(sql) + ' | curl -fsS -m 8 -H "Surreal-NS: kun" -H "Surreal-DB: cluster_lab" -H "Accept: application/json" --data-binary @- http://127.0.0.1:8000/sql | jq -ec \'if length == 1 and .[0].status == "OK" then [.[0].result] else error(tostring) end\''
    node.wait_until_succeeds("test \"$(" + q + ")\" = '[true]'", timeout=75)

before_node = owner()
ims.succeed(ikun("store", vip, "cluster-proof", *(part for i in range(4) for part in battery(i))))
vectors(before_node, 4)
before_capacity = predict()
assert before_node is fault_target
pd="http://"+healthy[0].ip+":2379"
leader="pd"+str(fault_target.index)
control=healthy[0]
pdcheck="curl -fsS -m 4 "+pd+"/pd/api/v1/leader | jq -er .name"
if control.succeed(pdcheck).strip()!=leader:
    control.succeed("pd-ctl -u "+pd+" member leader transfer "+leader)
assert control.wait_until_succeeds("test \"$("+pdcheck+")\" = "+leader,30)
# Node 1 is the combined-loss case. Other node runs keep their natural placement.
if fault_target is node1:
    def pd_json(endpoint):
        return json.loads(control.succeed("curl -fsS -m 4 " + shlex.quote(pd + "/pd/api/v1/" + endpoint)))

    addresses = {f"{n.ip}:20160" for n in members}
    stores = {row["store"]["address"]: int(row["store"]["id"]) for row in pd_json("stores")["stores"]}
    assert set(stores) == addresses, stores
    target_store = stores[f"{node1.ip}:20160"]

    def region_leaders():
        rows = pd_json("regions")["regions"]
        assert rows, "refusing to cut without any TiKV regions"
        for r in rows:
            assert {int(peer["store_id"]) for peer in r["peers"] if peer.get("role_name", "Voter") == "Voter"} == set(stores.values()), r["id"]
        return {int(r["id"]): int(r.get("leader", {}).get("store_id", 0)) for r in rows}

    for region, current in region_leaders().items():
        if current != target_store:
            control.succeed(f"pd-ctl -u {shlex.quote(pd)} operator add transfer-leader {region} {target_store}")
    deadline = time.monotonic() + 70
    stable_since = None
    while True:
        placements = region_leaders()
        pending = pd_json("operators")
        assert pending is None or isinstance(pending, list), pending
        now = time.monotonic()
        if not pending and all(store == target_store for store in placements.values()):
            stable_since = stable_since if stable_since is not None else now
            if now - stable_since >= 5:
                break
        else:
            stable_since = None
        if now >= deadline:
            raise RuntimeError(f"refusing to cut: TiKV regions not settled on node 1: {placements}, pending={pending}")
        time.sleep(0.6)
    assert control.succeed(pdcheck).strip() == leader and owner() is fault_target
    placements = region_leaders()
    assert all(store == target_store for store in placements.values()) and not pd_json("operators"), placements
    print("PRE_CUT_TIKV_LEADERS", target_store, placements, flush=True)

print("PASS: fault target holds both VIP and PD leadership",fault_target.hostname,flush=True)
cut_wall = time.time()
print("CUT_WALL",cut_wall,flush=True)
before_node.crash()
cut=time.monotonic()
print("CUT_PROCESS_EXIT_WALL",time.time(),flush=True)
time.sleep(max(0,35-(time.monotonic()-cut)))
early="early-after-cut"
print("EARLY STORE SEND",round(time.monotonic()-cut,2),flush=True)
ret,out=ims.execute(shlex.join(["timeout","22s","ikun","store",vip,early,*(part for i in range(4) for part in battery(i))])+" 2>&1",27)
print("EARLY STORE RESULT",round(time.monotonic()-cut,2),ret,out[-600:],flush=True)
early_ok = False
if ret == 0:
    ret,out=ims.execute(ikun("predict",vip,early,"42.5",*battery(5,True)),20)
    j=json.loads(out) if ret==0 else None
    if isinstance(j,dict):j=[j]
    print("EARLY IMMEDIATE PREDICT",round(time.monotonic()-cut,2),ret,j,flush=True)
    early_ok = ret==0 and len(j)==1 and j[0]["capacity"]==before_capacity and j[0]["ng_type"] is None
print("FIXED_EARLY_PROBE", "PASS" if early_ok else "FAIL", flush=True)
if not early_ok:
    print("Fixed early probe missed; continuing the independent functional checks without replaying that batch",flush=True)

wait_vip()
survivors = [n for n in members if n is not before_node]
new_primary = next(n for n in survivors if n.execute("ip -4 addr show dev eth1 | grep -q '192.168.90.100/'")[0] == 0)
assert predict() == before_capacity
ims.succeed(ikun("store", vip, "cluster-proof", *battery(4)))
vectors(new_primary, 5)
for n in survivors:
    vectors(n,5)
predict()
print("PASS: active VM crashed; same VIP served old Predict, new Store, real OST derivation, and subsequent Predict")

# Obtain timing evidence from existing journals, after the fixed early request.
for n in survivors:
    journal = f"journalctl -b --since @{int(cut_wall)-5} --no-pager -o short-unix -u lab-pd -u lab-tikv -u lab-surreal -u lab-kun -u lab-vip"
    status, output = n.execute(journal, timeout=20)
    (run / f"{n.hostname}-failover.journal.txt").write_text(output)
    print("FAILOVER_JOURNAL", n.hostname, status, len(output), flush=True)


# A new query process on a survivor, not just warm reconnect after the fault.
cold = next(n for n in survivors if n is not new_primary)
print("COLD STOP settings", cold.succeed("systemctl show -p TimeoutStopUSec -p MainPID lab-surreal").strip().replace("\n"," "),flush=True)
cold.succeed("systemctl stop --no-block lab-surreal")
cold.wait_until_succeeds("test $(systemctl show --value -p MainPID lab-surreal) = 0 && systemctl show --value -p ActiveState lab-surreal | grep -Ex 'inactive|failed'",120)
stop_result=cold.succeed("systemctl show --value -p Result lab-surreal").strip()
print("COLD STOP result",stop_result,flush=True)
assert stop_result == "success",stop_result
cold.succeed("systemctl start --no-block lab-surreal")
cold.wait_until_succeeds("surreal is-ready --endpoint http://127.0.0.1:8000", timeout=75)
vectors(cold, 5)
ims.succeed(ikun("remove", vip, "cluster-proof"))
status, result = ims.execute(ikun("remove", vip, "cluster-proof") + " 2>&1")
assert status != 0 and "batch_not_found" in result, result
print("PASS: surviving node cold started on local PD; same VIP preserved Remove semantics")

cold.crash()
ims.wait_until_fails(f"curl -fsS -m 2 {vip}/health/ready", timeout=70)
new_primary.wait_until_succeeds("! ip -4 addr show dev eth1 | grep -q 192.168.90.100/", 20)
print("PASS: surviving node had withdrawn the business VIP before new minority Store",flush=True)
reject_physical(new_primary)
status, response = ims.execute(ikun("store", vip, "minority-proof", *(part for i in range(4) for part in battery(i))) + " 2>&1")
assert status != 0, response
print("PASS: lost majority withdrew readiness and did not acknowledge Store")
