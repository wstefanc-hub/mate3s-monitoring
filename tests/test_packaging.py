"""Tests for the Debian packaging (debian/, packaging/). Standard library only.

Nothing here contacts the Mate3S or touches the host's systemd: the
maintainer scripts run against stub commands in a temporary directory, and
the configurator writes to temporary paths.

The .deb build check runs only where dpkg-buildpackage and debhelper are
installed; it is skipped otherwise.
"""
import contextlib
import importlib.machinery
import io
import importlib.util
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEBIAN = ROOT / "debian"
CONFIGURE = ROOT / "packaging" / "mate3s-configure"
CONF_EXAMPLE = ROOT / "packaging" / "mate3s.conf.example"
POLLER = ROOT / "mate3s-poller" / "mate3s_poll.py"
UNITS = {
    "mate3s-poller": DEBIAN / "mate3s-monitoring.mate3s-poller.service",
    "mate3s-dashboard": DEBIAN / "mate3s-monitoring.mate3s-dashboard.service",
}


def load_configure():
    loader = importlib.machinery.SourceFileLoader("mate3s_configure",
                                                  str(CONFIGURE))
    spec = importlib.util.spec_from_loader("mate3s_configure", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


cfgmod = load_configure()


def unit_text(name):
    return UNITS[name].read_text().replace("\\\n", " ")


def unit_value(name, key):
    m = re.search(rf"^{key}=(.*)$", unit_text(name), re.M)
    return m.group(1).strip() if m else None


class UnitFiles(unittest.TestCase):
    def test_execstart_variables_are_all_in_the_example_config(self):
        keys = set(cfgmod.read_conf(CONF_EXAMPLE))
        for name in UNITS:
            used = set(re.findall(r"\$\{(\w+)\}", unit_value(name, "ExecStart")))
            self.assertTrue(used, name)
            self.assertLessEqual(used, keys, name)

    def test_configurator_writes_every_key_the_units_use(self):
        used = set()
        for name in UNITS:
            used |= set(re.findall(r"\$\{(\w+)\}", unit_value(name, "ExecStart")))
        self.assertLessEqual(used, set(cfgmod.DEFAULTS))

    def test_example_config_matches_configurator_defaults(self):
        self.assertEqual(cfgmod.read_conf(CONF_EXAMPLE), cfgmod.DEFAULTS)

    def test_approved_poll_limits_are_the_defaults(self):
        d = cfgmod.DEFAULTS
        self.assertEqual(d["MATE3S_HOST"], "192.168.53.78")
        self.assertEqual(d["POLL_INTERVAL"], "60")
        self.assertEqual(d["POLL_TIMEOUT"], "10")
        self.assertEqual(d["POLL_BACKOFF"], "300")
        self.assertEqual(d["POLL_MAX_FAILURES"], "3")

    def test_poller_give_up_is_not_restarted(self):
        self.assertEqual(unit_value("mate3s-poller", "Restart"), "on-failure")
        prevent = unit_value("mate3s-poller", "RestartPreventExitStatus").split()
        self.assertIn("3", prevent)   # --max-failures reached
        self.assertIn("2", prevent)   # bad config value (argparse)
        # A crash restart waits as long as the poller's own back-off.
        self.assertGreaterEqual(int(unit_value("mate3s-poller", "RestartSec")),
                                int(cfgmod.DEFAULTS["POLL_BACKOFF"]))

    def test_units_are_gated_on_the_config_and_use_installed_paths(self):
        for name in UNITS:
            self.assertEqual(unit_value(name, "ConditionPathExists"),
                             "/etc/mate3s-monitoring/mate3s.conf")
            self.assertEqual(unit_value(name, "EnvironmentFile"),
                             "/etc/mate3s-monitoring/mate3s.conf")
            self.assertEqual(unit_value(name, "User"), "mate3s")
            self.assertIn("--db /var/lib/mate3s-monitoring/mate3s.db",
                          unit_value(name, "ExecStart"))
            self.assertEqual(unit_value(name, "ReadWritePaths"),
                             "/var/lib/mate3s-monitoring")

    def test_installed_paths_match_the_install_file(self):
        installed = DEBIAN.joinpath("mate3s-monitoring.install").read_text()
        for name in UNITS:
            script = unit_value(name, "ExecStart").split()[1]
            self.assertTrue(script.startswith("/usr/lib/mate3s-monitoring/"))
            self.assertIn(Path(script).name, installed)
        self.assertIn("dashboard/index.html usr/lib/mate3s-monitoring/",
                      installed)

    def test_poller_is_installed_disabled(self):
        rules = DEBIAN.joinpath("rules").read_text()
        self.assertRegex(rules, r"--no-start --no-enable --name=mate3s-poller")
        self.assertRegex(rules, r"--no-start --name=mate3s-dashboard")

    def test_poller_arguments_parse(self):
        """The ExecStart line, with the example config substituted, is
        accepted by the poller's own argument parser."""
        env = cfgmod.read_conf(CONF_EXAMPLE)
        cmd = re.sub(r"\$\{(\w+)\}", lambda m: env[m.group(1)],
                     unit_value("mate3s-poller", "ExecStart")).split()
        self.assertEqual(cmd[1], "/usr/lib/mate3s-monitoring/mate3s_poll.py")
        r = subprocess.run(["python3", str(POLLER), "--help"],
                           capture_output=True, text=True)
        for opt in [a for a in cmd[2:] if a.startswith("--")]:
            self.assertIn(opt, r.stdout)
        self.assertEqual(cmd[-1], "192.168.53.78")


class Configurator(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.conf = self.tmp / "etc" / "mate3s.conf"
        self.db = self.tmp / "mate3s.db"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_cfg(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            return cfgmod.main(["-n", "--no-systemctl", "--conf", str(self.conf),
                                "--db", str(self.db),
                                "--poller-script", str(POLLER), *args])

    def test_fresh_run_writes_defaults_and_creates_db(self):
        self.assertEqual(self.run_cfg(), 0)
        self.assertEqual(cfgmod.read_conf(self.conf), cfgmod.DEFAULTS)
        self.assertEqual(oct(self.conf.stat().st_mode & 0o777), "0o644")
        with sqlite3.connect(self.db) as c:
            cols = [r[1] for r in c.execute("PRAGMA table_info(readings)")]
        self.assertIn("raw_json", cols)

    def test_existing_db_is_left_alone(self):
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE keep (x)")
        self.run_cfg()
        with sqlite3.connect(self.db) as c:
            names = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(names, {"keep"})

    def test_rerun_keeps_values_backs_up_and_carries_unknown_keys(self):
        self.run_cfg("--host", "10.0.0.5", "--port", "8081")
        with open(self.conf, "a") as f:
            f.write("MY_NOTE=hello\n")
        self.run_cfg("--interval", "120")
        got = cfgmod.read_conf(self.conf)
        self.assertEqual(got["MATE3S_HOST"], "10.0.0.5")
        self.assertEqual(got["DASHBOARD_PORT"], "8081")
        self.assertEqual(got["POLL_INTERVAL"], "120")
        self.assertEqual(got["MY_NOTE"], "hello")
        self.assertEqual(len(list(self.conf.parent.glob("mate3s.conf.bak.*"))), 1)

    def test_unchanged_rerun_makes_no_backup(self):
        self.run_cfg()
        self.run_cfg()
        self.assertEqual(list(self.conf.parent.glob("*.bak.*")), [])

    def test_bad_values_change_nothing(self):
        self.run_cfg()
        before = self.conf.read_text()
        for args in (["--host", "1.2.3.4 --once"], ["--host", ""],
                     ["--interval", "5"], ["--interval", "abc"],
                     ["--timeout", "60"], ["--port", "80"],
                     ["--port", "70000"], ["--bind", "lan"],
                     ["--max-failures", "-1"]):
            with self.subTest(args=args):
                with self.assertRaises(SystemExit) as cm:
                    self.run_cfg(*args)
                self.assertIn("Nothing was changed", str(cm.exception))
                self.assertEqual(self.conf.read_text(), before)

    def test_fast_interval_is_allowed_with_a_warning(self):
        warnings = cfgmod.validate(dict(cfgmod.DEFAULTS, POLL_INTERVAL="30"))
        self.assertEqual(len(warnings), 1)
        self.assertEqual(cfgmod.validate(dict(cfgmod.DEFAULTS)), [])


@unittest.skipUnless(shutil.which("sh"), "needs /bin/sh")
class MaintainerScripts(unittest.TestCase):
    """Runs debian/postinst against stub systemctl, deb-systemd-invoke and
    user-management commands, and checks which units it restarts."""

    def run_postinst(self, enabled=(), was_active=(), conf=True,
                     action="configure"):
        w = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, w)
        (w / "bin").mkdir()
        (w / "etc").mkdir()
        (w / "run" / "systemd" / "system").mkdir(parents=True)
        if conf:
            (w / "etc" / "mate3s.conf").write_text("MATE3S_HOST=x\n")
        for u in was_active:
            (w / "run" / f"{u}.upgrade-was-active").write_text("")
        en = " ".join(f"{u}.service" for u in enabled)
        stubs = {
            "systemctl": f"""#!/bin/sh
case "$*" in
  *is-enabled*) for u in {en}; do case "$*" in *"$u"*) exit 0;; esac; done; exit 1;;
esac
echo "systemctl $*" >> {w}/calls
""",
            "deb-systemd-invoke": f'#!/bin/sh\necho "invoke $*" >> {w}/calls\n',
            "deb-systemd-helper": "#!/bin/sh\nexit 0\n",
            "getent": "#!/bin/sh\nexit 0\n",
        }
        for cmd in ("adduser", "addgroup", "chown", "chmod", "mkdir"):
            stubs[cmd] = "#!/bin/sh\nexit 0\n"
        for name, body in stubs.items():
            p = w / "bin" / name
            p.write_text(body)
            p.chmod(0o755)
        script = DEBIAN.joinpath("postinst").read_text()
        script = (script
                  .replace('"${DPKG_ROOT:-}/etc/mate3s-monitoring"', f'"{w}/etc"')
                  .replace("/run/systemd/system", f"{w}/run/systemd/system")
                  .replace('"/run/$u.upgrade-was-active"',
                           f'"{w}/run/$u.upgrade-was-active"'))
        (w / "postinst").write_text(script)
        env = dict(os.environ, PATH=f"{w}/bin:/usr/bin:/bin")
        env.pop("DPKG_ROOT", None)
        r = subprocess.run(["sh", str(w / "postinst"), action],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = (w / "calls").read_text() if (w / "calls").exists() else ""
        leftover = list((w / "run").glob("*.upgrade-was-active"))
        self.assertEqual(leftover, [], "flags must be cleared")
        return re.findall(r"invoke restart (\S+)\.service", calls)

    def test_fresh_install_without_config_starts_nothing(self):
        self.assertEqual(self.run_postinst(enabled=["mate3s-dashboard"],
                                           conf=False), [])

    def test_upgrade_restarts_enabled_dashboard_but_not_disabled_poller(self):
        self.assertEqual(self.run_postinst(enabled=["mate3s-dashboard"]),
                         ["mate3s-dashboard"])

    def test_upgrade_restarts_enabled_poller(self):
        self.assertEqual(
            sorted(self.run_postinst(enabled=["mate3s-dashboard",
                                              "mate3s-poller"])),
            ["mate3s-dashboard", "mate3s-poller"])

    def test_poller_running_but_not_enabled_is_restarted(self):
        self.assertEqual(self.run_postinst(was_active=["mate3s-poller"]),
                         ["mate3s-poller"])

    def test_handed_over_poller_stays_stopped(self):
        # Disabled and stopped (polling moved to another machine).
        self.assertNotIn("mate3s-poller", self.run_postinst(enabled=[]))

    def test_abort_upgrade_brings_units_back(self):
        self.assertEqual(self.run_postinst(enabled=["mate3s-dashboard"],
                                           action="abort-upgrade"),
                         ["mate3s-dashboard"])

    def test_scripts_are_valid_sh(self):
        for s in ("preinst", "postinst", "prerm", "postrm"):
            r = subprocess.run(["sh", "-n", str(DEBIAN / s)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{s}: {r.stderr}")

    def test_purge_never_removes_the_database(self):
        postrm = DEBIAN.joinpath("postrm").read_text()
        self.assertNotRegex(postrm, r"rm -[a-z]*r[a-z]* [^\n]*var/lib")
        self.assertIn("rmdir --ignore-fail-on-non-empty", postrm)


@unittest.skipUnless(shutil.which("dpkg-buildpackage") and shutil.which("dh"),
                     "needs dpkg-buildpackage and debhelper")
class DebBuild(unittest.TestCase):
    def test_package_contents(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        src = tmp / "src"
        shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(
            ".git", "__pycache__", "*.db*", "*.deb"))
        # nocheck: the build would otherwise run this suite again, including
        # this test, recursively.
        env = dict(os.environ, DEB_BUILD_OPTIONS="nocheck")
        r = subprocess.run(["dpkg-buildpackage", "-us", "-uc", "-b"], cwd=src,
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        debs = list(tmp.glob("mate3s-monitoring_*_all.deb"))
        self.assertEqual(len(debs), 1)
        files = subprocess.run(["dpkg-deb", "-c", str(debs[0])],
                               capture_output=True, text=True).stdout
        for path in ("./usr/lib/mate3s-monitoring/mate3s_poll.py",
                     "./usr/lib/mate3s-monitoring/mate3s_dashboard.py",
                     "./usr/lib/mate3s-monitoring/index.html",
                     "./usr/sbin/mate3s-configure",
                     "./etc/mate3s-monitoring/mate3s.conf.example",
                     "systemd/system/mate3s-poller.service",
                     "systemd/system/mate3s-dashboard.service",
                     "./var/lib/mate3s-monitoring/"):
            self.assertIn(path, files)
        # The real config is never package content.
        self.assertNotIn("mate3s-monitoring/mate3s.conf\n", files)


if __name__ == "__main__":
    unittest.main()
