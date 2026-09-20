"""Focused operation contracts; real SSH/VM acceptance is a separate gate."""
import argparse
import ast
import importlib.util
import json
import io
import fcntl
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deployment_ops", ROOT / "tools/ops.py")
OPS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(OPS)
TARGET_SPEC = importlib.util.spec_from_file_location("deployment_target", ROOT / "tools/target.py")
TARGET = importlib.util.module_from_spec(TARGET_SPEC)
TARGET_SPEC.loader.exec_module(TARGET)


class LifecycleRejectionTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((ROOT / "tests/lifecycle-test.py").read_text())
        reject = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "reject")
        self.controller = mock.Mock()
        namespace = {"controller": self.controller}
        exec(compile(ast.Module(body=[reject], type_ignores=[]), "<lifecycle reject>", "exec"), namespace)
        self.reject = namespace["reject"]

    def test_timeout_signal_and_success_cannot_pass_as_rejection(self):
        for code in (0, 124, 137, 143, -9):
            with self.subTest(code=code):
                self.controller.execute.return_value = (code, "Host key verification failed")
                with self.assertRaises(AssertionError):
                    self.reject("fixture", "Host key verification failed")

    def test_expected_failure_requires_matching_reason(self):
        self.controller.execute.return_value = (1, "Host key verification failed")
        self.reject("fixture", "Host key verification failed")
        self.controller.execute.return_value = (1, "unrelated failure")
        with self.assertRaises(AssertionError):
            self.reject("fixture", "Host key verification failed")

    def test_direct_ssh_requires_exact_255(self):
        self.controller.execute.return_value = (255, "Host key verification failed")
        self.reject("fixture", "Host key verification failed", expected_code=255)
        self.controller.execute.return_value = (124, "Host key verification failed")
        with self.assertRaises(AssertionError):
            self.reject("fixture", "Host key verification failed", expected_code=255)


