import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import plistlib
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).parents[1] / "utils" / "macos-service-account"
LOADER = importlib.machinery.SourceFileLoader("macos_service_account", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
msa = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(msa)


def make_plist(attrs):
    raw = {f"dsAttrTypeStandard:{k}": v for k, v in attrs.items()}
    return plistlib.dumps(raw).decode("utf-8")


class FakeProcResult:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeOpenDirectory:
    """In-memory mock of macOS dscl/dseditgroup for unit tests."""

    def __init__(self):
        self.users = {
            "root": {
                "UniqueID": ["0"],
                "PrimaryGroupID": ["0"],
                "RealName": ["System Administrator"],
                "NFSHomeDirectory": ["/var/root"],
                "UserShell": ["/bin/sh"],
                "IsHidden": ["0"],
            },
            "alice": {
                "UniqueID": ["501"],
                "PrimaryGroupID": ["20"],
                "RealName": ["Alice"],
                "NFSHomeDirectory": ["/Users/alice"],
                "UserShell": ["/bin/zsh"],
                "IsHidden": ["0"],
            },
            "hidden-admin": {
                "UniqueID": ["502"],
                "PrimaryGroupID": ["20"],
                "RealName": ["Hidden Admin"],
                "NFSHomeDirectory": ["/var/empty"],
                "UserShell": ["/bin/zsh"],
                "IsHidden": ["1"],
            },
            "_apple": {
                "UniqueID": ["205"],
                "PrimaryGroupID": ["205"],
                "RealName": ["Apple Daemon"],
                "NFSHomeDirectory": ["/var/empty"],
                "UserShell": ["/usr/bin/false"],
                "IsHidden": ["1"],
            },
            "existing-svc": {
                "UniqueID": ["400"],
                "PrimaryGroupID": ["400"],
                "RealName": ["Existing Service"],
                "NFSHomeDirectory": ["/var/empty"],
                "UserShell": ["/usr/bin/false"],
                "IsHidden": ["1"],
            },
        }
        self.groups = {
            "wheel": {"PrimaryGroupID": ["0"], "GroupMembership": ["root"]},
            "daemon": {"PrimaryGroupID": ["1"], "GroupMembership": []},
            "staff": {"PrimaryGroupID": ["20"], "GroupMembership": ["alice"]},
            "admin": {"PrimaryGroupID": ["80"], "GroupMembership": ["root"]},
            "existing-svc": {"PrimaryGroupID": ["400"], "GroupMembership": []},
        }
        self.calls = []
        self.fail_on = None

    def run(self, cmd, text=True, capture_output=True):
        self.calls.append(list(cmd))
        if self.fail_on and self.fail_on(cmd):
            return FakeProcResult(2, "", "injected failure")
        exe = cmd[0]
        if exe == msa.DSCL:
            return self._handle_dscl(cmd[1:])
        if exe == msa.DSEDITGROUP:
            return self._handle_dseditgroup(cmd[1:])
        raise AssertionError(f"unexpected command: {cmd}")

    def _handle_dscl(self, args):
        plist = False
        if args[0] == "-plist":
            plist = True
            args = args[1:]
        assert args[0] == "."
        op = args[1]
        path = args[2]

        if op == "-list":
            attr = args[3] if len(args) > 3 else None
            if path == "/Users":
                if attr == "UniqueID":
                    lines = [f"{u:<24} {d['UniqueID'][0]}" for u, d in self.users.items()]
                else:
                    lines = list(self.users.keys())
                return FakeProcResult(0, "\n".join(lines) + "\n")
            if path == "/Groups":
                if attr == "PrimaryGroupID":
                    lines = [f"{g:<24} {d['PrimaryGroupID'][0]}" for g, d in self.groups.items()]
                else:
                    lines = list(self.groups.keys())
                return FakeProcResult(0, "\n".join(lines) + "\n")

        if op == "-read":
            kind, name = path.strip("/").split("/", 1)
            store = self.users if kind == "Users" else self.groups
            if name not in store:
                return FakeProcResult(56, "", f"eDSRecordNotFound: {path}")
            if plist:
                return FakeProcResult(0, make_plist(store[name]))
            return FakeProcResult(0, "")

        if op == "-create":
            kind, name = path.strip("/").split("/", 1)
            store = self.users if kind == "Users" else self.groups
            rec = store.setdefault(name, {})
            if len(args) == 5:
                attr, val = args[3], args[4]
                rec[attr] = [val]
            return FakeProcResult(0, "")

        if op == "-delete":
            kind, name = path.strip("/").split("/", 1)
            store = self.users if kind == "Users" else self.groups
            if name not in store:
                return FakeProcResult(56, "", f"eDSRecordNotFound: {path}")
            del store[name]
            return FakeProcResult(0, "")

        raise AssertionError(f"unhandled dscl op: {args}")

    def _handle_dseditgroup(self, args):
        action = args[args.index("-o") + 1]
        assert action == "edit"
        grp = args[-1]
        if grp not in self.groups:
            return FakeProcResult(1, "", f"group not found: {grp}")
        members = self.groups[grp].setdefault("GroupMembership", [])
        if "-a" in args:
            user = args[args.index("-a") + 1]
            if user not in members:
                members.append(user)
        elif "-d" in args:
            user = args[args.index("-d") + 1]
            if user in members:
                members.remove(user)
        return FakeProcResult(0, "")


def run_cli(argv, od, euid=0):
    stdout = io.StringIO()
    stderr = io.StringIO()

    def factory(dry_run=False):
        return msa.CommandRunner(
            dry_run=dry_run,
            run_fn=od.run,
            geteuid_fn=lambda: euid,
        )

    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        rc = msa.main(argv, runner_factory=factory)
    return rc, stdout.getvalue(), stderr.getvalue()


class TestMacosServiceAccount(unittest.TestCase):
    def test_add_auto_allocates_uid_gid_and_group(self):
        od = FakeOpenDirectory()
        rc, out, err = run_cli(
            ["add", "runner-svc", "--real-name", "Runner Service", "--json"],
            od,
        )
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(data["uid"], 401)
        self.assertEqual(data["gid"], 401)
        self.assertEqual(data["created_group"], "runner-svc")
        self.assertEqual(od.users["runner-svc"]["UniqueID"], ["401"])
        self.assertEqual(od.users["runner-svc"]["IsHidden"], ["1"])
        self.assertEqual(od.groups["runner-svc"]["PrimaryGroupID"], ["401"])

    def test_dry_run_mode_purity_for_all_mutating_commands(self):
        od = FakeOpenDirectory()
        users_before = copy.deepcopy(od.users)
        groups_before = copy.deepcopy(od.groups)

        for argv in (
            ["add", "runner-svc", "--dry-run", "--json"],
            ["modify", "existing-svc", "--real-name", "New", "--dry-run", "--json"],
            ["remove", "existing-svc", "--remove-group", "--dry-run", "--json"],
        ):
            od.calls.clear()
            rc, out, err = run_cli(argv, od, euid=501)
            self.assertEqual(rc, 0, f"{argv}: {err}")
            self.assertTrue(json.loads(out)["dry_run"])
            self.assertEqual(od.users, users_before)
            self.assertEqual(od.groups, groups_before)
            mutating = [
                c for c in od.calls
                if "-create" in c or "-delete" in c or c[0] == msa.DSEDITGROUP
            ]
            self.assertEqual(mutating, [], f"unexpected mutating calls for {argv}: {mutating}")

    def test_non_root_rejected_for_all_mutating_commands(self):
        od = FakeOpenDirectory()
        for argv in (
            ["add", "runner-svc"],
            ["modify", "existing-svc", "--real-name", "New"],
            ["remove", "existing-svc"],
        ):
            rc, _out, err = run_cli(argv, od, euid=501)
            self.assertEqual(rc, 1)
            self.assertIn("root privileges required", err)

    def test_add_rejects_protected_or_invalid_names_including_trailing_newline(self):
        od = FakeOpenDirectory()
        for bad in ("root", "daemon", "nobody", "BadName", "../etc", "a b", "svc\n"):
            rc, _out, err = run_cli(["add", bad], od)
            self.assertEqual(rc, 1, f"expected failure for {bad!r}: {err}")

    def test_add_rejects_leading_dash_real_name(self):
        od = FakeOpenDirectory()
        rc, _out, err = run_cli(["add", "svc1", "--real-name=-delete"], od)
        self.assertEqual(rc, 1)
        self.assertIn("must not start with '-'", err)

    def test_add_refuses_dangerous_home_paths_and_double_slash(self):
        od = FakeOpenDirectory()
        for bad_home in ("/var/empty", "//", "//Users", "/users", "/Users/Shared", "/Users/alice"):
            rc, _out, err = run_cli(
                ["add", "svc1", "--home", bad_home, "--create-home"],
                od,
            )
            self.assertEqual(rc, 1, f"expected failure for home={bad_home!r}: {err}")

    def test_add_create_home_refuses_symlink_and_other_owner(self):
        od = FakeOpenDirectory()
        with tempfile.TemporaryDirectory() as tmpdir:
            target = os.path.join(tmpdir, "real")
            os.makedirs(target)
            link = os.path.join(tmpdir, "link")
            os.symlink(target, link)

            rc, _out, err = run_cli(["add", "svc1", "--home", link, "--create-home"], od)
            self.assertEqual(rc, 1)
            self.assertNotIn("svc1", od.users)

            # Existing dir owned by current test euid (not 401) must be refused
            existing_dir = os.path.join(tmpdir, "owned-by-other")
            os.makedirs(existing_dir)
            rc, _out, err = run_cli(["add", "svc2", "--home", existing_dir, "--create-home"], od)
            self.assertEqual(rc, 1)
            self.assertIn("owned by UID", err)
            self.assertNotIn("svc2", od.users)

    def test_add_rollback_on_mid_flight_failure(self):
        od = FakeOpenDirectory()
        od.fail_on = lambda cmd: cmd[0] == msa.DSEDITGROUP
        rc, _out, err = run_cli(["add", "svc-rollback", "--add-group", "staff"], od)
        self.assertEqual(rc, 1)
        self.assertIn("injected failure", err)
        self.assertNotIn("svc-rollback", od.users)
        self.assertNotIn("svc-rollback", od.groups)

    def test_add_rejects_gid_collision_and_privileged_groups(self):
        od = FakeOpenDirectory()
        rc, _out, err = run_cli(["add", "svc1", "--gid", "20", "--group", "newgrp"], od)
        self.assertEqual(rc, 1)
        self.assertIn("already in use", err)

        rc, _out, err = run_cli(["add", "svc1", "--add-group", "admin"], od)
        self.assertEqual(rc, 1)
        self.assertIn("privileged group", err)

        rc, _out, err = run_cli(["add", "svc1", "--group", "wheel"], od)
        self.assertEqual(rc, 1)
        self.assertIn("privileged primary", err)

        rc, _out, err = run_cli(["add", "svc1", "--gid", "80"], od)
        self.assertEqual(rc, 1)
        self.assertIn("privileged primary", err)

        rc, _out, err = run_cli(["modify", "existing-svc", "--group", "admin"], od)
        self.assertEqual(rc, 1)
        self.assertIn("privileged primary", err)

    def test_remove_home_preflight_ownership_keeps_account_on_failure(self):
        od = FakeOpenDirectory()
        with tempfile.TemporaryDirectory() as tmpdir:
            home_dir = os.path.join(tmpdir, "other-owned")
            os.makedirs(home_dir)
            od.users["existing-svc"]["NFSHomeDirectory"] = [home_dir]
            # 400 != current test euid, so ownership check fails BEFORE deleting account
            rc, _out, err = run_cli(["remove", "existing-svc", "--remove-home"], od)
            self.assertEqual(rc, 1)
            self.assertIn("owned by UID", err)
            self.assertIn("existing-svc", od.users)

    def test_add_with_supplementary_groups(self):
        od = FakeOpenDirectory()
        rc, _out, err = run_cli(
            ["add", "svc1", "--no-create-group", "--add-group", "staff"],
            od,
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(od.users["svc1"]["PrimaryGroupID"], ["1"])
        self.assertIn("svc1", od.groups["staff"]["GroupMembership"])

    def test_modify_guards_non_service_accounts(self):
        od = FakeOpenDirectory()
        for target in ("alice", "_apple", "hidden-admin", "root"):
            rc, _out, err = run_cli(["modify", target, "--real-name", "X"], od)
            self.assertEqual(rc, 1, f"expected guard for {target}: {err}")

    def test_modify_updates_attributes_and_groups(self):
        od = FakeOpenDirectory()
        rc, out, err = run_cli(
            [
                "modify",
                "existing-svc",
                "--real-name",
                "Updated Service",
                "--shell",
                "/bin/zsh",
                "--no-hidden",
                "--add-group",
                "staff",
                "--json",
            ],
            od,
        )
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(data["updated_attributes"]["RealName"], "Updated Service")
        self.assertEqual(od.users["existing-svc"]["UserShell"], ["/bin/zsh"])
        self.assertEqual(od.users["existing-svc"]["IsHidden"], ["0"])
        self.assertIn("existing-svc", od.groups["staff"]["GroupMembership"])

    def test_modify_rejects_uid_collision_and_group_overlap(self):
        od = FakeOpenDirectory()
        rc, _out, err = run_cli(["modify", "existing-svc", "--uid", "501", "--force"], od)
        self.assertEqual(rc, 1)
        self.assertIn("already in use", err)

        rc, _out, err = run_cli(
            ["modify", "existing-svc", "--add-group", "staff", "--remove-group", "staff"],
            od,
        )
        self.assertEqual(rc, 1)
        self.assertIn("both --add-group and --remove-group", err)

    def test_remove_guards_system_standard_and_hidden_admin_accounts(self):
        od = FakeOpenDirectory()
        for target in ("alice", "_apple", "hidden-admin"):
            rc, _out, err = run_cli(["remove", target], od)
            self.assertEqual(rc, 1, f"expected guard for {target}: {err}")

        rc, _out, err = run_cli(["remove", "root", "--force"], od)
        self.assertEqual(rc, 1)
        self.assertIn("protected account", err)

    def test_remove_cleans_dangling_group_memberships_and_home(self):
        od = FakeOpenDirectory()
        od.groups["staff"]["GroupMembership"].append("existing-svc")
        with tempfile.TemporaryDirectory() as tmpdir:
            home_dir = os.path.join(tmpdir, "svc-home")
            os.makedirs(home_dir)
            od.users["existing-svc"]["NFSHomeDirectory"] = [home_dir]

            rc, _out, err = run_cli(
                ["remove", "existing-svc", "--remove-group", "--remove-home", "--force"],
                od,
            )
            self.assertEqual(rc, 0, err)
            self.assertNotIn("existing-svc", od.users)
            self.assertNotIn("existing-svc", od.groups)
            self.assertNotIn("existing-svc", od.groups["staff"]["GroupMembership"])
            self.assertFalse(os.path.exists(home_dir))

    def test_remove_home_rejects_relative_and_symlink_paths(self):
        od = FakeOpenDirectory()
        od.users["existing-svc"]["NFSHomeDirectory"] = ["relative/path"]
        rc, _out, err = run_cli(["remove", "existing-svc", "--remove-home"], od)
        self.assertEqual(rc, 1)
        self.assertIn("single-slash absolute path", err)

        with tempfile.TemporaryDirectory() as tmpdir:
            target = os.path.join(tmpdir, "real")
            os.makedirs(target)
            link = os.path.join(tmpdir, "link")
            os.symlink(target, link)
            od.users["existing-svc"]["NFSHomeDirectory"] = [link]
            rc, _out, err = run_cli(["remove", "existing-svc", "--remove-home"], od)
            self.assertEqual(rc, 1)
            self.assertIn("symlink", err)

    def test_remove_group_refuses_gid_mismatch_or_other_members(self):
        od = FakeOpenDirectory()
        od.groups["existing-svc"]["PrimaryGroupID"] = ["499"]
        rc, _out, err = run_cli(["remove", "existing-svc", "--remove-group"], od)
        self.assertEqual(rc, 1)
        self.assertIn("does not match", err)

        od.groups["existing-svc"]["PrimaryGroupID"] = ["400"]
        od.groups["existing-svc"]["GroupMembership"] = ["alice"]
        rc, _out, err = run_cli(["remove", "existing-svc", "--remove-group"], od)
        self.assertEqual(rc, 1)
        self.assertIn("still has members", err)

        od.groups["existing-svc"]["GroupMembership"] = []
        od.groups["existing-svc"]["GroupMembers"] = ["11111111-2222-3333-4444-555555555555"]
        rc, _out, err = run_cli(["remove", "existing-svc", "--remove-group"], od)
        self.assertEqual(rc, 1)
        self.assertIn("still has UUID members", err)

        od.groups["existing-svc"]["GroupMembers"] = []
        od.groups["existing-svc"]["NestedGroups"] = ["66666666-7777-8888-9999-aaaaaaaaaaaa"]
        rc, _out, err = run_cli(["remove", "existing-svc", "--remove-group"], od)
        self.assertEqual(rc, 1)
        self.assertIn("still has nested groups", err)

    def test_remove_home_refuses_when_nested_user_home_exists(self):
        od = FakeOpenDirectory()
        with tempfile.TemporaryDirectory() as tmpdir:
            parent_home = os.path.join(tmpdir, "svc-root")
            nested_home = os.path.join(parent_home, "alice")
            os.makedirs(nested_home)
            od.users["existing-svc"]["NFSHomeDirectory"] = [parent_home]
            od.users["alice"]["NFSHomeDirectory"] = [nested_home]

            rc, _out, err = run_cli(
                ["remove", "existing-svc", "--remove-home", "--force"],
                od,
            )
            self.assertEqual(rc, 1)
            self.assertIn("contains home directory of account 'alice'", err)
            self.assertTrue(os.path.exists(nested_home))
            self.assertIn("existing-svc", od.users)

    def test_try_read_fails_closed_on_non_56_errors(self):
        od = FakeOpenDirectory()
        od.fail_on = lambda cmd: "-read" in cmd
        rc, _out, err = run_cli(["show", "existing-svc"], od)
        self.assertEqual(rc, 1)
        self.assertIn("injected failure", err)

    def test_list_and_show_json(self):
        od = FakeOpenDirectory()
        rc, out, err = run_cli(["list", "--json"], od)
        self.assertEqual(rc, 0, err)
        names = [a["username"] for a in json.loads(out)["accounts"]]
        self.assertEqual(names, ["existing-svc", "hidden-admin"])

        rc, out, err = run_cli(["list", "--all-system", "--json"], od)
        self.assertEqual(rc, 0, err)
        names = [a["username"] for a in json.loads(out)["accounts"]]
        self.assertIn("_apple", names)
        self.assertIn("alice", names)

        rc, out, err = run_cli(["show", "existing-svc", "--json"], od)
        self.assertEqual(rc, 0, err)
        info = json.loads(out)
        self.assertEqual(info["uid"], 400)
        self.assertEqual(info["primary_group"], "existing-svc")


if __name__ == "__main__":
    unittest.main()
