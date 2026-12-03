"""Pool observations constrain capacity, without turning tools into authority."""

import plistlib
from unittest import mock

from test_core import Fixture
from archivist import native_storage, recovery, storage_capabilities
from archivist.util import Problem


class NativePoolTests(Fixture):
    def apfs(self, *, device="disk9s1", uuid="01234567-89AB-CDEF-0123-456789ABCDEF", **volume):
        info = {"APFSContainerReference": "disk9", "DeviceIdentifier": device}
        data = {
            "Containers": [
                {
                    "ContainerReference": "disk9",
                    "APFSContainerUUID": uuid,
                    "CapacityFree": 1000,
                    "Volumes": [dict(DeviceIdentifier=device, CapacityInUse=100, **volume)],
                }
            ]
        }
        return info, data

    def observe_apfs(self, info, data):
        encoded = [plistlib.dumps(item).decode("utf-8") for item in (info, data)]
        with mock.patch.object(native_storage.shutil, "which", return_value="/usr/sbin/diskutil"):
            with mock.patch.object(native_storage, "_query", side_effect=encoded) as query:
                result = native_storage.allocation_pool(
                    self.base, {"driver": "apfs"}, platform_name="darwin"
                )
        return result, query

    def report(self, pool, volume):
        return {
            "allocation_pool": pool,
            "filesystem": {"driver": "apfs", "volume_id": volume},
            "identity": {"platform": "darwin"},
        }

    def test_sibling_volumes_share_container_but_other_container_is_separate(self):
        first, _ = self.observe_apfs(*self.apfs())
        second, query = self.observe_apfs(*self.apfs(device="disk9s2"))
        third, _ = self.observe_apfs(*self.apfs(uuid="FEDCBA98-7654-3210-FEDC-BA9876543210"))
        domain = storage_capabilities.capacity_domain
        self.assertEqual(domain(self.report(first, "one")), domain(self.report(second, "two")))
        self.assertNotEqual(domain(self.report(first, "one")), domain(self.report(third, "one")))
        self.assertEqual(query.call_args_list[-1].args[0][-1], "disk9")

    def test_quota_bounds_available_but_reserve_does_not_add_free_space(self):
        pool, _ = self.observe_apfs(*self.apfs(CapacityQuota=300, CapacityReserve=900))
        self.assertEqual(pool["available_bytes"], 200)
        self.assertEqual(pool["constraints"]["volume_reserve_bytes"], 900)

    def test_missing_and_invalid_container_identifiers_are_unknown(self):
        for bad in ("-" * 36, "not-a-uuid"):
            with self.subTest(bad=bad):
                pool, _ = self.observe_apfs(*self.apfs(uuid=bad))
                self.assertEqual(pool["state"], "UNKNOWN")
                self.assertIsNone(pool["id"])
        info, data = self.apfs()
        del info["DeviceIdentifier"]
        pool, query = self.observe_apfs(info, data)
        self.assertEqual(pool["state"], "UNKNOWN")
        self.assertEqual(query.call_count, 1)

    def test_unknown_shared_pools_cannot_be_counted_as_independent(self):
        with mock.patch.object(native_storage.shutil, "which", return_value=None):
            pool = native_storage.allocation_pool(
                self.base, {"driver": "apfs"}, platform_name="darwin"
            )
        self.assertTrue(pool["issues"])
        for observation in (pool, None):
            with self.assertRaises(Problem) as caught:
                storage_capabilities.capacity_domain(self.report(observation, "unknown sibling"))
            self.assertEqual(caught.exception.code, "STORAGE_POOL_UNKNOWN")

    def test_zfs_accounting_identity_survives_partial_optional_guid_query_failure(self):
        facts = {"driver": "zfs", "source": "tank/a"}
        with mock.patch.object(native_storage.shutil, "which", return_value=None):
            no_tools = native_storage.allocation_pool(self.base, facts)
        with mock.patch.object(
            native_storage.shutil,
            "which",
            side_effect=lambda name: "/sbin/zpool" if name == "zpool" else None,
        ), mock.patch.object(native_storage, "_query", return_value="987654321\n"):
            with_guid = native_storage.allocation_pool(self.base, {**facts, "source": "tank/b"})
        self.assertNotEqual(no_tools["id"], with_guid["id"])
        self.assertEqual(
            storage_capabilities.capacity_domain(self.report(no_tools, "one")),
            storage_capabilities.capacity_domain(self.report(with_guid, "two")),
        )

    def test_zfs_native_pool_name_groups_datasets_without_external_tools(self):
        with mock.patch.object(native_storage.shutil, "which", return_value=None):
            pools = [
                native_storage.allocation_pool(self.base, {"driver": "zfs", "source": name})
                for name in ("tank/a", "tank/b", "other/a")
            ]
        self.assertEqual(pools[0]["id"], pools[1]["id"])
        self.assertNotEqual(pools[0]["id"], pools[2]["id"])

    def test_zfs_guid_and_effective_available_are_observed_separately(self):
        with mock.patch.object(
            native_storage.shutil, "which", side_effect=lambda name: "/sbin/" + name
        ):
            with mock.patch.object(
                native_storage,
                "_query",
                side_effect=[
                    "987654321\n",
                    "available\t120\nquota\t500\nrefquota\t200\nreservation\t0\nrefreservation\t0\n",
                ],
            ) as query:
                pool = native_storage.allocation_pool(
                    self.base, {"driver": "zfs", "source": "tank/a"}
                )
        self.assertEqual(pool["id"], "zfs-guid:987654321")
        self.assertEqual(pool["available_bytes"], 120)
        self.assertEqual(query.call_args.args[0][-1], "tank/a")

    def test_invalid_zfs_name_never_reaches_a_tool(self):
        with mock.patch.object(native_storage, "_query") as query:
            pool = native_storage.allocation_pool(
                self.base, {"driver": "zfs", "source": "-o injected"}
            )
        query.assert_not_called()
        self.assertEqual(pool["state"], "UNKNOWN")

    def test_ordinary_filesystem_and_role_guard_do_not_query_pool_tools(self):
        with mock.patch.object(native_storage, "_query") as query:
            native_storage.allocation_pool(self.base, {"driver": "ext4"})
            facts = recovery.filesystem_facts(self.base)
            facts.update(driver="apfs", name="apfs")
            with mock.patch.object(recovery, "filesystem_facts", return_value=facts):
                storage_capabilities.require_role(self.base, "workspace")
        query.assert_not_called()

    def test_report_binds_pool_identity_but_not_volatile_free_space(self):
        pool = {
            "id": "apfs:pool",
            "state": "OBSERVED",
            "basis": "fixture",
            "shared": True,
            "available_bytes": 200,
            "constraints": {},
            "issues": [],
        }
        with mock.patch.object(native_storage, "allocation_pool", return_value=pool):
            first = storage_capabilities.inspect_path(self.base, "staging")
            pool["available_bytes"] = 100
            second = storage_capabilities.inspect_path(self.base, "staging")
            pool["id"] = "apfs:changed"
            third = storage_capabilities.inspect_path(self.base, "staging")
        self.assertEqual(first["free_bytes"], 200)
        self.assertEqual(second["free_bytes"], 100)
        self.assertEqual(first["binding"], second["binding"])
        self.assertNotEqual(first["binding"], third["binding"])

    def test_numeric_metadata_is_bounded_and_booleans_are_not_sizes(self):
        for value in (True, False, -1, 2**63, "-1", "1.0", None):
            with self.subTest(value=value):
                self.assertIsNone(native_storage._integer(value))
        self.assertEqual(native_storage._integer("123"), 123)