class LifecycleBackgroundTests(unittest.TestCase):
    def test_launch_detaches_output_and_records_success_or_failure(self):
        tree = ast.parse((ROOT / "tests/lifecycle-test.py").read_text())
        scenario = next(node for node in tree.body if isinstance(node, ast.With)
                        and ast.literal_eval(node.items[0].context_expr.args[0]).startswith("G5 concurrent"))
        launch = scenario.body[1].value.args[0]
        for status in (0, 7):
            with self.subTest(status=status), tempfile.TemporaryDirectory(prefix="kun background ") as directory:
                root = pathlib.Path(directory)
                released = root / "released"
                code = ("import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); end=time.monotonic()+5\n"
                        "while not p.exists() and time.monotonic()<end: time.sleep(0.01)\n"
                        "print('worker output'); print('worker error',file=sys.stderr)\n"
                        "sys.exit(int(sys.argv[2]) if p.exists() else 99)")
                command = shlex.join([sys.executable, "-c", code, str(released), str(status)])
                shell = eval(compile(ast.Expression(launch), "<lifecycle background>", "eval"), {"command": command})
                for name in ("hold.log", "hold.exit"):
                    shell = shell.replace("/root/" + name, shlex.quote(str(root / name)))
                with subprocess.Popen(["bash", "-euo", "pipefail", "-c", shell],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as process:
                    try:
                        output = process.communicate(timeout=2)
                        self.assertEqual(process.returncode, 0)
                        self.assertEqual(output, ("", ""))
                        self.assertFalse((root / "hold.exit").exists())
                    finally:
                        released.touch()
                        process.communicate(timeout=10)
                        deadline = time.monotonic() + 5
                        while not (root / "hold.exit").exists() and time.monotonic() < deadline:
                            time.sleep(0.01)
                self.assertEqual((root / "hold.exit").read_text().strip(), str(status))
                self.assertEqual((root / "hold.log").read_text().splitlines(), ["worker error", "worker output"])


class LifecycleActivationTests(unittest.TestCase):
    def test_injection_rejects_new_unit_but_allows_old_without_removing_config(self):
        tree = ast.parse((ROOT / "tests/lifecycle-test.py").read_text())
        scenario = next(node for node in tree.body if isinstance(node, ast.With)
                        and ast.literal_eval(node.items[0].context_expr.args[0]).startswith("G5 deterministic activation"))
        assignments = [node for node in scenario.body if isinstance(node, ast.Assign)
                       and node.targets[0].id in ("failure", "drop_in")]
        with tempfile.TemporaryDirectory(prefix="kun-activation-") as directory:
            root = pathlib.Path(directory)
            new_unit = root / "new/etc/systemd/system/kun.service"
            new_unit.parent.mkdir(parents=True)
            new_unit.write_text("new application unit\n")
            old_unit = root / "old.service"
            old_unit.write_text("old application unit\n")
            namespace = {"updated": {"storeRoots": [str(root / "new")]}}
            exec(compile(ast.Module(body=assignments, type_ignores=[]), "<activation injection>", "exec"), namespace)
            config_dir = root / "root-config"
            config_dir.mkdir()
            failure = config_dir / "lifecycle-failure.conf"
            drop_in = namespace["drop_in"].replace(namespace["failure"], str(failure))
            failure.write_text(drop_in)
            failure.chmod(0o444)
            config_dir.chmod(0o555)
            argv = shlex.split(next(line.removeprefix("ExecStartPre=") for line in drop_in.splitlines()
                                    if line.startswith("ExecStartPre=")))
            argv[0] = shutil.which(pathlib.Path(argv[0]).name)
            active = root / "active.service"
            argv = [str(active) if arg == "/etc/systemd/system/kun.service" else arg for arg in argv]
            try:
                for unit, status in ((new_unit, 1), (old_unit, 0)):
                    with self.subTest(unit=unit.name, status=status):
                        active.symlink_to(unit)
                        result = subprocess.run(argv, capture_output=True, text=True, timeout=5)
                        active.unlink()
                        self.assertEqual(result.returncode, status, result.stderr)
                        self.assertEqual(failure.read_text(), drop_in)
            finally:
                config_dir.chmod(0o755)


class LifecycleCleanupTests(unittest.TestCase):
    def test_cleanup_cannot_consume_driver_query_and_preserves_exit_status(self):
        tree = ast.parse((ROOT / "tests/lifecycle-test.py").read_text())
        remote = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "remote")
        scenario = next(node for node in tree.body if isinstance(node, ast.With)
                        and ast.literal_eval(node.items[0].context_expr.args[0]).startswith("G5 deterministic activation"))
        cleanup = next(node for node in scenario.body if isinstance(node, ast.Expr)
                       and any(isinstance(part, ast.Constant) and part.value == "rm" for part in ast.walk(node)))
        for status in (0, 7):
            with self.subTest(status=status):
                controller = mock.Mock()
                namespace = {"controller": controller, "shlex": shlex, "failure": "/run/test-only.conf",
                             "ssh": ["bash", "-c", f"cat; exit {status}", "ssh-stdin-fixture"]}
                exec(compile(ast.Module(body=[remote, cleanup], type_ignores=[]), "<cleanup transport>", "exec"), namespace)
                command = controller.succeed.call_args.args[0]
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", command],
                                        input="echo ${PIPESTATUS[0]}\n", capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout, "", "cleanup consumed the driver's return-code query")
                self.assertEqual(controller.succeed.call_args.kwargs.get("timeout"), 60)


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kun operation paths ")
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        for name in ("private key", "known hosts"):
            (self.directory / name).write_text("test fixture, not a credential\n")
        self.args = argparse.Namespace(identity_file=str(self.directory / "private key"),
                                       known_hosts=str(self.directory / "known hosts"),
                                       host="192.0.2.10", user="root", port=2222)
        self.manifest = {"node": {"targetIdentity": "test node '$()"},
                         "disk": {"stablePath": "/dev/disk/by-id/test disk '$()",
                                  "serial": "serial '$()", "minimumBytes": 100}}

    def response(self, *, identity=None, path=None, serial=None, size="100", installed="0"):
        return "\0".join([identity or self.manifest["node"]["targetIdentity"], installed,
                          path or self.manifest["disk"]["stablePath"],
                          serial or self.manifest["disk"]["serial"], size, ""])

    def test_aliases_are_private_and_preserve_caller_files(self):
        with OPS.SSHConnection(self.args) as connection:
            directory = connection.directory
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertTrue(all(not any(c.isspace() for c in arg) for arg in connection.options))
            self.assertEqual((directory / "identity").resolve(), pathlib.Path(self.args.identity_file))
        self.assertFalse(directory.exists())
        self.assertTrue(pathlib.Path(self.args.identity_file).exists())

    def test_probe_sends_only_fixed_script_and_compares_data_locally(self):
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(OPS, "run", return_value=self.response()) as run:
            self.assertFalse(connection.probe(self.manifest))
            argv = run.call_args.args[0]
            self.assertEqual(argv[-3:], ["--", "root@192.0.2.10", "sh -s"])
            self.assertEqual(run.call_args.kwargs["input"], OPS.PROBE_SCRIPT)
            self.assertNotIn(self.manifest["disk"]["stablePath"], OPS.PROBE_SCRIPT)
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertIn("GlobalKnownHostsFile=/dev/null", argv)

    def test_probe_rejects_wrong_identity_disk_serial_capacity_and_shape(self):
        for response in (self.response(identity="wrong"), self.response(path="/dev/wrong"),
                         self.response(serial="wrong"), self.response(size="99"),
                         self.response(size="not a number"), self.response(installed="2"), "truncated"):
            with self.subTest(response=response), OPS.SSHConnection(self.args) as connection:
                with mock.patch.object(OPS, "run", return_value=response), self.assertRaises(OPS.Error):
                    connection.probe(self.manifest)

    def test_wrong_host_key_failure_is_propagated_without_writes(self):
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(
            OPS, "run", side_effect=subprocess.CalledProcessError(255, ["ssh"])) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                connection.probe(self.manifest)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs["input"], OPS.PROBE_SCRIPT)

    def test_target_operation_is_fixed_program_with_json_stdin(self):
        request = {"operation": "inspect", "data": "spaces; $(touch /bad) ' \""}
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(OPS, "run", return_value='{"ok":true}') as run:
            self.assertEqual(connection.target(request), {"ok": True})
            self.assertEqual(run.call_args.args[0][-1], "/run/current-system/sw/bin/kun-deployment-target")
            self.assertEqual(json.loads(run.call_args.kwargs["input"]), request)
            self.assertNotIn(request["data"], " ".join(run.call_args.args[0]))

    def test_invalid_destination_cannot_be_an_ssh_option(self):
        for host in ("-oProxyCommand=anything", "root@other", "host;touch", "host with spaces"):
            with self.subTest(host=host), self.assertRaises(OPS.Error):
                OPS.SSHConnection(argparse.Namespace(**(vars(self.args) | {"host": host})))

    def test_copy_trust_is_scoped_to_receiving_process(self):
        key = "deployment-test:" + "A" * 40 + "+/A="
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(OPS, "run") as run:
            connection.copy_system("/nix/store/test-system", key)
            argv = run.call_args.args[0]
            query = OPS.urllib.parse.urlsplit(argv[3]).query
            self.assertNotIn("+", query)
            for encoded in ("%20", "%2B", "%2F", "%3D"):
                self.assertIn(encoded, query)
            params = dict(
                (OPS.urllib.parse.unquote(name), OPS.urllib.parse.unquote(value))
                for name, value in (field.split("=", 1) for field in query.split("&"))
            )
            self.assertEqual(params["remote-store"], "local")
            self.assertEqual(params["remote-program"],
                "nix-daemon --option require-sigs true --option trusted-public-keys " + key)
            self.assertEqual(argv[:3], ["nix", "copy", "--to"])
            self.assertEqual(argv[-1], "/nix/store/test-system")
            self.assertIn("StrictHostKeyChecking=yes", run.call_args.kwargs["env"]["NIX_SSHOPTS"])
            self.assertEqual(run.call_count, 1)

    def test_copy_rejects_malformed_trust_before_transport(self):
        for key in ("", "key:bad", "key:" + "A" * 43 + "= --option require-sigs false", "key;command:" + "A" * 43 + "="):
            with self.subTest(key=key), OPS.SSHConnection(self.args) as connection, mock.patch.object(OPS, "run") as run:
                with self.assertRaises(OPS.Error):
                    connection.copy_system("/nix/store/test-system", key)
                run.assert_not_called()

    def test_copy_signature_failure_is_not_retried_or_bypassed(self):
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(
            OPS, "run", side_effect=subprocess.CalledProcessError(1, ["nix", "copy"])) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                connection.copy_system("/nix/store/test-system", "deployment-test:" + "A" * 43 + "=")
            self.assertEqual(run.call_count, 1)

    def test_install_rejects_installed_target_before_installer(self):
        self.args.bundle = "unused"
        self.args.cache_public_key = "unused"
        manifest = self.manifest | {"storeRoots": ["/nix/store/test"] * 5}
        with mock.patch.object(OPS, "verify", return_value=(self.directory, manifest)), mock.patch.object(
            OPS, "run", return_value=self.response(installed="1")) as run:
            with self.assertRaisesRegex(OPS.Error, "already installed"):
                OPS.install(self.args)
            self.assertEqual(run.call_count, 1)

    def test_install_passes_noninteractive_strict_ssh_options_to_installer(self):
        self.args.bundle = "unused"
        self.args.cache_public_key = "unused"
        roots = ["/nix/store/test-" + role for role in ("system", "disko", "tools", "installer", "kexec")]
        manifest = self.manifest | {"storeRoots": roots}
        with mock.patch.object(OPS, "verify", return_value=(self.directory, manifest)), mock.patch.object(
            OPS, "run", side_effect=[self.response(), "", self.response(installed="1")]
        ) as run, mock.patch.object(OPS.SSHConnection, "operate") as operate, mock.patch.object(
            OPS.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")
        ):
            OPS.install(self.args)
            argv = run.call_args_list[1].args[0]
            self.assertEqual(argv[0], roots[3] + "/bin/nixos-anywhere")
            self.assertEqual(argv[argv.index("--store-paths") + 1:argv.index("--store-paths") + 3], roots[1::-1])
            self.assertEqual(argv[argv.index("--kexec") + 1], str(self.directory / "kexec.tar.gz"))
            self.assertEqual(argv[argv.index("--ssh-port") + 1], "2222")
            identity = pathlib.Path(argv[argv.index("-i") + 1])
            options = [argv[index + 1] for index, value in enumerate(argv) if value == "--ssh-option"]
            self.assertIn("BatchMode=yes", options)
            self.assertIn("StrictHostKeyChecking=yes", options)
            self.assertIn("GlobalKnownHostsFile=/dev/null", options)
            self.assertIn("UpdateHostKeys=no", options)
            self.assertIn("UserKnownHostsFile=" + str(identity.parent / "known_hosts"), options)
            self.assertEqual(identity.name, "identity")
            self.assertFalse(any(c.isspace() for c in str(identity)))
            self.assertEqual(argv[-1], "root@192.0.2.10")
            self.assertIn("--copy-host-keys", argv)
            self.assertIn("--no-substitute-on-destination", argv)
            operate.assert_called_once_with("install", manifest)

    def test_install_waits_for_reboot_connection_refusal_before_final_probe(self):
        self.args.bundle = self.args.cache_public_key = "unused"
        manifest = self.manifest | {"storeRoots": ["/nix/store/test"] * 5}
        refused = subprocess.CompletedProcess([], 255, "", "ssh: connect to host 192.0.2.10 port 2222: Connection refused\n")
        with mock.patch.object(OPS, "verify", return_value=(self.directory, manifest)), mock.patch.object(
            OPS, "run", side_effect=[self.response(), "", self.response(installed="1")]
        ), mock.patch.object(OPS.subprocess, "run", side_effect=[refused, subprocess.CompletedProcess([], 0, "", "")]) as ssh, mock.patch(
            "time.sleep"
        ) as sleep, mock.patch.object(OPS.SSHConnection, "operate") as operate:
            OPS.install(self.args)
            self.assertEqual(ssh.call_count, 2)
            sleep.assert_called_once()
            argv = ssh.call_args.args[0]
            self.assertEqual(argv[-3:], ["--", "root@192.0.2.10", "true"])
            for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "GlobalKnownHostsFile=/dev/null", "UpdateHostKeys=no"):
                self.assertIn(option, argv)
            self.assertEqual(ssh.call_args.kwargs["env"]["LC_ALL"], "C")
            self.assertLessEqual(ssh.call_args.kwargs["timeout"], 15)
            operate.assert_called_once_with("install", manifest)

    def test_reboot_wait_fails_immediately_on_trust_authentication_or_unknown_error(self):
        for reason in ("Host key verification failed", "Permission denied (publickey)",
                       "REMOTE HOST IDENTIFICATION HAS CHANGED", "Connection closed by remote host",
                       "Permission denied\nssh: connect to host 192.0.2.10 port 2222: Connection refused\n"):
            with self.subTest(reason=reason), OPS.SSHConnection(self.args) as connection, mock.patch.object(
                OPS.subprocess, "run", return_value=subprocess.CompletedProcess([], 255, "", reason)
            ) as ssh, mock.patch("time.sleep") as sleep:
                with self.assertRaises(OPS.Error):
                    connection.wait_for_ssh()
                ssh.assert_called_once()
                sleep.assert_not_called()

    def test_reboot_wait_has_a_total_deadline(self):
        clock = [0.0]
        def refuse(*args, **kwargs):
            clock[0] += kwargs["timeout"]
            return subprocess.CompletedProcess([], 255, "", "ssh: connect to host 192.0.2.10 port 2222: Connection refused\n")
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(OPS.subprocess, "run", side_effect=refuse), mock.patch(
            "time.monotonic", side_effect=lambda: clock[0]
        ), mock.patch("time.sleep", side_effect=lambda duration: clock.__setitem__(0, clock[0] + duration)):
            with self.assertRaisesRegex(OPS.Error, "180 seconds"):
                connection.wait_for_ssh()
        self.assertEqual(clock[0], 180)

    def test_reboot_wait_does_not_retry_an_unclassified_ssh_timeout(self):
        with OPS.SSHConnection(self.args) as connection, mock.patch.object(
            OPS.subprocess, "run", side_effect=subprocess.TimeoutExpired(["ssh"], 10)
        ) as ssh, mock.patch("time.sleep") as sleep:
            with self.assertRaises(OPS.Error):
                connection.wait_for_ssh()
            ssh.assert_called_once()
            sleep.assert_not_called()

    def test_install_rejects_wrong_identity_immediately_after_ssh_recovers(self):
        self.args.bundle = self.args.cache_public_key = "unused"
        manifest = self.manifest | {"storeRoots": ["/nix/store/test"] * 5}
        with mock.patch.object(OPS, "verify", return_value=(self.directory, manifest)), mock.patch.object(
            OPS, "run", side_effect=[self.response(), "", self.response(identity="wrong", installed="1")]
        ) as run, mock.patch.object(OPS.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), mock.patch(
            "time.sleep"
        ) as sleep, mock.patch.object(OPS.SSHConnection, "operate") as operate:
            with self.assertRaisesRegex(OPS.Error, "target identity mismatch"):
                OPS.install(self.args)
            self.assertEqual(run.call_count, 3)
            sleep.assert_not_called()
            operate.assert_not_called()


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kun-target-test.")
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        for name in ("STATE", "RUNTIME", "ROOTS"):
            path = self.root / name
            path.mkdir()
            patch = mock.patch.object(TARGET, name, path)
            patch.start()
            self.addCleanup(patch.stop)
        self.old = {"artifacts": {"system": {"storePath": "/nix/store/" + "a"*32 + "-old"}},
                    "compatibility": {key: "same" for key in ("schema", "ost", "database", "infrastructure", "disk", "network", "maintenance")}}
        self.new = self.old | {"artifacts": {"system": {"storePath": "/nix/store/" + "b"*32 + "-new"}}}
        for name in ("CURRENT", "PROFILE"):
            path = self.root / name
            path.symlink_to(TARGET.system_path(self.old))
            patch = mock.patch.object(TARGET, name, path)
            patch.start()
            self.addCleanup(patch.stop)
        TARGET.atomic_record(TARGET.STATE / "installed-manifest.json", self.old)
        for name, kwargs in (
            ("check_material", {"side_effect": TARGET.system_path}),
            ("check_system", {}), ("activate", {}), ("http_code", {"side_effect": [503, 200]}),
        ):
            patch = mock.patch.object(TARGET, name, **kwargs)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)
        real_read = TARGET.read
        def read(path):
            if path.name == "site.json":
                return {"businessAddress": "192.0.2.10", "ports": {"http": 80}}
            return real_read(path)
        patch = mock.patch.object(TARGET, "read", side_effect=read)
        patch.start()
        self.addCleanup(patch.stop)
        self.events = []
        patch = mock.patch.object(TARGET, "emit", side_effect=self.events.append)
        patch.start()
        self.addCleanup(patch.stop)

    def reply(self):
        event = self.events[-1]
        action = "restore" if event["event"] == "activation-failed" else event["event"]
        return {"action": action, "operationId": event["operationId"]}

    def test_update_commits_only_after_ack_and_preserves_previous_root(self):
        def reply():
            self.assertTrue((TARGET.STATE / "maintenance.json").exists())
            self.assertTrue((TARGET.RUNTIME / "maintenance").exists())
            self.assertEqual(TARGET.read(TARGET.STATE / "installed-manifest.json"), self.old)
            return self.reply()
        with mock.patch.object(TARGET, "receive", side_effect=reply):
            TARGET.operate({"operation": "update", "manifest": self.new})
        self.assertEqual(TARGET.read(TARGET.STATE / "installed-manifest.json"), self.new)
        self.assertEqual(TARGET.read(TARGET.STATE / "previous-manifest.json"), self.old)
        self.assertEqual((TARGET.ROOTS / "previous").readlink(), TARGET.system_path(self.old))
        self.assertFalse((TARGET.RUNTIME / "maintenance").exists())
        self.assertFalse((TARGET.STATE / "maintenance.json").exists())

    def test_disconnect_before_or_after_switch_preserves_fence_and_record(self):
        for acknowledged in (0, 1):
            with self.subTest(acknowledged=acknowledged):
                count = 0
                def reply():
                    nonlocal count
                    count += 1
                    if count > acknowledged:
                        raise TARGET.Error("controller disconnected")
                    return self.reply()
                with mock.patch.object(TARGET, "receive", side_effect=reply), self.assertRaisesRegex(TARGET.Error, "disconnected"):
                    TARGET.operate({"operation": "update", "manifest": self.new})
                self.assertTrue((TARGET.RUNTIME / "maintenance").exists())
                operation = TARGET.read(TARGET.STATE / "maintenance.json")
                self.assertEqual(operation["phase"], "isolating" if acknowledged == 0 else "awaiting-confirmation")
                self.assertEqual(TARGET.read(TARGET.STATE / "installed-manifest.json"), self.old)
                with self.assertRaisesRegex(TARGET.Error, "unfinished"):
                    TARGET.operate({"operation": "update", "manifest": self.new})
                (TARGET.STATE / "maintenance.json").unlink()
                self.http_code.side_effect = [503, 200]

    def test_failed_activation_restores_only_with_live_controller_ack(self):
        self.activate.side_effect = [TARGET.Error("activation failed"), None]
        with mock.patch.object(TARGET, "receive", side_effect=self.reply):
            TARGET.operate({"operation": "update", "manifest": self.new})
        self.assertEqual(self.activate.call_args_list, [mock.call(self.new), mock.call(self.old)])
        self.assertEqual(self.events[-1]["event"], "failed-restored")
        self.assertEqual(TARGET.read(TARGET.STATE / "installed-manifest.json"), self.old)
        self.assertFalse((TARGET.RUNTIME / "maintenance").exists())

    def test_activation_timeout_is_uncertain_and_never_auto_restores(self):
        self.activate.side_effect = subprocess.TimeoutExpired("switch", 180)
        with mock.patch.object(TARGET, "receive", side_effect=self.reply), self.assertRaisesRegex(TARGET.Error, "uncertain"):
            TARGET.operate({"operation": "update", "manifest": self.new})
        self.assertEqual(self.activate.call_count, 1)
        self.assertTrue((TARGET.STATE / "maintenance.json").exists())
        self.assertTrue((TARGET.RUNTIME / "maintenance").exists())

    def test_rollback_selects_supplied_bundle_not_installed_record(self):
        with mock.patch.object(TARGET, "receive", side_effect=self.reply):
            TARGET.operate({"operation": "rollback", "manifest": self.new})
        self.activate.assert_called_once_with(self.new)

    def test_recover_requires_matching_old_bundle(self):
        with mock.patch.object(TARGET, "receive", side_effect=TARGET.Error("disconnect")), self.assertRaises(TARGET.Error):
            TARGET.operate({"operation": "update", "manifest": self.new})
        with self.assertRaisesRegex(TARGET.Error, "recovery bundle"):
            TARGET.operate({"operation": "recover", "manifest": self.new})
        self.http_code.side_effect = [503, 200]
        with mock.patch.object(TARGET, "receive", side_effect=self.reply):
            TARGET.operate({"operation": "recover", "manifest": self.old})
        self.activate.assert_called_once_with(self.old)
        self.assertFalse((TARGET.STATE / "maintenance.json").exists())

    def test_incompatibility_rejects_before_fencing(self):
        with self.assertRaisesRegex(TARGET.Error, "incompatible"):
            TARGET.operate({"operation": "update", "manifest": self.new | {"compatibility": {}}})
        self.assertFalse((TARGET.STATE / "maintenance.json").exists())
        self.activate.assert_not_called()
        self.assertFalse(OPS.compatible({"compatibility": {}}, {"compatibility": {}}))

    def test_missing_old_material_rejects_before_creating_operation(self):
        def material(manifest):
            if manifest == self.old:
                raise TARGET.Error("previous system material is missing")
            return TARGET.system_path(manifest)
        self.check_material.side_effect = material
        with self.assertRaisesRegex(TARGET.Error, "material is missing"):
            TARGET.operate({"operation": "update", "manifest": self.new})
        self.assertFalse((TARGET.STATE / "maintenance.json").exists())
        self.assertFalse((TARGET.RUNTIME / "maintenance").exists())
        self.activate.assert_not_called()

    def test_target_lock_rejects_second_modifier(self):
        with (TARGET.STATE / "operation.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with mock.patch.object(TARGET, "receive", return_value={"operation": "update"}), mock.patch.object(TARGET, "operate") as operate, mock.patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(TARGET.main(), 1)
                operate.assert_not_called()

    def test_atomic_record_is_private_and_never_truncates_existing_on_failure(self):
        record = TARGET.STATE / "example.json"
        TARGET.atomic_record(record, {"old": True})
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        with mock.patch.object(TARGET.os, "replace", side_effect=OSError("write failure")), self.assertRaises(OSError):
            TARGET.atomic_record(record, {"new": True})
        self.assertEqual(TARGET.read(record), {"old": True})
        self.assertEqual(list(TARGET.STATE.glob(".record-*")), [])


class InstallationReadinessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="kun-install-ready.")
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.manifest = {"artifacts": {"system": {"storePath": "/nix/store/" + "a" * 32 + "-system"}},
                         "software": {"packages": {"kun": {"storePath": str(self.root / "package")}}}}
        self.system = TARGET.system_path(self.manifest)
        for name in ("STATE", "RUNTIME", "ROOTS", "CURRENT", "PROFILE"):
            path = self.root / name
            if name in ("CURRENT", "PROFILE"):
                path.symlink_to(self.system)
            else:
                path.mkdir()
            self.patch(TARGET, name, path)
        self.patch(TARGET, "check_material", side_effect=lambda manifest: self.system)
        self.now = 0.0
        self.events = []
        self.calls = []
        self.snapshots = [self.units()]
        self.ready = [200]
        self.public_code = 503
        self.query_cost = 0.0
        self.readiness_error = None
        self.patch(TARGET.time, "monotonic", side_effect=lambda: self.now)
        self.sleep = self.patch(TARGET.time, "sleep", side_effect=self.advance)
        self.patch(TARGET, "run", side_effect=self.run_command)
        self.patch(TARGET, "http_code", side_effect=self.http)
        self.patch(TARGET, "emit", side_effect=self.events.append)
        self.patch(TARGET, "receive", side_effect=lambda: {"action": self.events[-1]["event"], "operationId": self.events[-1]["operationId"]})
        original_read_text = pathlib.Path.read_text
        system = self.system
        def read_text(path, *args, **kwargs):
            if str(path) == "/boot/loader/loader.conf":
                return "default fixture.conf\n"
            if str(path) == "/boot/loader/entries/fixture.conf":
                return f"options init={system}/init\n"
            if str(path).endswith("/etc/kun-deployment/site.json"):
                return json.dumps({"businessAddress": "192.0.2.10", "ports": {"http": 80, "kun": 10584}})
            return original_read_text(path, *args, **kwargs)
        self.patch(pathlib.Path, "read_text", read_text)
        original_resolve = pathlib.Path.resolve
        self.exe = self.root / "package/bin/kun"
        def resolve(path, *args, **kwargs):
            if str(path) == "/proc/123/exe":
                return self.exe
            return original_resolve(path, *args, **kwargs)
        self.patch(pathlib.Path, "resolve", resolve)

    def patch(self, owner, name, *args, **kwargs):
        patch = mock.patch.object(owner, name, *args, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def advance(self, seconds):
        self.now += seconds

    def units(self, starting=False):
        return [{"Id": name, "LoadState": "loaded", "ActiveState": active, "SubState": sub,
                 "Result": "success", "ExecMainStatus": "0", "MainPID": pid, "Job": job}
                for name, active, sub, pid, job in (
                    ("kun.service", "inactive" if starting else "active", "dead" if starting else "running", "0" if starting else "123", "268" if starting else ""),
                    ("kun-surrealdb.service", "activating" if starting else "active", "start-post" if starting else "running", "1095", "270" if starting else ""),
                    ("kun-module-init.service", "inactive", "dead", "0", "269" if starting else ""))]

    def run_command(self, argv, **kwargs):
        self.calls.append(argv)
        if "--value" in argv:
            return self.snapshots[0][0]["MainPID"]
        self.assertEqual(argv[:2], ["systemctl", "show"])
        self.assertGreater(kwargs["timeout"], 0)
        self.assertLessEqual(kwargs["timeout"], 120 - self.now)
        self.advance(min(self.query_cost, kwargs["timeout"]))
        units = self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]
        return "\n\n".join("\n".join(f"{k}={v}" for k, v in unit.items()) for unit in units)

    def http(self, url, **kwargs):
        if kwargs:
            self.assertGreater(kwargs["timeout"], 0)
            self.assertLessEqual(kwargs["timeout"], 120 - self.now)
        if url.endswith("/health/ready"):
            if self.readiness_error:
                raise self.readiness_error
            code = self.ready.pop(0) if len(self.ready) > 1 else self.ready[0]
            if code != 200:
                self.assertEqual(self.events, [])
                self.assertTrue((TARGET.RUNTIME / "maintenance").exists())
            return code
        return 200 if url.endswith("/status.json") else self.public_code

    def install(self):
        TARGET.operate({"operation": "install", "manifest": self.manifest})

    def assert_isolated(self):
        self.assertTrue((TARGET.RUNTIME / "maintenance").exists())
        self.assertTrue((TARGET.STATE / "maintenance.json").exists())
        self.assertFalse((TARGET.STATE / "installed-manifest.json").exists())
        self.assertEqual(self.events, [])

    def test_starting_then_ready_confirms_only_after_health(self):
        self.snapshots = [self.units(starting=True), self.units()]
        self.ready = [503, 200]
        self.install()
        self.assertGreater(self.sleep.call_count, 0)
        self.assertEqual([e["event"] for e in self.events], ["isolated", "switched", "complete"])
        self.assertEqual(TARGET.read(TARGET.STATE / "installed-manifest.json"), self.manifest)
        self.assertFalse((TARGET.RUNTIME / "maintenance").exists())

    def test_failed_missing_or_uninterpretable_units_stop_immediately(self):
        for field, value in (("ActiveState", "failed"), ("LoadState", "not-found"), ("Result", "exit-code"), ("MainPID", "unknown")):
            with self.subTest(field=field):
                self.snapshots = [self.units()]
                self.snapshots[0][1][field] = value
                with self.assertRaises(TARGET.Error):
                    self.install()
                self.assert_isolated()
                self.sleep.assert_not_called()
                (TARGET.STATE / "maintenance.json").unlink()

    def test_deadline_bounds_slow_queries_and_preserves_isolation(self):
        self.snapshots = [self.units(starting=True)]
        self.query_cost = 119.5
        with self.assertRaisesRegex(TARGET.Error, "timed out"):
            self.install()
        self.assertLessEqual(self.now, 120)
        self.assert_isolated()

    def test_missing_or_malformed_job_stops_immediately(self):
        for job in (None, "unknown", " ", "123 garbage", "-1", "1.0"):
            with self.subTest(job=job):
                self.snapshots = [self.units()]
                if job is None:
                    del self.snapshots[0][1]["Job"]
                else:
                    self.snapshots[0][1]["Job"] = job
                with self.assertRaises(TARGET.Error):
                    self.install()
                self.assert_isolated()
                self.sleep.assert_not_called()
                (TARGET.STATE / "maintenance.json").unlink()

    def test_identity_executable_or_isolation_mismatch_is_not_retried(self):
        for kind in ("profile", "executable", "isolation"):
            with self.subTest(kind=kind):
                if kind == "profile":
                    TARGET.PROFILE.unlink()
                    TARGET.PROFILE.symlink_to(self.root / "wrong-system")
                elif kind == "executable":
                    self.exe = self.root / "wrong-executable"
                else:
                    self.public_code = 200
                with self.assertRaises(TARGET.Error):
                    self.install()
                self.assert_isolated()
                self.sleep.assert_not_called()
                (TARGET.STATE / "maintenance.json").unlink()
                TARGET.PROFILE.unlink()
                TARGET.PROFILE.symlink_to(self.system)
                self.exe = self.root / "package/bin/kun"


