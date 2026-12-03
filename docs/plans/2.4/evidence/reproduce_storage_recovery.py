import subprocess
"""Small owned-fixture audit of Archivist 2.3.0; no production files/device I/O.

Run: PYTHONDONTWRITEBYTECODE=1 python reproduce_storage_recovery.py
The late-write test injects one changed destination byte at fsync, not a claim
that physical hardware was exercised. All fixture writes stay under this folder.
"""
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(os.environ.get("ARCHIVIST_REVIEW_ROOT", str(Path(__file__).resolve().parents[4])))
NOTES = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO))
from archivist.application import Application
from archivist import collection_restore, destinations, recovery, storage_capabilities


def main():
    report = {'environment': {'python': sys.version, 'sqlite': sqlite3.sqlite_version,
              'platform': platform.platform(), 'euid': os.geteuid()}, 'findings': {}}
    with tempfile.TemporaryDirectory(prefix='audit-owned-', dir=str(NOTES)) as folder:
        base = Path(folder)
        source = base / 'source'
        source.mkdir()
        content = b'expected archival file bytes\n'
        (source / 'file.txt').write_bytes(content)
        app = Application(base / 'workspace')
        scan = app.call('scan', {'root': str(source), 'backend': 'filesystem'})
        plan = app.call('plan', {'snapshots': [scan['snapshot_id']], 'policy': {
            'minimum': 0, 'target': 2_000_000, 'maximum': 4_000_000, 'codec': 'none'}})
        args = {'plan_id': plan['id'], 'output': str(base / 'set')}
        args['approval'] = app.call('preflight_build', args)['approval']
        built = app.call('build', args)
        bundle = Path(built['path'])
        report['baseline'] = {'scan_state': scan['state'],
            'archive_state': recovery.run(bundle)['state'],
            'filesystem': recovery.filesystem_facts(base)['driver']}

        original_fsync = os.fsync
        injections = []
        def corrupt_standalone(fd):
            original_fsync(fd)
            path = os.readlink('/proc/self/fd/' + str(fd))
            if '/.ordinary.partial-' in path and path.endswith('/file.txt'):
                os.pwrite(fd, b'!', 0)
                original_fsync(fd)
                injections.append(path)
        ordinary = base / 'ordinary'
        with mock.patch.object(recovery.os, 'fsync', side_effect=corrupt_standalone):
            result = recovery.run(bundle, ordinary)
        actual = next(ordinary.rglob('file.txt')).read_bytes()
        report['findings']['ordinary_restore_no_output_readback'] = {
            'injection_count': len(injections), 'returned_state': result['state'],
            'published': ordinary.is_dir(), 'expected_sha256': hashlib.sha256(content).hexdigest(),
            'actual_sha256': hashlib.sha256(actual).hexdigest(), 'bytes_match': actual == content,
            'input_archive_still_valid': recovery.run(bundle)['state']}

        injections.clear()
        def corrupt_collection(fd):
            original_fsync(fd)
            path = os.readlink('/proc/self/fd/' + str(fd))
            if '/work/member-' in path and path.endswith('.partial'):
                os.pwrite(fd, b'!', 0)
                original_fsync(fd)
                injections.append(path)
        collecting = base / 'collection'
        cargs = {'bundles': [str(bundle)], 'output': str(collecting)}
        review = collection_restore.preflight(**cargs)
        try:
            with mock.patch.object(recovery.os, 'fsync', side_effect=corrupt_collection):
                result = collection_restore.restore(**cargs, approval=review['approval'])
            outcome = {'returned_state': result['state']}
        except Exception as exc:
            outcome = {'error_type': type(exc).__name__, 'code': getattr(exc, 'code', None),
                       'message': str(exc)}
        report['findings']['collection_control_rejects_output_corruption'] = {
            **outcome, 'injection_count': len(injections), 'published': collecting.exists()}

        usage = shutil.disk_usage(base)
        with mock.patch.object(shutil, 'disk_usage', return_value=type(usage)(usage.total, usage.total, 0)):
            lowfree = collection_restore.preflight([str(bundle)], base / 'low-free-collection')
            try:
                Application.restore_review(str(bundle), str(base / 'low-free-ordinary'))
                ordinary_lowfree = 'accepted'
            except Exception as exc:
                ordinary_lowfree = getattr(exc, 'code', type(exc).__name__)
        report['findings']['collection_preflight_zero_space'] = {
            'free_bytes': lowfree['storage_inspection']['free_bytes'],
            'logical_bytes_available': lowfree['logical_bytes_available'],
            'can_complete': lowfree['can_complete'],
            'approval_returned': bool(lowfree['approval']),
            'ordinary_preflight': ordinary_lowfree}

        facts = recovery.filesystem_facts(base)
        facts.update(name='fuse.ltfs', driver='fuse.ltfs', read_only=False)
        target = base / 'workspace-on-modeled-ltfs'
        with mock.patch.object(recovery, 'filesystem_facts', return_value=facts) as observation:
            Application(target)
        report['findings']['workspace_skips_storage_role_gate'] = {
            'modeled_driver': facts['driver'], 'filesystem_facts_calls': observation.call_count,
            'workspace_database_created': (target / 'workspace.sqlite').is_file(),
            'boundary': 'Host remained ordinary filesystem; demonstrates missing gate, not LTFS SQLite behavior'}

        tape = base / 'modeled-ltfs-destination'
        tape.mkdir()
        original_facts = recovery.filesystem_facts
        original_mount = destinations.mount_identity
        def modeled_facts(path):
            observed = original_facts(path)
            if Path(path) == tape:
                observed.update(name='fuse.ltfs', driver='fuse.ltfs')
            return observed
        def modeled_mount(path, kind):
            observed = original_mount(path, 'disk')
            if kind == 'ltfs':
                observed['mount'] = {'target': str(tape), 'source': 'owned-fixture', 'fstype': 'fuse.ltfs'}
            return observed
        with mock.patch.object(recovery, 'filesystem_facts', side_effect=modeled_facts):
            dest = app.call('destination', {'path': str(tape), 'label': 'Tape as default disk'})
            try:
                app.call('preflight_copy', {'bundle': str(bundle), 'destination': dest['id']})
                refusal = None
            except Exception as exc:
                refusal = getattr(exc, 'code', type(exc).__name__)
            try:
                with mock.patch.object(destinations, 'mount_identity', side_effect=modeled_mount):
                    app.call('destination', {'path': str(tape), 'label': 'Corrected Tape',
                         'kind': 'ltfs', 'experimental': True})
                correction = 'accepted'
            except Exception as exc:
                correction = getattr(exc, 'code', type(exc).__name__)
        report['findings']['ltfs_misregistration_cannot_follow_error_advice'] = {
            'initial_registration_kind': dest['kind'],
            'marker_written': (tape / destinations.MARKER).is_file(),
            'copy_refusal': refusal, 'reregister_as_ltfs': correction,
            'boundary': 'Native mount report modeled; all writes to owned ordinary fixture'}

        fresh = Application(base / 'migration-workspace')
        copies = []
        origin = bundle
        for number in (1, 2):
            destination = fresh.call('destination', {
                'path': str(base / ('migration-disk-' + str(number))),
                'label': 'Migration fixture ' + str(number)})
            copy_args = {'bundle': str(origin), 'destination': destination['id']}
            copy_args['approval'] = fresh.call('preflight_copy', copy_args)['approval']
            copied = fresh.call('copy', copy_args)
            origin = Path(copied['path'])
            copied_index = recovery.inspect(origin)[1]
            copies.append({'copy_state': copied['state'],
                 'verify_state': recovery.run(origin)['state'],
                 'receipt_hashes': [ref['receipt_sha256'] for ref in copied_index['packages']]})
        initial_receipts = [ref['receipt_sha256'] for ref in recovery.inspect(bundle)[1]['packages']]
        report['existing_capabilities'] = {'fresh_workspace_copy_and_copy_of_copy': copies,
            'unchanged_package_receipts': all(copy['receipt_hashes'] == initial_receipts for copy in copies),
            'boundary': 'Two ordinary directories on one real filesystem; no physical media independence claimed'}
        try:
            fresh.call('register_artifacts', {'bundle': str(origin)})
            registered = 'accepted'
        except Exception as exc:
            registered = {'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)}
        report['existing_capabilities']['register_artifacts_in_empty_workspace'] = registered

        report['findings']['shared_pool_domain_model'] = {}
        for driver, source_a, source_b in [('apfs', '/dev/disk9s1', '/dev/disk9s2'),
                                           ('zfs', 'tank/a', 'tank/b')]:
            a = {'identity': {'platform': 'darwin' if driver == 'apfs' else 'linux'},
                 'filesystem': {'driver': driver, 'volume_id': 'volume-a', 'source': source_a}}
            b = {'identity': a['identity'], 'filesystem': {
                 'driver': driver, 'volume_id': 'volume-b', 'source': source_b}}
            report['findings']['shared_pool_domain_model'][driver] = {
                'domains_equal': storage_capabilities.capacity_domain(a) == storage_capabilities.capacity_domain(b),
                'boundary': 'Synthetic observations of volumes/datasets in one pool; no native pool tested'}
    report['fixtures_removed'] = not base.exists()
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
