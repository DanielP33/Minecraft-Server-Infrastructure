#!/usr/bin/env python3
"""Run only on an isolated Docker host after the operator accepts the Minecraft EULA."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import mcctl
import subprocess

def set_values(name, **kwargs):
    path=mcctl.instance(name)/".env"
    lines=path.read_text().splitlines()
    path.write_text("\n".join(f"{line.split('=',1)[0]}={kwargs[line.split('=',1)[0]]}" if line.split('=',1)[0] in kwargs else line for line in lines)+"\n")

def call(name,*args):
    return mcctl.compose(name,list(args))

def rcon(name,*args):
    call(name,"exec","-T","mc","rcon-cli",*args)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--mode",choices=("vanilla","forge"),required=True)
    p.add_argument("--accept-eula",action="store_true",required=True)
    a=p.parse_args()
    name="ci-"+a.mode
    restored="ci-restored-"+a.mode
    created=[]
    try:
        mcctl.init(name,a.mode);created.append(name)
        set_values(name,EULA="TRUE",PORT="25570",JAVA_MEMORY="2G",CONTAINER_MEMORY="4g",VIEW_DISTANCE="3",SIMULATION_DISTANCE="3",BACKUP_INTERVAL="24h")
        call(name,"config","--quiet")
        call(name,"up","-d","--wait","--wait-timeout","600")
        call(name,"ps")
        rcon(name,"list")
        rcon(name,"scoreboard","objectives","add","recovery","dummy")
        rcon(name,"scoreboard","players","set","Fixture","recovery","42")
        rcon(name,"save-all","flush")
        call(name,"exec","-T","backups","backup","now")
        backup_dir=mcctl.instance(name)/"backups"
        backups=sorted(p for p in backup_dir.iterdir() if p.is_file() and p.name.endswith((".tgz", ".tar.gz")))
        if len(backups)!=1:
            raise RuntimeError(f"Expected one fresh gzip-compressed tar backup; found {len(backups)}")
        print("Created backup:",backups[0].name)
        call(name,"down","--timeout","120")
        mcctl.init(restored,a.mode,backups[0]);created.append(restored)
        if not (mcctl.instance(restored)/"data/world/data/scoreboard.dat").is_file():
            raise RuntimeError("Scoreboard was not present in the recovered world.")
        # Full live restore on vanilla. The Forge restore fixture is verified offline
        # without an additional Forge installation/download.
        if a.mode=="vanilla":
            set_values(restored,EULA="TRUE",PORT="25571",JAVA_MEMORY="2G",CONTAINER_MEMORY="4g",VIEW_DISTANCE="3",SIMULATION_DISTANCE="3")
            call(restored,"up","-d","--wait","--wait-timeout","600")
            # Verify actual restored Minecraft state, not just file existence.
            path=mcctl.instance(restored)
            values=mcctl.read_settings(path)
            import os
            env={k:v for k,v in os.environ.items() if k not in mcctl.SETTINGS|mcctl.RESERVED and not k.startswith("COMPOSE_")}
            env.update(values);env.update(INSTANCE_NAME=restored,STATE_DIR=str(path),HOST_UID=str(os.getuid()),HOST_GID=str(os.getgid()))
            cmd=["docker","compose","--project-name","mc-"+restored,"--project-directory",str(mcctl.ROOT),"--env-file",str(path/".env"),"-f",str(mcctl.ROOT/"compose.yaml"),"exec","-T","mc","rcon-cli","scoreboard","players","get","Fixture","recovery"]
            result=subprocess.check_output(cmd,cwd=mcctl.ROOT,env=env,text=True)
            print(result)
            if "42" not in result: raise RuntimeError("Restored game state did not contain score 42.")
        print("PASS:",a.mode,"ready, authenticated RCON, consistent backup and separate restore")
    finally:
        for item in reversed(created):
            try:call(item,"down","--timeout","120")
            except Exception as e: print("Cleanup error:",e,file=sys.stderr)

if __name__=="__main__":main()
