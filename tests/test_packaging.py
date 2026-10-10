import argparse
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid
from unittest import mock

sys.dont_write_bytecode = True

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("deployment_ops", ROOT / "tools" / "ops.py")
OPS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(OPS)
ROLES = ("system", "disko", "tools", "installer", "kexec")


def command(*argv, **kwargs):
    return subprocess.run(argv, check=True, text=True, stdout=subprocess.PIPE, **kwargs).stdout.strip()


def write_manifest(bundle, root, public):
    material = OPS.path_material([root], OPS.file_cache_uri(bundle / "cache"))[root]
    artifact = {"storePath": root, **material}
    manifest = {
        "schemaVersion": 2,
        "site": "fixture",
        "topology": "small-1",
        "node": {"name": "fixture", "system": "x86_64-linux", "targetIdentity": "fixture"},
        "disk": {}, "network": {}, "ssh": {}, "software": {}, "infrastructure": {}, "compatibility": {},
        "artifacts": {role: artifact for role in ROLES},
        "storeRoots": [root for _ in ROLES],
        "trustedCachePublicKey": public,
        "payloads": {},
    }
    for path in sorted(p for p in bundle.rglob("*") if p.is_file()):
        manifest["payloads"][path.relative_to(bundle).as_posix()] = OPS.sha(path)
    OPS.dump(bundle / "manifest.json", manifest)


