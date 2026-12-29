#!/usr/bin/env python3
"""Create isolated Minecraft Compose instances and manage their lifecycle."""
import argparse
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "state"
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}\Z")
RESERVED = {"INSTANCE_NAME", "STATE_DIR", "HOST_UID", "HOST_GID"}
SETTINGS = {"MODE", "EULA", "MC_VERSION", "FORGE_VERSION", "PORT", "BIND_IP",
            "JAVA_MEMORY", "CONTAINER_MEMORY", "CPU_LIMIT", "MAX_PLAYERS",
            "VIEW_DISTANCE", "SIMULATION_DISTANCE", "MOTD", "BACKUP_INTERVAL",
            "RETENTION_DAYS"}

def instance(name):
    if not NAME.fullmatch(name):
        raise ValueError("Instance names must be 1–31 lowercase letters, digits or hyphens.")
    if STATE.is_symlink():
        raise ValueError("state/ must be a real directory.")
    path = STATE / name
    if path.is_symlink():
        raise ValueError("Instance cannot be a symbolic link.")
    return path

def restore_archive(archive, target):
    """Extract regular files/directories from a trusted local backup into fresh staging."""
    if target.exists() or target.is_symlink():
        raise ValueError("Restore target must not exist.")
    target.mkdir(mode=0o700)
    try:
        with tarfile.open(archive, "r:gz") as source:
            seen = set()
            # Validate the whole archive before writing anything.
            for member in source.getmembers():
                path = PurePosixPath(member.name)
                if (path.is_absolute() or ".." in path.parts or "\\" in member.name
                        or not (member.isdir() or member.isfile())):
                    raise ValueError(f"Unsafe archive member: {member.name!r}")
                normalized = str(path)
                if normalized in seen and normalized != ".":
                    raise ValueError(f"Duplicate archive member: {member.name!r}")
                seen.add(normalized)
            for member in source.getmembers():
                normalized = PurePosixPath(member.name)
                dest = target.joinpath(*normalized.parts)
                if member.isdir():
                    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
                elif member.isfile():
                    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    with source.extractfile(member) as inp, dest.open("xb") as out:
                        shutil.copyfileobj(inp, out)
                    dest.chmod(0o600 | (member.mode & stat.S_IXUSR))
        if not (target / "server.properties").is_file() or not (target / "world" / "level.dat").is_file():
            raise ValueError("Backup is missing server.properties or world/level.dat; expected this project's whole-data backup.")
    except BaseException:
        shutil.rmtree(target)
        raise

