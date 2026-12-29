#!/usr/bin/env python3
"""Exercise real servers, persistence and recovery on disposable runners."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mcctl

def set_values(name, **kwargs):
    path = mcctl.instance(name) / ".env"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(f"{line.split('=',1)[0]}={kwargs[line.split('=',1)[0]]}"
                              if line.split('=',1)[0] in kwargs else line for line in lines)+"\n")

def call(name, *args, capture=False):
    return mcctl.compose(name, list(args), capture=capture)

def rcon(name, *args, capture=False):
    result = call(name, "exec", "-T", "mc", "rcon-cli", *args, capture=capture)
    return result.stdout if capture else None

def assert_score(name, expected):
    value = rcon(name, "scoreboard", "players", "get", "Fixture", "recovery", capture=True)
    print("Game-state check:", value.strip())
    if not re.search(rf"\b{expected}\b", value):
        raise RuntimeError(f"Expected scoreboard value {expected}.")

def inventory(name, service):
    cid = call(name, "ps", "-q", service, capture=True).stdout.strip()
    if not cid or "\n" in cid:
        raise RuntimeError(f"Expected one container for {service}.")
    info = json.loads(subprocess.check_output(["docker", "inspect", cid], text=True))[0]
    return cid, info

def security_checks(name, expected_port):
    mc_id, mc = inventory(name, "mc")
    _, backup = inventory(name, "backups")
    ports = mc["NetworkSettings"]["Ports"]
    assert ports["25565/tcp"] == [{"HostIp":"127.0.0.1","HostPort":str(expected_port)}], "Wrong game port binding"
    assert not ports.get("25575/tcp"), "RCON published to host"
    assert not any(backup["NetworkSettings"]["Ports"].values()), "Backup service published a host port"
    assert any(m["Destination"] == "/data" and not m["RW"] for m in backup["Mounts"]), "Backup data mount not read-only"
    assert any(m["Destination"] == "/data" and m["RW"] for m in mc["Mounts"]), "Game data not writable"
    assert not any(m["Destination"] == "/var/run/docker.sock" for m in mc["Mounts"] + backup["Mounts"])
    properties = dict(line.split("=", 1) for line in
                      (mcctl.instance(name)/"data/server.properties").read_text().splitlines()
                      if "=" in line and not line.startswith("#"))
    assert properties["online-mode"] == "true", "Online authentication disabled"
    assert properties["white-list"] == "true", "Whitelist disabled"
    assert properties["enable-rcon"] == "true", "RCON required for backups"
    assert "rcon.password" in properties and properties["rcon.password"], "Missing RCON password"
    expected_secret = (mcctl.instance(name)/"secrets/rcon").read_text().strip()
    assert properties["rcon.password"] == expected_secret, "Wrong RCON secret"
    print("PASS: loopback game binding, private RCON, authenticated whitelist and read-only backup mount")
    return mc_id

def backup_files(name):
    return sorted(p for p in (mcctl.instance(name)/"backups").iterdir()
                  if p.is_file() and p.name.endswith((".tgz", ".tar.gz")))

def wait_scheduled(name, after):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        for path in backup_files(name):
            try:
                st = path.stat()
                if st.st_mtime < after or time.time()-st.st_mtime < 2:
                    continue
                with tarfile.open(path, "r:gz") as t:
                    if not any(n.lstrip("./") == "world/data/scoreboard.dat" for n in t.getnames()):
                        continue
                return path
            except (OSError, EOFError, tarfile.TarError):
                pass
        time.sleep(2)
    raise RuntimeError("Scheduled backup did not produce a readable world archive.")

def refusal_without_eula(name):
    result = subprocess.run([sys.executable,str(mcctl.ROOT/"scripts/mcctl.py"),name,"up"],
                            cwd=mcctl.ROOT, capture_output=True, text=True)
    assert result.returncode != 0 and "EULA" in result.stderr, "EULA gate did not refuse startup"
    print("PASS: refusing startup without EULA acceptance")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("vanilla","forge"), required=True)
    parser.add_argument("--accept-eula", action="store_true", required=True)
    args = parser.parse_args()
    name = "ci-"+args.mode
    restored = "ci-restored-"+args.mode
    created = []
    try:
        mcctl.init(name,args.mode); created.append(name)
        refusal_without_eula(name)
        fixture = {"EULA":"TRUE","PORT":"25570","JAVA_MEMORY":"2G","CONTAINER_MEMORY":"4g",
                   "VIEW_DISTANCE":"3","SIMULATION_DISTANCE":"3","BACKUP_INTERVAL":"15s","RETENTION_DAYS":"1"}
        set_values(name,**fixture)
        call(name,"config","--quiet")
        call(name,"up","-d","--wait","--wait-timeout","600")
        call(name,"ps")
        initial_id = security_checks(name,25570)
        rcon(name,"list")
        rcon(name,"scoreboard","objectives","add","recovery","dummy")
        rcon(name,"scoreboard","players","set","Fixture","recovery","42")
        rcon(name,"save-all","flush")
        after = time.time()-1
        scheduled = wait_scheduled(name,after)
        print("PASS: unattended scheduled backup created",scheduled.name)
        # Switch only the backup schedule to avoid collision during manual backup.
        set_values(name,BACKUP_INTERVAL="24h")
        call(name,"up","-d","--wait","--wait-timeout","120")
        assert security_checks(name,25570) == initial_id, "Changing backup interval restarted game server"
        # Test retention on a disposable copy of a real backup.
        stale = scheduled.parent/f"{name}-20200101-000000.tar.gz"
        shutil.copyfile(scheduled,stale)
        older = time.time()-3*24*60*60
        os.utime(stale,(older,older))
        rcon(name,"scoreboard","players","set","Fixture","recovery","73")
        rcon(name,"save-all","flush")
        before = set(backup_files(name))
        call(name,"exec","-T","backups","backup","now")
        after_files = set(backup_files(name))
        fresh = after_files-before
        assert len(fresh)==1, "Manual backup did not create exactly one new archive"
        assert not stale.exists(), "Retention did not prune expired backup"
        assert scheduled.exists(), "Retention unexpectedly removed recent backup"
        manual = fresh.pop()
        print("PASS: manual backup and retention",manual.name)
        with tarfile.open(manual,"r:gz") as archive:
            members = archive.getnames()
            if args.mode=="forge":
                assert any(n.lstrip("./").startswith("libraries/") and n.endswith(".jar") for n in members), "Forge runtime libraries missing from archive"
                print("PASS: Forge backup contains the runtime libraries referenced by its installation metadata")
        # Verify persistent state after down/up of original instance.
        call(name,"down","--timeout","120")
        call(name,"up","-d","--wait","--wait-timeout","600")
        assert_score(name,73)
        call(name,"down","--timeout","120")
        print("PASS: game state survived Compose down/up")
        # Restore without overwriting original, then boot recovered instance.
        mcctl.init(restored,args.mode,manual); created.append(restored)
        original_secret=(mcctl.instance(name)/"secrets/rcon").read_bytes()
        new_secret=(mcctl.instance(restored)/"secrets/rcon").read_bytes()
        assert original_secret != new_secret, "Restore reused original RCON secret"
        assert (mcctl.instance(restored)/"data/world/data/scoreboard.dat").is_file()
        assert (mcctl.instance(name)/"data/world/data/scoreboard.dat").is_file()
        refusal_without_eula(restored)
        set_values(restored,EULA="TRUE",PORT="25571",JAVA_MEMORY="2G",CONTAINER_MEMORY="4g",
                   VIEW_DISTANCE="3",SIMULATION_DISTANCE="3",BACKUP_INTERVAL="24h")
        call(restored,"up","-d","--wait","--wait-timeout","600")
        security_checks(restored,25571)
        assert_score(restored,73)
        print("PASS:",args.mode,"scheduled backup, manual backup, retention, private network, restart persistence and independently booted recovery")
    except Exception:
        for item in created:
            try: call(item,"logs","--no-color","--tail","60","mc","backups")
            except Exception: pass
        raise
    finally:
        for item in reversed(created):
            try:
                call(item,"down","--timeout","120")
            except Exception as e:
                print("Cleanup error:",e,file=sys.stderr)

if __name__=="__main__":
    main()
