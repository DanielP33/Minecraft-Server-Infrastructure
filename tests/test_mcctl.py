import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mcctl

def archive(p, members):
    with tarfile.open(p, "w:gz") as t:
        for name, content in members.items():
            i = tarfile.TarInfo(name)
            if isinstance(content, bytes):
                i.size = len(content)
                t.addfile(i, io.BytesIO(content))
            else:
                i.type = tarfile.SYMTYPE
                i.linkname = content
                t.addfile(i)

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.old_root, self.old_state = mcctl.ROOT, mcctl.STATE
        mcctl.ROOT, mcctl.STATE = self.base, self.base / "state"
    def tearDown(self):
        mcctl.ROOT, mcctl.STATE = self.old_root, self.old_state
        self.temp.cleanup()
    def fixture(self, extras=None):
        p = self.base / "backup.tgz"
        archive(p, {"./server.properties": b"online-mode=true\n",
                    "world/level.dat": b"synthetic-world",
                    "world/data/scoreboard.dat": b"score", **(extras or {})})
        return p
    def test_init_defaults_and_secrets(self):
        mcctl.init("one", "vanilla")
        mcctl.init("two", "forge")
        a, b = mcctl.instance("one"), mcctl.instance("two")
        self.assertIn("EULA=FALSE", (a / ".env").read_text())
        self.assertEqual(mcctl.read_settings(a)["MC_VERSION"], "1.21.11")
        self.assertEqual(mcctl.read_settings(b)["MC_VERSION"], "1.20.1")
        self.assertNotEqual((a/"secrets/rcon").read_text(),(b/"secrets/rcon").read_text())
        self.assertEqual((a/"secrets/rcon").stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(mcctl.read_settings(a)["PORT"], mcctl.read_settings(b)["PORT"])
    def test_repeat_initialization_does_not_replace_data(self):
        mcctl.init("one", "vanilla")
        marker=mcctl.instance("one")/"data"/"keep"
        marker.write_text("unchanged")
        with self.assertRaises(ValueError): mcctl.init("one", "forge")
        self.assertEqual(marker.read_text(), "unchanged")
    def test_restore_separate_instance(self):
        p=self.fixture()
        mcctl.init("restored", "vanilla", p)
        self.assertEqual((mcctl.instance("restored")/"data/world/level.dat").read_bytes(), b"synthetic-world")
        self.assertEqual((mcctl.instance("restored")/"data/world/data/scoreboard.dat").read_bytes(), b"score")
        self.assertEqual(mcctl.read_settings(mcctl.instance("restored"))["EULA"], "FALSE")
    def test_reject_paths(self):
        for name in ("../escape", "/absolute", "Upper", "a/b", "a"*32, ".."):
            with self.subTest(name=name), self.assertRaises(ValueError): mcctl.instance(name)
    def test_reject_symlink_state(self):
        outside=self.base/"outside"; outside.mkdir()
        mcctl.STATE.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError): mcctl.init("one", "vanilla")
        self.assertEqual(list(outside.iterdir()), [])
    def test_reject_archive_traversal_and_link(self):
        for extras in ({"../outside":b"bad"}, {"/absolute":b"bad"}, {"evil":"../outside"}, {"bad\\name":b"bad"}):
            with self.subTest(extras=extras),self.assertRaises(ValueError): mcctl.init("bad", "vanilla", self.fixture(extras))
            self.assertFalse(mcctl.instance("bad").exists())
            self.assertFalse((self.base/"outside").exists())
    def test_reject_corrupt_archive(self):
        p=self.base/"broken.tgz";p.write_bytes(b"not tar")
        with self.assertRaises(tarfile.TarError): mcctl.init("bad", "forge", p)
        self.assertFalse(mcctl.instance("bad").exists())
    def test_reject_missing_world(self):
        p=self.base/"empty.tgz";archive(p,{"server.properties":b""})
        with self.assertRaises(ValueError): mcctl.init("bad", "vanilla", p)
        self.assertFalse(mcctl.instance("bad").exists())
    def test_reject_overwrite_target(self):
        p=self.base/"data";p.mkdir()
        (p/"marker").write_text("keep")
        with self.assertRaises(ValueError): mcctl.restore_archive(self.fixture(),p)
        self.assertEqual((p/"marker").read_text(),"keep")
    def test_config_parser_rejects_reserved_or_shell(self):
        mcctl.init("one", "vanilla")
        config=mcctl.instance("one")/".env"
        orig=config.read_text()
        for bad in ("STATE_DIR=/tmp\n","PORT=1234\n","BAD=1\n","MOTD=$HOME\n"):
            config.write_text(orig+bad)
            with self.assertRaises(ValueError): mcctl.read_settings(mcctl.instance("one"))
    def test_duplicate_archive_member_rejected(self):
        p=self.base/"duplicates.tgz"
        with tarfile.open(p,"w:gz") as t:
            for name in ("world/level.dat","./world/level.dat"):
                member=tarfile.TarInfo(name)
                member.size=1
                t.addfile(member,io.BytesIO(b"x"))
        with self.assertRaises(ValueError): mcctl.init("bad","vanilla",p)
        self.assertFalse(mcctl.instance("bad").exists())
    def test_special_file_rejected(self):
        p=self.base/"fifo.tgz"
        with tarfile.open(p,"w:gz") as t:
            member=tarfile.TarInfo("fifo");member.type=tarfile.FIFOTYPE
            t.addfile(member)
        with self.assertRaises(ValueError): mcctl.init("bad","vanilla",p)
        self.assertFalse(mcctl.instance("bad").exists())
    def test_compose_uses_named_project_and_ignores_shell_overrides(self):
        mcctl.init("forge-test","forge")
        with patch.dict(os.environ,{"COMPOSE_PROJECT_NAME":"unrelated","EULA":"TRUE","STATE_DIR":"/wrong"}), patch("mcctl.os.getuid",return_value=1000), patch("mcctl.os.getgid",return_value=1000), patch("mcctl.subprocess.run") as run:
            mcctl.compose("forge-test",["config","--quiet"])
            command=run.call_args.args[0]
            env=run.call_args.kwargs["env"]
            self.assertIn("mc-forge-test",command)
            self.assertIn(str(mcctl.ROOT/"compose.forge.yaml"),command)
            self.assertNotIn("COMPOSE_PROJECT_NAME",env)
            self.assertEqual(env["EULA"],"FALSE")
            self.assertEqual(env["STATE_DIR"],str(mcctl.instance("forge-test")))
    def test_secret_permissions_guard(self):
        mcctl.init("one","vanilla")
        (mcctl.instance("one")/"secrets/rcon").chmod(0o644)
        with patch("mcctl.subprocess.run") as run:
            with self.assertRaises(ValueError): mcctl.compose("one",["config","--quiet"])
            run.assert_not_called()
    def test_symlink_data_guard(self):
        mcctl.init("one","vanilla")
        data=mcctl.instance("one")/"data"; data.rmdir()
        outside=self.base/"outside"; outside.mkdir()
        data.symlink_to(outside,target_is_directory=True)
        with patch("mcctl.subprocess.run") as run:
            with self.assertRaises(ValueError): mcctl.compose("one",["config","--quiet"])
            run.assert_not_called()
    def test_restore_preserves_owner_execute_without_extra_permissions(self):
        p=self.base/"executable.tgz"
        with tarfile.open(p,"w:gz") as t:
            for name, mode in (("server.properties",0o644),("world/level.dat",0o644),("run.sh",0o4777)):
                member=tarfile.TarInfo(name);member.mode=mode;member.size=1
                t.addfile(member,io.BytesIO(b"x"))
        mcctl.init("restored","forge",p)
        self.assertEqual((mcctl.instance("restored")/"data/run.sh").stat().st_mode & 0o7777,0o700)
        self.assertEqual((mcctl.instance("restored")/"data/server.properties").stat().st_mode & 0o7777,0o600)
    def test_restore_keeps_existing_instance(self):
        mcctl.init("one", "forge")
        old=(mcctl.instance("one")/"secrets/rcon").read_text()
        with self.assertRaises(ValueError):mcctl.init("one","vanilla",self.fixture())
        self.assertEqual((mcctl.instance("one")/"secrets/rcon").read_text(),old)

if __name__=="__main__":
    unittest.main()