class PackagedMaterialTests(unittest.TestCase):
    def test_native_nar_fields_added_by_builder_do_not_change_packaged_identity(self):
        package = {"name": "kun", "version": "3.0.0", "storePath": "/nix/store/" + "b"*32 + "-kun"}
        metadata = {"node": {"targetIdentity": "fixture"}, "software": {
            "commit": "fixture-commit", "version": "3.0.0", "packages": {"kun": package}}}
        manifest = json.loads(json.dumps(metadata))
        manifest["software"]["packages"]["kun"].update({"narHash": "sha256-fixture", "narSize": 100, "closureSize": 200})
        manifest["artifacts"] = {"system": {"storePath": "/nix/store/" + "a"*32 + "-system"}}
        with mock.patch.object(TARGET, "read", return_value=metadata), mock.patch.object(pathlib.Path, "read_text", return_value="fixture\n"), mock.patch.object(TARGET, "run"):
            self.assertEqual(TARGET.check_material(manifest), TARGET.system_path(manifest))
            manifest["software"]["packages"]["kun"]["storePath"] = "/nix/store/" + "c"*32 + "-wrong"
            with self.assertRaisesRegex(TARGET.Error, "packaged system"):
                TARGET.check_material(manifest)


if __name__ == "__main__":
    unittest.main()