class PackagingTests(unittest.TestCase):
    @classmethod
    def cleanup_class(cls):
        secret = getattr(cls, "secret", None)
        if secret is not None and secret.exists():
            subprocess.run(["shred", "-u", str(secret)], check=True)
        temp = getattr(cls, "temp", None)
        if temp is not None and temp.exists():
            OPS.remove_tree(temp)
        build_temp = getattr(cls, "build_temp", None)
        if build_temp is not None and build_temp.exists():
            OPS.remove_tree(build_temp)

    @classmethod
    def setUpClass(cls):
        cls.temp = pathlib.Path(tempfile.mkdtemp(prefix="kun packaging tests "))
        cls.addClassCleanup(cls.cleanup_class)
        cls.build_temp = pathlib.Path(tempfile.mkdtemp(prefix="kun-build-tests."))
        cls.secret = cls.temp / "cache secret"
        cls.public_file = cls.temp / "cache public"
        cls.secret.write_text(command("nix", "key", "generate-secret", "--key-name", "kun-fixture-1") + "\n")
        cls.secret.chmod(0o600)
        cls.public = command("nix", "key", "convert-secret-to-public", input=cls.secret.read_text())
        cls.public_file.write_text(cls.public + "\n")
        cls.marker = cls.temp / "packaged code ran"
        fixture_flake = cls.build_flake()
        cls.store_root = command("nix", "build", "--offline", "--no-link", "--print-out-paths", f"path:{fixture_flake}#test-small-1-system")
        cls.base = cls.temp / "base" / "kun-release"
        cache = cls.base / "cache"
        cache.mkdir(parents=True)
        uri = OPS.file_cache_uri(cache, cls.secret)
        command("nix", "copy", "--to", uri, cls.store_root)
        (cls.base / "store-roots").write_text("".join(f"{role}\t{cls.store_root}\n" for role in ROLES))
        (cls.base / "cache-public-key").write_text(cls.public + "\n")
        (cls.base / "kexec.tar.gz").write_bytes(b"fixture kexec")
        write_manifest(cls.base, cls.store_root, cls.public)

    def setUp(self):
        self.case = self.temp / ("case " + uuid.uuid4().hex) / "kun-release"
        shutil.copytree(self.base, self.case)

    def tearDown(self):
        if self.case.parent.exists(): OPS.remove_tree(self.case.parent)
        self.marker.unlink(missing_ok=True)

    def args(self, *, public=None, import_store=False):
        return argparse.Namespace(bundle=str(self.case), cache_public_key=str(public or self.public_file), import_store=import_store)

    def refresh_payload(self, relative):
        manifest = OPS.load(self.case / "manifest.json")
        manifest["payloads"][relative] = OPS.sha(self.case / relative)
        OPS.dump(self.case / "manifest.json", manifest)

    def archive(self, source=None):
        archive = self.temp / ("archive " + uuid.uuid4().hex + ".tar.gz")
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(source or self.case, arcname="kun-release")
        digest = archive.with_suffix(".sha256")
        digest.write_text(OPS.sha(archive) + "\n")
        self.addCleanup(archive.unlink, missing_ok=True)
        self.addCleanup(digest.unlink, missing_ok=True)
        return archive, digest

    @classmethod
    def build_flake(cls, *, missing_material=False):
        flake = cls.build_temp / uuid.uuid4().hex
        flake.mkdir()
        packages = (
            '{ missing = { storePath = "/nix/store/00000000000000000000000000000000-missing"; }; }'
            if missing_material else "{}"
        )
        source = """{
  inputs.nixpkgs.url = @NIXPKGS@;
  outputs = { self, nixpkgs }:
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
      inherit (import ./packaging-fixtures.nix { inherit pkgs; }) fixture kexec;
    in {
      packages.x86_64-linux = {
        test-small-1-system = fixture;
        test-small-1-disko = fixture;
        deployment-tools = fixture;
        nixos-anywhere-strict = fixture;
        kexec-installer = kexec;
      };
      deploymentManifests.test-small-1 = {
        schemaVersion = 2;
        site = "fixture-build";
        topology = "small-1";
        node = { name = "fixture"; system = "x86_64-linux"; targetIdentity = "fixture"; };
        disk = { };
        network = { };
        ssh = { };
        software = { packages = @PACKAGES@; };
        infrastructure = { };
        compatibility = { };
      };
    };
}
"""
        replacements = {
            "@NIXPKGS@": json.dumps("path:" + os.environ["KUN_TEST_NIXPKGS"]),
            "@PACKAGES@": packages,
        }
        for needle, value in replacements.items():
            source = source.replace(needle, value)
        (flake / "flake.nix").write_text(source)
        (flake / "flake.lock").write_text(json.dumps({
            "nodes": {
                "nixpkgs": {
                    "locked": {
                        "narHash": "sha256-lrp67w8AulE9Ks53n27I45ADSzbOCn4H+CNW1Ck8B+8=",
                        "path": os.environ["KUN_TEST_NIXPKGS"],
                        "type": "path",
                    },
                    "original": {
                        "path": os.environ["KUN_TEST_NIXPKGS"],
                        "type": "path",
                    },
                },
                "root": {"inputs": {"nixpkgs": "nixpkgs"}},
            },
            "root": "root",
            "version": 7,
        }, indent=2) + "\n")
        shutil.copy2(ROOT / "tests" / "packaging-fixture.nix", flake / "packaging-fixture.nix")
        shutil.copy2(ROOT / "tests" / "packaging-fixtures.nix", flake / "packaging-fixtures.nix")
        return flake

    def run_build(self, flake, output, digest, bootstrap):
        return subprocess.run([
            sys.executable, "-B", str(ROOT / "tools" / "ops.py"), "build",
            "--flake", f"path:{flake}",
            "--cache-signing-key", str(self.secret),
            "--cache-public-key", str(self.public_file),
            "--output", str(output),
            "--digest-output", str(digest),
            "--bootstrap-output", str(bootstrap),
        ], env={**os.environ, "TMPDIR": str(self.temp)}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_run_executes_without_capture(self):
        with mock.patch.object(OPS.subprocess, "run") as called:
            called.return_value.stdout = "ignored"
            self.assertIsNone(OPS.run(["observable"]))
            called.assert_called_once()

    def test_remove_tree_does_not_chmod_external_links(self):
        owned = self.temp / ("owned " + uuid.uuid4().hex)
        outside = self.temp / ("outside " + uuid.uuid4().hex)
        owned.mkdir()
        outside.mkdir()
        external_file = outside / "material"
        external_file.write_text("material")
        external_file.chmod(0o400)
        (owned / "directory-link").symlink_to(outside, target_is_directory=True)
        os.link(external_file, owned / "file-hardlink")

        OPS.remove_tree(owned)

        self.assertTrue(external_file.exists())
        self.assertEqual(external_file.stat().st_mode & 0o777, 0o400)
        OPS.remove_tree(outside)

    def test_real_signed_cache_accepts_legitimate_nar_symlink_and_imports(self):
        destination = self.temp / ("destination " + uuid.uuid4().hex)
        with mock.patch.dict(os.environ, {"NIX_REMOTE": f"local?root={destination}"}):
            OPS.verify(self.args(import_store=True))
        imported = destination / self.store_root.removeprefix("/") / "share" / "legitimate-link"
        self.assertTrue(imported.is_symlink())
        OPS.remove_tree(destination)

    def test_packaged_verifier_checks_the_native_fixture(self):
        tools = os.environ["KUN_TEST_TOOLS"]
        result = subprocess.run([
            str(pathlib.Path(tools) / "bin" / "deployment-ops"), "verify",
            "--bundle", str(self.case),
            "--cache-public-key", str(self.public_file),
        ], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_v1_and_non_small_1_bundles_are_rejected(self):
        manifest = OPS.load(self.case / "manifest.json")
        for field, value in (("schemaVersion", 1), ("topology", "small-2")):
            with self.subTest(field=field):
                changed = manifest | {field: value}
                OPS.dump(self.case / "manifest.json", changed)
                with self.assertRaisesRegex(OPS.Error, "manifest shape or topology"):
                    OPS.verify(self.args())
        OPS.dump(self.case / "manifest.json", manifest)
        archive = self.temp / ("v1-" + uuid.uuid4().hex + ".tar.gz")
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(self.case, arcname="kun-small-1")
        self.addCleanup(archive.unlink, missing_ok=True)
        with self.assertRaisesRegex(OPS.Error, "archive member"):
            OPS.validate_archive(archive)

    def test_wrong_key_and_missing_signature_fail_closed(self):
        other_secret = self.temp / ("other " + uuid.uuid4().hex)
        other_public = other_secret.with_suffix(".pub")
        other_secret.write_text(command("nix", "key", "generate-secret", "--key-name", "wrong-1") + "\n")
        other_secret.chmod(0o600)
        other_public.write_text(command("nix", "key", "convert-secret-to-public", input=other_secret.read_text()) + "\n")
        self.addCleanup(subprocess.run, ["shred", "-u", str(other_secret)], check=False)
        wrong = other_public.read_text().strip()
        (self.case / "cache-public-key").write_text(wrong + "\n")
        manifest = OPS.load(self.case / "manifest.json"); manifest["trustedCachePublicKey"] = wrong
        manifest["payloads"]["cache-public-key"] = OPS.sha(self.case / "cache-public-key"); OPS.dump(self.case / "manifest.json", manifest)
        with self.assertRaises(subprocess.CalledProcessError): OPS.verify(self.args(public=other_public))
        OPS.remove_tree(self.case); shutil.copytree(self.base, self.case)
        narinfo = next((self.case / "cache").glob("*.narinfo"))
        narinfo.write_text("\n".join(line for line in narinfo.read_text().splitlines() if not line.startswith("Sig:")) + "\n")
        self.refresh_payload(narinfo.relative_to(self.case).as_posix())
        with self.assertRaises(subprocess.CalledProcessError): OPS.verify(self.args())

    def test_corrupt_nar_is_rejected_by_native_content_check(self):
        nar = next((self.case / "cache" / "nar").iterdir())
        data = bytearray(nar.read_bytes()); data[len(data)//2] ^= 1; nar.write_bytes(data)
        self.refresh_payload(nar.relative_to(self.case).as_posix())
        with self.assertRaises(subprocess.CalledProcessError): OPS.verify(self.args())

    def test_missing_or_mismatched_native_material_is_rejected(self):
        manifest = OPS.load(self.case / "manifest.json")
        manifest["artifacts"]["system"].pop("narSize")
        OPS.dump(self.case / "manifest.json", manifest)
        with self.assertRaisesRegex(OPS.Error, "material identity"):
            OPS.verify(self.args())

        OPS.remove_tree(self.case)
        shutil.copytree(self.base, self.case)
        manifest = OPS.load(self.case / "manifest.json")
        manifest["artifacts"]["system"]["narHash"] = "sha256:" + "0" * 52
        OPS.dump(self.case / "manifest.json", manifest)
        with self.assertRaisesRegex(OPS.Error, "material identity"):
            OPS.verify(self.args())

    def test_missing_extra_symlink_and_hardlink_payloads_are_rejected(self):
        (self.case / "kexec.tar.gz").unlink()
        with self.assertRaises(OPS.Error): OPS.safe_bundle(self.case)
        shutil.copytree(self.base, self.case, dirs_exist_ok=True)
        extra = self.case / "extra"; extra.write_text("extra")
        manifest = OPS.load(self.case / "manifest.json"); manifest["payloads"]["extra"] = OPS.sha(extra); OPS.dump(self.case / "manifest.json", manifest)
        with self.assertRaises(OPS.Error): OPS.safe_bundle(self.case)
        extra.unlink(); manifest["payloads"].pop("extra"); OPS.dump(self.case / "manifest.json", manifest)
        (self.case / "unsafe-link").symlink_to("kexec.tar.gz")
        with self.assertRaises(OPS.Error): OPS.safe_bundle(self.case)
        (self.case / "unsafe-link").unlink(); os.link(self.case / "kexec.tar.gz", self.case / "unsafe-hardlink")
        with self.assertRaises(OPS.Error): OPS.safe_bundle(self.case)

    def test_bootstrap_checks_hash_before_extracting_or_running_code(self):
        archive, digest = self.archive()
        with archive.open("ab") as stream: stream.write(b"corruption")
        result = subprocess.run([str(ROOT / "tools" / "bootstrap.sh"), str(archive), str(digest), str(self.public_file)], env={**os.environ, "KUN_TEST_MARKER": str(self.marker)}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.marker.exists())
        self.assertNotIn("preserved bootstrap staging", result.stderr)

    def test_bootstrap_rejects_traversal_and_abnormal_nodes(self):
        archive = self.temp / ("unsafe " + uuid.uuid4().hex + ".tar.gz")
        with tarfile.open(archive, "w:gz") as tf:
            info = tarfile.TarInfo("kun-release/../escape"); info.size = 1; tf.addfile(info, io.BytesIO(b"x"))
            link = tarfile.TarInfo("kun-release/link"); link.type = tarfile.SYMTYPE; link.linkname = "/tmp/escape"; tf.addfile(link)
        digest = archive.with_suffix(".sha256"); digest.write_text(OPS.sha(archive) + "\n")
        result = subprocess.run([str(ROOT / "tools" / "bootstrap.sh"), str(archive), str(digest), str(self.public_file)], env={**os.environ, "KUN_TEST_MARKER": str(self.marker)}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(result.returncode, 0); self.assertFalse(self.marker.exists())
        archive.unlink(); digest.unlink()

    def test_bootstrap_imports_then_invokes_packaged_tool_with_space_paths(self):
        archive, digest = self.archive()
        destination = self.temp / ("bootstrap destination " + uuid.uuid4().hex)
        self.assertFalse((destination / self.store_root.removeprefix("/")).exists())
        result = subprocess.run([str(ROOT / "tools" / "bootstrap.sh"), str(archive), str(digest), str(self.public_file)], env={**os.environ, "KUN_TEST_MARKER": str(self.marker), "NIX_REMOTE": f"local?root={destination}"}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.marker.read_text(), "invoked")
        OPS.remove_tree(destination)

    def test_build_cli_publishes_verified_outputs_without_secret_material(self):
        flake = self.build_flake()
        delivery = self.case / "delivery"
        archive = delivery / "kun-release.tar.gz"
        digest = delivery / "kun-release.tar.gz.sha256"
        bootstrap = delivery / "deployment-bootstrap"
        staging_before = set(self.temp.glob("kun-release.*"))

        result = self.run_build(flake, archive, digest, bootstrap)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(self.temp.glob("kun-release.*")), staging_before)
        self.assertEqual(digest.read_text(), OPS.sha(archive) + "\n")
        OPS.validate_archive(archive)
        self.assertEqual(bootstrap.read_bytes(), (ROOT / "tools" / "bootstrap.sh").read_bytes())
        self.assertEqual(bootstrap.stat().st_mode & 0o777, 0o555)
        secret = self.secret.read_bytes().strip()
        self.assertNotIn(secret, digest.read_bytes())
        self.assertNotIn(secret, bootstrap.read_bytes())
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                if member.isfile():
                    self.assertNotIn(secret, tf.extractfile(member).read())

    def test_build_cli_rejects_output_collisions_before_staging(self):
        output = self.case / "collision"
        staging_before = set(self.temp.glob("kun-release.*"))

        result = self.run_build(self.case, output, output, self.case / "bootstrap")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("release output paths must be distinct", result.stderr)
        self.assertEqual(set(self.temp.glob("kun-release.*")), staging_before)
        self.assertFalse(output.exists())

    def test_build_failure_preserves_owned_non_secret_staging(self):
        flake = self.build_flake(missing_material=True)
        delivery = self.case / "failed delivery"

        result = self.run_build(
            flake,
            delivery / "kun-release.tar.gz",
            delivery / "kun-release.tar.gz.sha256",
            delivery / "deployment-bootstrap",
        )

        self.assertNotEqual(result.returncode, 0)
        match = re.search(r"^preserved release staging: (.+)$", result.stderr, re.MULTILINE)
        self.assertIsNotNone(match, result.stderr)
        staging = pathlib.Path(match.group(1))
        self.assertEqual(staging.parent, self.temp)
        self.assertTrue(staging.is_dir())
        secret = self.secret.read_bytes().strip()
        for path in staging.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret, path.read_bytes())
        self.assertFalse(delivery.exists())


if __name__ == "__main__":
    unittest.main()
