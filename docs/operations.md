# Operations and recovery

## Isolated instances

The management script operates only in its repository's `state/<instance>` directory and creates a named Docker Compose project `mc-<instance>`. Use a unique game port when running multiple instances on the same host. Each instance has its own secret, world and backups. These files are ignored by Git; do not copy them into the repository or publish them.

Use a normal, non-root Linux user with Docker access. In WSL use Docker Desktop integration and store the checkout in the Linux filesystem so private file permissions work as intended. A Docker administrator can access container files and credentials by design.

## Configuration

- `MC_VERSION`: explicit game version. Forge also requires a matching `FORGE_VERSION`; profiles select Java 21 (Vanilla) or Java 17 (Forge).
- `JAVA_MEMORY`, `CONTAINER_MEMORY`, `CPU_LIMIT`: JVM heap and container limits. Budget extra memory, not just Java heap.
- `VIEW_DISTANCE`, `SIMULATION_DISTANCE`, `MAX_PLAYERS`: scale gradually; CPU and memory requirements vary with mods and player activity.
- `BIND_IP`, `PORT`: game TCP listener; loopback by default. Change bind address only when you intend to allow access from the LAN/VPN. The firewall is your responsibility.
- `EULA`: false until you read and accept the current terms.
- `BACKUP_INTERVAL`, `RETENTION_DAYS`: upstream backup intervals and pruning retention. Check archive timestamps periodically.

The whitelist stays enabled and online authentication is mandatory. Use the console to manage whitelist entries. Keep the RCON port private; the connection is on the application's Compose network, not the public game port. Do not mount the Docker socket in either container.

## Recovery

1. After an on-demand backup, inspect the backup directory in the instance. Use a completed `.tar.gz` (or `.tgz`) rather than an in-progress file. Keep the archive and matching mod files off-host. Backups contain sensitive server data and should be encrypted when moved outside trusted storage.
2. Initialize a new instance of the same mode with `--restore path/to/archive.tgz`. The archive must contain the default `world/level.dat` and `server.properties`. This intentionally refuses unknown layouts. Preserve the same game and loader version when recovering a real world.
3. Use the same Forge mod set in the new instance's mod folder. Forge archives include installed JARs and loader libraries; Vanilla archives omit JARs. Keep exact source mod versions separately and use only backups you created yourself. For older Forge archives that omitted JARs, generate a fresh archive with the current configuration.
4. Choose a free local game port, set the accepted EULA, then start the new instance. Confirm the game health check and inspect the new world's player state. Do not delete the original.
5. Only after a successful recovery, stop the old instance and decide whether to reuse its port or leave both independent.

The restore process only accepts regular files/directories from a trusted local gzip tar file. It validates paths and rejects links, duplicates, existing targets and missing world data. It does not authenticate a backup's origin; optionally store a SHA-256 checksum alongside off-host copies. Do not use third-party archives.

Backups coordinate Minecraft world saving through RCON. Mods that write independent data outside vanilla save commands may require a graceful stopped-server snapshot for strict consistency. Stop the server before making such a snapshot. Backups on the same disk do not protect against disk loss.

## Upgrade strategy

1. Take and retain a backup; record the exact image tag, Minecraft, Java and loader version.
2. Restore to a new instance first, choose a free port, and test the version change separately. The current profiles pin known Java runtimes; when changing game versions, check compatibility and update the Compose image tag/digest as necessary.
3. Upgrade only once the recovered copy starts and the intended mod set works. Never downgrade a migrated world without restoring the previous backup.

## References

- [Minecraft EULA](https://www.minecraft.net/en-us/eula)
- [itzg server: Java version and image tags](https://docker-minecraft-server.readthedocs.io/en/latest/versions/java/)
- [itzg server: Forge setup](https://docker-minecraft-server.readthedocs.io/en/latest/types-and-platforms/server-types/forge/)
- [itzg server: health checks](https://docker-minecraft-server.readthedocs.io/en/latest/misc/healthcheck/)
- [itzg backup service: options and restoration](https://github.com/itzg/docker-mc-backup)