def init(name, mode, archive=None):
    if mode not in {"vanilla", "forge"}:
        raise ValueError("Choose vanilla or forge.")
    path = instance(name)
    if path.exists():
        raise ValueError("Instance already exists; choose a fresh name.")
    STATE.mkdir(mode=0o700, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".init-", dir=STATE))
    try:
        if archive:
            restore_archive(Path(archive).resolve(strict=True), stage / "data")
        else:
            (stage / "data").mkdir(mode=0o700)
        for folder in ("mods", "backups", "secrets"):
            (stage / folder).mkdir(mode=0o700)
        secret = stage / "secrets" / "rcon"
        fd = os.open(secret, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write(secrets.token_hex(32) + "\n")
        version = "1.21.11" if mode == "vanilla" else "1.20.1"
        port = 25565 if mode == "vanilla" else 25566
        settings = f"""# Read https://www.minecraft.net/en-us/eula before changing EULA.
MODE={mode}
EULA=FALSE
MC_VERSION={version}
FORGE_VERSION=47.4.32
PORT={port}
BIND_IP=127.0.0.1
JAVA_MEMORY=2G
CONTAINER_MEMORY=3g
CPU_LIMIT=2.0
MAX_PLAYERS=10
VIEW_DISTANCE=8
SIMULATION_DISTANCE=6
MOTD=Minecraft Server Infrastructure
BACKUP_INTERVAL=6h
RETENTION_DAYS=14
"""
        (stage / ".env").write_text(settings, encoding="utf-8")
        (stage / ".env").chmod(0o600)
        # Recheck immediately before the atomic publish of staging.
        if path.exists():
            raise ValueError("Instance already exists.")
        stage.rename(path)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    print(f"Initialized {path.relative_to(ROOT)}. Review .env and accept the EULA before starting.")

def read_settings(path):
    if not path.is_dir() or not (path / ".env").is_file():
        raise ValueError("Instance does not exist. Use init first.")
    values = {}
    for line in (path / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, val = line.partition("=")
        if not sep or key not in SETTINGS or key in values:
            raise ValueError("Invalid or duplicate setting in instance .env.")
        if "\x00" in val or "$" in val or val.startswith(("'", '"')):
            raise ValueError("Use literal, unquoted values in .env (no shell expansion).")
        values[key] = val
    if values.get("MODE") not in {"vanilla", "forge"}:
        raise ValueError("MODE must be vanilla or forge.")
    return values

def compose(name, args, *, capture=False):
    path = instance(name)
    values = read_settings(path)
    for folder in ("data", "backups", "secrets", "mods"):
        p = path / folder
        if not p.is_dir() or p.is_symlink():
            raise ValueError(f"{folder} must be a local directory.")
    secret = path / "secrets" / "rcon"
    if not secret.is_file() or secret.is_symlink() or secret.stat().st_mode & 0o077:
        raise ValueError("RCON secret must be a private regular file (chmod 600).")
    # Prefer the instance configuration over arbitrary Compose interpolation from the shell.
    env = {k: v for k, v in os.environ.items()
           if k not in SETTINGS | RESERVED and not k.startswith("COMPOSE_")}
    env.update(values)
    env.update({"INSTANCE_NAME": name, "STATE_DIR": str(path),
                "HOST_UID": str(os.getuid()), "HOST_GID": str(os.getgid())})
    if os.getuid() == 0:
        raise ValueError("Run as a non-root user with Docker access.")
    command = ["docker", "compose", "--project-name", f"mc-{name}",
               "--project-directory", str(ROOT), "--env-file", str(path / ".env"),
               "-f", str(ROOT / "compose.yaml")]
    if values["MODE"] == "forge":
        command.extend(["-f", str(ROOT / "compose.forge.yaml")])
    command.extend(args)
    return subprocess.run(command, env=env, cwd=ROOT, check=True,
                          capture_output=capture, text=capture)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance")
    parser.add_argument("action", choices=("init", "config", "up", "down", "status", "logs", "console", "backup"))
    parser.add_argument("--mode", choices=("vanilla", "forge"))
    parser.add_argument("--restore", type=Path, help="Local .tar.gz or .tgz archive, only with init")
    a = parser.parse_args()
    try:
        if a.action == "init":
            if not a.mode:
                parser.error("init requires --mode vanilla or forge")
            init(a.instance, a.mode, a.restore)
            return
        if a.mode or a.restore:
            parser.error("--mode and --restore are only for init")
        values = read_settings(instance(a.instance))
        if a.action == "up" and values.get("EULA", "").upper() != "TRUE":
            raise ValueError("Read and accept the Minecraft EULA in the instance .env first.")
        actions = {
            "config": ["config", "--quiet"],
            "up": ["up", "-d", "--wait", "--wait-timeout", "600"],
            "down": ["down", "--timeout", "120"],
            "status": ["ps"],
            "logs": ["logs", "--tail", "100", "-f", "mc", "backups"],
            "console": ["exec", "mc", "rcon-cli"],
            "backup": ["exec", "-T", "backups", "backup", "now"],
        }
        compose(a.instance, actions[a.action])
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as e:
        print(f"mcctl: {e}", file=sys.stderr)
        raise SystemExit(1)

if __name__ == "__main__":
    main()

