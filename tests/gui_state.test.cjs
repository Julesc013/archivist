/* Behavioral checks of the shipped app.js in a minimal DOM.
 * No browser renderer, CSS or CSP enforcement is simulated or claimed here.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
    constructor(tag = 'div') {
        this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {};
        this.listeners = {}; this.attributes = {}; this.value = ''; this._text = '';
        this.disabled = false; this.hidden = false; this.open = false; this.style = {};
        const names = new Set();
        this.classList = { add: name => names.add(name), toggle: (name, on) => on ? names.add(name) : names.delete(name), contains: name => names.has(name), remove: name => names.delete(name) };
    }
    set textContent(text) { this._text = String(text); this.children = []; if (this.tagName === 'SELECT') this.value = ''; }
    get textContent() { return this._text + this.children.map(c => typeof c === 'string' ? c : c.textContent).join(''); }
    append(...children) { for (const child of children) { if (typeof child !== 'string') { child.parentElement = this; child.ownerDocument = this.ownerDocument; } this.children.push(child); } }
    appendChild(child) { this.append(child); return child; }
    removeChild(child) { const i = this.children.indexOf(child); if (i < 0) throw new Error('Missing child'); this.children.splice(i, 1); child.parentElement = null; return child; }
    insertBefore(child, reference) { if (child === reference) return child; if (child.parentElement) child.parentElement.removeChild(child); const index = reference === null ? this.children.length : this.children.indexOf(reference); if (index < 0) throw new Error('Missing reference'); child.parentElement = this; child.ownerDocument = this.ownerDocument; this.children.splice(index, 0, child); return child; }
    replaceChildren(...children) { this.children = children; this._text = ''; if (this.tagName === 'SELECT') this.value = ''; }
    setAttribute(name, value) { this.attributes[name] = String(value); if (name === 'open') this.open = true; }
    removeAttribute(name) { delete this.attributes[name]; if (name === 'open') this.open = false; }
    hasAttribute(name) { return Object.hasOwn(this.attributes, name); }
    getAttribute(name) { return this.attributes[name] === undefined ? null : this.attributes[name]; }
    contains(node) { return this === node || this.children.some(child => typeof child !== 'string' && child.contains(node)); }
    focus() { if (this.ownerDocument) this.ownerDocument.activeElement = this; }
    getClientRects() { return this.hidden ? [] : [1]; }
    querySelectorAll(selector) {
        const tags = selector.split(',').map(part => part.trim().split(/[:[.]/)[0].toUpperCase()).filter(Boolean);
        return this.children.flatMap(child => typeof child === 'string' ? [] : [...((tags.includes(child.tagName) || selector.includes('[tabindex]') && child.hasAttribute('tabindex')) && !(selector.includes(':not(:disabled)') && child.disabled) ? [child] : []), ...child.querySelectorAll(selector)]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    addEventListener(name, listener) { (this.listeners[name] ||= []).push(listener); }
    dispatchEvent(event) { for (const fn of this.listeners[event.type] || []) fn(event); }
    showModal() { this.setAttribute('open', ''); }
    close() { this.removeAttribute('open'); }
}

const profiles = {
    zstd: { label: 'TAR + Zstandard', maximum: 22, default: 3, store: 'none' },
    gzip: { label: 'TAR + gzip', maximum: 9, default: 6, store: 'none' },
    none: { label: 'Plain TAR', maximum: 0, default: 0, store: 'none' },
    'zip-store': { label: 'ZIP Store', maximum: 0, default: 0, store: 'zip-store' },
    'zip-deflate': { label: 'ZIP Deflate', maximum: 9, default: 6, store: 'zip-store' },
    auto: { label: 'Automatic', maximum: 22, default: 3, store: 'none' }
};
function workspaceSettings(overrides = {}) {
    const values = Object.assign({
        'defaults.scan.cache_fingerprints': false, 'defaults.scan.cache_extensions': false,
        'defaults.scan.backend': 'filesystem', 'defaults.scan.hash_files': false, 'defaults.scan.cross_mounts': false,
        'defaults.scan.timeout': 1800, 'defaults.scan.index_policy': 'report', 'tools.everything.executable': '',
        'tools.everything.instance': '1.5a', 'defaults.plan.minimum': 10000000000, 'defaults.plan.target': 100000000000,
        'defaults.plan.maximum': 200000000000, 'defaults.plan.codec': 'auto', 'defaults.plan.level': 3,
        'defaults.plan.outer_depth': 4, 'defaults.plan.group_depth': 0, 'defaults.plan.keep_whole': 0, 'defaults.plan.merge_below': 0,
        'defaults.plan.text_fraction': 0.6, 'defaults.plan.text_minimum': 1000000000,
        'defaults.build.preservation': 'logical-files-v1', 'defaults.build.parity_percent': 0, 'defaults.restore.native_metadata': 'native', 'interface.appearance': 'system'
    }, overrides);
    return { format: 'ArchivistSettings/1', revision: 0, workspace: '/workspace', values, origins: Object.fromEntries(Object.keys(values).map(key => [key, 'default'])) };
}
const settingsSchemaFixture = { fields: [
    { default: 'filesystem', key: 'defaults.scan.backend', label: 'Acquisition backend', kind: 'choice', group: 'Acquisition', choices: ['filesystem', 'everything', 'auto'], description: 'Everything is opt-in.' },
    { default: false, key: 'defaults.scan.hash_files', label: 'Hash source contents', kind: 'boolean', group: 'Acquisition', description: 'Reads each source file.' },
    { default: 1800, key: 'defaults.scan.timeout', label: 'Export timeout', kind: 'integer', group: 'Resources', unit: 'seconds', minimum: 1, maximum: 86400, description: 'Bounded export.' },
    { default: 'system', key: 'interface.appearance', label: 'Appearance', kind: 'choice', group: 'Appearance', choices: ['system', 'light', 'dark'], description: 'Display only.' }
] };

function selectionReceipt(planId, criteria, extra = {}) {
    return Object.assign({ format: 'ArchivistPackageSelection/1', plan_id: planId, plan_fingerprint: 'a'.repeat(64), criteria, matched_count: 2, package_count: 3, metadata_count: 1, source_count: 1, snapshot_count: 1, namespace_count: 1, package_digest: 'b'.repeat(64), selection_digest: 'c'.repeat(64) }, extra);
}
function allocatedGroup(group, bundle, medium, basis = 'measured', count = group.packages.length) {
    const receipt = selectionReceipt('plan-one', { selection_id: 'selection-' + bundle }, { package_count: count, matched_count: count, metadata_count: 1 });
    return Object.assign({}, group, { packages_count: count, packages_omitted: count - group.packages.length, metadata_completeness: 'complete', selection: receipt, selection_state: 'FROZEN', copy_ready: basis === 'measured', allocation_binding: { format: 'ArchivistAllocatedGroup/1', plan_id: 'plan-one', plan_fingerprint: receipt.plan_fingerprint, selection_digest: receipt.selection_digest, medium_label: medium, source_bundle: bundle, measurement_basis: basis, payload_verified: false, execution_approved: false, binding_sha256: 'd'.repeat(64) } });
}
function receiptStorage() {
    const stored = new Map();
    return {
        stored,
        get length() { return stored.size; },
        key: i => Array.from(stored.keys())[i],
        getItem: key => stored.get(key) || null,
        setItem: (key, value) => stored.set(key, value),
        removeItem: key => stored.delete(key)
    };
}

function harness(options = {}) {
    const incompleteReview = options.incompleteReview;
    const elements = new Map();
    const node = id => { if (!elements.has(id)) { const element = new Element(id.includes('select') ? 'select' : 'div'); element.ownerDocument = document; elements.set(id, element); document.body.append(element); } return elements.get(id); };
    const requests = []; let respond = null, respondWork = null, respondSelection = args => selectionReceipt(args.plan_id, args.criteria), respondRaw = null, timerId = 0, taskId = 0, api; const timers = new Map(), queuedTasks = new Map();
    const document = {
        getElementById: node, createElement: tag => { const e = new Element(tag); e.ownerDocument = document; return e; }, createTextNode: text => String(text),
        querySelector: () => ({ content: 'test-token' }),
        querySelectorAll: selector => selector === '#package-rows tr' ? node('package-rows').children : [],
        documentElement: new Element('html'), body: new Element('body'), listeners: {},
        addEventListener(name, listener) { (this.listeners[name] ||= []).push(listener); }
    };
    document.documentElement.ownerDocument = document; document.body.ownerDocument = document; document.documentElement.append(document.body);
    node('source-actions').insertBefore(node('use-plan'), null);
    const context = vm.createContext({
        document, console, Event, navigator: options.navigator, AbortController: options.AbortController, TextEncoder, window: options.storage || options.crypto ? { sessionStorage: options.storage, crypto: options.crypto } : undefined, setTimeout: (fn, ms) => { timers.set(++timerId, { fn, ms }); return timerId; }, clearTimeout: id => timers.delete(id),
        Option: function(text, value) { const option = new Element('option'); option.textContent = text; option.value = value; return option; },
        fetch: async (url, options) => {
            // Initial application boot waits here. Tests exercise actual handlers with controlled API responses.
            if (!respond) return new Promise(() => {});
            const call = { url, options };
            requests.push(call);
            // Read responders see the action and arguments decoded from the actual request.
            if (url === '/api/read') {
                assert.equal(options.method, 'POST');
                call.read = JSON.parse(options.body);
            }
            if (respondRaw) return respondRaw(url, options);
            if (url === '/api/describe' && respondWork) { const value = JSON.parse(options.body); return { ok: true, status: 200, json: async () => ({ format: 'ArchivistOperationExplanation/1', version: 'test', action: value.action, status: 'DRAFT', digest: 'fixture-digest', effects: [], procedure: [], roles: [], parameters: [], command: { copyable: false, text: 'Fixture representation', reason: 'Fixture has no shell renderer.' }, copy: { command: null, summary: 'redacted fixture', structured: '{}' } }) }; }
            let value;
            const submission = url === '/api/task' ? JSON.parse(options.body) : null;
            if (submission && (respondWork || ['plan_review', 'estimates', 'duplicates', 'recovery_find', 'allocate', 'package_selection', 'freeze_allocation'].includes(submission.action))) {
                // Simulate the documented task transport, while executing the actual UI handlers.
                const id = 'fixture-task-' + (++taskId), task = { id, action: submission.action, state: 'COMPLETE', progress: { phase: 'Done', done: 1, total: 1, unit: 'items', elapsed_seconds: 1, idle_seconds: 0, events: [] } };
                try { task.result = await (submission.action === 'package_selection' ? respondSelection(submission.args) : respondWork ? respondWork(submission.action, submission.args) : respond({ read: submission }, options)); }
                catch (error) { task.state = 'FAILED'; task.error = { code: error.code || 'FIXTURE', message: error.message, detail: error.detail || {} }; }
                if (task.result && submission.action.startsWith('preflight_') && !incompleteReview && task.result.write_targets === undefined) task.result.write_targets = [];
                if (task.result && task.result.execution_state === 'WAITING') task.state = 'WAITING';
                queuedTasks.set(id, task); value = { task_id: id };
                setImmediate(() => api.polling());
            } else if (url === '/api/tasks' && queuedTasks.size) value = [...queuedTasks.values()];
            else if (url.startsWith('/api/task/') && queuedTasks.has(url.split('/').pop())) value = queuedTasks.get(url.split('/').pop());
            else if (["preflight_plan", "preflight_revise", "preflight_revert"].includes(readAction(call))) {
                const action = readAction(call).slice(10);
                value = { operation: action, workspace: '/workspace', effect: 'Save a revision', arguments: readArgs(call), approval: 'fixture-' + action + '-approval', write_targets: [] };
            }
            else if (['preflight_settings_update','preflight_settings_reset'].includes(readAction(call))) {
                const action = readAction(call).slice(10), args = readArgs(call);
                value = { operation: action, workspace: '/workspace', settings_revision: args.expected_revision, write_targets: [], approval: 'fixture-' + action + '-approval',
                    changes: (args.keys || Object.keys(args.changes)).map(key => ({ key, label: key, before: false, after: args.changes?.[key] })) };
            }
            else if (readAction(call) === "preflight_scan") { const args = readArgs(call); value = { operation: "scan", source: args.root || "/snapshot", arguments: args, approval: "fixture-scan-approval", write_targets: [] }; }
            else value = await respond(call.read ? call : url, options);
            return { ok: true, status: 200, json: async () => value };
        }
    });
    for (const asset of ['acquisition.js', 'app.js']) vm.runInContext(fs.readFileSync(path.join(__dirname, '../source/static', asset), 'utf8'), context);
    api = vm.runInContext('({request, read, refresh, view, discardTrial, storageMap, addBytes, operationOutcome, operationVisible, protectedSourceRoots, sourceMediaDialog, showOperationDetails, operationExplanation, copyOperationText, operationDetailsCurrent, setDialogOperation, operationDetailsButton, submissionReceipts, renderSubmissionReceipts, S, selectPlan, packages, members, packageDetail, renderPlanSelector, planLabel, loadList, size, progressText, jobEvidence, polling, waitingTasks, schedulePolling, findRecovery, recoveryArgs, recoverySearchArgs, fileAction, showTrial, tree, work, prefs, activateWorkspace, dialog, closeDialog, renderProgress, reviewSpaces, writeTargetsReview, reviewWorkspace, showWorkspaceApproval, reviewAndRun, newScan, snapshotList, planReport, buildDialog, destDialog, destinationRepairDialog, calibrateDialog, replicaVerifyDialog, replicaHistory, showRecovery, storageReport, inspectStorage, sourcePackageSelection, frozenPackageSelection, resumeBuild, rebindBuildDialog, renderBuilds, copyDialog, renderScans, newPlan, openSettings, saveSettings, resetSettingsDialog, diagnosticsDialog, settingsChanged, openJobs, showJob, jobEventPage, controlJob, reviewJobRetry, scanDiff, compareObservationDialog, typesAndIssues, stagingPoolDialog, stagingBuildDialog, stagingReservations, loadStagingPools, collectionRestoreArgs, showCollectionRecovery, addMixedMedium, mediaSettings, connectedCopies, registerArtifactsDialog, volumeHistory, stagingRetentionDialog, preservationChoice, syncOperationChoices, replicaLifecycleDialog, renderReplicas, archiveView, durabilityEvidence, batchDialog, batchReviewReport, reviewBatch, loadBatches, showBatch, batchHistory, cancelBatchDialog, savedBatchDialog, loadCatalogues, cataloguePackages, catalogueAdoptDialog, historyMaintenanceDialog})', context);
    api.S.status = { workspace: '/workspace', compression_profiles: profiles, max_folder_depth: 524288, operational_settings: workspaceSettings() };
    api.S.doctor = { platform: 'Linux', capabilities: { preservation_profiles: ['logical-files-v1', 'posix-user-xattrs-v1', 'apple-forks-v1', 'windows-ads-v1'] } };
    return { api, node, document, requests, timers, respond: fn => { respond = fn; }, respondWork: fn => { respondWork = fn; }, respondSelection: fn => { respondSelection = fn; }, respondRaw: fn => { respond = () => null; respondRaw = fn; } };
}
function descendants(element, tag) {
    return element.children.flatMap(child => typeof child === 'string' ? [] : [...(child.tagName === tag ? [child] : []), ...descendants(child, tag)]);
}
const fullPackage = { id: 'P000001', kind: 'data', snapshot_id: 'scan-one', anchor: 'Projects', reason: 'WHOLE_DIRECTORY', codec: 'gzip', level: 5, file_count: 1, logical_bytes: 12, estimated_bytes: 16384, status: 'READY' };
const plan = { id: 'plan-one', label: 'Home archive', created: '2026-11-17T08:00:00Z', parent_plan: null, state: 'READY', counts: { packages: 101, files: 101, logical_bytes: 1212, excluded_observations: 0 } };
const readArgs = call => call.read ? call.read.args : {};
const readAction = call => call.read ? call.read.action : null;
const onlyReads = calls => calls.every(call => !call.options.method || call.url === '/api/read');
function baseRead(url) {
    const action = readAction(url);
    if (action === 'status') return { workspace: '/workspace', version: 'test', compression_profiles: profiles, max_folder_depth: 524288, operational_settings: workspaceSettings() };
    if (action === 'packages') return { plan, packages: [fullPackage], total: 1 };
    return [];
}
function input(h, title, scope = 'dialog-body') { const found = [...descendants(h.node(scope), 'INPUT'), ...descendants(h.node(scope), 'SELECT'), ...descendants(h.node(scope), 'TEXTAREA')].find(node => node.getAttribute('aria-label') === title); assert(found, 'Missing field: ' + title); return found; }
function clickIn(h, scope, text) { const control = descendants(h.node(scope), 'BUTTON').find(node => node.textContent === text); assert(control, 'Missing button: ' + text); return control.listeners.click[0](); }
function submit(h) { return h.node('dialog-form').listeners.submit[0]({ preventDefault() {} }); }
function flushPreferences(h) { for (const [id, timer] of h.timers) if (timer.ms === 350) { h.timers.delete(id); return timer.fn(); } }
function posted(h, action) { return h.requests.filter(r => r.url === '/api/task').map(r => JSON.parse(r.options.body)).filter(r => r.action === action); }
function settingInput(h, key) { const found = [...descendants(h.node('settings-fields'), 'INPUT'), ...descendants(h.node('settings-fields'), 'SELECT')].find(node => node.getAttribute('data-setting-key') === key); assert(found, 'Missing setting: ' + key); return found; }
function changeSetting(h, key, value) { const control = settingInput(h, key); if (control.type === 'checkbox') control.checked = value; else control.value = String(value); control.listeners.input[0](); return control; }
const args = process.argv.slice(2);
const match = args.length === 2 && args[0] === '--match' && args[1].trim().toLowerCase();
if (args.length && !match) throw new Error('Usage: node tests/gui_state.test.cjs [--match TEXT]');
const records = [];
async function check(name, fn) {
    if (match && !name.toLowerCase().includes(match)) return;
    let timer;
    try {
        await Promise.race([fn(), new Promise((resolve, reject) => {
            timer = setTimeout(() => reject(new Error('Timed out after 5 seconds')), 5000);
        })]);
        records.push({ check: name, result: 'PASS' });
    } catch (error) {
        console.error('Failed GUI check: ' + name);
        throw error;
    } finally { clearTimeout(timer); }
}

(async () => {
    const explanation = (action = 'verify', overrides = {}) => Object.assign({ format: 'ArchivistOperationExplanation/1', version: 'test', action, title: 'Verify archive contents', status: 'DRAFT', digest: 'f'.repeat(64), scope: { workspace: '/workspace', settings_revision: 0 }, arguments: { bundle: '/archive/private' }, parameters: [{ name: 'bundle', value: '/archive/private', origin: 'explicit', reason: 'Selected archive input.', changed: true }], roles: [{ id: 'archive-1', role: 'archive input', path: '/archive/private', access: 'read', scope: 'selected archive' }], effects: [{ code: 'READ_PAYLOAD', label: 'Read archive payload', detail: 'Read back the selected contents.' }], warnings: [], blockers: [], procedure: [{ id: 'verify', title: 'Verify contents', detail: 'Decode and compare the recorded bytes.' }], command: { shell: 'posix-sh', text: "python3 archivist.py verify '/archive/private'", copyable: true, argv: ['python3', 'archivist.py', 'verify', '/archive/private'] }, native_commands: [{ kind: 'internal', title: 'Performed internally by Archivist', argv: null }], authority: { grants_authority: false }, privacy: { bounded: true }, copy: { command: "python3 archivist.py verify '/archive/private'", summary: '# Verify archive-1\nRead and verify the selected archive. No authority.', structured: '{"archive":"archive-1","redacted":true}' } }, overrides);
    await check('Suffix and issue pages navigate independently and reuse only the first page', async () => {
        const h = harness(), calls = [];
        h.node('source-issues').open = true;
        h.api.S.scan = 'scan-one'; h.api.S.scanRecord = {state:'REVIEW', counts:{issues:101}};
        h.respond(call => {
            const action = readAction(call), args = readArgs(call);
            const {offset, limit} = args;
            assert.equal(limit, 100); calls.push([action, offset]);
            const rows = Array.from({length:Math.min(limit, 101 - offset)}, (_, i) => offset + i);
            if (action === 'types') return {total:101, rows:rows.map(n => ({extension:'file-' + n, files:1, bytes:12, class:'other'}))};
            assert.equal(action, 'issues');
            return rows.map(n => ({code:'SKIP', path:'omitted-' + n, detail:'test'}));
        });
        await h.api.typesAndIssues();
        await clickIn(h, 'issue-list', 'Next');
        assert(h.node('issue-list').textContent.includes('omitted-100'));
        assert(!h.node('type-list').textContent.includes('file-100'));
        await clickIn(h, 'type-list', 'Next');
        assert(h.node('type-list').textContent.includes('file-100'));
        await clickIn(h, 'issue-list', 'Previous');
        assert(h.node('issue-list').textContent.includes('omitted-0'));
        assert(h.node('type-list').textContent.includes('file-100'));
        assert.deepEqual(calls, [['types',0],['issues',0],['issues',100],['types',100]]);
    });
    await check('Storage bars preserve decimal labels, identity and sums past the exact Number range', async () => {
        const h = harness(), chosen = [];
        const items = ['9007199254740993', '9223372036854775807', 9, null].map((bytes, key) => ({ bytes, key, label: 'Entry ' + key }));
        h.api.storageMap('source-space', 'Logical', items, 'Current page', item => chosen.push(item.key));
        const region = h.node('source-space');
        assert.match(region.textContent, /9232379236109516809 B/);
        assert.match(region.textContent, /9007199254740993 B/);
        assert.match(region.textContent, /1 unknown/);
        assert.equal(descendants(region, 'BUTTON').length, 3);
        await descendants(region, 'BUTTON')[0].listeners.click[0]();
        assert.deepEqual(chosen, [0]);
        assert.equal(h.api.addBytes(Number.MAX_SAFE_INTEGER, 2), '9007199254740993');
    });
    await check('Checking an ordinary archive carries exact names, optional digest and no write approval', async () => {
        const h = harness(), name = 'folder/résumé & 001.txt';
        h.respond(url => readAction(url) === 'archive_open' ? {
            dialect: 'ZIP', container: 'zip', offset: 0, total: 1, logical_bytes: 42,
            entries: [{path: name, kind: 'file', bytes: 42, metadata: {compression_method: 0}}]
        } : baseRead(url));
        h.respondWork(action => {
            assert.equal(action, 'archive_verify');
            return {state: 'REFERENCE_MATCH', files_hashed: 1, bytes_hashed: 42, selection_sha256: 'a'.repeat(64), integrity: 'match'};
        });
        await h.node('open-ordinary-archive').onclick();
        input(h, 'Archive file').value = '/source.zip';
        await submit(h);
        assert.equal(posted(h, 'archive_verify').length, 0);
        const chosen = input(h, 'Select ' + name); chosen.checked = true; chosen.onchange();
        input(h, 'Previous selection SHA-256 (optional)').value = 'a'.repeat(64);
        await clickIn(h, 'dialog-body', 'Check contents');
        assert.deepEqual(posted(h, 'archive_verify')[0].args, {input: '/source.zip', format: 'zip', members: [name], expect_sha256: 'a'.repeat(64)});
        assert.match(h.node('dialog-body').textContent, /Reference matched/);
        chosen.checked = false; chosen.onchange();
        assert.doesNotMatch(h.node('dialog-body').textContent, /Reference matched/);
        assert.equal(posted(h, 'archive_restore').length, 0);
    });
    await check('Plan changes use read-only revision cursors and never treat empty ranges as completion', async () => {
        const h = harness(), revision = { ...plan, parent_plan: 'plan-prior' };
        const sample = { path: 'leaf', change: 'MOVED', before_package: 'P1', after_package: 'P2', before_codec: 'none', after_codec: 'gzip', after_level: 4, size: 4 };
        h.api.S.plan = revision.id;
        h.respond(url => {
            if (readAction(url) === 'packages') return { plan: revision, packages: [fullPackage], total: 1 };
            const a = readArgs(url);
            assert.equal(readAction(url), 'plan_diff');
            assert.equal(a.plan_id, 'plan-prior'); assert.equal(a.target_plan_id, revision.id);
            return a.cursor ? { rows: [sample], offset: 0, total: 1, next_cursor: null }
                : { rows: [], offset: 0, total: null, next_cursor: 'next.1' };
        });
        await h.api.packages();
        await clickIn(h, 'plan-revision-note', 'Compare changes');
        assert.match(h.node('dialog-body').textContent, /More entries/);
        await clickIn(h, 'dialog-body', 'Continue checking');
        assert.match(h.node('dialog-body').textContent, /Changes 1–1 of 1/);
        assert.match(h.node('dialog-body').textContent, /leafMovedP1.*P2.*gzip 4/);
        await clickIn(h, 'dialog-body', 'First page');
        assert.match(h.node('dialog-body').textContent, /More entries/);
        assert.equal(posted(h, 'plan_diff').length, 0);
        h.api.closeDialog();
    });
    await check('Operation details only use passive describe transport and cannot submit work', async () => {
        const h = harness(); h.respond((url, options) => { assert.equal(url, '/api/describe'); assert.equal(options.method, 'POST'); assert.deepEqual(JSON.parse(options.body), { action: 'verify', arguments: { bundle: '/archive/private' }, draft: {} }); return explanation(); });
        await h.api.showOperationDetails('verify', { bundle: '/archive/private' });
        assert.equal(h.requests.length, 1); assert.equal(posted(h, 'verify').length, 0); assert.equal(h.node('dialog-submit').hidden, true);
        assert(h.node('dialog-body').textContent.includes('Draft explanation')); assert(h.node('dialog-body').textContent.includes('Procedure')); assert(h.node('dialog-body').textContent.includes('Equivalent Archivist command'));
        await submit(h); assert.equal(h.requests.length, 1);
        h.api.closeDialog(); assert.equal(h.requests.length, 1);
    });
    await check('Operation details retain the draft form and restore its handler without executing it', async () => {
        const h = harness(); h.respond(() => explanation('scan')); let executed = 0;
        const field = new Element('input'); field.value = '/chosen'; h.api.dialog('Scan draft', field, 'Scan', () => { executed++; });
        h.api.setDialogOperation('scan', () => ({ root: field.value })); await h.node('dialog-operation-details').onclick();
        assert.equal(h.node('dialog-cancel').textContent, 'Back to form'); await submit(h); assert.equal(executed, 0);
        h.node('dialog-cancel').onclick(); assert.equal(h.node('dialog-title').textContent, 'Scan draft'); assert.equal(h.node('dialog-body').children[0], field); assert.equal(field.value, '/chosen'); assert.equal(h.node('dialog-submit').hidden, false);
        assert.equal(executed, 0); assert.equal(h.requests.length, 1);
    });
    await check('Changed inputs discard a delayed explanation and changed settings disable runnable copy', async () => {
        const h = harness(); let release, root = '/first'; h.respond(() => new Promise(resolve => { release = resolve; }));
        const pending = h.api.showOperationDetails('verify', () => ({ bundle: root })); root = '/second'; release(explanation());
        await assert.rejects(pending, /inputs, settings or workspace changed/); assert.equal(h.node('dialog').open, false);
        h.respond(() => explanation()); await h.api.showOperationDetails('verify', () => ({ bundle: root })); h.api.S.status.operational_settings.revision++;
        assert.equal(h.api.operationDetailsCurrent(), false); const panel = h.node('dialog-body').children[0]; assert.equal(panel.operationParts.commandCopy.disabled, true); assert(panel.textContent.includes('Stale explanation'));
        await assert.rejects(h.api.copyOperationText('command', panel, 'copied', true), /incomplete or stale/);
    });
    await check('Clipboard denial exposes selectable exact text and summaries use backend redaction', async () => {
        const copied = [], h = harness({ navigator: { clipboard: { writeText: async text => { copied.push(text); throw new Error('denied'); } } } }); h.respond(() => explanation());
        await h.api.showOperationDetails('verify', { bundle: '/archive/private' }); const panel = h.node('dialog-body').children[0];
        const summary = descendants(panel, 'BUTTON').find(node => node.textContent === 'Copy review summary'); await summary.listeners.click[0]();
        assert.equal(copied[0], explanation().copy.summary); assert(!copied[0].includes('/archive/private')); assert.equal(panel.operationParts.fallback.hidden, false); assert.equal(panel.operationParts.fallback.value, copied[0]); assert.equal(panel.operationParts.fallback.readOnly, true); assert.equal(h.document.activeElement, panel.operationParts.fallback); assert.equal(h.requests.length, 1);
    });
    await check('Incomplete command rendering stays non-runnable and treats archive labels as text', async () => {
        const h = harness(); h.respond(() => explanation('verify', { title: '<img src=x onerror=alert(1)>', command: { text: '<unresolved>', shell: 'unsupported', copyable: false, reason: 'Complete selection required.' }, blockers: [{ code: 'SELECTION_UNRESOLVED', message: 'Complete selection required.' }], copy: { command: null, summary: 'redacted', structured: '{}' } }));
        await h.api.showOperationDetails('verify', { bundle: '/archive/private' }); const panel = h.node('dialog-body').children[0]; assert.equal(panel.operationParts.commandCopy.disabled, true); assert.equal(h.node('dialog-title').textContent, '<img src=x onerror=alert(1)>'); assert.equal(descendants(panel, 'IMG').length, 0); assert.equal(posted(h, 'verify').length, 0);
    });
    await check('Compact explanation keeps destructive and physical read effects outside disclosures', async () => {
        const h = harness(), material = ['deletion', 'device_control', 'tape_motion', 'tape_write', 'host_read_effects'];
        const panel = h.api.operationExplanation(explanation('tape_write', { scope: { selection: null }, effects: material.map(code => ({ code, label: code, detail: 'Material effect: ' + code })), blockers: [{ code: 'MISSING', message: 'No current write authority.' }] }));
        const visibleText = panel.children.filter(child => typeof child !== 'string' && child.tagName !== 'DETAILS').map(child => child.textContent).join(' ');
        for (const code of material) assert(visibleText.includes('Material effect: ' + code));
        assert(visibleText.includes('No current write authority.')); assert(!visibleText.includes('Selection:')); assert.equal(h.requests.length, 0);
    });
    await check('Role references preserve selected identities instead of showing only generated resource IDs', async () => {
        const h = harness(), panel = h.api.operationExplanation(explanation('copy', { roles: [{ id: 'resource-1', role: 'destination', path: null, reference: 'destination-explicit-001', access: 'resolve-during-current-review' }, { id: 'resource-2', role: 'scratch', path: '/approved-control', access: 'temporary-write-after-workspace-approval' }] }));
        const roles = descendants(panel, 'DL')[0];
        assert(roles.textContent.includes('destination-explicit-001')); assert(roles.textContent.includes('Resolved during current review')); assert(roles.textContent.includes('Temporary writes need workspace approval')); assert(!roles.textContent.includes('resource-1')); assert.equal(h.requests.length, 0);
    });
    await check('Sampling and batch abandonment can be described without running either operation', async () => {
        const h = harness(); h.api.S.plan = 'plan-one'; h.api.S.package = 'P001001';
        h.respond((url, options) => readAction(url) === 'estimates' ? {rows:[]} : explanation(JSON.parse(options.body).action));
        await h.node('sample-codec').onclick(); await clickIn(h, 'sample-panel', 'Operation details');
        assert.deepEqual(JSON.parse(h.requests[1].options.body).arguments, { plan_id: 'plan-one', package_id: 'P001001', planned: true });
        assert.equal(posted(h, 'sample').length, 0); h.api.closeDialog();
        h.api.cancelBatchDialog({ id: 'batch-one', label: 'Pending intent' }); await h.node('dialog-operation-details').onclick();
        assert.deepEqual(JSON.parse(h.requests[2].options.body).arguments, { batch_id: 'batch-one' });
        assert.equal(posted(h, 'batch_cancel').length, 0); assert.equal(h.requests.length, 3);
    });
    await check('Scan details capture the complete form with explicit false and do not scan or inspect storage', async () => {
        const h = harness(); h.respond(() => explanation('scan')); h.api.newScan();
        input(h, 'Source directory').value = '/offline/source'; input(h, 'Label (optional)').value = 'Originals';
        await h.node('dialog-operation-details').onclick();
        assert.equal(h.requests.length, 1); const body = JSON.parse(h.requests[0].options.body); assert.equal(body.action, 'scan');
        assert.equal(body.arguments.cache_extensions, false); assert.equal(body.arguments.cache_fingerprints, false);
        assert.equal(body.arguments.root, '/offline/source'); assert.equal(body.arguments.label, 'Originals'); assert.equal(body.arguments.hash_files, false); assert.equal(body.arguments.cross_mounts, false); assert.equal(body.arguments.timeout, 1800); assert.equal(body.arguments.backend, 'filesystem');
        assert.equal(posted(h, 'scan').length, 0); assert.equal(h.requests.filter(item => readAction(item) === 'storage_inspect').length, 0);
    });
    await check('Changing storage preserves the path and disk choices while switching the exact reviewed action', async () => {
        const h = harness(); h.api.newScan();
        const root = input(h, 'Source directory'), storage = input(h, 'Keep scan in');
        const hash = descendants(h.node('dialog-body'), 'INPUT').find(node => node.title && node.title.includes('recorded content hash'));
        root.value = '/originals'; hash.checked = true;
        for (const value of ['memory', 'disk', 'memory', 'disk']) {
            storage.value = value; storage.listeners.change[0]();
            const action = value === 'disk' ? 'scan' : 'ram_plan';
            h.respond(() => explanation(action));
            await h.node('dialog-operation-details').onclick();
            const body = JSON.parse(h.requests[h.requests.length - 1].options.body);
            assert.equal(body.action, action);
            assert.equal(body.arguments.root, root.value);
            assert.equal(body.arguments.hash_files, value === 'disk' ? true : undefined);
            assert.equal(body.arguments.retain, value === 'memory' ? true : undefined);
            h.node('dialog-cancel').onclick();
        }
        assert(hash.checked);
        assert.equal(posted(h, 'scan').length + posted(h, 'ram_plan').length, 0);
    });
    await check('Task inspector keeps input nodes visible, blocks submit, stales edited commands, and returns to same draft', async () => {
        const h = harness(); h.respond(() => explanation('scan')); h.api.newScan();
        const root = input(h, 'Source directory'); root.value = '/chosen';
        await h.node('dialog-operation-details').onclick();
        assert.equal(h.node('dialog').getAttribute('aria-modal'), 'false');
        assert.equal(input(h, 'Source directory'), root); assert.equal(h.node('task-inspector').hidden, false);
        assert.equal(h.node('dialog-submit').hidden, true); await submit(h); assert.equal(posted(h, 'scan').length, 0);
        root.value = '/changed'; h.node('dialog-body').listeners.input[0]();
        const panel = h.node('task-inspector').children[1]; assert.equal(panel.operationParts.commandCopy.disabled, true);
        root.value = '/chosen'; h.node('dialog-body').listeners.input[0](); assert.equal(h.api.operationDetailsCurrent(), false);
        h.node('dialog-cancel').onclick(); assert.equal(h.node('task-inspector').hidden, true);
        assert.equal(input(h, 'Source directory'), root); assert.equal(h.node('dialog-submit').hidden, false);
    });
    await check('Build description preserves every selected package and does not freeze a selection or run preflight', async () => {
        const h = harness(); h.api.S.plan = 'plan-one'; h.respond(() => explanation('build')); h.api.buildDialog();
        input(h, 'Staging output directory').value = '/stage/new'; input(h, 'Build scope').value = 'packages';
        const ids = Array.from({length: 10001}, (_, i) => 'P' + String(i + 1).padStart(6, '0')); input(h, 'Build package IDs').value = ids.join(',');
        await h.node('dialog-operation-details').onclick(); const body = JSON.parse(h.requests[0].options.body);
        assert.deepEqual(body.arguments.packages, ids); assert.equal(body.arguments.parity_percent, 0); assert.equal(body.arguments.accept_exclusions, false); assert.equal(body.arguments.preservation, 'logical-files-v1');
        assert.equal(h.requests.length, 1); assert.equal(posted(h, 'package_selection').length, 0); assert.equal(posted(h, 'preflight_build').length, 0);
    });
    await check('Source-scoped build description marks unresolved closure without substituting the visible package page', async () => {
        const h = harness(); h.api.S.plan = 'plan-one'; h.respond(url => url === '/api/describe' ? explanation('build', { command: { copyable: false, text: 'Incomplete', reason: 'Selection unresolved' }, copy: { command: null, summary: 'redacted', structured: '{}' } }) : { sources: [{label: 'Source A', root:'/source/A', snapshot_id:'scan-a'}, {label:'Source B', root:'/source/B', snapshot_id:'scan-b'}] });
        h.api.buildDialog(); const scope = input(h, 'Build scope'); scope.value = 'sources'; await scope.listeners.change[0](); input(h, 'Build source scan-b').checked = true;
        await h.node('dialog-operation-details').onclick(); const call = h.requests.find(item => item.url === '/api/describe'), body = JSON.parse(call.options.body);
        assert.deepEqual(body.draft, { selection_scope: 'sources', source_snapshot_ids:['scan-b'] }); assert.equal(body.arguments.packages, undefined); assert.equal(body.arguments.selection, undefined); assert.equal(posted(h, 'package_selection').length, 0); assert.equal(h.node('task-inspector').children[1].operationParts.commandCopy.disabled, true);
    });
    await check('Current approval review includes the common procedure while describe carries no approval', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => ({ approval:'current-secret', write_targets:[{path:'/stage/new',role:'staging',scope:'subtree'}] }));
        await h.api.reviewAndRun('build', { plan_id:'plan-one',output:'/stage/new',parity_percent:0 });
        const call=h.requests.find(item=>item.url==='/api/describe'); assert(call); assert.equal(JSON.parse(call.options.body).arguments.approval,undefined); assert(h.node('dialog-body').textContent.includes('Procedure')); assert(h.node('dialog-body').textContent.includes('Current capacity, identities and complete review evidence')); assert.equal(h.node('dialog-submit').hidden,false); assert.equal(posted(h,'build').length,0); assert.equal(h.document.activeElement,h.node('dialog-close'));
    });
    await check('Large passive reviews stay out of the URL and retain the last selected path and package', async () => {
        const h = harness(), roots = Array.from({length:640}, (_, i) => '/photos/' + 'é'.repeat(100) + i);
        roots[roots.length - 1] = '/' + 'photos/'.repeat(640) + 'last';
        const packages = Array.from({length:10000}, (_, i) => 'P' + String(i).padStart(6, '0'));
        h.respond((call, options) => {
            if (call === '/api/workspace-review') {
                assert.deepEqual(JSON.parse(options.body), {path:'/control', protected_sources:roots});
                return {approval:'current', write_targets:[]};
            }
            assert.equal(call.url, '/api/read');
            assert.equal(readAction(call), 'packages');
            assert.deepEqual(readArgs(call), {packages});
            return {total: packages.length};
        });
        h.api.showWorkspaceApproval({workspace:'/control', workspace_approved:false});
        h.node('workspace-protected-sources').value = roots.join('\n');
        await h.node('workspace-approval-review').onclick();
        assert.equal(h.node('workspace-approval-accept').disabled, false);
        assert.equal((await h.api.read('packages', {packages})).total, packages.length);
        assert(h.requests.every(r => !r.url.includes('?') && r.options.body.length > 65536));
        assert.equal(posted(h, 'scan').length, 0);
    });
    await check('Initial source-media designation is explicit and any edit invalidates workspace review', async () => {
        const h = harness(); h.respond((url, options) => { assert.equal(url, '/api/workspace-review'); assert.deepEqual(JSON.parse(options.body).protected_sources,['/original/disk','/original/trailing ']); return {approval:'workspace-current',write_targets:[]}; });
        h.api.showWorkspaceApproval({workspace:'/control',workspace_approved:false}); h.node('workspace-protected-sources').value='/original/disk\n/original/trailing ';
        await h.node('workspace-approval-review').onclick(); assert.equal(h.node('workspace-approval-accept').disabled,false);
        h.node('workspace-protected-sources').value='/different'; h.node('workspace-protected-sources').listeners.input[0](); assert.equal(h.node('workspace-approval-accept').disabled,true); await h.node('workspace-approval-accept').onclick(); assert.equal(h.requests.filter(item=>item.url==='/api/workspace').length,0);
    });
    await check('Protected-source policy form binds the recorded revision and never assumes source-folder protection is a disk lock', async () => {
        const h = harness(), policy={format:'ArchivistSourceMediaPolicy/1',revision:7,assignments:[{root:'/original',identity:{volume:'fixture'}}],scope:'OBSERVED_VOLUME_AND_BACKING',os_read_only_changed:false};
        h.respond(url => url==='/api/describe' ? explanation('source_media_update') : policy);
        await h.api.sourceMediaDialog(); assert(h.node('dialog-body').textContent.includes('Every writable role')); assert(h.node('dialog-body').textContent.includes('does not change operating-system flags')); input(h,'Protected source roots').value='/original\n/other';
        await h.node('dialog-operation-details').onclick(); const body=JSON.parse(h.requests.find(item=>item.url==='/api/describe').options.body); assert.deepEqual(body.arguments,{roots:['/original','/other'],expected_revision:7}); assert.equal(posted(h,'source_media_update').length,0);
        assert.throws(()=>h.api.protectedSourceRoots('/same\n/same'),/once/); assert.equal(h.api.protectedSourceRoots(Array.from({length:300},(_,i)=>'/'+i).join('\n')).length,300);
        const longRoot = '/' + 'photos/'.repeat(640) + 'last';
        assert.equal(h.api.protectedSourceRoots(longRoot)[0], longRoot);
        assert.throws(() => h.api.protectedSourceRoots('/photos\0/last'), /null character/);
    });
    await check('Compact archive action groups retain every lifecycle control without promoting deletion', async () => {
        const h=harness(); h.api.S.builds=[{id:'build-one',state:'COMPLETE',plan_id:'plan-one',path:'/staging/one'}]; h.api.renderBuilds();
        const row=h.node('build-rows').children[0], group=descendants(row,'DETAILS')[0]; assert(group); assert.equal(descendants(group,'SUMMARY')[0].textContent,'More actions');
        const labels=descendants(row,'BUTTON').map(item=>item.textContent); for(const label of ['Copy…','Verify','Continue build…','Reconnect staging…','Calibrate…','Recover','Retention…','Evidence']) assert(labels.includes(label));
        assert.equal(descendants(row,'BUTTON').find(item=>item.className==='primary').textContent,'Copy…'); assert.equal(group.open,false);
    });
    await check('Operation explanation displays bidi and control characters as visible code points', async () => {
        const h=harness(); assert.equal(h.api.operationVisible('/name\u202Etxt\t'),'\/name\\u202etxt\\u0009');
        const panel=h.api.operationExplanation(explanation('verify',{parameters:[{name:'bundle',value:'/name\u202Etxt',display_value:'"/name\\u202etxt"',origin:'explicit',changed:true}],roles:[{id:'source-1',role:'source',path:'/name\u202Etxt',access:'read'}]}));
        assert(!panel.textContent.includes('\u202E')); assert(panel.textContent.includes('\\u202e'));
    });
    await check('Observed outcome keeps unobserved and uncertain steps distinct from executed work', async () => {
        const h=harness(), panel=h.api.operationOutcome({format:'ArchivistOperationOutcome/1',action:'build',state:'INTERRUPTED',evidence_basis:'Durable phase records only; no syscall trace.',steps:[{id:'one',title:'Read source',state:'executed',evidence:'Recorded read phase'},{id:'two',title:'Publish',state:'not_observed'},{id:'three',title:'Cleanup',state:'uncertain'}],completion:{state:'INTERRUPTED'}});
        assert(panel.textContent.includes('Not observed')); assert(panel.textContent.includes('Uncertain')); assert(panel.textContent.includes('Executed')); assert(panel.textContent.includes('no syscall trace')); assert.equal(h.requests.length,0);
    });
    await check('Native outcome observations expose incomplete arguments and omission without executable copy', async () => {
        const h = harness(), panel = h.api.operationOutcome({ format: 'ArchivistOperationOutcome/1', action: 'build', state: 'FAILED', steps: [{ title: 'Waiting for media', state: 'waiting' }], unobserved_procedure_steps: true, native_commands: [{ id: 'native-1', argv: ['encoder', '/path\u202Ename'], arguments_complete: false, argument_count: 8, state: 'failed_or_uncertain', returncode: null, routing: { stdout: 'explicit descriptor' } }], commands_omitted: 3, steps_omitted: 2, recording_errors: 1, completion: { job_state: 'FAILED', physical_media_qualification: 'NOT_ESTABLISHED' } });
        for (const text of ['Waiting', 'Failed or uncertain', 'Argument evidence is incomplete', '3 additional native launch records', '2 additional milestone records', '1 evidence recording errors', 'not archive verification', '\\u202e']) assert(panel.textContent.includes(text), text);
        assert(!panel.textContent.includes('\u202E')); assert.equal(descendants(panel, 'BUTTON').length, 0); assert.equal(h.requests.length, 0);
        const absent = h.api.operationOutcome({ format: 'ArchivistOperationOutcome/1', action: 'scan', state: 'COMPLETE', steps: [], native_commands: [] });
        assert(absent.textContent.includes('Missing evidence does not mean a step was skipped')); assert(absent.textContent.includes('does not establish that no child process ran'));
    });
    await check('The common permission review distinguishes application scope from an OS lock', async () => {
        const h = harness(), panel = h.api.writeTargetsReview({ write_targets: [{ path: '/stage/new-set', role: 'staging', anchor: '/stage', scope: 'subtree', read_only: false, storage_identity: { volume: 'fixture-one' } }, { path: '/tape', role: 'destination', anchor: '/tape', scope: 'subtree', read_only: null }] });
        assert(panel.textContent.includes('write access starts denied')); assert(panel.textContent.includes('/stage/new-set')); assert(panel.textContent.includes('Staging output')); assert(panel.textContent.includes('does not permanently unlock')); assert(panel.textContent.includes('no operating-system lock is claimed'));
        assert.equal(h.requests.length, 0);
    });
    await check('An incomplete backend permission review cannot offer execution', async () => {
        const h = harness({ incompleteReview: true }); h.respond(baseRead); h.respondWork(() => ({ approval: 'missing-targets' }));
        await assert.rejects(h.api.reviewAndRun('destination', { path: '/unreviewed', label: 'No permission' }), /complete write-target review/);
        assert.equal(posted(h, 'destination').length, 0);
    });
    await check('A saved revision loads its packages once and replaces the previous reopening choice', async () => {
        const h = harness();
        h.api.selectPlan('previous-plan');
        h.respond(call => readAction(call) === 'members' ? {rows: [], total: 0} : baseRead(call));
        h.respondWork(() => ({id: plan.id}));
        await h.api.work('revise', {plan_id: 'previous-plan'});
        assert.deepEqual(h.requests.filter(call => readAction(call) === 'packages').map(call => readArgs(call).plan_id), [plan.id]);
        assert.equal(h.api.S.plan, plan.id);
        assert.equal(h.api.S.view, 'plan');
        assert.equal(h.requests.filter(call => readAction(call) === 'members').length, 1);
        assert.equal(descendants(h.node('package-pages'), 'BUTTON').length, 0);
        assert.equal(descendants(h.node('member-pages'), 'BUTTON').length, 0);
        await flushPreferences(h);
        const saved = h.requests.filter(call => call.url === '/api/preferences');
        assert.equal(saved.length, 1);
        assert.equal(JSON.parse(saved[0].options.body).selected_plan, plan.id);
    });
    await check('A completed scan or listing import opens at its root and remembers the observation', async () => {
        const scan = { id: 'replacement', state: 'COMPLETE', counts: {eligible_files: 0, excluded: 0, errors: 0} };
        for (const action of ['scan', 'import_efu']) {
            const h = harness();
            Object.assign(h.api.S, {scan: 'previous', node: 12, treeOffset: 100});
            h.respond(call => readAction(call) === 'browse'
                ? {scan, directory: {id: 1, parent: null}, rows: [], total: 0} : baseRead(call));
            h.respondWork(() => ({snapshot_id: scan.id}));
            await h.api.work(action, {});
            assert.deepEqual(h.requests.filter(call => readAction(call) === 'browse').map(readArgs),
                [{snapshot_id: scan.id, node_id: null, offset: 0}]);
            await flushPreferences(h);
            const saved = h.requests.find(call => call.url === '/api/preferences');
            assert.equal(JSON.parse(saved.options.body).selected_snapshot, scan.id);
        }
    });
    await check('Reopening never browses partial scans or silently changes a cleared plan', async () => {
        for (const state of ['FAILED', 'RUNNING']) {
            const h = harness();
            const scan = { id: 'interrupted', backend: 'filesystem', state, counts: {} };
            h.respond(call => {
                switch (readAction(call)) {
                case 'status': return { ...baseRead(call), preferences: { selected_snapshot: scan.id, selected_plan: null } };
                case 'scans': return [{ ...scan, id: 'previous', state: 'COMPLETE' }, scan];
                case 'plans': return [plan];
                default: return baseRead(call);
                }
            });
            await h.api.refresh({opening: true});
            assert.equal(h.api.S.plan, null);
            assert.equal(h.api.S.scan, scan.id);
            assert(h.node('scan-summary').textContent.includes('Jobs'));
            assert(!h.node('scan-summary').textContent.includes('undefined'));
            assert(h.node('source-table').hidden && h.node('use-plan').disabled);
            assert(!h.node('new-plan').disabled);
            assert(!h.requests.some(call => ['browse', 'packages'].includes(readAction(call))));
            assert(onlyReads(h.requests));
        }
    });
    await check('Empty workflow links to Sources; failed scans do not imply plan readiness', async () => {
        const h = harness(); h.api.S.scans = [{id:'failed',state:'FAILED',label:'Failed scan',counts:{files:0}}];
        h.api.renderScans(); assert.equal(h.node('use-plan').disabled,true); assert.equal(h.node('new-plan').disabled,true);
        assert(h.node('sources-next').textContent.includes('No usable observation'));
        h.api.S.scans.push({id:'observed',state:'REVIEW',label:'Review',counts:{files:1}});
        h.api.renderScans(); assert.equal(h.node('use-plan').disabled,false);
        assert(h.node('sources-next').textContent.includes('exclusions'));
        assert.equal(h.requests.length,0);
    });
    await check('Archive verification shows its own result and source path without claiming other media', async () => {
        const h = harness(); h.api.S.view='archive';
        h.api.showRecovery({state:'CONTENTS_VERIFIED',packages:1,members:2,logical_bytes:10},'archive-verification-result','/stage/archive');
        assert.equal(h.node('archive-verification-result').hidden,false);
        assert(h.node('archive-verification-result').textContent.includes('/stage/archive'));
        assert.equal(h.node('archive-verification-result').dataset.state, 'CONTENTS_VERIFIED');
        assert(h.node('archive-verification-result').textContent.includes('Archive contents verified'));
        assert(!h.node('recovery-result').textContent.includes('CONTENTS_VERIFIED'));
    });
    await check('Startup mode changes do not submit permission or settings writes before approval', async () => {
        const h = harness(); h.api.showWorkspaceApproval({workspace:'/control',workspace_approved:false});
        h.node('startup-appearance').onclick();
        assert.equal(h.document.documentElement.dataset.appearance,'dark');
        assert.equal(h.node('workspace-approval-accept').disabled,true);
        assert.equal(h.requests.length,0);
    });
    await check('Initial workspace page reviews read-only and invalidates permission after path edits', async () => {
        const h = harness();
        h.respond(url => { assert(url === '/api/workspace-review'); return { approval: 'workspace-current', write_targets: [{ path: '/control', role: 'workspace', anchor: '/', scope: 'subtree', read_only: false }] }; });
        h.api.showWorkspaceApproval({ workspace: '/control', workspace_approved: false });
        assert.equal(h.node('app-shell').hidden, true); assert.equal(h.node('workspace-onboarding').hidden, false); assert.equal(h.node('workspace-approval-accept').disabled, true); assert.equal(h.requests.length, 0);
        h.node('workspace-approval-review').focus();
        await h.node('workspace-approval-review').onclick();
        assert(h.document.activeElement === h.node('workspace-approval-state'));
        assert.equal(h.requests.length, 1); assert.equal(h.requests[0].options.method, 'POST'); assert.deepEqual(JSON.parse(h.requests[0].options.body), {path:'/control'}); assert.equal(h.node('workspace-approval-accept').disabled, false);
        assert(h.node('workspace-approval-report').textContent.includes('/control'));
        h.node('workspace-approval-path').value = '/different'; h.node('workspace-approval-path').listeners.input[0]();
        assert.equal(h.node('workspace-approval-accept').disabled, true); await h.node('workspace-approval-accept').onclick();
        assert.equal(h.requests.filter(r => r.url === '/api/workspace').length, 0);
    });
    await check('A slow location review leaves focus on a later edit with no approval', async () => {
        const h = harness();
        let respond;
        h.respond(() => new Promise(resolve => { respond = resolve; }));
        h.api.showWorkspaceApproval({ workspace: '/control', workspace_approved: false });
        const inspect = h.node('workspace-approval-review');
        inspect.focus();
        const pending = inspect.onclick();
        await new Promise(resolve => setImmediate(resolve));
        const location = h.node('workspace-approval-path');
        location.focus(); location.value = '/new'; location.listeners.input[0]();
        respond({ approval:'old', write_targets:[] });
        await pending;
        assert(h.document.activeElement === location);
        assert(h.node('workspace-approval-accept').disabled);
        assert(!inspect.disabled);
    });
    await check('A lost initial workspace acknowledgement cannot be replayed from the approval button', async () => {
        const h = harness(); h.respond(url => { if (url === '/api/workspace-review') return { approval: 'workspace-current', write_targets: [{ path: '/control', role: 'workspace', scope: 'subtree' }] }; if (url === '/api/workspace') throw new Error('Response lost'); return baseRead(url); });
        h.api.showWorkspaceApproval({ workspace: '/control', workspace_approved: false }); await h.node('workspace-approval-review').onclick(); await h.node('workspace-approval-accept').onclick();
        assert(h.node('workspace-approval-state').textContent.includes('Reload before continuing')); assert.equal(h.node('workspace-approval-accept').disabled, true); await h.node('workspace-approval-accept').onclick();
        assert.equal(h.requests.filter(r => r.url === '/api/workspace').length, 1);
        assert.deepEqual(JSON.parse(h.requests.find(r => r.url === '/api/workspace').options.body), { path: '/control', approval: 'workspace-current' });
    });
    await check('Workspace switching requires review and submits its exact approval only after confirmation', async () => {
        const h = harness(); h.respond(url => url === '/api/workspace-review' ? { approval: 'switch-current', write_targets: [{ path: '/next', role: 'workspace', scope: 'subtree' }] } : url === '/api/workspace' ? { workspace_generation: 'workspace-next' } : baseRead(url));
        await assert.rejects(h.api.activateWorkspace('/next'), /Review and approve/); assert.equal(h.requests.length, 0);
        await h.api.reviewWorkspace('/next'); assert.equal(h.requests.filter(r => r.url === '/api/workspace').length, 0); assert(h.node('dialog-body').textContent.includes('/next'));
        await submit(h); const call = h.requests.find(r => r.url === '/api/workspace'); assert.deepEqual(JSON.parse(call.options.body), { path: '/next', approval: 'switch-current' });
    });
    await check('Off-page selection opens its actual gzip encoding and level', async () => {
        const h = harness(); Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packages: [{ ...fullPackage, id: 'P000101', codec: 'none', level: 3 }] });
        h.respond(url => { assert.equal(readAction(url), 'package'); return fullPackage; });
        await h.node('edit-codec').onclick();
        assert.equal(descendants(h.node('encoding-editor'), 'SELECT')[0].value, 'gzip');
        assert.equal(Number(descendants(h.node('encoding-editor'), 'INPUT')[0].value), 5);
        assert.equal(h.node('dialog').open, false);
        assert.equal(h.requests.length, 1);
    });
    await check('Sampling shows the live original-read amount and does nothing on cancel or stale input', async () => {
        const h = harness();
        Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(url => {
            if (readAction(url) !== 'preflight_sample') return baseRead(url);
            return { operation: 'sample', arguments: readArgs(url), selection_sha256: 'a'.repeat(64), write_targets: [], approval: 'sample-approval', files: 2, read_bytes: 8000, source: '/source/projects', experiments: [{codec: 'gzip',level:5}], effect: 'Read sample' };
        });
        h.respondWork(() => { throw new Error('Not confirmed'); });
        await h.node('sample-codec').onclick();
        await clickIn(h, 'sample-panel', 'Review sample');
        assert.match(h.node('dialog-body').textContent, /2 original files/);
        assert.match(h.node('dialog-body').textContent, /source\/projects/);
        input(h, 'Maximum original read','sample-panel').value = '1';
        await submit(h);
        assert.match(h.node('dialog-error').textContent, /expired/);
        h.api.closeDialog(); assert.equal(posted(h, 'sample').length, 0);
    });
    await check('A single offline price precedes any optional read and cannot spill into another selection', async () => {
        const h = harness();
        Object.assign(h.api.S, {plan:plan.id, package:fullPackage.id, packageRecord:fullPackage, packagePlan:plan.id});
        const answer = {plan_id:plan.id, rows:[{package_id:fullPackage.id, codec:'gzip', level:5, forecast_encoded_bytes:900, estimated_artifact_bytes:1800, codec_allowance_bytes:120, basis:'HEURISTIC'}]};
        h.respond(url => {
            assert.equal(readAction(url), 'estimates');
            assert.deepEqual(readArgs(url), {plan_id:plan.id, package_id:fullPackage.id});
            return answer;
        });
        await h.node('sample-codec').onclick();
        assert.equal(h.requests.length, 1);
        assert.match(h.node('sample-panel').textContent, /No source read/);
        assert.match(h.node('sample-panel').textContent, /Automatic · Read size from available memory/);
        assert.match(h.node('sample-panel').textContent, /Archive budget .* including .* possible expansion/);
        assert.equal(posted(h,'sample').length,0);
        h.respond(() => { h.api.S.package = 'P000002'; return answer; });
        await h.node('sample-codec').onclick();
        assert.doesNotMatch(h.node('sample-panel').textContent, /No source read/);
        assert.equal(posted(h,'sample').length,0);
    });
    await check('Automatic measurement binds the resolved coverage and only the planned setting', async () => {
        const h = harness();
        Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(url => {
            if (readAction(url) !== 'preflight_sample') return baseRead(url);
            const args = readArgs(url);
            assert.equal(args.planned, true); assert.equal(args.whole, undefined);
            return {operation:'sample', arguments:args, write_targets:[], approval:'partial', files:48, read_bytes:65536, source:'/projects', whole:false, experiments:[{codec:'gzip',level:6}], effect:'Estimate from selected regions'};
        });
        h.node('sample-results').textContent = 'Earlier estimate';
        h.respondWork(() => {
            assert.equal(h.node('sample-results').textContent,'');
            return {whole:false, recovery_limit:64, sample_bytes:65536, logical_bytes:99999, results:[{codec:'gzip',level:6,planned:true,forecast_encoded_bytes:16384,no_further_savings_bytes:20000}]};
        });
        await h.node('sample-codec').onclick();
        const mode = input(h,'Measurement','sample-panel');
        assert.equal(mode.value,'planned');
        await clickIn(h,'sample-panel','Review sample');
        assert.match(h.node('dialog-body').textContent,/Partial sample/);
        assert(h.node('dialog-body').textContent.includes((65536).toLocaleString() + ' bytes'));
        assert.equal(h.node('sample-results').textContent,'Earlier estimate');
        assert.equal(posted(h,'sample').length,0);
        await submit(h);
        assert.equal(posted(h,'sample')[0].args.planned,true);
        assert.match(h.node('sample-results').textContent,/estimated archive/);
        assert.match(h.node('sample-results').textContent,/first 64 changes/);
        assert.match(h.node('sample-results').textContent,/unread data/);
        assert.doesNotMatch(h.node('sample-results').textContent,/Suggested setting/);
    });
    await check('Whole-package measurement is an explicit choice and shows one framed length', async () => {
        const h = harness();
        Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(url => {
            if (readAction(url) !== 'preflight_sample') return baseRead(url);
            const args = readArgs(url);
            assert.equal(args.whole, true);
            return { operation:'sample', arguments:args, write_targets:[], approval:'full', files:100, read_bytes:65536, source:'/projects', experiments:[{codec:'gzip',level:6}], effect:'Read complete files' };
        });
        h.respondWork(() => ({whole:true, sample_bytes:65536, logical_bytes:65536, results:[{codec:'gzip',level:6,planned:true,forecast_encoded_bytes:16384}]}));
        await h.node('sample-codec').onclick();
        const mode = input(h,'Measurement','sample-panel');
        assert.equal(mode.value,'planned');
        mode.value='whole'; mode.listeners.change[0]();
        await clickIn(h,'sample-panel','Review sample');
        assert.equal(posted(h,'sample').length,0);
        await submit(h);
        assert.equal(posted(h,'sample')[0].args.whole,true);
        assert.match(h.node('sample-results').textContent,/25.00% including archive framing/);
    });
    await check('Read limits stay explicit and correction removes only the inline review error', async () => {
        const h = harness();
        h.respondWork(action => { assert.equal(action, 'estimates'); return {rows: []}; });
        const record = {...fullPackage, logical_bytes:1465200, file_count:1280};
        Object.assign(h.api.S, {plan:plan.id, package:record.id, packageRecord:record, packagePlan:plan.id});
        h.node('notice').textContent = 'Unrelated service warning';
        h.respond(url => {
            if (readAction(url) !== 'preflight_sample') return baseRead(url);
            const args = readArgs(url);
            if (args.max_bytes < record.logical_bytes) throw new Error('SAMPLE_WHOLE: Limit too small');
            return {operation:'sample', arguments:args, write_targets:[], approval:'full', files:1280, read_bytes:record.logical_bytes, estimated_working_bytes:44000000, source:'/projects', experiments:[{codec:'gzip',level:6}], effect:'Read complete files'};
        });
        await h.node('sample-codec').onclick();
        const mode = input(h, 'Measurement', 'sample-panel'), limit = input(h, 'Maximum original read', 'sample-panel');
        mode.value = 'whole'; mode.listeners.change[0]();
        limit.value = '1'; limit.listeners.input[0]();
        assert.match(h.node('sample-panel').textContent, /Select at least 2 MiB/);
        assert.equal(limit.value, '1');
        await clickIn(h, 'sample-panel', 'Review sample');
        assert.match(h.node('sample-panel').textContent, /Limit too small/);
        assert.equal(h.node('notice').textContent, 'Unrelated service warning');
        limit.value = '4'; limit.listeners.input[0]();
        await clickIn(h, 'sample-panel', 'Review sample');
        assert.doesNotMatch(h.node('sample-panel').textContent, /Limit too small|Select at least|entry limit/);
        assert.match(h.node('dialog-body').textContent, /Estimated working memory/);
        assert.equal(h.node('notice').textContent, 'Unrelated service warning');
        assert.equal(posted(h, 'sample').length, 0);
    });
    await check('Complete comparisons show both framed lengths without partial-sample columns', async () => {
        const h = harness();
        Object.assign(h.api.S, {plan:plan.id, package:fullPackage.id, packageRecord:fullPackage, packagePlan:plan.id});
        h.respond(url => readAction(url) === 'preflight_sample' ? {operation:'sample', arguments:readArgs(url), write_targets:[], approval:'full', files:1, read_bytes:2048, source:'/projects', experiments:[fullPackage], effect:'Read complete files'} : baseRead(url));
        h.respondWork(() => ({whole:true, sample_bytes:2048, logical_bytes:2048, recommendation:{codec:'gzip',level:6,criterion:'Fastest close result'}, results:[
            {codec:'gzip',level:5,forecast_encoded_bytes:512,planned:true,encode_seconds:0.005,decode_seconds:0.003},
            {codec:'gzip',level:6,forecast_encoded_bytes:498,trial:true}
        ]}));
        await h.node('sample-codec').onclick();
        input(h,'Measurement','sample-panel').value = 'whole';
        const compare = input(h,'Try another setting on the same bytes','sample-panel');
        compare.checked = true; compare.onchange();
        await clickIn(h,'sample-panel','Review sample'); await submit(h);
        const view = h.node('sample-results').textContent;
        assert.match(view, /512 bytes · 25.00%/);
        assert.match(view, /498 bytes · 24.32%/);
        assert.match(view, /Encode 5.0 ms · Decode 3.0 ms/);
        assert.doesNotMatch(view, /If unread bytes/);
        await clickIn(h,'sample-results','Review TAR + gzip · 6');
        assert.equal(posted(h,'sample').length,1);
        assert.equal(posted(h,'revise').length,0);
    });
    await check('A trial result opens the editor without saving or reading originals twice', async () => {
        const h = harness();
        Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(url => {
            if (readAction(url) !== 'preflight_sample') return baseRead(url);
            const args = readArgs(url);
            assert.deepEqual(args.trial, {codec: 'gzip', level: 4});
            return { operation: 'sample', arguments: args, selection_sha256: 'a'.repeat(64), write_targets: [], approval: 'reviewed', files: 1, read_bytes: 2048, source: '/projects', experiments: [args.trial] };
        });
        h.respondWork(() => ({ sample_bytes: 2048, logical_bytes: 4096, basis: 'Measured', recommendation: { codec: 'gzip', level: 4, forecast_encoded_bytes: 910, criterion: '2 settings tie for the smallest projection.', minimum_forecast_bytes: 910, within_two_percent: [
            {codec: 'gzip',level: 4,forecast_encoded_bytes: 910}, {codec: 'gzip',level: 6,forecast_encoded_bytes: 910},
            {codec: 'gzip',level: 3,forecast_encoded_bytes: 921}
        ] }, results: [
            {codec: 'gzip',level: 4,forecast_encoded_bytes: 910,output_bytes: 400,encoded_input_ratio: 0.195,encode_seconds: 0.002,decode_seconds: 0.001,trial: true}
        ] }));
        await h.node('sample-codec').onclick();
        const compare = input(h, 'Try another setting on the same bytes', 'sample-panel');
        compare.checked = true; compare.onchange();
        input(h, 'Compression level', 'sample-panel').value = '4';
        await clickIn(h, 'sample-panel', 'Review sample'); await submit(h);
        const comparison = h.node('sample-results').textContent;
        assert(comparison.includes('Suggested setting'));
        assert(comparison.includes('2 settings tie'));
        assert(comparison.includes('Within 2%'));
        assert(comparison.includes('gzip · 4 (smallest projection)'));
        assert(comparison.includes('gzip · 6 (smallest projection)'));
        assert(!comparison.includes('gzip · 3 (smallest projection)'));
        await clickIn(h, 'sample-results', 'Review TAR + gzip · 4');
        assert(h.node('encoding-editor').textContent.includes('910 B'));
        assert.equal(input(h, 'Encoding', 'encoding-editor').value, 'gzip');
        assert.equal(Number(input(h, 'Compression level', 'encoding-editor').value), 4);
        assert.equal(posted(h, 'sample').length, 1); assert.equal(posted(h, 'revise').length, 0);
    });
    await check('Method sliders reset to a sensible default and zero stores the same container', async () => {
        const h = harness();
        Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(baseRead);
        await h.node('edit-codec').onclick();
        const slider = input(h, 'Compression level', 'encoding-editor'), codec = input(h, 'Encoding', 'encoding-editor');
        assert.equal(slider.type, 'range'); assert.equal(slider.max, '9');
        codec.value = 'zstd'; codec.listeners.change[0]();
        assert.equal(slider.max, '22'); assert.equal(slider.value, '3');
        slider.value = '22'; slider.listeners.input[0]();
        assert.match(h.node('encoding-editor').textContent, /extra memory/);
        codec.value = 'zip-deflate'; codec.listeners.change[0]();
        assert.equal(slider.max, '9'); assert.equal(slider.value, '6');
        slider.value = '0'; slider.listeners.input[0]();
        await clickIn(h, 'encoding-editor', 'Save revision');
        const review = h.requests.find(r => readAction(r) === 'preflight_revise');
        assert.deepEqual(readArgs(review).codec_changes, { [fullPackage.id]: { codec: 'zip-store', level: 0 } });
    });
    await check('Compression targets all pages or the frozen checked IDs and keeps level-only edits method-free', async () => {
        for (const checked of [true, false]) {
            const h = harness(); Object.assign(h.api.S, { plan: plan.id, planRecord: plan, packages: [fullPackage] });
            if (checked) { h.api.S.selected.add('P000001'); h.api.S.selected.add('P000203'); }
            h.respond(baseRead); await h.node('bulk-codec').onclick();
            const change = input(h, 'Change');
            change.value = 'level'; change.listeners.change[0]();
            input(h, 'Compression level').value = '4';
            await submit(h);
            const review = h.requests.find(r => readAction(r) === 'preflight_revise');
            assert.deepEqual(readArgs(review).compression, { packages: checked ? ['P000001', 'P000203'] : 'all', level: 4 });
            assert.equal(posted(h, 'revise').length, 0);
        }
    });
    await check('Encoding review leaves no job on cancellation and refuses an edited draft', async () => {
        const h = harness();
        Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(baseRead); h.respondWork(() => { throw new Error('No task should run.'); });
        await h.node('edit-codec').onclick();
        await clickIn(h, 'encoding-editor', 'Save revision');
        assert.equal(h.node('dialog-title').textContent, 'Review revision');
        assert.match(h.node('dialog-body').textContent, /gzip level 5/);
        h.api.closeDialog();
        assert.equal(posted(h, 'revise').length, 0);
        await clickIn(h, 'encoding-editor', 'Save revision');
        descendants(h.node('encoding-editor'), 'INPUT')[0].value = '6';
        await submit(h);
        assert.match(h.node('dialog-error').textContent, /expired/);
        assert.equal(h.requests.filter(r => r.url === '/api/task').length, 0);
    });
    await check('Reverting copies the parent decisions into a new child only after review', async () => {
        const h = harness(), revision = { ...plan, parent_plan: 'plan-prior' };
        h.api.S.plan = revision.id;
        h.respond(url => {
            if (readAction(url) === 'packages') return { plan: revision, packages: [fullPackage], total: 1 };
            if (readAction(url) === 'plan_diff') return { rows: [], total: 0 };
            return baseRead(url);
        });
        h.respondWork(action => { assert.equal(action, 'revert'); return { id: 'copy-of-parent', state: 'READY' }; });
        await h.api.packages();
        await clickIn(h, 'plan-revision-note', 'Compare changes');
        await clickIn(h, 'dialog-body', 'Revert to previous revision…');
        assert.equal(h.node('dialog-title').textContent, 'Review revert');
        assert.equal(posted(h, 'revert').length, 0);
        await submit(h);
        assert.deepEqual(posted(h, 'revert').map(item => item.args), [
            { plan_id: revision.id, target_plan_id: 'plan-prior', approval: 'fixture-revert-approval' }
        ]);
    });
    await check('A retained package editor cannot revise a different selected package', async () => {
        const h = harness(); Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.respond(baseRead); await h.node('edit-codec').onclick(); const save = descendants(h.node('encoding-editor'), 'BUTTON').find(node => node.textContent==='Save revision');
        h.api.selectPlan('other-plan'); await save.listeners.click[0]();
        assert.equal(posted(h,'revise').length,0); assert.equal(h.node('encoding-editor').hidden,true);
    });
    await check('Snapshot evidence stays in the owning record list without replacing the browser task', async () => {
        const h = harness(), record={id:'snapshot-1',state:'READY',path:'/snapshot',created_at:'now'};
        h.respond(() => ({total:1, rows:[record]})); await h.api.snapshotList();
        await clickIn(h,'snapshot-list','Details'); assert.equal(h.node('dialog').open,false);
        assert(h.node('snapshot-evidence').textContent.includes('snapshot-1')); assert.equal(h.node('snapshot-evidence').hidden,false);
        await clickIn(h,'snapshot-evidence','Close snapshot evidence'); assert.equal(h.node('snapshot-evidence').hidden,true);
    });
    await check('Build evidence selection survives an unchanged refresh; changed records replace controls', async () => {
        const h=harness(), b={id:'build-one',plan_id:plan.id,path:'/stage/one',state:'COMPLETE'};
        h.api.S.builds=[b]; h.api.renderBuilds(); const original=h.node('build-rows').children[0];
        await clickIn(h,'build-rows','Evidence'); assert(h.node('build-evidence').textContent.includes('/stage/one')); assert.equal(original.classList.contains('selected'),true);
        h.api.renderBuilds(); assert.equal(h.node('build-rows').children[0],original);
        h.api.S.builds=[{...b,state:'PARTIAL'}]; h.api.renderBuilds(); assert.notEqual(h.node('build-rows').children[0], original);
        await clickIn(h,'build-evidence','Close build evidence'); assert.equal(h.node('build-rows').children[0].classList.contains('selected'),false);
    });
    await check('Stage and copy keep segment click targets across unchanged refreshes', async () => {
        for (const copy of [false, true]) {
            const h = harness(), records = copy ? 'replicas' : 'builds';
            const render = copy ? h.api.renderReplicas : h.api.renderBuilds;
            const bar = h.node(copy ? 'copy-space' : 'stage-space');
            const rows = h.node(copy ? 'replica-rows' : 'build-rows');
            const record = (id, bytes) => ({ id, path: '/media/' + id, state: 'COMPLETE', readback_recorded: copy, plan_id: plan.id,
                detail: { archive_bytes: bytes, verification: { logical_bytes: bytes } } });
            h.api.S[records] = [record('first', 10), record('second', 20)]; render();
            const before = descendants(bar, 'BUTTON')[1];
            h.api.S[records] = [record('first', 10), record('second', 20)]; render();
            assert(descendants(bar, 'BUTTON')[1] === before, 'refresh replaced the active click target');
            await before.listeners.click[0]();
            assert(rows.children[1].classList.contains('storage-focus'));
            h.api.S[records] = [record('second', 30),record('first', 10)]; render();
            assert(!bar.contains(before));
            assert(rows.children[0].classList.contains('storage-focus'));
            assert.equal(descendants(bar, 'BUTTON')[0].getAttribute('aria-pressed'),'true');
            assert.equal(descendants(bar, 'BUTTON')[1].getAttribute('aria-pressed'),'false');
            h.api.S[records] = [record('first', 10)]; render();
            assert.equal(bar.dataset.selectedKey, undefined);
            assert(!rows.children[0].classList.contains('storage-focus'));
        }
    });
    await check('Clearing plan removes stale rows, inspector and enabled actions', async () => {
        const h = harness(); Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id });
        h.node('package-rows').append(new Element('tr')); h.node('member-rows').append(new Element('tr'));
        h.api.selectPlan(null);
        assert.equal(h.node('package-rows').children.length, 0); assert.equal(h.node('member-rows').children.length, 0);
        assert.equal(h.node('package-name').textContent, 'Select a package'); assert.equal(h.node('edit-codec').disabled, true);
    });
    await check('Split uses the full file count and refuses stale or empty groups before writing', async () => {
        const h = harness(), record = { ...fullPackage, file_count: 231 };
        Object.assign(h.api.S, { plan: plan.id, package: record.id, packageRecord: record, packagePlan: plan.id });
        h.respond(baseRead); await h.node('split-package').onclick();
        const split = input(h, 'Files in first group', 'encoding-editor');
        assert.equal(split.max, '230');
        for (const bad of ['0','231','1.4']) {
            split.value = bad;
            await clickIn(h, 'encoding-editor', 'Review split');
            assert(!h.requests.some(r => readAction(r) === 'preflight_revise'));
        }
        split.value = '215';
        await clickIn(h, 'encoding-editor', 'Review split');
        const review = h.requests.find(r => readAction(r) === 'preflight_revise');
        assert.deepEqual(readArgs(review).split, { package_id: record.id, after: 215 });
        h.api.S.package = 'P000002';
        await submit(h);
        assert.equal(posted(h, 'revise').length, 0);
    });
    await check('Plan previews the first data group once without selecting files or touching source media', async () => {
        const h = harness(), dir = {...fullPackage, id: 'D1', kind: 'directories'};
        h.api.selectPlan(plan.id);
        h.respond(url => readAction(url) === 'members' ?
            { rows: [{id: 5, path: 'Projects/notes', kind: 'file', size: 12}], total: 1 } :
            {plan, packages: [dir, fullPackage], total: 2});
        await h.api.packages();
        assert.equal(h.api.S.package, null, 'No background preview on Source');
        h.api.view('plan');
        await h.api.packages();
        assert.equal(h.node('package-name').textContent, 'Projects · ' + fullPackage.id);
        assert.match(h.node('member-rows').textContent, /Projects\/notes/);
        assert.equal(h.api.S.selected.size + h.api.S.members.size, 0);
        await h.api.packages();
        assert.deepEqual(h.requests.map(readAction), ['packages', 'packages', 'members', 'packages']);
        await h.node('package-rows').children[0].onclick();
        await h.api.packages();
        assert.equal(h.api.S.package, dir.id);
    });
    await check('Old paths disappear immediately and a late preview cannot replace the current archive', async () => {
        const h = harness(), next = {...fullPackage, id: 'P2'};
        h.api.selectPlan(plan.id); h.api.view('plan');
        let release;
        h.respond(url => readAction(url) === 'members' ? new Promise(resolve => { release = resolve; }) :
            {plan, packages: [fullPackage, next], total: 2});
        const preview = h.api.packages();
        await new Promise(setImmediate);
        h.respond(() => ({rows: [{id: 4, path: 'New', kind: 'file', size: 12}], total: 1}));
        await h.node('package-rows').children[1].onclick();
        release({ rows: [], total: 0 }); await preview;
        assert.match(h.node('member-rows').textContent, /New/);
        h.respond(() => { throw Error('Offline'); });
        await h.node('package-rows').children[0].onclick();
        assert.equal(h.node('member-rows').children.length, 0);
        assert.match(h.node('package-reason').textContent, /retry/);
    });
    await check('Group lock state keeps measurement available and expires on a changed plan', async () => {
        const h = harness(); h.api.selectPlan(plan.id);
        h.respond(url => readAction(url) === 'members' ? { rows: [], total: 2 } :
            {plan, packages:[{ ...fullPackage, file_count:2, locked:true }],total:1});
        await h.api.packages(); await h.node('package-rows').children[0].onclick();
        assert.equal(h.node('lock-package').textContent, 'Unlock group');
        assert.equal(h.node('edit-codec').disabled,true);
        assert.equal(h.node('split-package').disabled,true);
        assert.equal(h.node('sample-codec').disabled,false);
        await h.node('lock-package').onclick();
        const review = h.requests.find(r => readAction(r)==='preflight_revise');
        assert.deepEqual(readArgs(review).lock, { packages: [fullPackage.id], locked:false });
        h.api.selectPlan(null); await submit(h);
        assert.equal(posted(h,'revise').length,0);
    });
    await check('Move chooser searches compatible packages outside the visible page', async () => {
        const h = harness(); Object.assign(h.api.S, { plan: plan.id, package: fullPackage.id, packageRecord: fullPackage, packagePlan: plan.id, packages: [fullPackage] }); h.api.S.members.add(7);
        h.respond(url => {
            const args = readArgs(url); assert.equal(readAction(url), 'packages'); assert.equal(args.snapshot_id, 'scan-one'); assert.equal(args.exclude_package_id, fullPackage.id); assert.equal(args.kind, 'data');
            return { total: 1, packages: [{ ...fullPackage, id: 'P000101', anchor: 'Other project' }] };
        });
        await h.node('move-members').onclick();
        const options = descendants(h.node('dialog-body'), 'OPTION'); assert(options.some(o => o.value === 'P000101'));
        assert.equal(h.requests.length, 1);
    });
    await check('Move folder sends a single frozen parent ID across all packages without rewriting its path', async () => {
        const h = harness(); h.api.selectPlan(plan.id);
        h.respond(url => {
            if (readAction(url) === 'members') return { rows: [{ id: 7, parent: 5, kind: 'file', path: 'Projects/notes.txt', size: 12 }], total: 1 };
            if (readArgs(url).kind === 'data') assert.equal(readArgs(url).exclude_package_id, null);
            return { plan, packages: [fullPackage], total: 1 };
        });
        await h.api.packages(); await h.node('package-rows').children[0].onclick();
        await clickIn(h, 'member-rows', 'Move folder…');
        assert.match(h.node('dialog-body').textContent, /Projects across all archives/);
        await submit(h);
        const review = h.requests.find(r => readAction(r) === 'preflight_revise');
        assert.deepEqual(readArgs(review).move, { node_ids: [5], target: null });
        assert.equal(posted(h, 'revise').length, 0);
    });
    await check('Folder exceptions use the recorded plan and preserve wide IDs across navigation', async () => {
        const h = harness(), id = '9007199254740997'; h.api.selectPlan(plan.id);
        h.respond(url => {
            const args = readArgs(url);
            if (readAction(url) === 'members') return { rows: [{ id: 7, parent: 5, kind: 'file', path: 'Projects/notes.txt', size: 12 }], total: 1 };
            if (readAction(url) === 'browse') {
                assert.equal(args.plan_id, plan.id);
                assert.equal(args.snapshot_id, 'scan-one');
                if (args.node_id === 5) return { directory: { path: 'Projects' }, total: 1, rows: [{ id: 8, eligible: 1, name: 'Docs', kind: 'directory', path: 'Projects/Docs', total_files: 1 }] };
                assert.equal(args.node_id, 8);
                return { directory: { path: 'Projects/Docs' }, total: 1, rows: [{ id, eligible: 1, name: 'keep', kind: 'file', path: 'Projects/Docs/keep', size: 5 }] };
            }
            return { plan, packages: [fullPackage], total: 1 };
        });
        await h.api.packages(); await h.node('package-rows').children[0].onclick();
        await clickIn(h, 'member-rows', 'Move folder…');
        await clickIn(h, 'dialog-body', 'Choose exceptions…');
        const keep = path => descendants(h.node('dialog-body'), 'INPUT').find(node => node.getAttribute('aria-label') === 'Keep Projects/' + path + ' in place');
        await clickIn(h, 'dialog-body', 'Open Docs');
        const choice = keep('Docs/keep');
        choice.checked = true; choice.onchange();
        await clickIn(h, 'dialog-body', 'Up one folder');
        assert.equal(keep('Docs').disabled, true);
        await clickIn(h, 'dialog-body', 'Open Docs');
        assert.equal(keep('Docs/keep').checked, true);
        await submit(h);
        const review = h.requests.find(r => readAction(r) === 'preflight_revise');
        assert.deepEqual(readArgs(review).move, { node_ids: [5], keep_node_ids: [id], target: null });
        assert.equal(posted(h, 'revise').length, 0);
    });
    await check('Selecting a package fetches its member list once', async () => {
        const h = harness(); h.api.selectPlan(plan.id);
        h.respond(url => readAction(url) === 'packages' ? { plan, packages: [fullPackage], total: 1 } : { rows: [{ id: 7, kind: 'file', path: 'Projects/notes.txt', size: 12 }], total: 1 });
        await h.api.packages(); const before = h.requests.length;
        await h.node('package-rows').children[0].onclick();
        const newRequests = h.requests.slice(before); assert.equal(newRequests.length, 1); assert.equal(readAction(newRequests[0]), 'members');
    });
    await check('A discard confirmation follows the measured project even when its plan stays selected', async () => {
        const h = harness(), held = { project: 'saved', saved: true, proposals: 1 };
        let ram = { state: 'saved', project: 'saved' };
        h.respond(url => {
            assert.equal(url, '/api/tasks');
            return { tasks: [], ram };
        });
        await h.api.polling();
        h.api.discardTrial(held);
        assert.equal(h.document.activeElement, h.node('dialog-cancel'));
        for (const state of ['busy', 'unavailable']) {
            ram = { state };
            await h.api.polling();
            assert(h.node('dialog-submit').disabled);
            const before = h.requests.length;
            await submit(h);
            assert.equal(h.requests.length, before);
        }
        ram = { state: 'saved', project: 'saved' };
        await h.api.polling();
        assert(!h.node('dialog-submit').disabled);
        ram = { state: 'unsaved', project: 'measured', plan_ref: 'ram:saved' };
        await h.api.polling();
        assert.match(h.node('dialog-title').textContent, /project changed/i);
        assert(h.node('dialog-submit').hidden && h.node('dialog-operation-details').hidden);
        const before = h.requests.length;
        await submit(h);
        assert.equal(h.requests.length, before);
        assert.equal(h.node('ram-project').dataset.state, 'unsaved');
    });
    await check('Temporary edits stay in Plan until another tab changes the active project', async () => {
        const h = harness(), current = 'ram:first';
        let ram = { state: 'unsaved', project: 'first' };
        h.api.S.plans = [plan];
        h.respond(url => {
            if (url === '/api/tasks') return { tasks: [], ram };
            assert.equal(readAction(url), 'packages');
            assert.equal(readArgs(url).plan_id, current);
            return { plan: { ...plan, id: 'local-db-id' }, packages: [fullPackage], total: 1 };
        });
        await h.api.polling();
        h.api.selectPlan(current); await h.api.packages();
        assert.equal(h.node('plan-select').value, current);
        assert.equal(h.node('archive-plan-select').value, '');
        assert(!h.node('archive-plan-select').textContent.includes('In memory'));
        assert(h.node('open-build').hidden && h.node('build-plan').disabled);
        assert(h.node('allocation').hidden && !h.node('bulk-codec').disabled);
        assert(h.node('plan-open-ram').textContent.includes('Save'));
        ram = { state: 'unsaved', project: 'sampled', plan_ref: current }; await h.api.polling();
        assert.equal(h.api.S.plan, current); assert.equal(h.node('plan-select').value, current);
        ram = { state: 'busy' }; await h.api.polling();
        assert.equal(h.api.S.plan, current); assert(h.node('plan-open-ram').disabled);
        ram = { state: 'saved', project: 'second' }; await h.api.polling();
        assert.equal(h.api.S.plan, null); assert.equal(h.node('package-rows').children.length, 0);
        assert(!h.node('plan-open-ram').hidden);
        h.api.selectPlan(plan.id);
        assert(!h.node('allocation').hidden && !h.node('build-plan').disabled);
    });
    await check('Same-label plan revisions have distinct visible identity', async () => {
        const h = harness(); h.api.S.plans = [plan, { ...plan, id: 'plan-two', parent_plan: plan.id }];
        h.api.renderPlanSelector(); const labels = h.node('plan-select').children.map(x => x.textContent);
        assert.notEqual(labels[1], labels[2]); assert(labels[1].includes('plan-one')); assert(labels[2].includes('plan-two'));
    });
    await check('Older object pages remain reachable beyond 100 records', async () => {
        const h = harness(); h.respond(url => { const args = readArgs(url); return Array.from({ length: args.offset ? 1 : 100 }, (_, i) => ({ id: 'scan-' + (args.offset + i) })); });
        await h.api.loadList('scans'); assert.equal(h.node('scan-load-more').hidden, false);
        await h.api.loadList('scans', true); assert.equal(h.api.S.scans.length, 101); assert.equal(h.node('scan-load-more').hidden, true);
        assert.equal(readArgs(h.requests[1]).offset, 100);
    });
    await check('Terminal progress never reports an active stall or ETA; running throughput is shown', async () => {
        const h = harness(), progress = { unit: 'bytes', done: 1024, elapsed_seconds: 5, idle_seconds: 45, rate: 1024, eta_seconds: null, cancel_requested: false };
        const finished = h.api.progressText({ state: 'COMPLETE', progress }); assert(!finished.includes('no new I/O')); assert(!finished.includes('ETA'));
        const running = h.api.progressText({ state: 'RUNNING', progress: { ...progress, idle_seconds: 1 } }); assert(running.includes('/s'));
    });
    await check('One poll carries live RAM and job status without fetching a preview or writing preferences', async () => {
        const h = harness();
        let ram = { state: 'unsaved', project: 'plan-1', proposals: 2 };
        h.respond(url => { assert.equal(url, '/api/tasks'); return { tasks: [], ram }; });
        await h.api.polling();
        assert.equal(h.requests[0].options.headers['X-AP20-Desktop'], '1');
        assert.equal(h.node('ram-project').textContent, 'RAM · Unsaved');
        assert(!h.node('plan-open-ram').hidden);
        assert(h.node('plan-next').textContent.includes('continue on disk'));
        await h.api.fileAction('quit');
        assert.equal(h.node('dialog-submit').textContent, 'Open RAM project');
        h.api.closeDialog();
        ram = { state: 'busy' };
        await h.api.polling();
        assert(h.node('ram-project').disabled);
        ram = { state: 'saved', project: 'plan-1', proposals: 2 };
        await h.api.polling();
        assert.equal(h.node('ram-project').textContent, 'RAM · Copy saved');
        assert(!h.node('ram-project').disabled);
        ram = { state: 'empty' };
        await h.api.polling();
        assert(h.node('ram-project').hidden);
        assert(h.node('plan-open-ram').hidden);
        assert.equal(h.requests.length, 4);
        assert(onlyReads(h.requests));
    });
    await check('Connection loss suspends all RAM shortcuts until the service confirms the live proposal', async () => {
        const h = harness();
        let connected = true;
        h.respond(() => {
            if (!connected) throw new Error('No connection');
            return { tasks: [], ram: { state: 'unsaved', project: 'p', proposals: 2 } };
        });
        await h.api.polling();
        connected = false; await h.api.polling();
        for (const key of ['ram-project', 'plan-open-ram']) assert(h.node(key).disabled);
        assert(h.node('plan-next').textContent.includes('Reconnect'));
        connected = true; await h.api.polling();
        for (const key of ['ram-project', 'plan-open-ram']) assert(!h.node(key).disabled);
        assert.equal(h.node('ram-project').textContent, 'RAM · Unsaved');
        assert.equal(h.requests.length, 3);
    });
    await check('A disconnected copy keeps its durable ID while live progress and stop controls become unavailable', async () => {
        const h = harness(), job = { id: 'existing', action: 'copy', state: 'RUNNING', progress: { phase: 'Copy archive object', done: 16, total: 32, unit: 'bytes', elapsed_seconds: 2, idle_seconds: 0 } };
        let online = true;
        h.respond(() => {
            if (!online) throw new Error('Transport unavailable');
            return { tasks: [job], ram: { state: 'empty' } };
        });
        await h.api.polling();
        assert.equal(h.node('task-phase').textContent, 'Copying archive object');
        h.node('pause-task').focus();
        online = false; await h.api.polling();
        assert.equal(h.node('task-phase').textContent, 'Activity unknown');
        assert.equal(h.api.S.active, 'existing');
        assert.notEqual(h.node('connection-state').textContent, 'Service stopped');
        assert(h.node('cancel-task').disabled && h.node('pause-task').disabled);
        assert(h.document.activeElement === h.node('activity-bar'));
        online = true; await h.api.polling();
        assert(h.document.activeElement === h.node('pause-task'));
        assert.equal(h.node('task-phase').textContent, 'Copying archive object');
        assert(!h.node('cancel-task').disabled);
        job.state = 'COMPLETE'; await h.api.polling();
        assert.equal(h.node('task-phase').textContent, 'Copy · complete');
        assert(h.node('task-progress').hidden && h.node('cancel-task').hidden);
        assert(h.requests.every(r => r.url === '/api/tasks'));
    });
    await check('Activity follows the worker that stopped even when a newer queued job was cancelled', async () => {
        const h = harness(), progress = { phase: 'Scan', done: 0, unit: 'items', elapsed_seconds: 1, idle_seconds: 0 };
        const worker = { id: 'first', action: 'scan', state: 'RUNNING', progress };
        const queued = { id: 'second', action: 'scan', state: 'QUEUED', progress };
        const rows = [queued, worker];
        h.respond(() => ({ tasks: rows }));
        await h.api.polling();
        assert.equal(h.api.S.active, worker.id);
        queued.state = 'CANCELLED';
        await h.api.polling();
        worker.state = 'PAUSED';
        for (let i = 0; i < 3; i++) {
            await h.api.polling();
            assert.equal(h.node('task-phase').textContent, 'Scan · paused');
            assert.equal(h.api.S.active, null);
            assert(h.node('pause-task').hidden && h.node('cancel-task').hidden);
        }
        worker.state = 'RUNNING';
        await h.api.polling();
        assert.equal(h.api.S.active, worker.id);
        worker.state = 'COMPLETE';
        await h.api.polling();
        assert.equal(h.node('task-phase').textContent, 'Scan · complete');
        rows.unshift({ id: 'third', action: 'plan', state: 'COMPLETE', progress });
        await h.api.polling();
        assert.equal(h.node('task-phase').textContent, 'Plan · complete');
        assert(h.requests.every(r => r.url === '/api/tasks'));
    });
    await check('RAM save suggests a sibling AP2 copy and returning to keep ignores the output field', async () => {
        const h = harness();
        h.respond(url => readAction(url) === 'ram_current' ? {retained: false} : baseRead(url));
        await h.node('new-scan').onclick();
        const storage = input(h, 'Keep scan in');
        assert.equal(storage.value, 'disk');
        h.api.S.status.workspace = '/control/My archive';
        storage.value = 'memory'; storage.listeners.change[0]();
        assert.equal(h.node('dialog-submit').textContent, 'Scan and plan');
        const choice = input(h, 'After planning'), output = input(h, 'New project file');
        assert.equal(choice.value, 'keep'); assert(output.disabled);
        input(h, 'Source directory').value = '/originals';
        choice.value = 'save'; choice.listeners.change[0]();
        assert(!output.disabled);
        assert(output.value.startsWith('/control/My archive-') && output.value.endsWith('.ap2'));
        output.value = '';
        await submit(h);
        assert(h.node('dialog-error').textContent.includes('Choose a new file'));
        output.value = '/review/project.ap2';
        choice.value = 'keep'; choice.listeners.change[0]();
        assert(output.disabled);
        h.respondWork(() => { throw new Error('Stop after observing the requested inputs'); });
        await submit(h);
        assert.equal(posted(h, 'export').length, 0);
        const args = posted(h, 'ram_plan')[0].args;
        assert.equal(args.retain, true); assert(!('output' in args));
    });
    await check('AP2 save suggests a sibling outside the active workspace and opening still explains AP20', async () => {
        for (const root of ['/tmp/Desk/New project', 'D:\\Archive\\Scan', '\\\\drive\\share\\Scan']) {
            const h = harness();
            h.api.S.status = {workspace: root};
            await h.api.fileAction('export');
            const suggestion = input(h, 'New output filename').value;
            assert(suggestion.startsWith(root + '-') && suggestion.endsWith('.ap2'));
            assert(!suggestion.slice(root.length).match(/[:\\/]/));
            assert.equal(posted(h, 'export').length, 0);
        }
        const h = harness();
        await h.api.fileAction('import');
        assert(h.node('dialog-body').textContent.includes('.ap2)'));
        assert(h.node('dialog-body').textContent.includes('.ap20'));
    });
    await check('Recovery lists local records and submits only the selected job and RAM bound', async () => {
        const h = harness();
        const entry = {job: 'saved', label: 'Saved', changes: 0, proposals: 1, path: '/copy.ap20', limit: 8 << 20, database_bytes: 1000000, completed: '2026-01-02T03:04:05Z'};
        h.respond(url => readAction(url) === 'ram_current' ? {available: true, recoveries: [Object.assign({}, entry, {job:'later', label:'Adjusted', changes:1, proposals:2}), entry]} : baseRead(url));
        await h.api.fileAction('recover-ram');
        assert.equal(posted(h, 'ram_plan').length, 0);
        const choice = input(h, 'Saved project or later change');
        assert.equal(choice.value, 'later');
        choice.value = 'saved'; choice.listeners.change[0]();
        input(h, 'RAM per database · MiB').value = '16';
        h.respondWork(() => { throw new Error('Save unavailable'); });
        await submit(h);
        assert.deepEqual(posted(h, 'ram_plan')[0].args, {recover_job: 'saved', retain: true, ram_budget: 16 << 20});
        assert.equal(posted(h, 'export').length, 0);
        assert(h.node('dialog-error').textContent.includes('Save unavailable'));
    });
    await check('Deferred history can retry without losing available saves or claiming none exist', async () => {
        const h = harness();
        const saved = {job:'saved', label:'Saved', changes:0, proposals:1, path:'/copy.ap2', database_bytes:10000, limit:8<<20};
        let retry = false;
        h.respond(url => readAction(url) === 'ram_current' ? {available:true, deferred:['large'], recoveries:retry ? [saved] : []} : baseRead(url));
        await h.api.fileAction('recover-ram');
        const text = () => h.node('dialog-body').textContent;
        assert.match(text(), /more working memory/);
        assert.doesNotMatch(text(), /No local saves/);
        retry = true;
        await clickIn(h, 'dialog-body', 'Retry this page');
        assert.equal(input(h, 'Saved project or later change').value, 'saved');
        assert.match(text(), /more working memory/);
        assert.equal(posted(h, 'ram_plan').length, 0);
    });
    await check('An unconfirmed job receipt offers a fresh save without promising replay', async () => {
        const h = harness();
        h.api.showTrial({retained:true, project:'ram-1', proposals:2, saved:false, recovery_gap:true,
            plan:{counts:{files:1, packages:1}}, planning_bytes:2048, database_bytes:4096, packages:[]});
        const body = h.node('dialog-body').textContent;
        assert.match(body, /Local recovery is unconfirmed/);
        assert.doesNotMatch(body, /File → Recover RAM project uses/);
        assert.match(body, /Save project/);
    });
    await check('An older runtime offers disk import without attempting a RAM replay', async () => {
        const h = harness();
        h.respond(url => readAction(url) === 'ram_current' ? {available: false, recoveries: [{job:'old', label:'Saved', changes:0, proposals:1, path:'/copy.ap20', database_bytes:10000, limit:8<<20}]} : baseRead(url));
        await h.api.fileAction('recover-ram');
        assert(h.node('dialog-submit').hidden);
        await clickIn(h, 'dialog-body', 'Import saved copy…');
        assert.equal(input(h, 'Project file').value, '/copy.ap20');
        assert.equal(posted(h, 'import').length, 0);
        assert.equal(posted(h, 'ram_plan').length, 0);
    });
    await check('Twelve unfinished tasks can be resumed separately and discarded without retaining hidden form nodes', async () => {
        const h = harness(); h.respond(baseRead);
        const drafts = h.node('task-drafts');
        for (let i = 0; i <= 12; i++) {
            await h.api.fileAction('import');
            input(h, 'New workspace directory').value = '/new-' + i;
        }
        const buttons = verb => descendants(drafts, 'BUTTON').filter(b => b.textContent.startsWith(verb + ' '));
        assert.equal(buttons('Resume').length, 12);
        const first = buttons('Resume')[0];
        await buttons('Resume')[8].listeners.click[0]();
        assert.equal(input(h, 'New workspace directory').value, '/new-8');
        assert.equal(buttons('Resume')[0], first);
        h.api.closeDialog();
        assert.equal(h.node('dialog-body').children.length, 0);
        await first.listeners.click[0]();
        assert.equal(input(h, 'New workspace directory').value, '/new-0');
        h.api.closeDialog();
        for (const button of buttons('Discard')) await button.listeners.click[0]();
        assert(drafts.hidden);
        assert.equal(drafts.children.length, 0);
        assert.equal(posted(h, 'import').length, 0);
    });
    await check('A late refusal keeps the build draft beside other tasks and restores only unapproved inputs', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        let refuse;
        h.respondWork((action, args) => {
            if (action === 'preflight_build') return { approval:'old', output:args.output, packages:['P000001'] };
            return new Promise((resolve, reject) => { refuse = reject; });
        });
        h.api.buildDialog();
        const title = h.node('dialog-title').textContent;
        input(h, 'Staging output directory').value = '/staging';
        await submit(h);
        const pending = submit(h);
        await new Promise(resolve => setImmediate(resolve));
        for (let i = 0; i <= 8; i++) await h.api.fileAction('import');
        input(h, 'New workspace directory').value = '/still-open';
        refuse(Object.assign(new Error('Review again'), {code: 'APPROVAL'}));
        await pending;
        assert.equal(input(h, 'New workspace directory').value, '/still-open');
        await clickIn(h, 'task-drafts', 'Resume ' + title);
        assert.equal(input(h, 'Staging output directory').value, '/staging');
        assert(h.node('dialog-error').textContent.includes('Review again'));
        await submit(h);
        assert.equal(posted(h, 'preflight_build').length, 2);
        assert.equal(posted(h, 'build').length, 1);
    });
    await check('A RAM plan finishing in the background leaves a later form intact', async () => {
        const h = harness();
        let release;
        h.respond(url => readAction(url) === 'ram_current' ? {retained: false} : baseRead(url));
        h.respondWork(() => new Promise(resolve => { release = resolve; }));
        await h.node('new-scan').onclick();
        const storage = input(h, 'Keep scan in');
        assert.equal(storage.value, 'disk');
        storage.value = 'memory'; storage.listeners.change[0]();
        assert.equal(h.node('dialog-submit').textContent, 'Scan and plan');
        input(h, 'Source directory').value = '/originals';
        const pending = submit(h);
        await new Promise(resolve => setImmediate(resolve));
        await h.api.fileAction('import');
        input(h, 'New workspace directory').value = '/next';
        release({ retained: true, project: 'plan-1' });
        await pending;
        assert.equal(h.node('dialog-title').textContent, 'Open project copy');
        assert.equal(input(h, 'New workspace directory').value, '/next');
        assert(h.node('task-drafts').hidden);
        assert.equal(posted(h, 'ram_plan').length, 1);
        assert(h.node('notice').textContent.includes('Open it from the top bar'));
    });
    await check('Quit stays open until the completed job has finished refreshing the view', async () => {
        const h = harness();
        let release, refreshing;
        const started = new Promise(resolve => { refreshing = resolve; });
        h.respondWork(() => ({state: 'COMPLETE'}));
        h.respond(call => {
            if (call === '/api/stop') return {stopping: true};
            if (readAction(call) === 'status') {
                refreshing();
                return new Promise(resolve => { release = () => resolve(baseRead(call)); });
            }
            return baseRead(call);
        });
        const job = h.api.work('build', {});
        await started;
        await h.api.fileAction('quit');
        assert.equal(h.node('dialog-submit').disabled, true);
        assert(h.node('dialog-status').textContent.includes('Finishing'));
        await submit(h);
        release(); await job;
        assert.equal(h.node('dialog-submit').disabled, false);
        assert.equal(h.node('dialog-status').textContent, '');
        assert(!h.requests.some(call => call.url === '/api/stop'));
        await submit(h);
        assert.equal(h.requests.filter(call => call.url === '/api/stop').length, 1);
    });
    await check('Quit saves the selected plan before the autosave timer fires', async () => {
        const h = harness();
        h.respond(url => url === '/api/stop' ? { stopping: true } : {});
        h.api.selectPlan(plan.id); h.api.prefs();
        await h.api.fileAction('quit');
        await submit(h);
        assert.deepEqual(h.requests.map(r => r.url), ['/api/preferences', '/api/stop']);
        assert.equal(JSON.parse(h.requests[0].options.body).selected_plan, plan.id);
    });
    await check('Quit waits for the current settings write and prevents a second autosave during shutdown', async () => {
        const h = harness(), calls = [];
        let saved, stopping;
        h.respond(url => {
            calls.push(url);
            if (url === '/api/preferences') return new Promise(resolve => { saved = resolve; });
            if (url === '/api/stop') return new Promise(resolve => { stopping = resolve; });
            throw new Error(url);
        });
        h.api.prefs(); flushPreferences(h);
        await h.api.fileAction('quit');
        const pending = submit(h);
        await new Promise(resolve => setImmediate(resolve));
        assert.deepEqual(calls, ['/api/preferences']);
        saved({}); await new Promise(resolve => setImmediate(resolve));
        assert.deepEqual(calls, ['/api/preferences', '/api/stop']);
        h.api.prefs(); flushPreferences(h);
        stopping({ stopping: true }); await pending;
        flushPreferences(h);
        assert.deepEqual(calls, ['/api/preferences', '/api/stop']);
        assert(!h.node('service-closed').hidden);
    });
    await check('Only an acknowledged shutdown replaces the workspace with the stopped screen', async () => {
        const h = harness();
        let stopped = false;
        h.respond(url => { assert.equal(url, '/api/stop'); return { stopping: stopped }; });
        await h.api.fileAction('quit');
        await submit(h);
        assert(h.node('dialog-error').textContent.includes('did not confirm'));
        assert(!h.node('app-shell').hidden);
        stopped = true; await submit(h);
        assert(h.node('app-shell').hidden && !h.node('service-closed').hidden);
        assert.equal(h.document.activeElement, h.node('service-title'));
        await h.api.polling();
        assert.equal(h.requests.length, 2);
    });
    await check('Task polling fetches a terminal result once and resolves its waiter', async () => {
        const h = harness(); let resolved = null; const task = { id: 'task-1', state: 'COMPLETE', progress: { phase: 'Done', unit: 'items', done: 1, total: 1, elapsed_seconds: 1, eta_seconds: null, idle_seconds: 0 } };
        h.api.waitingTasks.set(task.id, { resolve: value => { resolved = value; }, reject: error => { throw error; } });
        h.respond(url => url === '/api/tasks' ? [task] : { ...task, result: { ok: true } });
        await h.api.polling(); assert.equal(resolved.result.ok, true); assert.equal(h.api.waitingTasks.size, 0); assert.equal(h.requests.length, 2);
    });
    await check('Settings reset previews only the chosen saved overrides and binds their revision', async () => {
        const h = harness(); const saved = workspaceSettings({ 'defaults.scan.backend': 'everything', 'defaults.scan.hash_files': true, 'interface.appearance': 'dark' }); saved.revision = 7; for (const key of ['defaults.scan.backend','defaults.scan.hash_files','interface.appearance']) saved.origins[key] = 'workspace';
        h.respond(url => readAction(url) === 'settings' ? saved : readAction(url) === 'settings_schema' ? settingsSchemaFixture : baseRead(url));
        h.respondWork((action, args) => { assert.equal(action, 'settings_reset'); assert.equal(args.approval, 'fixture-settings_reset-approval'); assert.equal(args.expected_revision, 7); assert.deepEqual(Array.from(args.keys), ['defaults.scan.backend','defaults.scan.hash_files']); const result = workspaceSettings({ 'interface.appearance': 'dark' }); result.revision = 8; result.origins['interface.appearance'] = 'workspace'; return result; });
        await h.api.openSettings(); h.api.resetSettingsDialog(); assert(h.node('dialog-body').textContent.includes('2 saved override(s)')); assert(h.node('dialog-body').textContent.includes('everything')); assert(h.node('dialog-body').textContent.includes('filesystem')); await submit(h);
        assert.equal(posted(h, 'settings_reset').length, 1); assert.equal(settingInput(h,'defaults.scan.backend').value, 'filesystem'); assert.equal(settingInput(h,'interface.appearance').value, 'dark');
    });
    await check('Settings reset preserves an unsaved draft and a rejected stale revision', async () => {
        const h = harness(), saved = workspaceSettings({ 'defaults.scan.hash_files': true }); saved.origins['defaults.scan.hash_files'] = 'workspace';
        h.respond(url => readAction(url) === 'settings' ? saved : readAction(url) === 'settings_schema' ? settingsSchemaFixture : baseRead(url));
        await h.api.openSettings(); changeSetting(h,'defaults.scan.hash_files',false); assert.throws(h.api.resetSettingsDialog,/Save or cancel/); assert.equal(h.node('settings-reset').disabled,true); assert.equal(posted(h,'settings_reset').length,0);
        h.node('settings-cancel').onclick(); h.respondWork(() => { const error = new Error('Stale settings revision'); error.code = 'SETTINGS_STALE'; throw error; });
        h.api.resetSettingsDialog(); await submit(h); assert.equal(settingInput(h,'defaults.scan.hash_files').checked,true); assert.equal(settingInput(h,'defaults.scan.hash_files').disabled,false); assert.equal(posted(h,'settings_reset').length,1);
    });
    await check('Advanced plan options are explicit per-job values and leave saved defaults intact', async () => {
        const h = harness(); h.api.S.scans = [{ id: 'scan-one', state: 'COMPLETE', label: 'Source', root: '/source', counts: {eligible_bytes: 100} }]; h.api.S.scan='scan-one'; h.respond(baseRead); h.respondWork(() => ({id: plan.id}));
        const defaults = JSON.stringify(h.api.S.status.operational_settings.values); h.api.newPlan();
        assert.equal(input(h, 'TAR file headers').value, 'pax'); input(h, 'TAR file headers').value = 'gnu';
        input(h,'Flexibility · %').value='20'; input(h,'Outer directory depth').value='0'; input(h,'Prefer grouping at depth').value='16'; input(h,'Keep whole subtree below · GB').value='2'; input(h,'Merge small packages below · GB').value='0'; input(h,'Automatic text share · %').value='0'; input(h,'Automatic text minimum · GB').value='0';
        await submit(h); assert.equal(posted(h,'plan').length,0); assert.equal(h.node('dialog-title').textContent,'Review plan'); await submit(h); assert.equal(posted(h,'plan')[0].args.approval, 'fixture-plan-approval'); const policy = posted(h,'plan')[0].args.policy;
        assert.equal(policy.target_slack,20); assert.equal(policy.minimum_slack,20); assert.equal(policy.tar_format, 'gnu'); assert.equal(policy.outer_depth,0); assert.equal(policy.group_depth,16); assert.equal(policy.keep_whole,2000000000); assert.equal(policy.merge_below,0); assert.equal(policy.text_fraction,0); assert.equal(policy.text_minimum,0); assert.equal(JSON.stringify(h.api.S.status.operational_settings.values),defaults); assert.equal(posted(h,'settings_update').length,0);
    });
    await check('Automatic sizing leaves empty fields for the selected inventory and accepts individual constraints', async () => {
        const h = harness();
        h.api.S.scans = [{id:'scan-one', state:'COMPLETE', label:'Source', root:'/source', counts:{eligible_bytes:1}}];
        h.api.S.status.default_flexibility = 10;
        for (const key of ['minimum', 'target', 'maximum']) h.api.S.status.operational_settings.values['defaults.plan.' + key] = null;
        h.api.newPlan();
        const body = h.node('dialog-body');
        assert(!body.textContent.includes('Archive sizes'));
        assert(body.textContent.includes('Blank sizes use the selected inventories'));
        assert.equal(input(h,'Target · GB').value,'');
        for (const [key, value] of [['Minimum goal · GB','5'],['Target · GB','50'],['Maximum · GB','100']]) {
            const box = input(h,key); box.value = value; box.listeners.input[0]();
        }
        assert(body.textContent.includes('4.5 GB of data') && body.textContent.includes('55 GB'));
        const flexibility = input(h,'Flexibility · %');
        flexibility.value='0'; flexibility.listeners.input[0]();
        assert(body.textContent.includes('5 GB of data') && body.textContent.includes('50 GB'));
    });
    await check('Empty and blocked workflow steps point to the first missing input', async () => {
        const h = harness(), state = h.api.S;
        h.api.view('plan');
        assert(h.node('plan-selection').hidden && h.node('new-plan').hidden);
        h.api.view('archive');
        assert.equal(h.node('archive-go-plan').textContent, 'Go to Sources');
        assert(h.node('archive-context').hidden && h.node('stage-actions').hidden);
        h.api.view('copy');
        assert.equal(h.node('stage-back').textContent, 'Go to Sources');
        assert(h.node('copy-connected').hidden && h.node('copy-plan').hidden);
        state.scans = [{id:'s1', state:'COMPLETE', counts:{eligible_bytes:1}}];
        h.api.view('copy');
        assert.equal(h.node('stage-back').textContent, 'Go to Plan');
        state.plans = [{...plan, state: 'BLOCKED'}]; state.plan = plan.id;
        h.api.view('archive');
        assert(!h.node('archive-go-plan').hidden && h.node('stage-actions').hidden);
        assert.match(h.node('archive-instruction').textContent, /blocked/);
        state.plans = [plan]; h.api.view('copy');
        assert.equal(h.node('stage-back').textContent, 'Go to Stage');
        assert(!h.node('copy-connected').hidden && !h.node('copy-plan').hidden);
    });
    await check('Next step stays bound to the selected staging set and a confirmed readback', async () => {
        const h = harness(), state = h.api.S;
        state.plans = [plan]; state.plan = plan.id;
        state.builds = [{id:'first', plan_id:plan.id, path:'/stage/one',state:'COMPLETE'},
            {id:'second', plan_id:plan.id, path:'/stage/two',state:'COMPLETE',detail:{catalogue_sha256:'a'.repeat(64)}}];
        state.replicas = [{id:'bad', build_id:'first', readback_recorded:false, path:'/bad'},
            {id:'good', build_id:'second', readback_recorded:true, path:'/good'}];
        h.api.view('archive');
        assert(!h.node('stage-copy').hidden);
        h.api.view('copy'); assert(h.node('copy-recover').hidden);
        const picker = h.node('stage-choices'); picker.value = 'second'; picker.onchange();
        const verification = {archive_set_scope:'PARTIAL_PLAN',catalogue_sha256:'a'.repeat(64)};
        assert(h.node('copy-recover').hidden);
        state.replicas[1].detail = { verification }; picker.onchange();
        assert(h.node('copy-recover').hidden);
        verification.archive_set_scope = 'COMPLETE_PLAN';
        verification.catalogue_sha256 = 'b'.repeat(64); picker.onchange();
        assert(h.node('copy-recover').hidden);
        verification.catalogue_sha256 = 'a'.repeat(64); picker.onchange();
        assert(!h.node('copy-recover').hidden);
        assert.equal(h.node('archive-location').textContent, '/good');
        for (const outcome of ['REVIEW', 'DEGRADED']) {
            state.replicas[1].last_check = { outcome, state: outcome === 'REVIEW' ? 'FAILED' : 'COMPLETE' };
            picker.onchange();
            assert(h.node('copy-recover').hidden);
            assert(h.node('archive-summary').textContent.includes('Review'));
            assert(!h.node('archive-location').textContent.includes('/good'));
            h.api.renderReplicas();
            const row = h.node('replica-rows').children[1];
            assert(row.textContent.includes('Keep staging'));
            assert(row.textContent.includes(outcome === 'DEGRADED' ? 'PAR2' : 'FAILED'));
            assert(row.textContent.includes('Verify copy…') && row.textContent.includes('Recover'));
        }
        state.replicas[1].last_check = {outcome:'VERIFIED',state:'COMPLETE'};
        picker.onchange();
        assert(!h.node('copy-recover').hidden);
        state.more.replicas = true;
        picker.onchange();
        assert(h.node('copy-recover').hidden);
        assert(h.node('archive-instruction').textContent.includes('Load older copies'));
        state.more.replicas = false;
        state.replicas.push({...state.replicas[1], id:'another', path:'/second'}); picker.onchange();
        assert(h.node('copy-recover').hidden);
        assert(h.node('archive-summary').textContent.includes('Choose'));
        state.plan = 'other'; h.api.view('copy');
        assert(h.node('copy-recover').hidden && h.node('stage-choice').hidden);
        assert.equal(posted(h,'copy').length, 0);
    });
    await check('Copy during refresh accepts the same staging record but stops for a different binding', async () => {
        const staged = { id: 'stage', plan_id: plan.id, state: 'COMPLETE', path: '/drive/A', detail: { catalogue_sha256: 'a'.repeat(64) } };
        for (const change of [null, { id:'other' }, { plan_id:'other' }, { path:'/drive/B' }, { state:'PARTIAL_PLAN' }, { detail:{catalogue_sha256:'b'.repeat(64)} }]) {
            const h = harness(), s = h.api.S;
            s.plans = [plan]; s.plan = plan.id; s.builds = [staged];
            h.api.view('copy');
            // The builds read has settled. Other reads still own the pending redraw.
            s.builds = [{ ...staged, detail:{...staged.detail}, ...change }];
            await h.node('stage-choice').onclick();
            if (change) {
                assert(h.node('notice').textContent.includes('Refresh the staged sets'));
                assert(!h.node('dialog').open);
            } else assert.equal(h.node('dialog-title').textContent, 'Register destination');
            assert.equal(posted(h, 'copy').length, 0);
        }
    });
    await check('A list refresh cannot substitute another readback for the one shown on Copy', async () => {
        const h = harness(), s = h.api.S;
        const digest = 'a'.repeat(64);
        s.plans = [plan]; s.plan = plan.id;
        s.builds = [{id:'first', plan_id:plan.id, path:'/stage/one', state:'COMPLETE', detail:{catalogue_sha256:digest}}];
        const saved = {id:'readback',build_id:'first',path:'/one',readback_recorded:true,
            detail:{verification:{archive_set_scope:'COMPLETE_PLAN',catalogue_sha256:digest}}};
        s.replicas = [saved]; h.api.view('copy');
        assert.equal(h.node('archive-location').textContent, '/one');
        for (const change of [{id:'another'}, {path:'/two'}]) {
            s.replicas = [{...saved, ...change}];
            await h.node('copy-recover').onclick();
            assert.equal(s.view, 'archive');
            assert(h.node('notice').textContent.includes('Refresh the copy list'));
        }
        s.replicas = [{...saved}];
        await h.node('copy-recover').onclick();
        assert.equal(h.node('recover-source').value, '/one');
        assert.equal(h.node('recovery-expected').title, digest);
    });
    await check('Loading an older staging set updates the picker without switching the selected set', async () => {
        const h = harness(), state = h.api.S;
        state.plans = [plan]; state.plan = plan.id;
        const current = { id: 'first', plan_id: plan.id, path: '/stage/current', state: 'COMPLETE' };
        state.builds = [current]; state.more.builds = true; state.offsets.builds = 1;
        h.api.view('copy');
        const picker = h.node('stage-choices');
        assert(picker.hidden);
        h.respond(url => readAction(url) === 'builds' ? [{...current, id: 'older', path: '/stage/old'}] : baseRead(url));
        await h.node('build-load-more').onclick();
        assert.equal(picker.children.length, 2);
        assert(!picker.hidden);
        assert.equal(picker.value, 'first');
        picker.value = 'older'; picker.onchange();
        assert.equal(h.node('archive-location').textContent, '/stage/old');
    });
    await check('Regroup from the original scans when newer scans and another drive exist', async () => {
        const h = harness();
        const record = { ...plan, policy: { codec:'none', level:0, maximum:'9223372036854775807', target:1000000000, minimum:0, group_depth:7 } };
        h.api.S.view = 'plan'; h.api.S.plan = plan.id;
        h.api.S.scans = [{id:'different', state:'COMPLETE', label:'Another disk', counts:{eligible_bytes:1}}];
        h.respond(call => readAction(call) === 'packages' ? {plan:record,sources:[{snapshot_id:'old',label:'Original',root:'/offline'}]} : baseRead(call));
        await h.node('adjust-plan').onclick();
        assert.equal(input(h, 'Maximum · GB').value, '9223372036.854775807');
        assert.equal(input(h, 'Prefer grouping at depth').value, 7);
        input(h, 'Maximum · GB').value = '';
        await submit(h);
        const args = readArgs(h.requests.find(row => readAction(row) === 'preflight_plan'));
        assert.deepEqual(args.snapshots, ['old']);
        assert(!('maximum' in args.policy));
        assert.equal(posted(h,'plan').length, 0);
    });
    await check('Matching the outer layout uses the service depth range without truncating deep folders', async () => {
        const h = harness();
        h.api.S.status.max_folder_depth = 100001;
        h.api.S.scans = [{ id: 'scan-one', state: 'COMPLETE', label: 'Source', root: '/source', counts: {eligible_bytes: 100} }];
        h.api.S.scan = 'scan-one'; h.respond(baseRead); h.api.newPlan();
        const depth = input(h, 'Outer directory depth'), group = input(h, 'Prefer grouping at depth');
        assert.equal(depth.max, '100001'); assert.equal(group.max, depth.max);
        const label = descendants(h.node('dialog-body'), 'LABEL').find(row => row.textContent.includes('Match outer folders to grouping depth'));
        const match = descendants(label, 'INPUT')[0];
        match.checked = true; match.listeners.change[0]();
        group.value = '300'; group.listeners.input[0]();
        assert.equal(depth.value, '300');
        assert.equal(depth.disabled, true);
        await submit(h);
        const review = h.requests.find(r => readAction(r) === 'preflight_plan');
        assert.equal(readArgs(review).policy.outer_depth, 300);
    });
    await check('Multiple sources total the chosen scans exactly and keep rescans distinct', async () => {
        const h = harness();
        const scan = {label: 'Photo library', root: '/disk', source_id:'s', state:'COMPLETE'};
        h.api.S.scans = [
            {...scan, id:'old', started:'2026-01-01', counts:{eligible_bytes: 6}},
            {...scan, id:'new', started:'2026-02-01', counts:{eligible_bytes: '9007199254740992'}},
            {...scan, id:'other', source_id:'s2', started:'2026-01-02', counts:{eligible_bytes: 7}}
        ];
        h.api.S.scan = 'old';
        h.respond(baseRead); h.api.newPlan();
        const body = h.node('dialog-body');
        assert.match(body.textContent, /1 of 3 scans selected/);
        await clickIn(h, 'dialog-body', 'Use the latest listed scan of each source');
        assert.match(body.textContent, /2 of 3 scans selected · 9007199254740999 B/);
        await submit(h);
        const review = h.requests.find(request => readAction(request) === 'preflight_plan');
        assert.deepEqual(readArgs(review).snapshots, ['new','other']);
    });
    await check('Large plan thresholds retain the final byte through GB editing and review', async () => {
        const h = harness();
        h.api.S.scans = [{ id: 'scan-one', state: 'COMPLETE', label: 'Source', root: '/data', counts: {eligible_bytes: 10} }];
        h.api.S.scan = 'scan-one';
        h.respond(baseRead); h.respondWork(() => ({id: plan.id}));
        Object.assign(h.api.S.status.operational_settings.values, {
            'defaults.plan.keep_whole': '8000000000000000000001',
            'defaults.plan.merge_below': '9223372036854775809',
            'defaults.plan.text_minimum': 1
        });
        h.api.newPlan();
        assert.equal(input(h, 'Keep whole subtree below · GB').value, '8000000000000.000000001');
        assert.equal(input(h, 'Merge small packages below · GB').value, '9223372036.854775809');
        assert.equal(input(h, 'Automatic text minimum · GB').value, '0.000000001');
        input(h, 'Automatic text minimum · GB').value = '9007199.254740993';
        await submit(h);
        const policy = readArgs(h.requests.find(r => readAction(r) === 'preflight_plan')).policy;
        assert.equal(policy.keep_whole, '8000000000000000000001');
        assert.equal(policy.merge_below, '9223372036854775809');
        assert.equal(policy.text_minimum, '9007199254740993');
        await submit(h);
        assert.deepEqual(posted(h, 'plan')[0].args.policy, policy);
    });
    await check('Plan limits, tape budgets and reserves retain the last byte above 2^53', async () => {
        for (const [value, valid] of [['9223372036.854775807', true], ['9223372036.854775808', false]]) {
            const h = harness();
            h.api.S.scans = [{id: 'a', state: 'COMPLETE', label: 'Disk', root: '/disk', counts: {eligible_bytes: 1}}];
            h.respond(baseRead); h.api.newPlan();
            input(h, 'Maximum · GB').value = value;
            await submit(h);
            const review = h.requests.find(r => readAction(r) === 'preflight_plan');
            assert.equal(!!review, valid);
            if (valid) assert.equal(readArgs(review).policy.maximum, '9223372036854775807');
        }
        const h = harness(); h.respond(baseRead);
        await h.node('transport-write').onclick();
        input(h, 'Staged archive sets (one path per line)').value = '/one';
        input(h, 'Image 1 directory').value = '/new';
        input(h, 'Image 1 capacity (bytes)').value = '10000000000000000';
        const reserve = input(h, 'Image 1 reserve (bytes)');
        reserve.value = '10000000000000000';
        await submit(h);
        assert.equal(posted(h, 'preflight_transport_write').length, 0);
        reserve.value = '9999999999999999';
        await submit(h);
        const row = posted(h, 'preflight_transport_write')[0].args.media[0];
        assert.equal(row.capacity, '10000000000000000');
        assert.equal(row.reserve, '9999999999999999');
    });
    await check('Advanced plan option boundaries fail before a job is submitted', async () => {
        for (const [name,value] of [['Flexibility · %','101'],['Flexibility · %','2.5'],['Outer directory depth','524289'],['Outer directory depth','-1'],['Automatic text share · %','101'],['Automatic text minimum · GB','-1']]) {
            const h=harness(); h.api.S.scans=[{id:'scan-one',state:'COMPLETE',label:'Source',root:'/source',counts:{eligible_bytes:1}}]; h.api.S.scan='scan-one'; h.api.newPlan(); input(h,name).value=value; await submit(h);
            assert(h.node('dialog-error').textContent); assert.equal(posted(h,'plan').length,0);
        }
    });
    await check('Jobs polling preserves controls, selection containers and focus through 100 updates', async () => {
        const h = harness(); let done = 0;
        const task = () => ({ id: 'durable-one', action: 'scan', state: 'RUNNING', progress: { phase: 'Hash', done, total: 100, unit: 'bytes', elapsed_seconds: done, idle_seconds: 0, events: [] } });
        h.respond(() => [task()]); h.api.S.view = 'jobs'; await h.api.openJobs(0);
        const card = h.node('jobs-list').children[0], detail = descendants(card, 'BUTTON').find(n => n.textContent === 'Details and events'), pager = h.node('jobs-pages').children[0];
        detail.focus(); card.scrollTop = 23; h.node('jobs-list').scrollTop = 41;
        for (done = 1; done <= 100; done++) await h.api.polling();
        assert.equal(h.node('jobs-list').children[0], card); assert.equal(h.document.activeElement, detail); assert(card.contains(detail)); assert.equal(card.scrollTop, 23); assert.equal(h.node('jobs-list').scrollTop, 41); assert.equal(h.node('jobs-pages').children[0], pager);
        assert.equal(descendants(card, 'PROGRESS')[0].value, 100);
    });
    await check('An older active and awaited job is resolved by durable ID outside 150 history rows', async () => {
        const h = harness(); let completed = false, resolved = null;
        const older = () => ({ id: 'older-job', action: 'scan', state: completed ? 'COMPLETE' : 'RUNNING', progress: { phase: 'Scan', unit: 'entries', done: 1, total: null, elapsed_seconds: 1, idle_seconds: 0 }, result: { ok: true } });
        h.api.S.active = 'older-job'; h.api.waitingTasks.set('older-job', { resolve: value => { resolved = value; }, reject: error => { throw error; } });
        h.respond(url => url === '/api/tasks' ? Array.from({ length: 150 }, (_, i) => ({ ...older(), id: 'newer-' + i, state: 'CANCELLED' })) : older());
        for (let i = 0; i < 4; i++) await h.api.polling();
        assert.equal(h.api.S.active, 'older-job'); assert.equal(h.api.waitingTasks.size, 1); assert.equal(resolved, null);
        completed = true; await h.api.polling(); assert.equal(resolved.result.ok, true); assert.equal(h.api.waitingTasks.size, 0);
        assert.equal(h.requests.filter(r => r.url === '/api/task/older-job').length, 5); assert(onlyReads(h.requests));
    });
    await check('Byte progress distinguishes unknown totals from zero and retains exact counts', async () => {
        const h = harness();
        assert.equal(h.api.size(null), 'Unknown'); assert.equal(h.api.size(undefined), 'Unknown');
        assert.equal(h.api.size(0), '0 B');
        assert.equal(h.api.size(10), '10 B');
        assert.match(h.api.size(1024), /KB \/ 1 KiB$/);
        assert.equal(h.api.size('9007199254740993'), '9007199254740993 B');
        const p = { phase: 'Readback', unit: 'bytes', done: 4096, total: null, elapsed_seconds: 2, idle_seconds: 0 };
        h.api.renderProgress({ id: 'copy', action: 'copy', state: 'RUNNING', progress: p });
        assert(h.node('task-metrics').textContent.includes('total not yet measured'));
        assert(h.node('task-metrics').title.includes((4096).toLocaleString() + ' bytes processed'));
        h.api.renderProgress({ id: 'copy', action: 'copy', state: 'RUNNING', progress: { ...p, total: 8192 } });
        assert(h.node('task-metrics').textContent.includes(' of '));
        assert(h.node('task-metrics').title.includes((8192).toLocaleString() + ' bytes'));
    });
    await check('A disconnected queue keeps focus with the original job and respects a new choice', async () => {
        const h = harness(); h.api.S.view = 'jobs';
        const record = (id, state) => ({ id, state, control_generation: 1, action: 'scan', progress: { phase: 'Scan', unit: 'items', done: 0, total: 1 } });
        const first = record('camera', 'RUNNING'), second = record('letters', 'QUEUED');
        let online = true;
        h.respond(() => {
            if (!online) throw new Error('Transport unavailable');
            return [first, second];
        });
        await h.api.polling();
        const [camera, letters] = h.node('jobs-list').children;
        const button = (row, text) => descendants(row, 'BUTTON').find(node => node.textContent === text);
        const cancel = button(letters, 'Cancel'), details = button(camera, 'Details and events');
        const disconnect = async () => {
            cancel.focus(); online = false; await h.api.polling(); await h.api.polling();
            assert(cancel.disabled);
            assert(h.document.activeElement === letters);
        };
        await disconnect();
        online = true; await h.api.polling();
        assert(!cancel.disabled && h.document.activeElement === cancel);
        await disconnect();
        details.focus(); online = true; await h.api.polling();
        assert(h.document.activeElement === details);
        await disconnect();
        second.control_generation++; online = true; await h.api.polling();
        assert(h.document.activeElement === letters);
        await disconnect();
        second.state = 'COMPLETE'; online = true; await h.api.polling();
        assert(cancel.hidden && h.document.activeElement === letters);
        assert(h.requests.every(r => r.url === '/api/tasks'));
    });
    await check('Older job pages pin active work outside history without changing pagination', async () => {
        const h = harness(); h.api.S.view = 'jobs';
        const record = (id, state, done = 1) => ({ id, action: 'scan', state, progress: { phase: 'Scan', unit: 'items', done, total: 10, elapsed_seconds: 1, idle_seconds: 0 } });
        const old = [record('old-history', 'COMPLETE')];
        let state = 'RUNNING';
        h.respond(url => url === '/api/tasks' ? [record('latest-active', state)] : old);
        await h.api.openJobs(100);
        await h.api.polling();
        assert(h.node('jobs-list').textContent.includes('latest-active'), 'Live work must remain visible on older pages');
        assert(h.node('jobs-list').textContent.includes('old-history'));
        assert(h.node('jobs-summary').textContent.includes('101–101'));
        assert(h.node('jobs-pages').children[1].disabled, 'Pinned jobs must not extend history pagination');
        const pinned = h.node('jobs-list').children[0];
        await h.api.polling(); assert.equal(h.node('jobs-list').children[0], pinned);
        state = 'COMPLETE'; await h.api.polling();
        assert(!h.node('jobs-list').textContent.includes('latest-active'), 'Completed off-page work returns to history');
    });
    await check('Browsing a long queue refreshes just the visible IDs without retaining detailed jobs', async () => {
        const h = harness(); h.api.S.view = 'jobs';
        const record = (id, state = 'QUEUED') => ({ id, action: 'scan', state, progress: { phase: 'Scan', unit: 'items', done: 0, total: 1 } });
        let finished = false;
        const pages = [];
        h.respond(url => {
            if (url === '/api/tasks') return [record('current', 'RUNNING')];
            assert.equal(readAction(url), 'jobs');
            const args = readArgs(url);
            if (!args.job_ids) return Array.from({ length: args.limit }, (_, i) => record('older-' + (args.offset + i)));
            assert.equal(args.compact, true); pages.push(args.job_ids);
            return args.job_ids.map(id => record(id, finished ? 'CANCELLED' : 'QUEUED'));
        });
        for (const offset of [100, 200, 300, 400]) {
            await h.api.openJobs(offset); await h.api.polling();
            assert.equal(h.api.S.tasks.length, 1);
            assert.equal(h.node('jobs-list').children.length, 101);
            assert.equal(pages.length, offset / 100);
            assert.deepEqual(pages[pages.length - 1], Array.from({ length: 100 }, (_, i) => 'older-' + (offset + i)));
        }
        finished = true; await h.api.polling(); await h.api.polling();
        assert.equal(pages.length, 5);
        assert(h.node('jobs-list').textContent.includes('CANCELLED'));
        assert(!h.node('jobs-list').textContent.includes('older-100'));
        assert(!h.requests.some(r => r.url.startsWith('/api/task/')));
    });
    await check('A retained result under memory pressure is never passed to the completion callback as empty', async () => {
        for (const state of ['COMPLETE', 'WAITING']) {
            const h = harness(), rejected = [], record = { id: 'limited', action: 'scan', state, result_omitted: true, result_bytes: 2000000,
                progress: { phase: 'Scan', unit: 'items', done: 1, total: 1 } };
            h.api.waitingTasks.set(record.id, { resolve: assert.fail, reject: error => rejected.push(error) });
            h.respond(url => {
                if (url === '/api/tasks') return [record];
                assert.equal(url, '/api/task/limited'); return record;
            });
            await h.api.polling();
            assert.equal(h.api.waitingTasks.size, 0); assert.equal(rejected.length, 1);
            assert.equal(rejected[0].code, 'JOB_RESULT_MEMORY'); assert.equal(rejected[0].job_id, 'limited');
            assert(rejected[0].message.includes(state === 'COMPLETE' ? 'completed' : 'waiting'));
            assert(h.api.jobEvidence(record).includes('saved result'));
        }
    });
    await check('Busy status defers missing waiters and reads only confirmed terminal evidence after refresh', async () => {
        const h = harness(), resolved = [];
        const progress = { phase: 'Scan', unit: 'items', done: 0, total: 1 };
        let busy = true;
        for (const id of ['a', 'b']) h.api.waitingTasks.set(id, { resolve: row => resolved.push(row.id), reject: assert.fail });
        h.respond(url => {
            if (url === '/api/tasks') return busy ? [{ id: 'a', action: 'scan', progress, state: 'COMPLETE', durable_status_stale: true }] : [];
            if (readAction(url) === 'jobs') return readArgs(url).job_ids.map(id => ({ id, state: id === 'a' ? 'COMPLETE' : 'QUEUED', action: 'scan', progress }));
            assert.equal(url, '/api/task/a'); return { id: 'a', state: 'COMPLETE', result: { ok: true } };
        });
        await h.api.polling(); assert.equal(h.requests.length, 1); assert.equal(h.api.waitingTasks.size, 2);
        assert(h.node('connection-state').textContent.includes('stale'));
        busy = false; await h.api.polling();
        assert.deepEqual(resolved, ['a']); assert.equal(h.api.waitingTasks.size, 1);
        assert.equal(h.api.S.active, 'b'); assert.equal(h.api.S.tasks.length, 0);
    });
    await check('A focused job survives history replacement until focus leaves', async () => {
        const h = harness(); let id = 'old-job'; const record = () => ({ id, action: 'scan', state: 'COMPLETE', progress: { phase: 'Done', unit: 'items', done: 1, total: 1, elapsed_seconds: 1, idle_seconds: 0 } });
        h.respond(() => [record()]); await h.api.openJobs(0); const old = h.node('jobs-list').children[0], details = descendants(old, 'BUTTON')[0]; details.focus(); id = 'new-job'; await h.api.openJobs(0);
        assert(h.node('jobs-list').contains(details)); assert.equal(h.node('jobs-list').children.length, 2);
        h.node('jobs-refresh').focus(); await h.api.openJobs(0); assert(!h.node('jobs-list').contains(details)); assert.equal(h.node('jobs-list').children.length, 1);
    });
    await check('A stalled status header expires without accumulating overlapping reads', async () => {
        const h = harness(); h.respond(() => new Promise(() => {}));
        const pending = h.api.polling(), timeout = [...h.timers.values()].filter(t => t.ms === 5000).pop(); timeout.fn(); await pending;
        assert(h.node('connection-state').textContent.includes('Status stale'));
        for (let i = 0; i < 20; i++) await h.api.polling();
        assert.equal(h.requests.length, 1); assert([...h.timers.values()].some(t => t.ms === 2500));
    });
    await check('A stalled JSON body shares the read deadline and leaves waiters pending', async () => {
        const h = harness(); h.api.waitingTasks.set('job-one', {});
        h.respondRaw(async () => ({ ok: true, status: 200, json: () => new Promise(() => {}) }));
        const pending = h.api.polling(); await new Promise(resolve => setImmediate(resolve));
        [...h.timers.values()].filter(t => t.ms === 5000).pop().fn(); await pending;
        assert.equal(h.api.waitingTasks.size, 1); assert(h.node('connection-state').textContent.includes('Status stale')); assert.equal(h.requests.length, 1);
    });
    await check('An abortable timed-out read releases its slot for a fresh status observation', async () => {
        const h = harness({ AbortController }); let calls = 0;
        h.respondRaw((url, options) => { calls++; return calls === 1 ? new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new Error('aborted')))) : Promise.resolve({ ok: true, status: 200, json: async () => [] }); });
        const pending = h.api.polling(); [...h.timers.values()].filter(t => t.ms === 5000).pop().fn(); await pending; await new Promise(resolve => setImmediate(resolve));
        await h.api.polling(); assert.equal(calls, 2); assert.equal(h.node('connection-state').textContent, 'Service running');
    });
    await check('A mutation response timeout is explicitly uncertain and never automatically replayed', async () => {
        const h = harness(); h.respond(() => new Promise(() => {}));
        const pending = h.api.request('/api/task', { action: 'scan', args: {} });
        const rejected = assert.rejects(pending, error => error.code === 'RESPONSE_TIMEOUT' && error.uncertain === true);
        [...h.timers.values()].filter(t => t.ms === 15000).pop().fn(); await rejected;
        assert.equal(h.requests.length, 1); assert.equal(h.requests[0].options.method, 'POST');
    });
    await check('Lost submission acknowledgement reconnects by saved key without another POST', async () => {
        const storage = receiptStorage(), stored = storage.stored;
        const h = harness({ storage, crypto: require('node:crypto').webcrypto }); let task = null;
        h.respond((url, options) => {
            if (url === '/api/task') {
                const body = JSON.parse(options.body), receipt = stored.get('Archivist.PendingSubmission/2/' + body.idempotency_key);
                assert.equal(JSON.parse(receipt).key, body.idempotency_key);
                assert(!receipt.includes('/private-source')); assert(!receipt.includes('private-approval'));
                task = { id: 'accepted-once', action: body.action, idempotency_key: body.idempotency_key, state: 'COMPLETE', progress: { phase: 'Done', unit: 'items', done: 1, total: 1, elapsed_seconds: 1, idle_seconds: 0 }, result: { ok: true } };
                throw new Error('Response connection lost');
            }
            if (readAction(url) === 'job_lookup') { setImmediate(() => h.api.polling()); return { job: task }; }
            if (url === '/api/tasks') return [task];
            if (url === '/api/task/accepted-once') return task;
            return baseRead(url);
        });
        const result = await h.api.work('scan', { root: '/private-source', approval: 'private-approval' });
        assert.equal(result.ok, true); assert.equal(posted(h, 'scan').length, 1); assert.equal(h.api.submissionReceipts.size, 0); assert.equal(stored.size, 0);
    });
    await check('Unconfirmed receipts survive reload and protect matching intents without blocking unrelated work', async () => {
        const storage = receiptStorage(), stored = storage.stored, crypto = require('node:crypto').webcrypto;
        const h = harness({ storage, crypto }), args = { root: '/source-one', hash_files: false };
        h.respond(url => { if (url === '/api/task') throw new Error('acknowledgement lost'); return { job: null }; });
        await assert.rejects(h.api.work('scan', args), /could not be confirmed/); const saved = Array.from(stored.values(), text => JSON.parse(text));
        assert.equal(saved.length, 1); assert.match(saved[0].fingerprint, /^[0-9a-f]{64}$/); assert.equal(h.api.submissionReceipts.get(saved[0].key).uncertain, true);
        const restored = harness({ storage, crypto });
        restored.respond(url => readAction(url) === 'jobs' ? [] : { error: { code: 'FIXTURE_REFUSED', message: 'No work accepted in this fixture' } });
        await assert.rejects(restored.api.work('scan', { hash_files: false, root: '/source-one' }), /matching earlier request/); assert.equal(posted(restored, 'scan').length, 0);
        await assert.rejects(restored.api.work('scan', { root: '/unrelated-source', hash_files: false }), /FIXTURE_REFUSED/); assert.equal(posted(restored, 'scan').length, 1);
        await restored.api.openJobs(0); const allow = descendants(restored.node('submission-recovery-list'), 'BUTTON').find(b => b.textContent === 'Allow a separate request…'); await allow.listeners.click[0]();
        assert(restored.node('dialog-body').textContent.includes('may already exist')); await submit(restored); assert.equal(posted(restored, 'scan').length, 1);
        await assert.rejects(restored.api.work('scan', args), /FIXTURE_REFUSED/); assert.equal(posted(restored, 'scan').length, 2); assert.equal(restored.api.submissionReceipts.size, 1);
        await assert.rejects(restored.api.work('scan', args), /matching earlier request/); assert.equal(posted(restored, 'scan').length, 2);
    });
    await check('An unreadable entry and full session storage preserve older receipts and matching protection', async () => {
        const storage = receiptStorage(), legacy = 'Archivist.PendingSubmissions/1';
        const old = { key: 'gui-old', action: 'scan', workspace: '/workspace', created: 'now', separateAllowed: true };
        storage.setItem(legacy, JSON.stringify([old]));
        storage.setItem('Archivist.PendingSubmission/2/gui-bad', '{');
        const wide = { ...old, key: 'gui-next', workspace: '/' + 'a'.repeat(5000) };
        storage.setItem('Archivist.PendingSubmission/2/gui-next', JSON.stringify(wide));
        storage.setItem('another-app', 'keep');
        storage.setItem = () => { throw new Error('quota'); };
        const h = harness({ storage });
        assert.equal(h.api.submissionReceipts.size, 2);
        assert(!h.api.submissionReceipts.get(old.key).separateAllowed);
        assert.equal(h.api.submissionReceipts.get(wide.key).workspace, wide.workspace);
        h.respond(url => url === '/api/task' ? Promise.reject(new Error('offline')) : { job: null });
        await assert.rejects(h.api.work('scan', {root: '/new'}), /could not save/);
        assert(h.node('submission-recovery-list').textContent.includes('in memory only'));
        await assert.rejects(h.api.work('scan', {root: '/new'}), /matching earlier request/);
        assert.equal(posted(h, 'scan').length, 1);
        assert.equal(storage.getItem(legacy), JSON.stringify([old]));
        assert.equal(storage.getItem('another-app'), 'keep');
    });
    await check('An allowance to risk duplicate work never survives a reload', async () => {
        const storage = receiptStorage(), crypto = require('node:crypto').webcrypto;
        const h = harness({storage, crypto}), args = {root: '/new'};
        h.respond(url => url === '/api/task' ? Promise.reject(new Error('offline')) : { job: null });
        await assert.rejects(h.api.work('scan', args), /could not be confirmed/);
        const allow = descendants(h.node('submission-recovery-list'), 'BUTTON').find(b => b.textContent === 'Allow a separate request…');
        await allow.listeners.click[0](); await submit(h);
        const reopened = harness({storage, crypto});
        await assert.rejects(reopened.api.work('scan', args), /matching earlier request/);
        assert.equal(posted(reopened, 'scan').length, 0);
    });
    await check('Unrelated work survives a long queue, with one page rendered and all older receipts intact', async () => {
        const storage = receiptStorage(), crypto = require('node:crypto').webcrypto;
        const args = {root: '/new'}, h = harness({storage, crypto});
        h.respond(url => url === '/api/task' ? Promise.reject(new Error('lost')) : {job: null});
        await assert.rejects(h.api.work('scan', args), /could not be confirmed/);
        const old = Array.from(storage.stored.values())[0];
        const readings = Array.from({length: 101}, (_, i) => ({key: 'gui-legacy-' + i, workspace: '/workspace', action: 'scan', created: 'now'}));
        storage.setItem('Archivist.PendingSubmissions/1', JSON.stringify(readings));
        const restored = harness({storage, crypto});
        restored.respond(url => readAction(url) === 'jobs' ? [] : { error: { code: 'FIXTURE_REFUSED', message: 'Not accepted' } });
        await restored.api.openJobs(0);
        const panel = restored.node('submission-recovery-list');
        assert.equal(descendants(panel, 'ARTICLE').length, 100);
        assert(!panel.textContent.includes('gui-legacy-100'));
        await descendants(panel, 'BUTTON').find(b => b.textContent === 'Next').listeners.click[0]();
        assert.equal(descendants(panel, 'ARTICLE').length, 2);
        assert(panel.textContent.includes('gui-legacy-100'));
        await descendants(panel, 'BUTTON').find(b => b.textContent === 'Previous').listeners.click[0]();
        await assert.rejects(restored.api.work('scan', args), /matching earlier request/);
        assert(panel.textContent.includes(JSON.parse(old).key));
        assert.equal(posted(restored, 'scan').length, 0);
        await assert.rejects(restored.api.work('scan', {root: '/other'}), /FIXTURE_REFUSED/);
        assert.equal(posted(restored, 'scan').length, 1);
        assert.equal(storage.stored.size, 2);
        assert.equal(restored.api.submissionReceipts.size, 102);
    });
    await check('A second lost acknowledgement requires a fresh decision for each earlier attempt', async () => {
        const h = harness(), args = {root: '/one'};
        h.respond(url => url === '/api/task' ? Promise.reject(new Error('offline')) : {job: null});
        const allow = async index => {
            const buttons = descendants(h.node('submission-recovery-list'), 'BUTTON').filter(b => b.textContent === 'Allow a separate request…');
            await buttons[index].listeners.click[0](); await submit(h);
        };
        await assert.rejects(h.api.work('scan', args), /could not be confirmed/);
        await allow(0);
        await assert.rejects(h.api.work('scan', args), /could not be confirmed/);
        await allow(0);
        await assert.rejects(h.api.work('scan', args), /matching earlier request/);
        assert.equal(posted(h, 'scan').length, 2);
        await allow(1);
        await assert.rejects(h.api.work('scan', args), /could not be confirmed/);
        assert.equal(posted(h, 'scan').length, 3);
        assert.equal(h.api.submissionReceipts.size, 3);
    });
    await check('An inconclusive acceptance lookup retains its receipt without resubmission', async () => {
        const h = harness(); h.respond(url => url === '/api/task' ? Promise.reject(new Error('offline')) : { job: null });
        await assert.rejects(h.api.work('scan', { root: '/source' }), /could not be confirmed/);
        h.api.renderSubmissionReceipts(); const check = descendants(h.node('submission-recovery-list'), 'BUTTON').find(b => b.textContent === 'Check acceptance'); await check.listeners.click[0]();
        assert(h.node('submission-recovery-list').textContent.includes('could still commit')); assert.equal(h.api.submissionReceipts.size, 1); assert.equal(posted(h, 'scan').length, 1);
    });
    await check('An acceptance lookup cannot attach a different request identity', async () => {
        const h = harness(); h.respond(url => url === '/api/task' ? Promise.reject(new Error('lost')) : { job: { id: 'foreign-job', action: 'scan', idempotency_key: 'different-key', state: 'COMPLETE' } });
        await assert.rejects(h.api.work('scan', { root: '/source' }), /could not be confirmed/); assert.equal(h.api.submissionReceipts.size, 1); assert.equal(h.api.waitingTasks.size, 0); assert.equal(posted(h, 'scan').length, 1);
    });
    await check('Connection errors keep pending work pending and show reconnect status', async () => {
        const h = harness(); h.api.waitingTasks.set('task-1', {}); h.respond(() => { throw new Error('connection lost'); });
        await h.api.polling(); assert.equal(h.api.waitingTasks.size, 1); assert(h.node('connection-state').textContent.includes('reconnecting'));
        assert.equal(h.requests.length, 1);
    });
    await check('Recorded recovery follows one catalogue across remounts and forgets previous restore options', async () => {
        const h = harness(), digest = 'a'.repeat(64), panel = h.node('recovery-records');
        const verification = { catalogue_sha256: digest, archive_set_scope: 'PARTIAL_PLAN' };
        const row = { path: '/media/set', created: '2026-12-28', detail: { verification }, readback_recorded: true };
        h.respond(url => readAction(url) === 'replicas' ? [row, { ...row, readback_recorded: false }] : [
            { path: '/stage', state: 'COMPLETE', detail: { catalogue_sha256: 'b'.repeat(64) } },
            { path: '/old', state: 'RETIRED', detail: { catalogue_sha256: 'c'.repeat(64) } }
        ]);
        panel.open = true; await panel.listeners.toggle[0]();
        assert.equal(descendants(h.node('recover-replicas'), 'BUTTON').length, 1);
        assert.equal(descendants(h.node('recover-builds'), 'BUTTON').length, 1);
        assert(h.node('recover-replicas').textContent.includes('Part of the plan'));
        await clickIn(h, 'recover-replicas', 'Use copy');
        assert.equal(panel.open, false);
        assert.equal(h.api.recoveryArgs().bundle, row.path);
        assert.equal(h.api.recoveryArgs().expect_catalogue_sha256, digest);
        h.node('restore-members').value = 'disk/photo'; h.node('recover-output').value = '/out';
        h.node('restore-discard-xattrs').checked = true;
        const input = h.node('recover-source'); input.value = '/moved'; input.listeners.input[0]();
        assert.equal(h.node('restore-members').value, ''); assert.equal(h.node('recover-output').value, '');
        assert.equal(h.node('restore-discard-xattrs').checked, false);
        h.node('recover-query').value = 'photo';
        assert.equal(h.api.recoverySearchArgs().expect_catalogue_sha256, digest);
        assert.equal(h.api.recoveryArgs().bundle, '/moved');
        await h.node('recovery-change').onclick();
        assert.equal(input.value, ''); assert.equal(h.api.recoveryArgs().expect_catalogue_sha256, undefined);
        panel.open = true; await panel.listeners.toggle[0]();
        await clickIn(h, 'recover-builds', 'Use staged set');
        assert.equal(h.api.recoveryArgs().expect_catalogue_sha256, 'b'.repeat(64));
    });
    await check('Recovery lookup selects full matched packages and required directory metadata explicitly', async () => {
        const h = harness(); h.node('recover-source').value = '/archive'; h.node('recover-query').value = 'notes';
        h.respond(() => ({ catalogue_sha256: 'f'.repeat(64), total: 1, rows: [{ path: 'Projects/notes.txt', package_id: 'P000001', size: 12 }], package_ids: ['P000001', 'P000002'], metadata_completeness: 'complete', payload_verified: false }));
        await h.api.findRecovery(); assert.equal(h.api.S.recoveryPackages, null);
        await h.node('use-recovery-matches').onclick();
        assert.equal(JSON.stringify(h.api.recoveryArgs().packages), JSON.stringify(['P000001', 'P000002']));
        assert(h.node('recovery-selection').textContent.includes('Other members'));
        assert.equal(h.api.recoveryArgs().expect_catalogue_sha256, 'f'.repeat(64));
        h.node('recover-source').value = '/other'; assert.throws(() => h.api.recoveryArgs(), /Archive set changed/);
    });
    await check('Partial recovery kits report missing or unknown directory metadata honestly', async () => {
        for (const completeness of ['missing', 'unknown']) {
            const h = harness(); h.node('recover-source').value = '/partial'; h.node('recover-query').value = 'notes';
            h.respond(() => ({ total: 1, rows: [{ path: 'Projects/notes.txt', package_id: 'P000001', size: 12 }], package_ids: ['P000001'], metadata_completeness: completeness, missing_metadata_package_ids: completeness === 'missing' ? ['P000002'] : [], payload_verified: false }));
            await h.api.findRecovery(); await h.node('use-recovery-matches').onclick();
            const displayed = h.node('recovery-selection').textContent;
            assert(!displayed.includes('Required directory metadata is available'));
            assert(displayed.includes(completeness === 'missing' ? 'P000002' : 'unknown'));
            assert.equal(JSON.stringify(h.api.recoveryArgs().packages), JSON.stringify(['P000001']));
        }
    });
    await check('Media fit keeps native input explicit and reports missing metadata despite byte fit', async () => {
        const h = harness(); h.api.S.plan = plan.id;
        h.node('media-capacity').value = '12000';
        h.node('media-count').value = '1'; h.node('media-reserve').value = '5';
        h.respond(url => {
            assert.equal(readAction(url), 'freeze_allocation');
            const args = readArgs(url); assert.equal(args.media[0].capacity, 12000000000000);
            return {media: [{...args.media[0], used: 1000, packages: ['P000001'], missing_metadata_package_ids: ['P000002']}],
                unallocated: [], measurement: {basis: 'measured'}, metadata_dependencies_complete: false, basis: 'Measured package objects'};
        });
        await h.node('fit-media').onclick();
        const text = h.node('allocation-results').textContent;
        assert(text.includes('P000002')); assert(text.includes('does not yet have a complete recovery selection'));
        assert(text.includes('Size basis: measured')); assert(!text.includes('All package estimates fit'));
    });
    await check('Mounted LTFS allocation keeps adapter separate from native capacity and counts publication overhead', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.node('media-adapter').value = 'ltfs'; h.node('media-count').value = '1'; h.node('media-capacity').value = '12000'; h.node('media-reserve').value = '5';
        h.node('report-preservation').value = 'posix-user-xattrs-v1';
        h.respond(url => { const args = readArgs(url); assert.equal(args.media[0].kind, 'ltfs'); assert.equal(args.media[0].capacity, 12000000000000); assert.equal(args.preservation, 'posix-user-xattrs-v1'); return { media: [{ ...args.media[0], used: 12000, packages: ['P000001'], protocol_metadata_bytes: 4096 }], unallocated: [], basis: 'Conservative object and publication budget', measurement: { unbuilt_parity: 'Build PAR2 sidecars to measure their allocation cost.' } }; });
        await h.node('fit-media').onclick(); assert(h.node('allocation-results').textContent.includes('LTFS publication and object-ownership metadata budget'));
        assert(h.node('allocation-results').textContent.includes('Build PAR2 sidecars to measure their allocation cost.'));
        assert.equal(posted(h, 'freeze_allocation')[0].args.media[0].kind, 'ltfs');
    });
    await check('An unavailable encoder gives a usable alternative without changing the plan', async () => {
        const h = harness();
        h.api.S.doctor.zstd = { path: null };
        h.api.S.status.operational_settings = workspaceSettings({ 'defaults.plan.codec': 'zstd' });
        h.api.S.scans = [{ id: 'scan-one', state: 'COMPLETE', label: 'Source', root: '/source', counts: { eligible_bytes: 1 } }];
        h.api.S.scan = 'scan-one';
        h.api.newPlan();
        assert.equal(input(h, 'Encoding').value, 'zstd');
        assert.match(h.node('dialog-body').textContent, /Plain TAR/);
        assert.match(h.node('dialog-body').textContent, /zstd was not found/);
        const level = input(h, 'Compression level');
        level.value = '0'; level.listeners.input[0]();
        assert(!h.node('dialog-body').textContent.includes('zstd was not found'));
        assert(onlyReads(h.requests));
    });
    await check('The last tool check distinguishes unknown and zero available memory', async () => {
        for (const [bytes, expected] of [[null, 'Memory estimate unavailable'], [0, '0 B'], [1048576, '1 MiB']]) {
            const h = harness();
            h.respond(() => ({ platform: 'Linux', resources: { available_cpus: 1, headroom_bytes: bytes } }));
            await h.api.fileAction('doctor');
            const body = h.node('dialog-body').textContent;
            assert(body.includes(expected), body);
            assert(body.includes('1 logical CPU') && !body.includes('1 logical CPUs'));
            assert(onlyReads(h.requests));
        }
    });
    await check('Diagnostics show actionable checks before optional exact details', async () => {
        const h = harness(); h.respond(() => ({ platform: 'Linux', zstd: { path: null }, checks: [{ label: 'Zstandard', state: 'missing', detail: 'Not on PATH', action: 'Choose TAR or install zstd.' }] }));
        await h.api.fileAction('doctor'); assert(h.node('dialog-body').textContent.includes('Choose TAR or install zstd.'));
        assert.equal(descendants(h.node('dialog-body'), 'DETAILS').length, 1);
    });
    await check('Repeated work submission is single-flight and a failed view callback cannot erase completion', async () => {
        const h = harness(); let callbacks = 0;
        const task = { id: 'one-job', action: 'verify', state: 'COMPLETE', progress: { phase: 'Done', unit: 'items', done: 1, total: 1, elapsed_seconds: 1, eta_seconds: null, idle_seconds: 0 }, result: { state: 'VERIFIED' } };
        h.respond(url => {
            if (url === '/api/task') return { task_id: task.id };
            if (url === '/api/tasks') return [task];
            if (url === '/api/task/' + task.id) return task;
            return readAction(url) === 'status' ? { workspace: '/workspace', version: 'test' } : [];
        });
        const callback = () => { callbacks++; throw new Error('view render failed'); };
        const first = h.api.work('verify', { bundle: '/archive' }, callback);
        const second = h.api.work('verify', { bundle: '/archive' }, callback);
        assert.equal(first, second);
        await new Promise(resolve => setImmediate(resolve));
        await h.api.polling();
        const result = await first;
        assert.equal(result.state, 'VERIFIED'); assert.equal(callbacks, 1);
        assert.equal(h.requests.filter(r => r.url === '/api/task').length, 1);
        assert(h.node('notice').textContent.includes('completed, but'));
    });
    await check('Foreground work drains settings and blocks later settings through refresh and completion', async () => {
        const h = harness();
        let releasePreference, releaseRefresh, releaseCompletion, refreshStarted, completionStarted;
        const refreshing = new Promise(resolve => { refreshStarted = resolve; });
        const completing = new Promise(resolve => { completionStarted = resolve; });
        let preferenceCalls = 0;
        h.respond(url => {
            if (url === '/api/preferences') {
                preferenceCalls++;
                if (preferenceCalls === 1) return new Promise(resolve => { releasePreference = resolve; });
                return {};
            }
            if (readAction(url) === 'status') return new Promise(resolve => { releaseRefresh = resolve; refreshStarted(); });
            return baseRead(url);
        });
        h.respondWork(() => ({ id: 'new-plan' }));
        h.api.prefs(); flushPreferences(h);
        const pending = h.api.work('plan', { label: 'Reviewed plan' }, () => new Promise(resolve => { releaseCompletion = resolve; completionStarted(); }));
        h.api.prefs(); flushPreferences(h);
        assert.equal(posted(h, 'plan').length, 0, 'No task is submitted while settings own the writer lane');
        assert.equal(preferenceCalls, 1);
        releasePreference({}); await refreshing;
        h.api.prefs(); flushPreferences(h);
        assert.equal(preferenceCalls, 1, 'Refresh still belongs to the foreground operation');
        releaseRefresh({ workspace: '/workspace', version: 'test' }); await completing;
        h.api.prefs(); flushPreferences(h);
        assert.equal(preferenceCalls, 1, 'Completion callback must not race a settings write');
        releaseCompletion(); await pending;
        await flushPreferences(h);
        assert.equal(preferenceCalls, 2, 'Coalesced settings can save after foreground completion');
        assert.equal(posted(h, 'plan').length, 1, 'User work is never retried');
    });
    await check('Failed settings remain diagnosable without replaying settings or foreground work', async () => {
        const h = harness(); let preferenceCalls = 0;
        h.respond(url => {
            if (url === '/api/preferences') { preferenceCalls++; return { error: { code: 'BUSY', message: 'Another client holds the workspace' } }; }
            return baseRead(url);
        });
        h.respondWork(() => ({ id: 'new-plan' }));
        h.api.prefs(); flushPreferences(h);
        await h.api.work('plan', { label: 'Once only' });
        assert.equal(h.node('preference-state').hidden, false);
        assert(h.node('preference-state').title.includes('Another client holds'));
        await h.node('show-activity').onclick();
        assert.equal(h.api.S.view, 'jobs'); assert.equal(h.node('dialog').open, false);
        assert(h.node('activity-diagnostics').textContent.includes('Settings failure evidence'));
        assert(h.node('activity-diagnostics').textContent.includes('Another client holds'));
        flushPreferences(h);
        assert.equal(preferenceCalls, 1);
        assert.equal(posted(h, 'plan').length, 1);
    });
    await check('A workspace switch cannot overtake foreground work waiting for settings', async () => {
        const h = harness(); let releasePreference;
        h.respond(url => url === '/api/preferences' ? new Promise(resolve => { releasePreference = resolve; }) : url === '/api/workspace' ? { workspace_generation: 'workspace-next' } : baseRead(url));
        h.respondWork(() => ({ id: 'once-in-original-workspace' }));
        h.api.prefs(); flushPreferences(h);
        const pending = h.api.work('destination', { path: '/original-destination' });
        const switching = h.api.activateWorkspace('/next', 'workspace-review').then(value => ({ value }), error => ({ error }));
        await new Promise(resolve => setImmediate(resolve));
        assert.equal(h.requests.filter(r => r.url === '/api/workspace').length, 0, 'A waiting foreground operation must exclude a workspace switch');
        assert((await switching).error.message.includes('Finish or cancel current work'));
        releasePreference({}); await pending;
        assert.equal(posted(h, 'destination').length, 1);
    });
    await check('Workspace switching saves a pending selection only to its original workspace', async () => {
        const h = harness();
        h.respond(call => call === '/api/workspace' ? {workspace_generation: 'workspace-next'} : baseRead(call));
        h.api.selectPlan('plan-before-switch');
        h.api.prefs();
        await h.api.activateWorkspace('/next', 'workspace-review');
        await flushPreferences(h);
        const posts = h.requests.filter(call => ['/api/preferences', '/api/workspace'].includes(call.url));
        assert.deepEqual(posts.map(call => call.url), ['/api/preferences', '/api/workspace']);
        assert.equal(JSON.parse(posts[0].options.body).selected_plan, 'plan-before-switch');
        assert.notEqual(posts[0].options.headers['X-AP20-Workspace'], 'workspace-next');
        assert.equal(h.api.S.plan, null);
    });
    await check('Workspace switching drains settings and binds the new generation before refresh', async () => {
        const h = harness(); let releasePreference, releaseSwitch, releaseRefresh, switchStarted, refreshStarted, preferenceCalls = 0;
        const switchingRequest = new Promise(resolve => { switchStarted = resolve; });
        const refreshing = new Promise(resolve => { refreshStarted = resolve; });
        h.respond((url, options) => {
            if (url === '/api/preferences') { preferenceCalls++; if (preferenceCalls === 1) return new Promise(resolve => { releasePreference = resolve; }); return {}; }
            if (url === '/api/workspace') return new Promise(resolve => { releaseSwitch = resolve; switchStarted(); });
            if (readAction(url) === 'status') {
                assert.equal(options.headers['X-AP20-Workspace'], 'workspace-next');
                return new Promise(resolve => { releaseRefresh = resolve; refreshStarted(); });
            }
            return baseRead(url);
        });
        h.api.prefs(); flushPreferences(h);
        const switching = h.api.activateWorkspace('/next', 'workspace-review');
        assert.equal(h.requests.filter(r => r.url === '/api/workspace').length, 0);
        await assert.rejects(h.api.work('destination', { path: '/before-switch' }), /workspace switch/);
        h.api.prefs(); flushPreferences(h); assert.equal(preferenceCalls, 1);
        releasePreference({}); await switchingRequest;
        await assert.rejects(h.api.work('destination', { path: '/during-response' }), /workspace switch/);
        releaseSwitch({ workspace_generation: 'workspace-next' }); await refreshing;
        await assert.rejects(h.api.work('destination', { path: '/during-refresh' }), /workspace switch/);
        h.api.prefs(); flushPreferences(h); assert.equal(preferenceCalls, 1);
        releaseRefresh({ workspace: '/next', version: 'test' }); await switching;
        await flushPreferences(h);
        assert.equal(preferenceCalls, 2);
        assert.equal(h.requests.filter(r => r.url === '/api/preferences')[1].options.headers['X-AP20-Workspace'], 'workspace-next');
        assert.equal(posted(h, 'destination').length, 0);
    });
    await check('An unconfirmed workspace switch blocks further work without retry or guess', async () => {
        const h = harness();
        h.respond(url => { if (url === '/api/workspace') throw new Error('Connection lost after acceptance'); return baseRead(url); });
        await assert.rejects(h.api.activateWorkspace('/next', 'workspace-review'), /server may have changed workspace/);
        await assert.rejects(h.api.work('destination', { path: '/never-written' }), /Reload/);
        h.api.prefs(); flushPreferences(h); await h.api.polling();
        assert.equal(h.node('connection-state').textContent, 'Confirm workspace · reload');
        assert.equal(h.requests.filter(r => r.url === '/api/workspace').length, 1);
        assert.equal(h.requests.filter(r => r.url === '/api/preferences').length, 0);
        assert.equal(posted(h, 'destination').length, 0);
    });
    await check('A stale server workspace binding stops the tab and rejects waiters without replay', async () => {
        const h = harness(); let rejected;
        h.api.waitingTasks.set('prior-task', { reject: error => { rejected = error; } });
        h.respond(() => ({ error: { code: 'WORKSPACE_CHANGED', message: 'A different tab selected another workspace' } }));
        await assert.rejects(h.api.work('destination', { path: '/stale-target' }), /WORKSPACE_CHANGED/);
        assert.equal(h.requests[0].options.headers['X-AP20-Workspace'], 'test-token');
        assert(rejected.message.includes('Review operation history'));
        assert.equal(h.api.waitingTasks.size, 0);
        await assert.rejects(h.api.work('destination', { path: '/stale-target' }), /Reload/);
        assert.equal(posted(h, 'destination').length, 1);
        assert(h.node('notice').textContent.includes('Existing work was not resubmitted'));
    });
    await check('Old polling responses cannot stop a legitimate workspace switch', async () => {
        for (const timing of ['during', 'after']) {
            const h = harness(); let releasePoll, releaseSwitch;
            h.respond(url => {
                if (url === '/api/tasks') return new Promise(resolve => { releasePoll = resolve; });
                if (url === '/api/workspace') return new Promise(resolve => { releaseSwitch = resolve; });
                return baseRead(url);
            });
            h.respondWork(() => ({ id: 'next-workspace-result' }));
            const poll = h.api.polling();
            const switching = h.api.activateWorkspace('/next', 'workspace-review');
            if (timing === 'after') { releaseSwitch({ workspace_generation: 'workspace-next' }); await switching; }
            releasePoll({ error: { code: 'WORKSPACE_CHANGED', message: 'Previous request binding' } }); await poll;
            if (timing === 'during') { releaseSwitch({ workspace_generation: 'workspace-next' }); await switching; }
            await h.api.work('destination', { path: '/new-workspace-destination' });
            assert.equal(posted(h, 'destination').length, 1, timing + ' switch must leave the initiating tab usable');
            assert.equal(h.requests.find(r => r.url === '/api/task').options.headers['X-AP20-Workspace'], 'workspace-next');
        }
    });
    await check('A stale settings response stops a waiting foreground action before submission', async () => {
        const h = harness(); let releasePreference;
        h.respond(url => url === '/api/preferences' ? new Promise(resolve => { releasePreference = resolve; }) : baseRead(url));
        h.api.prefs(); flushPreferences(h);
        const pending = h.api.work('destination', { path: '/never-submitted' });
        const refused = assert.rejects(pending, /Reload/);
        releasePreference({ error: { code: 'WORKSPACE_CHANGED', message: 'Another tab switched workspace' } });
        await refused;
        assert.equal(posted(h, 'destination').length, 0);
        assert.equal(h.node('connection-state').textContent, 'Confirm workspace · reload');
    });
    await check('Duplicate modal submissions call the handler only once', async () => {
        const h = harness(); let calls = 0, release;
        h.api.dialog('Test submission', new Element('p'), 'Submit', () => { calls++; return new Promise(resolve => { release = resolve; }); });
        const submit = h.node('dialog-form').listeners.submit[0];
        const first = submit({ preventDefault() {} }); const second = submit({ preventDefault() {} });
        assert.equal(calls, 1); assert.equal(h.node('dialog-submit').disabled, true);
        release(); await Promise.all([first, second]); assert.equal(h.node('dialog-submit').disabled, false);
    });
    await check('Dialog fallback traps focus, handles Escape and returns focus', async () => {
        const h = harness(), opener = h.node('new-scan'); opener.focus();
        h.node('dialog').showModal = undefined; h.node('dialog').close = undefined;
        for (const id of ['dialog-close', 'dialog-cancel', 'dialog-submit']) { h.node(id).tagName = 'BUTTON'; h.node(id).tabIndex = 0; h.node('dialog').append(h.node(id)); }
        h.node('dialog').append(h.node('dialog-body'));
        h.api.dialog('Fallback', new Element('p'), 'Continue', () => {});
        h.node('dialog-submit').focus();
        h.document.listeners.keydown[0]({ key: 'Tab', shiftKey: false, preventDefault() {} });
        assert.equal(h.document.activeElement, h.node('dialog-close'));
        h.document.listeners.keydown[0]({ key: 'Tab', shiftKey: true, preventDefault() {} });
        assert.equal(h.document.activeElement, h.node('dialog-submit'));
        assert(h.node('dialog').hasAttribute('open')); assert.equal(h.node('dialog-backdrop').hidden, false);
        assert.equal(h.node('app-shell').getAttribute('aria-hidden'), 'true');
        h.document.listeners.keydown[0]({ key: 'Escape', preventDefault() {} });
        assert(!h.node('dialog').hasAttribute('open')); assert.equal(h.node('dialog-backdrop').hidden, true);
        assert.equal(h.document.activeElement, opener);
    });
    await check('An older directory response cannot overwrite a newer selection in the same scan', async () => {
        const h = harness(), pending = {};
        Object.assign(h.api.S, { scan: 'scan-one', node: 1, scans: [{ id: 'scan-one', state: 'COMPLETE', counts: { issues: 0 } }] });
        h.respond(url => {
            const action = readAction(url), args = readArgs(url);
            if (action === 'browse') return new Promise(resolve => { pending[args.node_id] = resolve; });
            return action === 'types' ? { total: 0, rows: [] } : [];
        });
        const older = h.api.tree(); h.api.S.node = 2; const newer = h.api.tree();
        const response = (id, path) => ({ directory: { id, parent: 0, path }, rows: [], total: 0, scan: { id: 'scan-one', backend: 'fixture', counts: { eligible_files: 0, excluded: 0, errors: 0 } } });
        pending[2](response(2, 'newer')); await newer;
        pending[1](response(1, 'older')); await older;
        assert.equal(h.node('tree-path').textContent, 'newer'); assert.equal(h.api.S.node, 2);
    });
    await check('Only a direct durable-ID absence can terminate a waiter without resubmission', async () => {
        const h = harness(); let rejection;
        h.api.waitingTasks.set('lost-task', { resolve() {}, reject: error => { rejection = error; } });
        h.respond(url => url === '/api/tasks' ? [] : { error: { code: 'JOB', message: 'Unknown job' } });
        await h.api.polling(); assert(rejection.message.includes('No operation was resubmitted'));
        assert.equal(h.api.waitingTasks.size, 0); assert.deepEqual(h.requests.map(r => r.url), ['/api/tasks', '/api/task/lost-task']);
    });
    await check('Changed authentication session stops retries and asks for reload', async () => {
        const h = harness(); let rejection;
        h.api.waitingTasks.set('old-task', { resolve() {}, reject: error => { rejection = error; } });
        h.respond(() => ({ error: { code: 'TOKEN', message: 'Session changed' } }));
        await h.api.polling(); assert(rejection.message.includes('session changed'));
        assert(h.node('connection-state').textContent.includes('reload')); assert.equal(h.api.waitingTasks.size, 0);
    });
    await check('Overall package counts stay distinct from active byte progress', async () => {
        const h = harness();
        h.api.renderProgress({ id: 't', action: 'build', state: 'RUNNING', progress: { phase: 'Hash package', unit: 'bytes', done: 200, total: 1000, elapsed_seconds: 10, idle_seconds: 0, overall: { done: 1, total: 3, unit: 'packages' }, package: { id: 'P000002', index: 2, total: 3 } } });
        assert(h.node('task-overall').textContent.includes('1 of 3 packages'));
        assert(h.node('task-package').textContent.includes('2 of 3'));
        assert.equal(h.node('task-progress').value, 200); assert.equal(h.node('task-overall-progress').value, 1);
    });
    await check('Build review explains retained staging separately from a later destination copy', async () => {
        const h = harness(), panel = h.api.reviewSpaces('build', { output: '/staging', estimated_required_bytes: 4096, free_bytes: 8192, capacity_breakdown: { basis: 'Remaining retained packages' } });
        assert(panel.textContent.includes('Staging · retained archive set'));
        assert(panel.textContent.includes('Final destination · separate copy'));
        assert(panel.textContent.includes('not just the largest package'));
    });
    await check('Extended build options are reviewed and submitted unchanged with the approval', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork((action, args) => action === 'preflight_build' ? { approval: 'build-review', packages: ['P000001'], preservation: args.preservation, parity_percent: args.parity_percent, output: args.output } : { state: 'COMPLETE' });
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/staging';
        input(h, 'Preservation profile').value = 'posix-user-xattrs-v1'; input(h, 'PAR2 redundancy (%) · 0 disables').value = '5';
        await submit(h); assert.equal(posted(h, 'build').length, 0);
        assert(h.node('dialog-body').textContent.includes('posix-user-xattrs-v1'));
        await submit(h); const args = posted(h, 'build')[0].args;
        assert.equal(args.approval, 'build-review'); assert.equal(args.parity_percent, 5); assert.equal(args.preservation, 'posix-user-xattrs-v1');
    });
    await check('Continue conversion binds the archive input and discloses its read cost before approval', async () => {
        const h = harness(); h.api.S.plan = plan.id;
        h.respond(url => readAction(url) === 'build_resume' ? { build_id: 'repack', plan_id: plan.id, path: '/new', from_archive: '/old', preservation: 'logical-files-v1', parity_percent: 0 } : baseRead(url));
        h.respondWork((action, args) => action === 'preflight_build' ? { approval: 'converted', output: args.output, conversion_reads: { maximum_simultaneous_inputs: 2, maximum_passes_per_input: 4, distinct_input_packages: 3, input_payload_bytes_upper: '9007199254740993' }, conversion: { path: '/old', parent: { catalogue_sha256: 'b'.repeat(64) }, original_payload_passes: 0 } } : { state: 'COMPLETE' });
        await h.api.resumeBuild({ id: 'repack', plan_id: plan.id, path: '/new' });
        assert.equal(input(h, 'Re-encode from archive (optional)').value, '/old');
        await submit(h); assert.equal(posted(h, 'preflight_build')[0].args.from_archive, '/old');
        assert(h.node('dialog-body').textContent.includes('No original file contents'));
        assert(h.node('dialog-body').textContent.includes('up to 2 open at once'));
        assert(h.node('dialog-body').textContent.includes('up to 4 passes per input'));
        assert(h.node('dialog-body').textContent.includes('9007199254740993 B'));
        assert(h.node('dialog-body').textContent.includes('Splitting a package'));
        assert.equal(posted(h, 'build').length, 0); await submit(h);
        assert.equal(posted(h, 'build')[0].args.from_archive, '/old');
    });
    await check('Decoded temporary space is opt-in and must match review before submission', async () => {
        for (const valid of [true, false]) {
            const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
            h.respondWork((action, args) => action === 'preflight_build' ? { approval: 'scratch', output: args.output,
                conversion_reads: { maximum_simultaneous_inputs: 4, maximum_passes_per_input: 2, distinct_input_packages: 6,
                    input_payload_bytes_upper: 19200, scratch: { path: '/workspace', limit_bytes: valid ? 2097152 : 4194304,
                        bytes: 1572864, inputs: ['P1'], archive_read_bytes_saved: 1024, read_bytes_upper: 1572864 } },
                conversion: { path: '/old', parent: { catalogue_sha256: 'a'.repeat(64) }, original_payload_passes: 0 }
            } : { state: 'COMPLETE' });
            h.api.buildDialog(); input(h, 'Staging output directory').value = '/new';
            const source = input(h, 'Re-encode from archive (optional)'), scratch = input(h, 'Temporary space limit (MiB)');
            assert.equal(scratch.value, '0'); source.value = '/old'; source.listeners.input[0]();
            scratch.value = '2'; source.value = ''; source.listeners.input[0](); assert.equal(scratch.value, '0');
            source.value = '/old'; source.listeners.input[0](); scratch.value = '2';
            await submit(h);
            assert.equal(posted(h, 'preflight_build')[0].args.conversion_scratch, 2097152);
            assert.equal(posted(h, 'build').length, 0);
            if (!valid) {
                assert.match(h.node('dialog-error').textContent, /Temporary space review/);
                continue;
            }
            assert.match(h.node('dialog-body').textContent, /Temporary decoded data/);
            assert.match(h.node('dialog-body').textContent, /uncompressed data during the build/);
            assert.match(h.node('dialog-body').textContent, /released when the last handle closes/);
            await submit(h); assert.equal(posted(h, 'build')[0].args.conversion_scratch, 2097152);
        }
    });
    await check('Build combines two selected input locations and reviews the assigned readers in order', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork((action, args) => action === 'preflight_build' ? { approval: 'multi', output: args.output,
            conversion_reads: { maximum_simultaneous_inputs: 1, maximum_passes_per_input: 2, distinct_input_packages: 3, input_payload_bytes_upper: 19200, input_locations: { dir: 0, media: 0, notes: 1 } },
            conversion: { original_payload_passes: 0, locations: args.from_archive.map((path, i) => ({ path, parent: { catalogue_sha256: String(i).repeat(64) } })) }
        } : { state: 'COMPLETE' });
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/new';
        await clickIn(h, 'dialog-body', 'Add input location');
        input(h, 'Input archive 2').value = '/south';
        await submit(h); assert(h.node('dialog-error').textContent.includes('Choose every input'));
        assert.equal(posted(h, 'preflight_build').length, 0);
        input(h, 'Re-encode from archive (optional)').value = '/north';
        await clickIn(h, 'dialog-body', 'Add input location');
        await clickIn(h, 'dialog-body', 'Remove input 3');
        await submit(h);
        const text = h.node('dialog-body').textContent;
        assert(text.includes('Input 1 · 2 selected packages')); assert(text.includes('Input 2 · 1 selected package'));
        assert(text.includes('/south')); assert(text.includes('1'.repeat(64)));
        assert.equal(posted(h, 'build').length, 0); await submit(h);
        assert.deepEqual(Array.from(posted(h, 'build')[0].args.from_archive), ['/north', '/south']);
    });
    await check('Continue conversion restores each path and refuses omitted location evidence', async () => {
        const h = harness(); h.api.S.plan = plan.id;
        h.respond(url => readAction(url) === 'build_resume' ? { build_id: 'repack', plan_id: plan.id, path: '/new', from_archive: ['/north', '/south'], preservation: 'logical-files-v1', parity_percent: 0 } : baseRead(url));
        h.respondWork(() => ({ approval: 'broken', conversion: { original_payload_passes: 0, locations: [{path: '/north', parent: { catalogue_sha256: 'a'.repeat(64) }}] } }));
        await h.api.resumeBuild({ id: 'repack', plan_id: plan.id, path: '/new' });
        assert.equal(input(h, 'Re-encode from archive (optional)').value, '/north');
        assert.equal(input(h, 'Input archive 2').value, '/south');
        await submit(h); assert(h.node('dialog-error').textContent.includes('Missing archive input'));
        assert.equal(posted(h, 'build').length, 0);
    });
    await check('Missing read budget blocks archive conversion before approval', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork(() => ({ approval: 'no-cost', conversion: { path: '/old', parent: { catalogue_sha256: 'b'.repeat(64) }, original_payload_passes: 0 } }));
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/next';
        input(h, 'Re-encode from archive (optional)').value = '/verified';
        await submit(h); assert(h.node('dialog-error').textContent.includes('Missing archive read budget'));
        assert.equal(posted(h, 'build').length, 0);
    });
    await check('Re-encoding refuses an incomplete conversion review', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork(() => ({ approval: 'missing-parent' }));
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/next';
        input(h, 'Re-encode from archive (optional)').value = '/verified';
        await submit(h); assert(h.node('dialog-error').textContent.includes('Missing archive input'));
        assert.equal(posted(h, 'build').length, 0);
    });
    await check('A refused stale build approval retains input, identifies changed components and never replays work', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        let reviews = 0, builds = 0;
        h.respondWork((action, args) => {
            if (action === 'preflight_build') { reviews++; return { approval: 'review-' + reviews, output: args.output, packages: ['P000001'], approval_components: { staging_location: reviews === 1 ? 'old' : 'new', storage_binding: 'prior', policy: 'same' } }; }
            if (action === 'build' && ++builds === 1) { const error = new Error('Write target or operation changed; review and approve again'); error.code = 'APPROVAL'; error.detail = { current_approval_components: { staging_location: 'new', storage_binding: 'changed', policy: 'same' }, current_pool_issues: ['Native tool timed out'] }; throw error; }
            return { state: 'COMPLETE' };
        });
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/staging';
        await submit(h); assert.equal(posted(h, 'preflight_build').length, 1); assert.equal(posted(h, 'build').length, 0);
        await submit(h); assert.equal(posted(h, 'build').length, 1); assert.equal(posted(h, 'build')[0].args.approval, 'review-1');
        assert.equal(input(h, 'Staging output directory').value, '/staging');
        const message = h.node('dialog-error').textContent;
        assert(message.includes('staging folder') && message.includes('staging volume'));
        assert(message.includes('storage pool') && !message.includes('policy'));
        assert(h.node('notice').textContent.includes('Nothing was resubmitted'));
        await submit(h); assert.equal(posted(h, 'preflight_build').length, 2); assert.equal(posted(h, 'build').length, 1);
        await submit(h); assert.equal(posted(h, 'build').length, 2); assert.equal(posted(h, 'build')[1].args.approval, 'review-2');
    });
    await check('Invalid parity percentage cannot begin preflight or silently downgrade', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead); h.api.buildDialog();
        input(h, 'Staging output directory').value = '/staging'; input(h, 'PAR2 redundancy (%) · 0 disables').value = '2.5';
        await submit(h); assert(h.node('dialog-error').textContent.includes('whole percentage')); assert.equal(h.requests.length, 0);
    });
    await check('Managed snapshot scans bind the explicit ID and force filesystem acquisition', async () => {
        const h = harness(); h.respond(url => {
            if (readAction(url) === 'browse') return { scan: { id: 'scan-frozen', state: 'COMPLETE', backend: 'filesystem', counts: { eligible_files: 0, excluded: 0, errors: 0 } }, directory: { id: 1, parent: null, path: '' }, rows: [], total: 0 };
            if (readAction(url) === 'types') return { rows: [], total: 0 };
            return baseRead(url);
        });
        h.respondWork(() => ({ snapshot_id: 'scan-frozen', backend: 'filesystem', counts: { errors: 0, excluded: 0 } }));
        h.api.newScan({ id: 'fsnap-one', path: '/frozen/root' });
        assert(input(h, 'Acquisition').disabled); assert(input(h, 'Source directory').disabled);
        await submit(h); assert.equal(posted(h,'scan').length,0); assert.equal(h.node('dialog-title').textContent,'Review scan'); await submit(h); const args = posted(h, 'scan')[0].args; assert.equal(args.approval, 'fixture-scan-approval');
        assert.equal(args.filesystem_snapshot_id, 'fsnap-one'); assert.equal(args.backend, 'filesystem'); assert.equal(args.root, undefined);
        assert(h.node('notice').textContent.includes('Scan complete'));
    });
    await check('Snapshot listing is paginated and does not claim live availability', async () => {
        const h = harness(); h.respond(url => { const args = readArgs(url); assert.equal(readAction(url), 'filesystem_snapshots'); assert.equal(args.offset, 100); return { rows: [{ id: 'fsnap-one', path: '/frozen/root', state: 'REMOVED', created_at: 'today' }], total: 101, availability_checked: false }; });
        await h.api.snapshotList(100); assert(h.node('snapshot-list').textContent.includes('does not check present availability'));
        const buttons = descendants(h.node('snapshot-list'), 'BUTTON'); assert(buttons.find(b => b.textContent === 'Scan snapshot…').disabled); assert(buttons.find(b => b.textContent === 'Remove snapshot…').disabled);
        assert(h.node('snapshot-pages').textContent.includes('101–101 of 101'));
    });
    await check('Unsupported native snapshot preflight stops before creation with a visible failure', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => { const e = new Error('Linux Btrfs is required'); e.code = 'SNAPSHOT_UNSUPPORTED'; throw e; });
        h.node('snapshot-create').onclick(); input(h, 'Btrfs source subvolume').value = '/source'; input(h, 'New snapshot container').value = '/snapshot';
        await submit(h); assert(h.node('dialog-error').textContent.includes('SNAPSHOT_UNSUPPORTED')); assert.equal(input(h, 'Btrfs source subvolume').value, '/source'); assert.equal(posted(h, 'snapshot_create').length, 0);
    });
    await check('Owned snapshot removal has a separate review and never starts from listing alone', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => action === 'preflight_snapshot_remove' ? { approval: 'remove-review', id: args.snapshot_id, path: '/frozen/root', already_removed: false } : { state: 'REMOVED' });
        await h.api.reviewAndRun('snapshot_remove', { snapshot_id: 'fsnap-one' });
        assert(h.node('dialog-body').textContent.includes('Future builds')); assert.equal(posted(h, 'snapshot_remove').length, 0);
        await submit(h); assert.equal(posted(h, 'snapshot_remove')[0].args.approval, 'remove-review');
    });
    await check('Plan review export keeps bounded page and media context explicit', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.node('report-bundle').value = '/build'; h.node('report-preservation').value = 'posix-user-xattrs-v1'; h.node('review-media').checked = true;
        h.node('media-count').value = '2'; h.node('media-capacity').value = '100'; h.node('media-reserve').value = '5';
        h.respondWork((action, args) => {
            assert.equal(args.offset, 100); assert.equal(args.limit, 100); assert.equal(args.bundle, '/build'); assert.equal(args.preservation, 'posix-user-xattrs-v1'); assert.equal(args.media.length, 2);
            if (action === 'preflight_export_review') return { ...args, approval: 'review-export' };
            if (action === 'export_review') return { path: '/report.html', packages_omitted: 200, sha256: 'a'.repeat(64) };
            return { plan, packages: [fullPackage], total: 201, packages_omitted: 200, sources: [], source_count: 1, staging: {}, staging_scope: 'Shown rows only', media: [{ id: 'Medium 1', used: 1024, package_count: 201, packages: ['P000101'], packages_omitted: 200, selection_complete: false }], basis: 'Not an execution approval' };
        });
        await h.api.planReport('plan_review', 100); assert(h.node('plan-report').textContent.includes('partial selection')); assert(h.node('plan-report').textContent.includes('200 omitted'));
        await h.node('export-review').onclick(); input(h, 'New plan review filename').value = '/report.html'; await submit(h); assert.equal(posted(h, 'export_review').length, 0); await submit(h);
        assert.equal(posted(h, 'export_review')[0].args.format, 'html'); assert(h.node('notice').textContent.includes('SHA-256'));
    });
    await check('Duplicate report states missing hash coverage and preserves literal member names', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork((action, args) => { assert.equal(action, 'duplicates'); assert.equal(args.member_limit, 10); return { coverage: { files: 10, hashed_files: 2, missing_hashes: 8, complete: false }, total: 1, redundant_logical_bytes: 12, basis: 'Recorded hashes only', interpretation: 'Membership unchanged', groups: [{ sha256: 'a'.repeat(64), copies: 2, size: 12, members: [{ package_id: 'P000001', path: '<script>alert(1)</script>' }], members_omitted: 1 }] }; });
        await h.api.planReport('duplicates'); assert(h.node('plan-report').textContent.includes('8 lack hashes')); assert(h.node('plan-report').textContent.includes('1 further members omitted'));
        assert(h.node('plan-report').textContent.includes('<script>')); assert.equal(descendants(h.node('plan-report'), 'SCRIPT').length, 0);
    });
    await check('Calibrated forecasts keep uncertainty and conservative capacity limits visible', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork(() => ({ history_samples: 3, history_truncated: true, sample_match: 'Exact codec and profile', rows: [{ package_id: 'P000001', basis: 'CALIBRATED', forecast_encoded_bytes: 100, conservative_tar_bytes: 200, sample_count: 3, extended_metadata_allowance_bytes: 131072, extended_metadata_allowance_basis: 'Fixed profile bound; no source reads' }], total: 1, uncertainty: 'Ranges are not confidence intervals', allocation_policy: 'Never allocate using forecast savings' }));
        await h.api.planReport('estimates'); const text = h.node('plan-report').textContent;
        assert(text.includes('Forecast from measured history')); assert(text.includes('history window truncated')); assert(text.includes('Never allocate')); assert(text.includes('not confidence intervals')); assert(text.includes('Extra PAX allowance')); assert(text.includes('Fixed profile bound; no source reads'));
    });
    await check('Verified results retain both error directions and the original evidence basis', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork(() => ({ history_samples: 1, rows: [123, -234].map((difference, i) => ({
            package_id: 'P' + i, basis: 'CALIBRATED', exact_observation: true, forecast_encoded_bytes: 500, estimated_artifact_bytes: 1000, sample_count: 1,
            forecast_check: { basis: 'SAMPLED', projected_bytes: 500 - difference, actual_bytes: 500, actual_minus_projected_bytes: difference }
        })), total: 2 }));
        await h.api.planReport('estimates'); const text = h.node('plan-report').textContent;
        assert(text.includes('Forecast accuracy')); assert(text.includes('SAMPLED')); assert(text.includes('+123')); assert(text.includes('−234'));
    });
    await check('A late report cannot overwrite a new plan selection', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead); let release;
        h.respondWork(() => new Promise(resolve => { release = resolve; })); const pending = h.api.planReport('estimates');
        await new Promise(resolve => setImmediate(resolve)); h.api.selectPlan('other-plan'); release({ total: 0 }); await pending;
        assert.equal(h.node('plan-report').textContent, ''); assert.equal(h.api.S.report, null);
    });
    await check('Destination media identity and explicit health device are passed to shared actions', async () => {
        const h = harness(); h.respond(baseRead);
        h.respondWork(action => action === 'preflight_destination' ? { approval: 'register-approved', path: '/disk', write_targets: [{ path: '/disk', role: 'destination', scope: 'subtree', read_only: false }] } : action === 'destination' ? { id: 'dest-one' } : { device: '/dev/sg4', tool: 'sg_logs', status: 'OBSERVED', health_passed: null, capability: { status: 'AVAILABLE' }, warnings: ['TapeAlert was not read'] });
        h.api.destDialog(); input(h, 'Destination directory').value = '/disk'; input(h, 'Cartridge barcode or disk ID (optional)').value = 'TAPE001'; await submit(h); assert.equal(posted(h, 'destination').length, 0); await submit(h);
        assert.equal(posted(h, 'destination')[0].args.media_id, 'TAPE001');
        h.node('drive-health').onclick(); input(h, 'Device path', 'health-panel').value = '/dev/sg4'; input(h, 'Health query tool', 'health-panel').value = 'sg_logs'; await clickIn(h, 'health-panel', 'Read device health');
        const args = posted(h, 'drive_health')[0].args; assert.equal(args.device, '/dev/sg4'); assert.equal(args.tool, 'sg_logs'); assert.equal(args.device_type, undefined);
        assert(h.node('health-result').textContent.includes('No overall device health verdict')); assert(h.node('health-result').textContent.includes('TapeAlert was not read'));
    });
    await check('Calibration of an existing set is explicit and reports reused evidence', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => ({ recorded: 1, already_recorded: 2, ignored_metadata_or_empty: 1, basis: 'Measured artifact lengths' }));
        h.api.calibrateDialog('/existing'); assert.equal(posted(h, 'calibrate').length, 0); await clickIn(h, 'calibration-panel', 'Verify and calibrate');
        assert.equal(posted(h, 'calibrate')[0].args.bundle, '/existing'); assert(h.node('calibration-result').textContent.includes('2 already recorded'));
    });
    await check('A failed check immediately withdraws the copy shortcut and keeps the original error', async () => {
        const h = harness(), replica = { id: 'r', path: '/copy/r', destination_id: 'A', readback_recorded: true };
        h.api.S.replicas = [replica]; h.api.renderReplicas();
        assert(h.node('replica-rows').textContent.includes('Copy from here…'));
        h.respond(url => readAction(url) === 'replicas' ? [{ ...replica, last_check: { outcome: 'REVIEW', state: 'FAILED' } }] : baseRead(url));
        h.respondWork((action, args) => {
            if (action === 'replica_verify') throw new Error('Disk disconnected');
            return { ...args, approval: 'review', packages: ['P000001'] };
        });
        h.api.replicaVerifyDialog(replica);
        await submit(h); await submit(h);
        assert(!h.node('replica-rows').textContent.includes('Copy from here…'));
        assert(h.node('replica-rows').textContent.includes('Latest check needs review'));
        assert(h.node('notice').textContent.includes('Disk disconnected'));
    });
    await check('Replica after-remount verification records operator context separately from the copy', async () => {
        const h = harness(); h.respond(url => readAction(url) === 'replica_history' ? { replica_id: 'replica-one', rows: [{ created: 'today', state: 'COMPLETE', arguments: { kind: 'after_remount', note: 'Reloaded by operator' } }], total: 1 } : baseRead(url));
        h.respondWork((action, args) => action === 'preflight_replica_verify' ? { ...args, approval: 'replica-review', media_id: 'TAPE001', packages: ['P000001'] } : { kind: args.kind, verification: { state: 'CONTENTS_VERIFIED', packages: 1, members: 1, logical_bytes: 12, parity_state: 'NOT_PRESENT' } });
        h.api.replicaVerifyDialog({ id: 'replica-one', path: '/disk/replica-one' }); input(h, 'Verification context').value = 'after_remount'; input(h, 'Verification note (optional)').value = 'Reloaded by operator';
        await submit(h); assert.equal(posted(h, 'replica_verify').length, 0); assert(h.node('dialog-body').textContent.includes('operator declarations'));
        await submit(h); const args = posted(h, 'replica_verify')[0].args;
        assert.equal(args.approval, 'replica-review'); assert.equal(args.kind, 'after_remount'); assert.equal(args.note, 'Reloaded by operator');
        assert(h.node('replica-history-panel').textContent.includes('Reloaded by operator')); assert(h.node('replica-history-panel').textContent.includes('does not establish physical tape qualification'));
    });
    await check('LTFS lifecycle actions remain separate reviewed operations and never automatically advance', async () => {
        const h = harness(), replica = { id: 'replica-ltfs', destination_id: 'dest-ltfs', path: '/ltfs/AP20-archives/replica-ltfs' };
        h.api.S.destinations = [{ id: 'dest-ltfs', kind: 'ltfs', path: '/ltfs' }]; h.respond(url => readAction(url) === 'destinations' ? [{ id: 'dest-ltfs', kind: 'ltfs', path: '/ltfs' }] : baseRead(url));
        const observed = { volume_uuid: 'native-volume', index_generation: 7, mount_path: '/ltfs', mount_instance: { mount_id: '21' } };
        h.respondWork((action, args) => action === 'preflight_replica_finalize' ? { ...args, observed, approval: 'index-current' } : action === 'replica_finalize' ? { state: 'REPLICA_INDEX_FINALIZED', replica_id: replica.id, path: replica.path, observed, physical_tape_qualified: false } : { state: 'REPLICA_DETACHED_OBSERVED', replica_id: replica.id, physical_reload_observed: false });
        h.api.replicaLifecycleDialog(replica); assert(h.node('dialog-body').textContent.includes('Unmount using the installed LTFS or vendor procedure')); assert.equal(h.requests.length, 0);
        await descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Review index finalization…').listeners.click[0]();
        assert.equal(h.node('dialog-title').textContent, 'Review LTFS index finalization'); assert(h.node('dialog-body').textContent.includes('native-volume')); assert.equal(posted(h, 'replica_finalize').length, 0);
        await submit(h); assert.equal(posted(h, 'replica_finalize')[0].args.approval, 'index-current'); assert.equal(posted(h, 'replica_finalize')[0].args.adapter, 'ltfs-sync-xattr-v1'); assert(h.node('dialog-body').textContent.includes('LTFS index finalization recorded')); assert.equal(posted(h, 'replica_detached').length, 0); assert.equal(posted(h, 'replica_verify').length, 0);
        await descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Record detached mount').listeners.click[0]();
        assert.deepEqual(posted(h, 'replica_detached')[0].args, { replica_id: replica.id }); assert(h.node('dialog-body').textContent.includes('Physical cartridge movement has not been observed')); assert.equal(posted(h, 'replica_verify').length, 0);
        await descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Verify after remount…').listeners.click[0](); assert.equal(input(h, 'Verification context').value, 'after_remount'); assert.equal(posted(h, 'preflight_replica_verify').length, 0);
    });
    await check('Mounted readback stays distinct from observed post-remount evidence and failed lifecycle events', async () => {
        const h = harness(); const mounted = h.api.durabilityEvidence({ durability: { level: 'MOUNTED_READBACK', reason: 'No mount transition' } });
        assert(mounted.textContent.includes('Mounted readback only')); assert(mounted.textContent.includes('No mount transition')); assert(!mounted.textContent.includes('Post-remount readback recorded'));
        const pending = h.api.durabilityEvidence({ durability: { post_remount_candidate: true } }, true); assert(pending.textContent.includes('must still read back every selected package'));
        const completed = h.api.durabilityEvidence({ durability: { level: 'POST_REMOUNT_READBACK' } }); assert(completed.textContent.includes('Post-remount readback recorded'));
        h.respond(() => ({ total: 2, rows: [{ kind: 'replica_finalize', state: 'FAILED', error: { message: 'Read-only LTFS mount' }, arguments: {} }, { kind: 'replica_detached', state: 'COMPLETE', result: { state: 'REPLICA_DETACHED_OBSERVED' }, arguments: {} }] }));
        await h.api.replicaHistory('replica-ltfs'); assert(h.node('replica-history-panel').textContent.includes('Index finalization')); assert(h.node('replica-history-panel').textContent.includes('Read-only LTFS mount')); assert(h.node('replica-history-panel').textContent.includes('Previous mount absence observed'));
    });
    await check('A large saved report stays visible without implying a successful check', async () => {
        const h = harness();
        h.respond(() => ({ total: 1, rows: [{ kind: 'replica_verify', state: 'FAILED', details_omitted: true, arguments: null, result: null }] }));
        await h.api.replicaHistory('replica');
        const history = h.node('replica-history-panel').textContent;
        assert(history.includes('FAILED') && history.includes('Report retained in workspace'));
        assert(history.includes('Free memory and reopen History'));
    });
    await check('A second copy carries the checked source through review and never defaults to itself', async () => {
        const h = harness(), source = { id: 'first', destination_id: 'A', readback_recorded: true, path: '/slot/first', state: 'COPY_READBACK' };
        h.api.S.destinations = ['A', 'B'].map(id => ({ id, label: id, path: '/disk-' + id, kind: 'disk', enabled: true }));
        h.api.S.replicas = [
            source, { ...source, id: 'suspect', last_check: { outcome: 'DEGRADED' } },
            { ...source, id: 'older', last_check: null, check_outcome: 'DEGRADED' }
        ];
        h.api.renderReplicas();
        const copies = descendants(h.node('replica-rows'), 'BUTTON').filter(item => item.textContent === 'Copy from here…');
        assert.equal(copies.length, 1);
        await copies[0].listeners.click[0]();
        assert.equal(input(h, 'Destination').value, 'B');
        assert.equal(input(h, 'Archive-set directory').value, source.path);
        assert.equal(h.requests.length, 0);
        input(h, 'Archive-set directory').value = '/remounted/first';
        h.respond(baseRead);
        let first = true;
        h.respondWork((action, args) => {
            if (first) { first = false; throw new Error('Shelf offline'); }
            return { ...args, operation: 'copy', source_replica: { replica_id: source.id, media_id: 'A' },
                archive_set: args.bundle, target: '/disk-B/second', approval: 'second-copy', packages: ['P000001'], estimated_additional_bytes: 900 };
        });
        await submit(h);
        assert(h.node('notice').textContent.includes('Shelf offline') && !h.node('notice-bar').hidden);
        await submit(h);
        assert(h.node('notice-bar').hidden);
        const summary = h.node('dialog-body').children[0].textContent;
        for (const value of ['Source copy · A', '/remounted/first', '/disk-B/second', '1 package', '900 B']) assert(summary.includes(value), value);
        assert.deepEqual(posted(h, 'preflight_copy')[0].args, { bundle: '/remounted/first', destination: 'B', source_replica_id: 'first' });
        assert.equal(posted(h, 'copy').length, 0);
        assert(h.node('dialog-body').textContent.includes('Source copy · A'));
        await submit(h);
        assert.deepEqual(posted(h, 'copy')[0].args, { ...posted(h, 'preflight_copy')[0].args, approval: 'second-copy' });
    });
    await check('An unchecked placement cannot borrow a verified sibling’s readback or lifecycle actions', async () => {
        const h = harness();
        const record = { destination_id: 'tape', state: 'COPY_READBACK', detail: { verification: { logical_bytes: 1048576 } } };
        h.api.S.destinations = [{ id: 'tape', kind: 'ltfs' }];
        h.api.S.replicas = [
            { ...record, id: 'read', path: '/set/first', readback_recorded: true },
            { ...record, id: 'written', path: '/set/second', readback_recorded: false },
            { ...record, id: 'unknown', path: '/set/third' }
        ];
        h.api.renderReplicas();
        const [verified, ...pending] = h.node('replica-rows').children;
        assert(verified.textContent.includes('Verify copy…'));
        for (const row of pending) {
            assert(row.textContent.includes('Readback unconfirmed')); assert(row.textContent.includes('Keep staging'));
            assert.deepEqual(descendants(row, 'BUTTON').map(item => item.textContent), ['History', 'Recover']);
        }
    });
    await check('Opening Copy never scrolls or takes focus back after a delayed refresh', async () => {
        for (const [button, title] of [['stage-copy', 'stage-title'], ['guide-check-copies', 'stored-copies-title']]) {
            const h = harness(), replica = {id:'existing', path:'/disk/set', state:'COMPLETE'};
            h.api.S.replicas = [replica]; h.api.view('archive'); h.api.renderReplicas();
            let release, scrolls = 0;
            h.node(title).scrollIntoView = () => { scrolls++; };
            h.respond(url => readAction(url) === 'replicas' ? new Promise(resolve => { release = resolve; }) : baseRead(url));
            const opening = h.node(button).onclick();
            await Promise.resolve();
            const next = h.node('copy-connected');
            const initial = h.document.activeElement;
            next.focus();
            const before = scrolls;
            release([replica]); await opening;
            assert.equal(h.document.activeElement === next, true);
            assert.equal(initial === h.node(title), true);
            assert.equal(before, 1);
            assert.equal(scrolls, before);
        }
    });
    await check('Stage, Copy and Library read the panels the operator opens', async () => {
        const h = harness();
        h.api.S.plan = plan.id;
        h.respond(call => {
            if (readAction(call) === 'archive_overview') return { label: 'Chosen plan' };
            return baseRead(call);
        });
        for (const route of ['archive', 'copy', 'library']) {
            h.api.view(route);
            const before = h.requests.length;
            await h.api.archiveView();
            const calls = h.requests.slice(before).map(readAction);
            assert.deepEqual(calls, ['builds', 'replicas', ...(
                route === 'archive' ? ['archive_overview'] : route === 'library' ? ['catalogues'] : []
            )]);
        }
        h.api.view('archive');
        const panel = h.node('staging-pools');
        panel.open = true;
        await panel.listeners.toggle[0]();
        assert.equal(readAction(h.requests.at(-1)), 'staging_pools');
        panel.open = false;
        const count = h.requests.length;
        await panel.listeners.toggle[0]();
        assert.equal(count, h.requests.length);
    });
    await check('Overlapping Stage and Copy refreshes reserve space for job status and read only current panels', async () => {
        const h = harness();
        let release;
        const slow = new Promise(resolve => { release = resolve; });
        h.respond(url => slow.then(() => baseRead(url)));
        for (const id of ['staging-pools', 'archive-fleet', 'archive-catalogues', 'archive-history']) h.node(id).open = true;
        h.api.view('archive');
        const staging = h.api.archiveView();
        h.api.view('copy');
        const refreshes = [staging, h.api.archiveView(), h.api.archiveView()];
        const status = h.api.read('status');
        release();
        const results = await Promise.all([...refreshes, status]);
        assert.equal(results[3].version, 'test');
        assert(onlyReads(h.requests));
        assert(!h.requests.some(call => readAction(call) === 'staging_pools'));
        for (const panel of ['history', 'batches', 'catalogues']) {
            assert.equal(h.requests.filter(call => readAction(call) === panel).length, 1, panel);
        }
    });
    await check('Paging while the archive list is loading supersedes the pending batch panel', async () => {
        const h = harness();
        let release;
        h.respond(url => readAction(url) === 'builds' ? new Promise(resolve => { release = resolve; }) : baseRead(url));
        h.api.view('copy');
        h.node('archive-fleet').open = true;
        const opening = h.api.archiveView();
        await h.api.loadBatches(100);
        release([]); await opening;
        const pages = h.requests.filter(call => readAction(call) === 'batches');
        assert.deepEqual(pages.map(call => readArgs(call).offset), [100]);
    });
    await check('Late plan coverage cannot restore the previous archive history', async () => {
        const h = harness();
        h.api.S.plan = 'plan-one';
        h.api.view('archive');
        h.node('archive-history').open = true;
        let started, release, revision = 0;
        const waiting = new Promise(resolve => { started = resolve; });
        h.respond(url => {
            if (readAction(url) === 'history') return [{ kind: 'build', state: 'revision-' + (++revision) }];
            if (readAction(url) === 'archive_overview' && revision === 1) {
                return new Promise(resolve => { release = resolve; started(); });
            }
            return baseRead(url);
        });
        const opening = h.api.archiveView();
        await waiting;
        await h.api.archiveView();
        release({ label: 'Old coverage' }); await opening;
        assert(h.node('history-list').textContent.includes('revision-2'));
        assert(!h.node('archive-context-facts').textContent.includes('Old coverage'));
    });
    await check('Archive refresh preserves an unchanged replica control through a pending click', async () => {
        const h = harness(), replica = { id: 'disk-copy', readback_recorded: true, destination_id: 'disk', path: '/disk/set', state: 'COMPLETE', created: 'today' }; let release;
        h.api.S.destinations = [{ id: 'disk', kind: 'disk' }]; h.api.S.replicas = [replica]; h.api.renderReplicas();
        const rows = h.node('replica-rows'), row = rows.children[0], verify = descendants(row, 'BUTTON').find(item => item.textContent === 'Verify copy…');
        verify.focus();
        h.respond(url => readAction(url) === 'replicas' ? new Promise(resolve => { release = resolve; }) : baseRead(url));
        const refreshing = h.api.archiveView(); release([{ ...replica }]); await refreshing;
        assert(rows.children[0] === row, 'An unchanged read must not detach the row between pointer down and pointer up');
        assert(rows.contains(verify)); assert(h.document.activeElement === verify);
        await verify.listeners.click[0](); assert.equal(h.node('dialog-title').textContent, 'Verify recorded copy'); assert.equal(input(h, 'Current replica directory').value, replica.path);
        assert.equal(h.requests.filter(item => item.url === '/api/task').length, 0);
    });
    await check('Replica controls refresh changed records and adapter bindings and discard removed rows', async () => {
        const h = harness(), replica = { id: 'disk-copy', readback_recorded: true, destination_id: 'disk', path: '/disk/set', state: 'COMPLETE', created: 'today' };
        h.api.S.destinations = [{ id: 'disk', kind: 'disk' }]; h.api.S.replicas = [replica]; h.api.renderReplicas();
        const rows = h.node('replica-rows'), original = rows.children[0];
        h.api.S.replicas = [{ ...replica, path: '/reconnected/set', state: 'VERIFIED' }]; h.api.renderReplicas();
        assert(rows.children[0] !== original); assert(!rows.contains(original)); assert(rows.textContent.includes('VERIFIED'));
        await descendants(rows, 'BUTTON').find(item => item.textContent === 'Verify copy…').listeners.click[0](); assert.equal(input(h, 'Current replica directory').value, '/reconnected/set'); h.api.closeDialog();
        const diskRow = rows.children[0]; h.api.S.destinations = [{ id: 'disk', kind: 'ltfs' }]; h.api.renderReplicas();
        assert(rows.children[0] !== diskRow); assert(descendants(rows, 'BUTTON').some(item => item.textContent === 'LTFS lifecycle…'));
        const mountedRow = rows.children[0], current = h.api.S.replicas; h.api.S.replicas = []; h.api.renderReplicas();
        assert.equal(descendants(rows, 'BUTTON').length, 0); assert(rows.textContent.includes('No stored copies'));
        h.api.S.replicas = current; h.api.renderReplicas(); assert(rows.children[0] !== mountedRow, 'Removed rows must leave the displayed-row cache');
    });
    await check('Replica controls cannot carry an unchanged record across a confirmed workspace transition', async () => {
        const h = harness(), replica = { id: 'same-copy-id', readback_recorded: true, path: '/disk/set', state: 'COMPLETE' };
        h.api.S.replicas = [replica]; h.api.renderReplicas(); const original = h.node('replica-rows').children[0];
        h.respond(url => url === '/api/workspace' ? { workspace_generation: 'workspace-next' } : baseRead(url));
        await h.api.activateWorkspace('/next', 'workspace-review'); assert.equal(h.node('replica-rows').children.length, 0);
        h.api.S.replicas = [{ ...replica }]; h.api.renderReplicas(); assert(h.node('replica-rows').children[0] !== original);
    });
    await check('A late archive response cannot restore old replica controls after a newer read or workspace switch', async () => {
        for (const switchWorkspace of [false, true]) {
            const h = harness(), old = { id: 'same-copy-id', readback_recorded: true, path: '/old/set', state: 'COMPLETE' }, current = { ...old, path: '/current/set' }; let release, reads = 0;
            h.api.S.replicas = [old]; h.api.renderReplicas();
            h.respond(url => url === '/api/workspace' ? { workspace_generation: 'workspace-next' } : readAction(url) === 'replicas' ? ++reads === 1 ? new Promise(resolve => { release = resolve; }) : [{ ...current }] : baseRead(url));
            const stale = h.api.archiveView();
            if (switchWorkspace) await h.api.activateWorkspace('/next', 'workspace-review');
            await h.api.archiveView(); const row = h.node('replica-rows').children[0];
            release([{ ...old }]); await stale;
            assert.equal(h.api.S.replicas[0].path, current.path); assert(h.node('replica-rows').children[0] === row);
            await descendants(row, 'BUTTON').find(item => item.textContent === 'Verify copy…').listeners.click[0](); assert.equal(input(h, 'Current replica directory').value, current.path);
        }
    });
    await check('LTFS lifecycle controls are absent for ordinary disk replicas and refuse an unchanged mount', async () => {
        const h = harness(), disk = { id: 'disk-copy', readback_recorded: true, destination_id: 'disk', path: '/disk/set' }, tape = { id: 'ltfs-copy', readback_recorded: true, destination_id: 'ltfs', path: '/ltfs/set' };
        h.api.S.destinations = [{ id: 'disk', kind: 'disk' }, { id: 'ltfs', kind: 'ltfs' }]; h.api.S.replicas = [disk, tape]; h.api.renderReplicas();
        assert.equal(descendants(h.node('replica-rows'), 'BUTTON').filter(item => item.textContent === 'LTFS lifecycle…').length, 1); assert.throws(() => h.api.replicaLifecycleDialog(disk), /mounted LTFS adapter/);
        h.respond(baseRead); h.respondWork(() => { const error = new Error('The finalized mount is still present'); error.code = 'LTFS_STILL_MOUNTED'; throw error; }); h.api.replicaLifecycleDialog(tape);
        await descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Record detached mount').listeners.click[0](); assert(h.node('notice').textContent.includes('LTFS_STILL_MOUNTED')); assert.equal(posted(h, 'replica_detached').length, 1); assert.equal(posted(h, 'replica_verify').length, 0);
    });
    await check('Recovery filters are submitted exactly and changing a filter invalidates selection from old search', async () => {
        const h = harness(); h.node('recover-source').value = '/archive'; h.node('recover-query').value = 'Projects'; h.node('recover-match').value = 'subtree'; h.node('recover-kind').value = 'file'; h.node('recover-min').value = '0'; h.node('recover-max').value = '42'; h.node('recover-packages').value = 'P000001, P000001';
        h.respond(() => ({ total: 1, rows: [{ path: 'Projects/file', kind: 'file', package_id: 'P000001', size: 12 }], package_ids: ['P000001'], metadata_completeness: 'complete' }));
        await h.api.findRecovery(); const args = posted(h, 'recovery_find')[0].args;
        assert.equal(args.mode, 'subtree'); assert.equal(args.kind, 'file'); assert.equal(args.min_bytes, 0); assert.equal(args.max_bytes, 42); assert.deepEqual(args.package_ids, ['P000001']);
        h.node('recover-max').value = '100'; await h.node('use-recovery-matches').onclick(); assert(h.node('notice').textContent.includes('Run the search again')); assert.equal(h.api.S.recoveryPackages, null);
        h.node('recover-min').value = '9007199254740992'; assert.throws(() => h.api.recoverySearchArgs(), /exact integer/);
    });
    await check('Recovery distinguishes partial sets and defers large result records until opened', async () => {
        const h = harness(), result = h.node('recovery-result');
        h.api.showRecovery({state:'RESTORED_VERIFIED',scope:'PARTIAL_PLAN',archive_set_scope:'PARTIAL_PLAN',members:1,packages:1,logical_bytes:1});
        assert.equal(h.node('notice').textContent,'Selection restored and verified');
        assert(result.textContent.includes('only part of the plan'));
        assert(result.textContent.includes('1 package · 1 entry'));
        const evidence = descendants(result, 'DETAILS')[0];
        assert(!evidence.textContent.includes('RESTORED_VERIFIED'));
        evidence.open = true; evidence.listeners.toggle[0]();
        assert(evidence.textContent.includes('RESTORED_VERIFIED'));
        evidence.open = false; evidence.listeners.toggle[0]();
        assert(!evidence.textContent.includes('RESTORED_VERIFIED'));
        h.api.showRecovery({state:'CONTENTS_VERIFIED',scope:'COMPLETE_PLAN',members:3,packages:2,logical_bytes:20});
        assert.equal(h.node('notice').textContent,'Full plan verified');
        assert(!result.textContent.includes('only part of the plan'));
    });
    await check('Changing the restore destination during preflight keeps the previous success and approval out of view', async () => {
        const h = harness(); h.respond(baseRead);
        h.node('recover-source').value = '/archive'; h.node('recover-output').value = '/first';
        h.api.showRecovery({state:'RESTORED_VERIFIED',members:1,packages:1,logical_bytes:12});
        h.respondWork((action, args) => {
            assert.equal(action, 'preflight_restore');
            h.node('recover-output').value = '/second';
            return { ...args, approval: 'previous' };
        });
        await h.node('restore-set').onclick();
        assert(h.node('recovery-result').hidden);
        assert(h.node('notice').textContent.includes('Restore choices changed'));
        assert(!h.node('dialog').open);
        assert.equal(posted(h, 'restore').length, 0);
    });
    await check('Search results populate exact restore paths and review binds the partial selection', async () => {
        const h = harness(); h.respond(baseRead);
        h.node('recover-source').value = '/archive'; h.node('recover-query').value = 'report'; h.node('recover-output').value = '/new';
        h.respondWork((action, args) => {
            if (action === 'recovery_find') return { rows: [{ path: 'disk/ report ', size: 12, kind: 'file', package_id: 'p' }], package_ids: ['p'], total: 1 };
            if (action === 'preflight_restore') return { ...args, approval: 'partial' };
            return { state: 'RESTORED_VERIFIED', packages: 1, members: 1, logical_bytes: 12, output: '/new' };
        });
        await h.api.findRecovery();
        const add = descendants(h.node('recovery-matches'), 'BUTTON')[0];
        await add.listeners.click[0](); await add.listeners.click[0]();
        assert.equal(h.node('restore-members').value, 'disk/ report ');
        assert(h.node('restore-paths').open);
        assert.equal(h.node('restore-path-summary').textContent, 'Restore only 1 path');
        h.node('restore-members').value += '\n\ndisk/subtree';
        h.node('restore-members').dispatchEvent(new Event('input'));
        assert.equal(h.node('restore-path-summary').textContent, 'Restore only 2 paths');
        await h.node('restore-set').onclick();
        assert(h.node('dialog-body').textContent.includes('Partial restore'));
        assert(h.node('dialog-body').textContent.includes('disk/ report '));
        await submit(h);
        assert.deepEqual(Array.from(posted(h, 'restore')[0].args.member_paths), ['disk/ report ', 'disk/subtree']);
    });
    await check('Restoration requires explicit xattr-loss approval and displays degraded parity honestly', async () => {
        const h = harness(); h.respond(baseRead); h.node('recover-source').value = '/archive'; h.node('recover-output').value = '/restore'; h.node('restore-discard-xattrs').checked = true;
        h.respondWork((action, args) => action === 'preflight_restore' ? { ...args, approval: 'restore-review' } : { state: 'RESTORED_VERIFIED', packages: 1, members: 1, logical_bytes: 12, output: '/restore', metadata_loss: true, parity_state: 'DEGRADED', publication_state: 'COMMITTED' });
        h.node('restore-discard-xattrs').dispatchEvent(new Event('change'));
        assert(!h.node('restore-options').open);
        assert(h.node('restore-option-summary').textContent.includes('Discard user attributes'));
        await h.node('restore-set').onclick(); assert(h.node('dialog-body').textContent.includes('accepts metadata loss')); await submit(h);
        assert.equal(posted(h, 'restore')[0].args.discard_xattrs, true); assert(h.node('recovery-result').textContent.includes('Metadata loss accepted')); assert(h.node('recovery-result').textContent.includes('PAR2 protection is degraded'));
        assert(h.node('notice').textContent.includes('degraded PAR2 protection')); assert.equal(h.node('notice').className, 'error');
    });
    await check('Filter-only recovery is usable and shows matched versus extracted totals', async () => {
        const h = harness(); h.node('recover-source').value = '/archive'; h.node('recover-query').value = ''; h.node('recover-kind').value = 'file';
        h.respond(() => ({ total: 1, rows: [{ path: 'ns/file', kind: 'file', size: 12, package_id: 'P000001' }], package_ids: ['P000001', 'P000002'], metadata_completeness: 'complete', selection_summary: { matched_members: 1, matched_logical_bytes: 12, whole_package_members: 4, whole_package_logical_bytes: 1000, additional_members: 3, required_tools: ['zstd'], missing_tools: ['zstd'] } }));
        await h.api.findRecovery(); assert.equal(posted(h, 'recovery_find')[0].args.query, '');
        assert(h.node('recovery-search-summary').textContent.includes('Whole-package extraction: 4 members')); assert(h.node('recovery-search-summary').textContent.includes('3 additional members')); assert(h.node('recovery-search-summary').textContent.includes('Missing decoder tools: zstd'));
        await h.node('use-recovery-matches').onclick(); assert(h.node('recovery-selection').textContent.includes('Whole-package extraction: 4 members'));
        h.node('recover-match').value = 'subtree'; assert.throws(() => h.api.recoverySearchArgs(), /explicit archive path/);
        h.node('recover-match').value = 'substring'; h.node('recover-kind').value = ''; assert.throws(() => h.api.recoverySearchArgs(), /choose a member-kind/);
    });
    await check('Replica completion and history retain degraded PAR2 warnings', async () => {
        const h = harness(), verification = { state: 'CONTENTS_VERIFIED', packages: 1, members: 1, logical_bytes: 12, parity_state: 'DEGRADED' };
        h.respond(url => readAction(url) === 'replica_history' ? { replica_id: 'replica-one', rows: [{ created: 'today', state: 'COMPLETE', arguments: { kind: 'readback' }, result: { verification } }], total: 1 } : baseRead(url));
        h.respondWork((action, args) => action === 'preflight_replica_verify' ? { ...args, approval: 'replica-review', packages: ['P000001'] } : { kind: args.kind, verification });
        h.api.replicaVerifyDialog({ id: 'replica-one', path: '/replica' }); await submit(h); await submit(h);
        assert(h.node('notice').textContent.includes('PAR2 protection is degraded')); assert.equal(h.node('notice').className, 'error');
        assert(h.node('replica-history-panel').textContent.includes('Degraded PAR2 protection')); assert(h.node('replica-history-panel').textContent.includes('repair sidecars still need attention'));
    });
    await check('Storage inspection describes unknown capability without granting write permission', async () => {
        const h = harness(); h.api.destDialog(); input(h, 'Destination directory').value = '/new/output';
        h.respond(url => { assert.equal(readAction(url), 'storage_inspect'); assert.equal(readArgs(url).role, 'destination'); return { requested_path: '/new/output', existing_ancestor: '/new', observation_scope: 'nearest_existing_ancestor', filesystem: { name: 'unknown', basis: 'unavailable' }, read_only: null, free_bytes: 4096, max_file_bytes: null, warnings: [{ code: 'UNKNOWN_FS', message: 'No filesystem-specific claim.' }], support_boundary: 'No publication test was performed.' }; });
        await descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Inspect storage').listeners.click[0]();
        const text = h.node('dialog-body').textContent;
        assert(text.includes('Unknown · no limit has been established')); assert(text.includes('nearest existing ancestor')); assert(text.includes('No publication test was performed')); assert.equal(input(h, 'Maximum file size · GB (optional)').value, ''); assert.equal(posted(h, 'destination').length, 0);
    });
    await check('Changing a storage path discards a delayed inspection for the previous disk', async () => {
        const h = harness(); h.api.newScan(); const path = input(h, 'Source directory'); path.value = '/old'; let release;
        h.respond(() => new Promise(resolve => { release = resolve; }));
        const pending = descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Inspect storage').listeners.click[0]();
        await new Promise(resolve => setImmediate(resolve)); path.value = '/new'; path.listeners.input.forEach(listener => listener());
        release({ requested_path: '/old', filesystem: { name: 'vfat' }, read_only: false, max_file_bytes: 4294967295 }); await pending;
        assert(!h.node('dialog-body').textContent.includes('vfat')); assert(!h.node('dialog-body').textContent.includes('/old')); assert.equal(posted(h, 'scan').length, 0);
    });
    await check('Observed timestamp loss is distinct from accepted xattr loss after verified contents', async () => {
        const h = harness(); h.api.showRecovery({ state: 'RESTORED_VERIFIED', packages: 1, members: 1, logical_bytes: 10, metadata_loss: true, xattrs_discarded: false, metadata_application: { state: 'DEGRADED', timestamps_checked: 1, timestamp_mismatches: 1, modes_checked: 0, mode_mismatches: 0, examples: [{ path: '<unsafe>.txt', field: 'mtime_ns', expected: 1001, observed: 1000 }], examples_omitted: 2 } });
        assert(h.node('recovery-result').textContent.includes('could not reproduce every recorded timestamp')); assert(!h.node('recovery-result').textContent.includes('Metadata loss accepted:')); assert(h.node('recovery-result').textContent.includes('<unsafe>.txt')); assert(h.node('recovery-result').textContent.includes('2 further metadata differences')); assert(h.node('notice').textContent.includes('metadata loss')); assert.equal(h.node('notice').className, 'error');
    });
    await check('Per-source builds freeze more than ten thousand packages without paging or choosing offline sources', async () => {
        const h = harness(); h.api.S.plan = plan.id;
        h.respond(url => readAction(url) === 'packages' ? { plan, sources: [{ snapshot_id: 'scan-one', label: 'Disk A', root: '/disk-a' }, { snapshot_id: 'scan-offline', label: 'Disk B', root: '/unplugged-b' }], packages: [fullPackage], total: 15001 } : baseRead(url));
        h.respondSelection(args => selectionReceipt(args.plan_id, args.criteria, { matched_count: 15000, package_count: 15001 }));
        h.respondWork((action, args) => ({ approval: 'source-review', selection: args.selection, output: args.output, packages_count: 15001, packages_omitted: true }));
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/staging'; const scope = input(h, 'Build scope'); scope.value = 'sources'; await scope.listeners.change[0]();
        assert.equal(input(h, 'Build source scan-one').checked, false); assert.equal(input(h, 'Build source scan-offline').checked, false);
        input(h, 'Build source scan-one').checked = true; await submit(h);
        const args = posted(h, 'preflight_build')[0].args; assert.equal(args.selection.package_count, 15001); assert.deepEqual(args.selection.criteria, { snapshot_ids: ['scan-one'] }); assert(!Object.hasOwn(args, 'packages')); assert.equal(posted(h, 'build').length, 0);
        assert.equal(h.requests.filter(r => readAction(r) === 'packages').length, 1); assert(h.node('dialog-body').textContent.includes('15,001 packages')); assert(h.node('dialog-body').textContent.includes('Selection SHA-256'));
        await submit(h); assert.deepEqual(posted(h, 'build')[0].args.selection, args.selection);
    });
    await check('Malformed, empty or mismatched frozen receipts never become build requests', async () => {
        for (const change of [{ package_count: 0 }, { plan_id: 'another-plan' }, { criteria: {} }, { selection_digest: 'not-a-digest' }]) {
            const h = harness(); h.respond(baseRead); h.respondSelection(args => selectionReceipt(args.plan_id, args.criteria, change));
            await assert.rejects(h.api.sourcePackageSelection(plan.id, ['scan-one'], () => true), /complete frozen selection/);
            assert.equal(posted(h, 'preflight_build').length, 0);
        }
    });
    await check('A changed source choice while freezing is pending stops before build preflight', async () => {
        const h = harness(); h.api.S.plan = plan.id; let release;
        h.respond(url => readAction(url) === 'packages' ? { plan, packages: [], total: 1, sources: [{ snapshot_id: 'scan-one', label: 'A', root: '/a' }] } : baseRead(url));
        h.respondSelection(args => new Promise(resolve => { release = () => resolve(selectionReceipt(args.plan_id, args.criteria)); }));
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/stage'; const scope = input(h, 'Build scope'); scope.value = 'sources'; await scope.listeners.change[0](); input(h, 'Build source scan-one').checked = true;
        const pending = submit(h); await new Promise(resolve => setImmediate(resolve)); input(h, 'Build source scan-one').checked = false; release(); await pending;
        assert(h.node('dialog-error').textContent.includes('selection review changed')); assert.equal(posted(h, 'preflight_build').length, 0);
    });
    await check('Whole-plan scope freezes an explicit empty criterion object instead of a huge ID list', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(baseRead); h.respondSelection(args => selectionReceipt(args.plan_id, args.criteria, { package_count: 1000001, matched_count: 1000001 }));
        h.respondWork((action, args) => ({ selection: args.selection, approval: 'whole-plan', output: args.output }));
        h.api.buildDialog(); input(h, 'Staging output directory').value = '/stage'; await submit(h);
        const args = posted(h, 'preflight_build')[0].args; assert.deepEqual(args.selection.criteria, {}); assert.equal(args.selection.package_count, 1000001); assert(!Object.hasOwn(args, 'packages'));
        assert(h.requests.every(row => readAction(row) !== 'packages')); assert(JSON.stringify(args).length < 1000);
    });
    await check('Empty explicit package scope cannot silently become an all-source build', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.api.buildDialog(); input(h, 'Staging output directory').value = '/stage'; input(h, 'Build scope').value = 'packages';
        await submit(h); assert(h.node('dialog-error').textContent.includes('at least one package ID')); assert.equal(h.requests.length, 0);
    });
    await check('Continue build restores checked path and metadata options without starting work', async () => {
        const h = harness(); h.api.S.plan = plan.id;
        h.respond(url => readAction(url) === 'build_resume' ? { build_id: 'build-one', plan_id: plan.id, path: '/staging/old', preservation: 'posix-user-xattrs-v1', parity_percent: 7, completed_package_ids: ['P000001'], state: 'PARTIAL_PLAN' } : baseRead(url));
        await h.api.resumeBuild({ id: 'build-one', plan_id: plan.id, path: '/staging/old' });
        assert.equal(input(h, 'Staging output directory').value, '/staging/old'); assert.equal(input(h, 'Preservation profile').value, 'posix-user-xattrs-v1'); assert.equal(input(h, 'PAR2 redundancy (%) · 0 disables').value, '7');
        assert(h.node('dialog-body').textContent.includes('not reverified their payload bytes')); assert.equal(posted(h, 'build').length, 0); assert.equal(posted(h, 'preflight_build').length, 0);
    });
    await check('Continue build rejects changed identity instead of guessing default settings', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.respond(() => ({ build_id: 'different', plan_id: plan.id, path: '/staging/old', preservation: 'logical-files-v1', parity_percent: 0 }));
        await assert.rejects(h.api.resumeBuild({ id: 'build-one', plan_id: plan.id, path: '/staging/old' }), /checked settings/); assert.equal(posted(h, 'build').length, 0);
    });
    await check('Reconnect staging reviews the explicitly chosen build and path before an approved update', async () => {
        const h = harness(), build = { id: 'build-one', plan_id: plan.id, path: '/staging/old', state: 'PARTIAL_PLAN' }; h.api.S.builds = [build]; h.respond(baseRead);
        h.respondWork((action, args) => action === 'preflight_rebind_build' ? { operation: 'rebind_build', build_id: args.build_id, plan_id: plan.id, old_path: build.path, path: args.path, package_count: 2, encoded_bytes_to_verify: 4096, completed_package_ids: ['P000001', 'P000002'], approval: 'reconnect-review' } : { state: 'STAGING_REBOUND', build_id: args.build_id, path: args.path, packages_verified: 2 });
        h.api.renderBuilds(); const reconnect = descendants(h.node('build-rows'), 'BUTTON').find(item => item.textContent === 'Reconnect staging…'); assert(reconnect); await reconnect.listeners.click[0]();
        const path = input(h, 'Current staging archive-set directory'); assert.equal(path.value, '/staging/old'); assert.equal(h.requests.length, 0);
        path.value = '/reconnected/archive-set'; await submit(h);
        assert.equal(posted(h, 'rebind_build').length, 0); assert.equal(h.node('dialog-title').textContent, 'Review staging reconnection');
        const review = h.node('dialog-body').textContent; assert(review.includes('/staging/old')); assert(review.includes('/reconnected/archive-set')); assert(review.includes('checks identity and metadata only')); assert(review.includes('2 committed packages'));
        path.value = '/unreviewed/path'; await submit(h);
        assert.equal(posted(h, 'rebind_build').length, 0);
        assert(h.node('dialog-error').textContent.includes('changed'));
        h.node('dialog-edit').onclick();
        assert.equal(input(h, 'Current staging archive-set directory').value, '/unreviewed/path');
        path.value = '/reconnected/archive-set'; await submit(h);
        assert.equal(posted(h, 'rebind_build').length, 0);
        await submit(h);
        assert.deepEqual(posted(h, 'rebind_build')[0].args, { build_id: build.id, path: '/reconnected/archive-set', approval: 'reconnect-review' });
        assert.equal(posted(h, 'build').length, 0); assert.equal(posted(h, 'preflight_build').length, 0); assert(h.node('notice').textContent.includes('2 packages read back'));
    });
    await check('Read-only reviews focus their top control instead of jumping to final confirmation', async () => {
        const h = harness(); h.api.dialog('Review staging reconnection', new Element('section'), 'Confirm staging reconnection', () => {});
        assert.equal(h.document.activeElement, h.node('dialog-close'));
        assert.notEqual(h.document.activeElement, h.node('dialog-submit'));
    });
    await check('Reconnect review discloses a missing catalogue anchor and the fixed identity of a pending retry', async () => {
        const h = harness(); h.respond(baseRead);
        h.respondWork(() => ({ operation: 'rebind_build', build_id: 'build-one', plan_id: plan.id, old_path: '/staging/old', path: '/staging/current', package_count: 2, encoded_bytes_to_verify: 4096, catalogue_anchor_state: 'WORKSPACE_DIGEST_NOT_RECORDED', pending_rebind: { id: 'rebind-one' }, approval: 'reconnect-review' }));
        h.api.rebindBuildDialog({ id: 'build-one', plan_id: plan.id, path: '/staging/old' }); input(h, 'Current staging archive-set directory').value = '/staging/current'; await submit(h);
        const review = h.node('dialog-body').textContent;
        assert(review.includes('no recorded catalogue digest proving this is the latest generation')); assert(review.includes('Full readback validates the selected sealed set')); assert(review.includes('partial or interrupted state remains explicit'));
        assert(review.includes('Retry requires the same observed target identity')); assert(review.includes('another remount changes that identity, reconnection is refused'));
        assert.equal(posted(h, 'rebind_build').length, 0); assert.equal(posted(h, 'build').length, 0);
    });
    await check('Empty reconnect path and failed ownership review cannot update or start a build', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => { throw new Error('The directory belongs to a different build.'); });
        h.api.rebindBuildDialog({ id: 'build-one', plan_id: plan.id, path: '/staging/old' }); input(h, 'Current staging archive-set directory').value = ' ';
        await submit(h); assert.equal(h.requests.length, 0); assert(h.node('dialog-error').textContent.includes('Enter the current'));
        input(h, 'Current staging archive-set directory').value = '/different/build'; await submit(h);
        assert.equal(posted(h, 'preflight_rebind_build').length, 1); assert.equal(posted(h, 'rebind_build').length, 0); assert.equal(posted(h, 'build').length, 0); assert(h.node('dialog-error').textContent.includes('different build'));
    });
    await check('Changed pending reconnect offers a separate current recovery review without replay', async () => {
        const h = harness(), build = { id: 'build-one', plan_id: plan.id, path: '/old/set' }; h.respond(baseRead);
        h.respondWork((action, args) => {
            if (action === 'preflight_rebind_build') { const error = new Error('Pending attachment changed'); error.code = 'BUILD_REBIND_CHANGED'; throw error; }
            if (action === 'preflight_rebase_rebind') return { ...args, operation: 'rebase_rebind', plan_id: plan.id, old_path: '/old/set', path: '/new/set', package_count: 2, encoded_bytes_to_verify: 2048, pending_rebind: { id: 'old-transaction' }, recovery_effect: 'Retain the previous journal and owned candidate, then complete the reviewed reconnect.', superseded_binding: { path: '/earlier/set' }, candidate_sha256: 'a'.repeat(64), approval: 'fresh-recovery' };
            return { state: 'STAGING_REBOUND', packages_verified: 2, superseded_transaction: { path: '/workspace/evidence' } };
        });
        h.api.rebindBuildDialog(build); input(h, 'Current staging archive-set directory').value = '/new/set'; await submit(h);
        assert.equal(h.node('dialog-title').textContent, 'Reconnect staging'); assert.equal(input(h, 'Current staging archive-set directory').value, '/new/set'); assert(h.node('dialog-body').textContent.includes('Staging reconnection needs review')); assert.equal(posted(h, 'preflight_rebase_rebind').length, 0); assert.equal(posted(h, 'rebind_build').length, 0);
        await descendants(h.node('dialog-body'), 'BUTTON').find(item => item.textContent === 'Review pending reconnection recovery…').listeners.click[0]();
        assert.equal(input(h, 'Current staging archive-set directory').value, '/new/set'); await submit(h);
        assert.equal(h.node('dialog-title').textContent, 'Review interrupted staging reconnect recovery'); assert(h.node('dialog-body').textContent.includes('previous journal')); assert(h.node('dialog-body').textContent.includes('/earlier/set')); assert.equal(posted(h, 'rebase_rebind').length, 0);
        await submit(h); assert.deepEqual(posted(h, 'rebase_rebind')[0].args, { build_id: 'build-one', path: '/new/set', approval: 'fresh-recovery' }); assert.equal(posted(h, 'preflight_rebind_build').length, 1); assert.equal(posted(h, 'rebind_build').length, 0);
    });
    await check('An unrecognized reconnect recovery journal refuses without changing staging', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => { const error = new Error('Unrecognized owned journal'); error.code = 'BUILD_REBIND_JOURNAL'; throw error; });
        h.api.rebindBuildDialog({ id: 'build-one', plan_id: plan.id, path: '/set' }, { recovery: true }); await submit(h);
        assert.equal(posted(h, 'preflight_rebase_rebind').length, 1); assert.equal(posted(h, 'rebase_rebind').length, 0); assert.equal(posted(h, 'rebind_build').length, 0); assert(h.node('dialog-error').textContent.includes('Unrecognized owned journal'));
    });
    await check('Measured media handoff retains all metadata IDs and the original plan through copy review', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.api.S.destinations = [{ id: 'dest-one', label: 'Tape A', kind: 'ltfs', path: '/tape', enabled: true }];
        h.node('media-count').value = '1'; h.node('media-capacity').value = '6000'; h.node('media-reserve').value = '5';
        h.respond(baseRead); h.respondWork((action, args) => action === 'freeze_allocation' ? { media: [allocatedGroup({ id: 'Medium 1', capacity: 6000000000000, reserve: 300000000000, used: 12000, packages: ['P000001', 'P000101'] }, '/sealed/build', 'Medium 1')], unallocated: [], measurement: { basis: 'measured', bundle: '/sealed/build' } } : { approval: 'copy-review', ...args });
        await h.node('fit-media').onclick(); const copy = descendants(h.node('allocation-results'), 'BUTTON').find(item => item.textContent === 'Copy this medium…'); assert(copy); await copy.listeners.click[0]();
        assert(input(h, 'Archive-set directory').disabled); assert(input(h, 'Frozen package selection').disabled);
        input(h, 'Archive-set directory').value = '/tampered'; input(h, 'Frozen package selection').value = ''; await submit(h);
        const args = posted(h, 'preflight_copy')[0].args; assert.equal(args.bundle, '/sealed/build'); assert.equal(args.selection.package_count, 2); assert.equal(args.selection.criteria.selection_id, 'selection-/sealed/build'); assert(!Object.hasOwn(args, 'packages')); assert.equal(args.expected_plan_id, plan.id); assert.equal(posted(h, 'copy').length, 0);
        await submit(h); assert.deepEqual(posted(h, 'copy')[0].args.selection, args.selection); assert.equal(posted(h, 'copy')[0].args.expected_plan_id, plan.id);
    });
    await check('Registering the first destination preserves a pending exact medium selection', async () => {
        const h = harness(); h.api.S.plan = plan.id; const dest = { id: 'dest-one', label: 'A', kind: 'disk', path: '/copy', enabled: true };
        h.respond(url => readAction(url) === 'destinations' ? [dest] : baseRead(url)); h.respondWork((action, args) => action === 'destination' ? dest : { approval: 'review', ...args });
        h.api.copyDialog('/sealed', { plan_id: plan.id, medium: 'Medium 2', packages: ['P000002', 'P000003'] });
        assert.equal(h.node('dialog-title').textContent, 'Register destination'); input(h, 'Destination directory').value = '/copy'; await submit(h); assert.equal(posted(h, 'destination').length, 0); await submit(h);
        assert.equal(h.node('dialog-title').textContent, 'Copy verified artifacts'); assert.equal(input(h, 'Package IDs (optional)').value, 'P000002, P000003'); await submit(h); assert.deepEqual(posted(h, 'preflight_copy')[0].args.packages, ['P000002', 'P000003']);
    });
    await check('Collection media allocation preserves each staged root and its exact copy selection', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.api.S.destinations = [{ id: 'dest-one', label: 'Tape A', kind: 'ltfs', path: '/tape', enabled: true }];
        h.node('media-count').value = '1'; h.node('media-capacity').value = '6000'; h.node('media-reserve').value = '5'; h.node('media-all-staged').checked = true;
        h.node('report-bundle').value = '/ignored'; h.node('report-preservation').value = 'posix-user-xattrs-v1';
        const groups = [{ bundle: '/staging-one/set', plan_id: plan.id, packages: ['P000001', 'P000101'], required_bytes: 12000 }, { bundle: '/staging-two/set', plan_id: plan.id, packages: ['P000002', 'P000102'], required_bytes: 14000 }].map(group => allocatedGroup(group, group.bundle, 'Medium 1'));
        h.respond(baseRead); h.respondWork((action, args) => {
            if (action === 'freeze_allocation') {
                assert.equal(args.collection, true);
                assert.equal(args.bundle, undefined); assert.equal(args.preservation, undefined);
                return { source_roots: groups.map(group => group.bundle), media: [{ ...args.media[0], used: 26000, packages: groups.flatMap(group => group.packages), copy_groups: groups }], unallocated: [], unbuilt_or_unavailable: ['P000003'], unavailable_roots: ['/offline'], basis: 'Available artifact lengths and separate recovery kits' };
            }
            return { approval: 'group-review', ...args };
        });
        await h.node('fit-media').onclick(); const copies = descendants(h.node('allocation-results'), 'BUTTON');
        assert.equal(copies.length, 2); assert.equal(posted(h, 'allocate').length, 0);
        assert(h.node('allocation-results').textContent.includes('Not built or unavailable now: P000003')); assert(h.node('allocation-results').textContent.includes('Historical offline measurements are not credited'));
        await copies[1].listeners.click[0](); assert(input(h, 'Archive-set directory').disabled); assert.equal(input(h, 'Archive-set directory').value, '/staging-two/set'); await submit(h);
        const args = posted(h, 'preflight_copy')[0].args; assert.equal(args.bundle, '/staging-two/set'); assert.deepEqual(args.selection, groups[1].selection); assert(!Object.hasOwn(args, 'packages')); assert.equal(args.expected_plan_id, plan.id); assert.equal(posted(h, 'copy').length, 0);
    });
    await check('One review uses every measured destination without broadening a subset or skipping missing media', async () => {
        const h = harness();
        const media = ['A', 'B'].map(id => {
            const group = allocatedGroup({bundle: '/stage/' + id, packages:['P000001'], required_bytes:5134}, '/stage/' + id, id);
            return {id, destination_id:'dest-' + id, copy_groups:[group]};
        });
        const copies = media.map(m => ({
            destination:m.destination_id, bundle:'/stage/' + m.id, selection:m.copy_groups[0].selection,
            expected_attachment:'attachment-' + m.id, expected_archive:'archive-' + m.id
        }));
        const result = {media, batch_copies:copies, unallocated:[], unbuilt_or_unavailable:[]};
        const draft = value => JSON.parse(JSON.stringify(h.api.connectedCopies(value, plan.id)));
        assert.deepEqual(draft(result), copies);
        assert.deepEqual(draft({...result, batch_copies:undefined}), []);
        assert.deepEqual(draft({...result, batch_copies:copies.slice(1)}), []);
        assert.deepEqual(draft({...result, batch_copies:copies.concat(copies)}), []);
        assert.deepEqual(draft({...result, unallocated_count:1}), []);
        assert.deepEqual(draft({...result, unbuilt_or_unavailable:['P000003']}), []);
        media[1].destination_id = '';
        assert.deepEqual(draft(result), []);
        media[1].destination_id = 'dest-B';
        media[1].copy_groups[0].allocation_binding.source_bundle = '/wrong-source';
        assert.deepEqual(draft(result), []);
        assert.equal(posted(h, 'batch_copy').length, 0);
    });
    await check('Changing all-staged selection invalidates earlier per-group copy handoffs', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.node('media-count').value = '1'; h.node('media-capacity').value = '100'; h.node('media-reserve').value = '0'; h.node('media-all-staged').checked = true;
        h.respond(baseRead); h.respondWork((action, args) => ({ source_roots: ['/set'], media: [{ ...args.media[0], used: 10000, packages: ['P000001'], copy_groups: [allocatedGroup({ bundle: '/set', plan_id: plan.id, packages: ['P000001'], required_bytes: 10000 }, '/set', args.media[0].id)] }], unallocated: [], basis: 'Measured' }));
        await h.node('fit-media').onclick(); const old = descendants(h.node('allocation-results'), 'BUTTON')[0]; assert(old);
        h.node('media-all-staged').checked = false; h.node('media-all-staged').listeners.change.forEach(listener => listener()); await old.listeners.click[0]();
        assert(h.node('notice').textContent.includes('allocation changed')); assert.equal(posted(h, 'preflight_copy').length, 0);
    });
    await check('Estimated media does not offer an executable copy handoff and changed settings invalidate measured handoffs', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.node('media-count').value = '1'; h.node('media-capacity').value = '100'; h.node('media-reserve').value = '0';
        let basis = 'mixed'; h.respond(baseRead); h.respondWork(() => ({ media: [allocatedGroup({ id: 'M', capacity: 100000000000, reserve: 0, used: 1024, packages: ['P000001'] }, '/build', 'M', basis)], unallocated: [], measurement: { basis, bundle: '/build' } }));
        await h.node('fit-media').onclick(); assert(!descendants(h.node('allocation-results'), 'BUTTON').some(item => item.textContent === 'Copy this medium…'));
        basis = 'measured'; await h.node('fit-media').onclick(); const old = descendants(h.node('allocation-results'), 'BUTTON').find(item => item.textContent === 'Copy this medium…'); assert(old);
        h.node('media-capacity').value = '200'; h.node('media-capacity').listeners.input.forEach(listener => listener()); assert.equal(h.node('allocation-results').textContent, ''); await old.listeners.click[0]();
        assert(h.node('notice').textContent.includes('allocation changed')); assert.equal(posted(h, 'preflight_copy').length, 0);
    });
    await check('Large arbitrary media groups submit the complete compact receipt, never the displayed preview', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.api.S.destinations = [{ id: 'dest-one', label: 'Copy', kind: 'disk', path: '/copy', enabled: true }];
        h.node('media-count').value = '1'; h.node('media-capacity').value = '100'; h.node('media-reserve').value = '0';
        const group = allocatedGroup({ id: 'Large', capacity: 100000000000, reserve: 0, used: 12000, packages: ['P000001', 'P000002'] }, '/large-set', 'Large', 'measured', 12002);
        h.respond(baseRead); h.respondWork((action, args) => action === 'freeze_allocation' ? { media: [group], unallocated: [], measurement: { basis: 'measured', bundle: '/large-set' } } : { approval: 'large-copy', ...args });
        await h.node('fit-media').onclick(); assert(h.node('allocation-results').textContent.includes('12,002 packages')); assert(h.node('allocation-results').textContent.includes('12000 further IDs retained'));
        await descendants(h.node('allocation-results'), 'BUTTON').find(item => item.textContent === 'Copy this medium…').listeners.click[0](); await submit(h);
        const args = posted(h, 'preflight_copy')[0].args; assert.deepEqual(args.selection, group.selection); assert(!Object.hasOwn(args, 'packages')); assert(JSON.stringify(args).length < 1100);
        assert(h.requests.every(row => readAction(row) !== 'packages')); await submit(h); assert.deepEqual(posted(h, 'copy')[0].args.selection, group.selection);
    });
    await check('A mismatched allocation source or selection binding cannot become a copy handoff', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.node('media-count').value = '1'; h.node('media-capacity').value = '100'; h.node('media-reserve').value = '0';
        const group = allocatedGroup({ id: 'M', capacity: 100000000000, reserve: 0, used: 1024, packages: ['P000001'] }, '/source', 'M');
        group.allocation_binding.selection_digest = 'e'.repeat(64); h.respond(baseRead); h.respondWork(() => ({ media: [group], unallocated: [], measurement: { basis: 'measured', bundle: '/source' } }));
        await h.node('fit-media').onclick(); assert.equal(descendants(h.node('allocation-results'), 'BUTTON').length, 0); assert.equal(posted(h, 'preflight_copy').length, 0);
        assert.throws(() => h.api.copyDialog('/different', { plan_id: plan.id, medium: 'M', selection: group.selection, allocation_binding: group.allocation_binding }), /complete supported package selection/);
    });
    await check('Settings drafts do not write until Save and Cancel restores saved values', async () => {
        const h = harness(), record = workspaceSettings();
        h.respond(url => readAction(url) === 'settings' ? record : readAction(url) === 'settings_schema' ? settingsSchemaFixture : baseRead(url));
        await h.api.openSettings(); changeSetting(h, 'defaults.scan.backend', 'everything');
        assert.equal(posted(h, 'settings_update').length, 0); assert.equal(h.node('settings-save').disabled, false);
        h.node('settings-cancel').onclick(); assert.equal(settingInput(h, 'defaults.scan.backend').value, 'filesystem');
        assert.equal(h.node('settings-save').disabled, true); assert.equal(posted(h, 'settings_update').length, 0);
        assert(h.node('settings-workspace').textContent.includes('/workspace')); assert(h.node('settings-workspace').textContent.includes('revision 0'));
    });
    await check('Reopening clean Settings adopts a newer observed revision while a dirty draft stays intact', async () => {
        const h = harness(); let record = workspaceSettings();
        h.respond(url => readAction(url) === 'settings' ? record : readAction(url) === 'settings_schema' ? settingsSchemaFixture : baseRead(url));
        await h.api.openSettings();
        record = workspaceSettings({ 'defaults.scan.timeout': 42, 'interface.appearance': 'dark' }); record.revision = 5; h.api.S.status.operational_settings = record;
        const before = h.requests.length; await h.api.openSettings();
        assert(h.requests.length > before); assert.equal(Number(settingInput(h, 'defaults.scan.timeout').value), 42); assert.equal(settingInput(h, 'interface.appearance').value, 'dark'); assert(h.node('settings-state').textContent.includes('Saved revision 5'));
        changeSetting(h, 'defaults.scan.timeout', '99'); record = workspaceSettings({ 'defaults.scan.timeout': 50 }); record.revision = 6; h.api.S.status.operational_settings = record;
        const editing = h.requests.length; await h.api.openSettings();
        assert.equal(h.requests.length, editing); assert.equal(settingInput(h, 'defaults.scan.timeout').value, '99'); assert(h.node('settings-state').textContent.includes('Your draft is retained')); assert.equal(posted(h, 'settings_update').length, 0);
    });
    await check('Byte settings preserve every digit during review and save', async () => {
        const h = harness(), key = 'resources.workspace_reserve', value = '8000000000000000000001';
        const schema = { fields: [{ key, default: 0, label: 'Free space', kind: 'integer', unit: 'bytes', group: 'Resources', description: 'Keep free' }] };
        let record = workspaceSettings({ [key]: '9007199254740993' });
        h.respond(url => readAction(url) === 'settings' ? record : readAction(url) === 'settings_schema' ? schema : baseRead(url));
        h.respondWork((action, args) => { assert.equal(action, 'settings_update'); assert.equal(args.changes[key], value);
            record = workspaceSettings(args.changes); record.revision = 1; return record; });
        await h.api.openSettings(); assert.equal(settingInput(h, key).value, '9007199254740993');
        changeSetting(h, key, value); await h.api.saveSettings(); await submit(h);
        assert.equal(posted(h, 'settings_update')[0].args.changes[key], value);
        assert.equal(settingInput(h, key).value, value);
    });
    await check('Settings Save sends one typed batch and reviewed revision through the shared operation', async () => {
        const h = harness(); let record = workspaceSettings();
        h.respond(url => readAction(url) === 'settings' ? record : readAction(url) === 'settings_schema' ? settingsSchemaFixture : readAction(url) === 'status' ? { workspace: '/workspace', version: 'test', operational_settings: record } : baseRead(url));
        h.respondWork((action, args) => { assert.equal(action, 'settings_update'); record = { ...record, revision: 1, values: { ...record.values, ...args.changes } }; return record; });
        await h.api.openSettings(); changeSetting(h, 'defaults.scan.hash_files', true); changeSetting(h, 'defaults.scan.timeout', 45); changeSetting(h, 'interface.appearance', 'dark');
        await h.node('settings-form').listeners.submit[0]({ preventDefault() {} });
        assert.equal(posted(h,'settings_update').length,0);
        assert.equal(h.node('dialog-title').textContent, 'Review workspace settings');
        assert.equal(h.node('dialog-operation-details').hidden, false);
        h.api.closeDialog();
        assert.equal(settingInput(h,'defaults.scan.timeout').value, '45');
        assert.equal(posted(h,'settings_update').length,0);
        await h.api.saveSettings(); await submit(h);
        assert.equal(posted(h,'settings_update')[0].args.approval, 'fixture-settings_update-approval');
        const writes = posted(h, 'settings_update'); assert.equal(writes.length, 1); assert.equal(writes[0].args.expected_revision, 0);
        assert.deepEqual(writes[0].args.changes, { 'defaults.scan.hash_files': true, 'defaults.scan.timeout': 45, 'interface.appearance': 'dark' });
        assert.equal(h.api.S.appearance, 'dark'); assert.equal(h.api.S.status.operational_settings.revision, 1); assert.equal(h.node('settings-save').disabled, true);
    });
    await check('Stale settings refusal keeps the draft visible and does not automatically retry', async () => {
        const h = harness(); h.respond(url => readAction(url) === 'settings' ? workspaceSettings() : readAction(url) === 'settings_schema' ? settingsSchemaFixture : baseRead(url));
        h.respondWork(() => { const error = new Error('Workspace settings changed; reload and review'); error.code = 'SETTINGS_STALE'; throw error; });
        await h.api.openSettings(); changeSetting(h, 'defaults.scan.backend', 'everything');
        await h.node('settings-form').listeners.submit[0]({ preventDefault() {} });
        await submit(h);
        assert(h.node('settings-state').textContent.includes('SETTINGS_STALE')); assert(h.node('settings-state').textContent.includes('draft is retained'));
        assert.equal(settingInput(h, 'defaults.scan.backend').value, 'everything'); assert.equal(h.node('settings-save').disabled, false); assert.equal(posted(h, 'settings_update').length, 1);
    });
    await check('Settings input and submission lock while a batch is in flight', async () => {
        const h = harness(); let release;
        h.respond(url => readAction(url) === 'settings' ? workspaceSettings() : readAction(url) === 'settings_schema' ? settingsSchemaFixture : baseRead(url));
        h.respondWork((action, args) => new Promise(resolve => { release = () => resolve({ ...workspaceSettings(args.changes), revision: 1 }); }));
        await h.api.openSettings(); const control = changeSetting(h, 'defaults.scan.timeout', 30);
        await h.api.saveSettings(); const first = submit(h); await h.api.saveSettings(); await new Promise(resolve => setImmediate(resolve));
        assert.equal(control.disabled, true); assert.equal(h.node('settings-reload').disabled, true); assert.equal(posted(h, 'settings_update').length, 1);
        release(); await first; assert.equal(settingInput(h, 'defaults.scan.timeout').disabled, false);
    });
    await check('A late settings response from another workspace cannot render its draft', async () => {
        const h = harness(); let release;
        h.respond(url => readAction(url) === 'settings' ? new Promise(resolve => { release = resolve; }) : readAction(url) === 'settings_schema' ? settingsSchemaFixture : url === '/api/workspace' ? { workspace_generation: 'new-generation' } : baseRead(url));
        const old = h.api.openSettings(); await h.api.activateWorkspace('/next', 'workspace-review'); release({ ...workspaceSettings(), workspace: '/old' }); await old;
        assert.equal(h.node('settings-fields').children.length, 0); assert(!h.node('settings-workspace').textContent.includes('/old'));
    });
    await check('Windows scan dialog stays filesystem by default and saved opt-in is explicit', async () => {
        const h = harness(); h.api.S.doctor = { platform: 'Windows 11' }; h.api.newScan();
        assert.equal(input(h, 'Acquisition').value, 'filesystem');
        h.api.S.status.operational_settings = workspaceSettings({ 'defaults.scan.backend': 'everything', 'tools.everything.instance': 'named-instance' }); h.api.newScan();
        assert.equal(input(h, 'Acquisition').value, 'everything'); assert.equal(input(h, 'Everything instance').value, 'named-instance');
    });
    await check('Binding and listing import wait for confirmation and submit the reviewed source exactly', async () => {
        for (const action of ['bind', 'import_efu']) {
            const h = harness();
            const sources = [{ id: 'a', label: 'A', root: '/old' }, { id: 'b', label: 'B', root: '/prior' }];
            h.api.S.scanRecord = { source_id: 'b' };
            h.respond(url => {
                if (readAction(url) === 'sources') return sources;
                if (readAction(url) !== 'preflight_' + action) return baseRead(url);
                const args = readArgs(url);
                return { operation: action, approval: 'reviewed', write_targets: [], arguments: args, source: args.input || args.root,
                    source_binding: sources[1], source_identity: { bytes: 500 } };
            });
            h.respondWork(() => ({ snapshot_id: 'new' }));
            if (action === 'bind') {
                await h.node('source-bind').onclick();
                assert.equal(input(h, 'Source').value, 'b');
                input(h, 'Current root directory').value = '/new';
            } else {
                await h.api.fileAction('efu');
                input(h, 'Everything export path (.efu / .csv)').value = '/listing.efu';
            }
            await submit(h);
            assert.equal(posted(h, action).length, 0);
            assert(h.node('dialog-body').textContent.includes(action === 'bind' ? '/prior' : '/listing.efu'));
            await submit(h);
            const writes = posted(h, action);
            assert.equal(writes.length, 1); assert.equal(writes[0].args.approval, 'reviewed');
            assert.equal(writes[0].args.input || writes[0].args.root, action === 'bind' ? '/new' : '/listing.efu');
        }
    });
    await check('Rescan binds the selected source identity and keeps its registered path', async () => {
        const h = harness(), source = { id: 'scan-old', source_id: 'source-stable', root: '/disk', label: 'Disk A', state: 'COMPLETE', counts: { issues: 0 } };
        Object.assign(h.api.S, { scan: source.id, scanRecord: source, scans: [source] });
        h.respond(url => readAction(url) === 'browse' ? { scan: { ...source, id: 'scan-new', backend: 'filesystem', counts: { eligible_files: 0, excluded: 0, errors: 0 } }, directory: { id: 1, parent: null, path: '' }, rows: [], total: 0 } : readAction(url) === 'types' ? { rows: [], total: 0 } : baseRead(url));
        h.respondWork(() => ({ snapshot_id: 'scan-new', backend: 'filesystem', counts: { errors: 0, excluded: 0 } }));
        await h.node('rescan-source').onclick(); assert(input(h, 'Source directory').disabled); input(h, 'Source directory').value = '/unrelated';
        await submit(h); assert.equal(posted(h,'scan').length,0); assert.equal(h.node('dialog-title').textContent,'Review scan'); await submit(h); const args = posted(h, 'scan')[0].args; assert.equal(args.approval, 'fixture-scan-approval'); assert.equal(args.source_id, 'source-stable'); assert.equal(args.root, '/disk'); assert.equal(h.api.S.scan, 'scan-new');
    });
    await check('Directory navigation reuses immutable type and issue summaries without losing stale-read guards', async () => {
        const h = harness(), scan = { id: 'scan-one', state: 'COMPLETE', backend: 'filesystem', counts: { eligible_files: 0, excluded: 0, errors: 0, issues: 0 } }; h.api.S.scan = scan.id;
        h.respond(url => readAction(url) === 'browse' ? { scan, directory: { id: readArgs(url).node_id || 1, parent: null, path: '' }, rows: [], total: 0 } : readAction(url) === 'types' ? { rows: [], total: 0 } : []);
        await h.api.tree();
        assert.equal(h.requests.filter(item => readAction(item) === 'types').length, 0);
        h.node('source-issues').open = true;
        await h.node('source-issues').listeners.toggle[0]();
        h.api.S.node = 2; await h.api.tree(); h.api.S.node = 3; await h.api.tree();
        assert.equal(h.requests.filter(item => readAction(item) === 'browse').length, 3);
        assert.equal(h.requests.filter(item => readAction(item) === 'types').length, 1); assert.equal(h.requests.filter(item => readAction(item) === 'issues').length, 1);
    });
    await check('Issues remain available while suffixes are pending, after failure and on retry', async () => {
        const h = harness(); let fail;
        h.api.S.scan = 'one'; h.api.S.scanRecord = { state: 'REVIEW', counts: { issues: 1 } };
        const row = { code: 'NONPORTABLE_NAME', path: 'item.', detail: 'Review' };
        h.respond(url => readAction(url) === 'issues' ? [row] : new Promise((resolve, reject) => { fail = reject; }));
        const panel = h.node('source-issues'); panel.open = true;
        const pending = panel.listeners.toggle[0](); await new Promise(resolve => setImmediate(resolve));
        assert(h.node('issue-list').textContent.includes('NONPORTABLE_NAME'));
        fail(new Error('No space')); await pending;
        assert(h.node('type-list').textContent.includes('Reopen to retry'));
        assert(h.node('issue-list').textContent.includes('item.'));
        h.respond(url => readAction(url) === 'issues' ? [row] : { total: 0, rows: [] });
        await panel.listeners.toggle[0]();
        assert(h.node('type-list').textContent.includes('0 observed suffixes'));
    });
    await check('Build and plan dialogs read workspace defaults while Continue preserves recorded zero', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.api.S.status.operational_settings = workspaceSettings({ 'defaults.build.preservation': 'posix-user-xattrs-v1', 'defaults.build.parity_percent': 5, 'defaults.plan.codec': 'gzip', 'defaults.plan.target': 50000000000, 'defaults.plan.text_fraction': 0.8 });
        h.api.buildDialog(); assert.equal(input(h, 'Preservation profile').value, 'posix-user-xattrs-v1'); assert.equal(Number(input(h, 'PAR2 redundancy (%) · 0 disables').value), 5);
        h.api.buildDialog({ preservation: 'logical-files-v1', parity_percent: 0 }); assert.equal(input(h, 'Preservation profile').value, 'logical-files-v1'); assert.equal(Number(input(h, 'PAR2 redundancy (%) · 0 disables').value), 0);
        h.api.S.scans = [{ id: 'scan-one', state: 'COMPLETE', label: 'Source', root: '/source', counts: { eligible_bytes: 1 } }]; h.api.S.scan = 'scan-one';
        h.api.newPlan(); assert.equal(input(h, 'Encoding').value, 'gzip'); assert.equal(Number(input(h, 'Target · GB').value), 50); assert(h.node('dialog-body').textContent.includes('80% text share'));
    });
    await check('Persistent Jobs displays waiting and interrupted work without replaying it', async () => {
        const h = harness(), rows = [{ id: 'job-wait', action: 'build', state: 'WAITING', wait_reason: { message: 'Reconnect source disk' }, attempt_count: 1, settings_revision: 2 }, { id: 'job-crash', action: 'copy', state: 'INTERRUPTED', attempt_count: 2, settings_revision: 1 }];
        h.respond(url => { assert.equal(readAction(url), 'jobs'); return rows; });
        await h.api.openJobs(0); assert(h.node('jobs-list').textContent.includes('Reconnect source disk')); assert(h.node('jobs-list').textContent.includes('interrupted')); assert(h.node('jobs-list').textContent.includes('settings revision 2'));
        assert.equal(descendants(h.node('jobs-list'), 'BUTTON').filter(node => node.textContent === 'Review recovery…').length, 2); assert(onlyReads(h.requests));
    });
    await check('Interrupted intent can be explicitly cancelled without replaying its operation', async () => {
        const h = harness(), controls = [], record = { id: 'job-interrupted', action: 'staging_retire', state: 'INTERRUPTED', control_generation: 7, attempt_count: 1, error: { code: 'INTERRUPTED', message: 'Retained interruption evidence' } };
        h.respond((url, options) => {
            if (url === '/api/job-control') { const command = JSON.parse(options.body); controls.push(command); record.state = 'CANCELLED'; return { state: 'CANCELLED', cancel_requested: true }; }
            assert.equal(readAction(url), 'jobs'); return [record];
        });
        await h.api.openJobs(0);
        const cancel = descendants(h.node('jobs-list'), 'BUTTON').find(node => node.textContent === 'Cancel');
        assert(cancel); await cancel.listeners.click[0]();
        assert.deepEqual(controls, [{ id: 'job-interrupted', action: 'cancel', expected_generation: 7, expected_state: 'INTERRUPTED' }]);
        assert(h.node('jobs-list').textContent.includes('CANCELLED'));
        assert(h.node('jobs-list').textContent.includes('Retained interruption evidence'));
        assert.equal(h.requests.filter(row => row.url === '/api/task').length, 0);
        assert.equal(descendants(h.node('jobs-list'), 'BUTTON').filter(node => node.textContent === 'Cancel' && !node.hidden).length, 0);
    });
    await check('A reused job card sends its latest generation and retry retains the reviewed generation', async () => {
        const h = harness(), controls = [];
        let row = {id: 'job-guard', action: 'build', state: 'PAUSED', control_generation: 1};
        h.respond((url, options) => {
            if (url !== '/api/job-control') return readAction(url) === 'jobs' ? [row] : baseRead(url);
            const request = JSON.parse(options.body); controls.push(request);
            return request.action === 'reconcile' ? {...row, may_retry: true} : {error: {code:'JOB_CHANGED', message:'Refresh Jobs'}};
        });
        await h.api.openJobs(0);
        const review = descendants(h.node('jobs-list'), 'BUTTON').find(b => b.textContent === 'Review recovery…');
        row = {...row, control_generation: '9007199254740993'};
        await h.api.openJobs(0);
        await review.listeners.click[0]();
        row = {...row, control_generation: '9007199254740994'};
        await h.api.openJobs(0);
        await submit(h);
        assert.deepEqual(controls, ['reconcile','resume'].map(action => ({
            id: row.id, action, expected_generation: '9007199254740993', expected_state:'PAUSED'
        })));
        assert.equal(posted(h, 'build').length, 0);
    });
    await check('The activity footer binds a stop to the displayed generation', async () => {
        const h = harness(), controls = [];
        h.respond((url, options) => {
            if (url === '/api/cancel' || url === '/api/job-control') { controls.push(JSON.parse(options.body)); return {state:'RUNNING'}; }
            return readAction(url) === 'jobs' ? [] : baseRead(url);
        });
        const progress = {phase:'Write',unit:'bytes',done:0,total:99,elapsed_seconds:1,idle_seconds:0};
        h.api.renderProgress({id:'active-1',action:'build',state:'RUNNING',progress,control_generation:4});
        await h.node('pause-task').onclick(); await h.node('cancel-task').onclick();
        const binding = {id:'active-1',expected_generation:4,expected_state:'RUNNING'};
        assert.deepEqual(controls, [{...binding,action:'pause'}, binding]);
    });
    await check('Retry requires a concrete recovery review before its separate resume request', async () => {
        const h = harness(), controls = [];
        h.respond((url, options) => { if (url === '/api/job-control') { const value = JSON.parse(options.body); controls.push(value); return value.action === 'reconcile' ? { may_retry: true, guidance: 'Owned partial verified; unchanged approval', state: 'PAUSED' } : { state: 'QUEUED' }; } return readAction(url) === 'jobs' ? [] : baseRead(url); });
        await h.api.reviewJobRetry('job-one'); assert.deepEqual(controls, [{ id: 'job-one', action: 'reconcile' }]); assert(h.node('dialog-body').textContent.includes('Owned partial verified'));
        assert(!h.node('dialog').classList.contains('task-page')); assert(h.node('dialog-body').textContent.includes('job-one'));
        await submit(h); assert.deepEqual(controls, [{ id: 'job-one', action: 'reconcile' }, { id: 'job-one', action: 'resume' }]); assert(h.node('notice').textContent.includes('new attempt'));
    });
    await check('Reviewed retry drains preferences and keeps the writer lane until current job status arrives', async () => {
        const h = harness(), controls = [];
        let releasePreference, releaseResume, resumeStarted, preferenceCalls = 0;
        const resuming = new Promise(resolve => { resumeStarted = resolve; });
        const progress = { phase: 'Ready', done: 0, total: null, unit: 'items', elapsed_seconds: 0, idle_seconds: 0, events: [] };
        const job = { id: 'job-one', action: 'scan', state: 'PAUSED', progress };
        h.respond((url, options) => {
            if (url === '/api/preferences') { preferenceCalls++; return preferenceCalls === 1 ? new Promise(resolve => { releasePreference = resolve; }) : {}; }
            if (url === '/api/job-control') { controls.push(JSON.parse(options.body)); resumeStarted(); return new Promise(resolve => { releaseResume = resolve; }); }
            if (url === '/api/tasks' || readAction(url) === 'jobs') return [job];
            return baseRead(url);
        });
        h.api.prefs(); flushPreferences(h);
        const pending = h.api.controlJob(job.id, 'resume');
        h.api.prefs(); flushPreferences(h);
        assert.equal(controls.length, 0, 'No retry may enter the worker while preferences own the writer lock');
        releasePreference({}); await resuming;
        h.api.prefs(); flushPreferences(h); assert.equal(preferenceCalls, 1);
        job.state = 'QUEUED'; releaseResume(job); await pending;
        assert.equal(h.api.S.active, job.id, 'The accepted queue identity is tracked before the next status poll');
        h.api.prefs(); flushPreferences(h); assert.equal(preferenceCalls, 1);
        job.state = 'COMPLETE'; await h.api.polling(); await flushPreferences(h);
        assert.equal(preferenceCalls, 2, 'Coalesced preferences can save after observed completion');
        assert.deepEqual(controls, [{ id: job.id, action: 'resume' }]);
    });
    await check('An older status poll cannot erase an accepted retry and reopen preference writes', async () => {
        const h = harness(); let releaseStatus, preferences = 0;
        const progress = { phase: 'Paused', done: 0, total: null, unit: 'items', elapsed_seconds: 0, idle_seconds: 0, events: [] };
        const oldJob = { id: 'job-one', action: 'scan', state: 'PAUSED', progress };
        h.respond(url => {
            if (url === '/api/tasks') return new Promise(resolve => { releaseStatus = resolve; });
            if (url === '/api/job-control') return { ...oldJob, state: 'QUEUED' };
            if (url === '/api/preferences') { preferences++; return {}; }
            return readAction(url) === 'jobs' ? [] : baseRead(url);
        });
        const poll = h.api.polling();
        await h.api.controlJob(oldJob.id, 'resume');
        releaseStatus([oldJob]); await poll;
        assert.equal(h.api.S.active, oldJob.id);
        h.api.prefs(); flushPreferences(h); assert.equal(preferences, 0);
    });
    await check('An older missing-job detail cannot erase a retry accepted during that lookup', async () => {
        const h = harness(); let releaseDetail, detailStarted, preferences = 0;
        const reading = new Promise(resolve => { detailStarted = resolve; });
        h.respondRaw(async url => {
            if (url === '/api/task/job-one') { detailStarted(); return new Promise(resolve => { releaseDetail = () => resolve({ ok: false, status: 404, json: async () => ({ error: { code: 'JOB', message: 'Old missing-job result' } }) }); }); }
            if (url === '/api/preferences') preferences++;
            return { ok: true, status: 200, json: async () => url === '/api/job-control' ? { state: 'QUEUED' } : [] };
        });
        h.api.S.active = 'job-one'; const poll = h.api.polling(); await reading;
        await h.api.controlJob('job-one', 'resume'); releaseDetail(); await poll;
        assert.equal(h.api.S.active, 'job-one');
        h.api.prefs(); flushPreferences(h); assert.equal(preferences, 0);
    });
    await check('Pause and cancellation bypass an in-flight preference write', async () => {
        for (const action of ['pause', 'cancel']) {
            const h = harness(); let releasePreference;
            h.respond(url => url === '/api/preferences' ? new Promise(resolve => { releasePreference = resolve; }) : url === '/api/job-control' ? { state: 'RUNNING' } : []);
            h.api.prefs(); flushPreferences(h);
            await h.api.controlJob('job-one', action);
            assert.equal(h.requests.filter(row => row.url === '/api/job-control').length, 1);
            releasePreference({});
        }
    });
    await check('Lost or ambiguous retry responses pause autosave without replay and keep stop controls available', async () => {
        for (const mode of ['lost', 'ambiguous-http']) {
            const h = harness(), controls = []; let preferences = 0;
            const oldJob = { id: 'job-one', action: 'scan', state: 'PAUSED', progress: { phase: 'Paused', done: 0, total: null, unit: 'items', elapsed_seconds: 0, idle_seconds: 0, events: [] } };
            h.respondRaw(async (url, options) => {
                let value = [];
                if (url === '/api/job-control') {
                    const control = JSON.parse(options.body); controls.push(control);
                    if (control.action === 'resume') {
                        if (mode === 'lost') throw new Error('Fixture lost response after committed retry');
                        return { ok: false, status: 400, json: async () => ({ error: { code: 'OSError', message: 'Fixture failed after queue commit' } }) };
                    }
                    value = { state: 'RUNNING' };
                } else if (url === '/api/preferences') { preferences++; value = {}; }
                else if (url === '/api/tasks' || readAction(url) === 'jobs') value = [oldJob];
                return { ok: true, status: 200, json: async () => value };
            });
            h.api.prefs();
            await assert.rejects(h.api.controlJob(oldJob.id, 'resume'), /settings autosave remains paused until reconnect/);
            await flushPreferences(h); assert.equal(preferences, 0);
            await h.api.polling(); h.api.prefs(); await flushPreferences(h); assert.equal(preferences, 0, 'An unchanged stopped row cannot resolve a possibly delayed mutation');
            assert(h.node('preference-state').textContent.includes('retry unconfirmed')); assert(h.node('preference-state').title.includes('reconnect'));
            await assert.rejects(h.api.controlJob(oldJob.id, 'resume'), /previous retry is unconfirmed/);
            await h.api.controlJob(oldJob.id, 'pause'); await h.api.controlJob(oldJob.id, 'cancel');
            assert.deepEqual(controls.map(row => row.action), ['resume', 'pause', 'cancel']);
        }
    });
    await check('A definite retry refusal releases autosave without replaying the request', async () => {
        const h = harness(); let preferences = 0, resumes = 0;
        h.respondRaw(async url => {
            if (url === '/api/job-control') { resumes++; return { ok: false, status: 400, json: async () => ({ error: { code: 'JOB_REVIEW', message: 'Approval changed before admission' } }) }; }
            if (url === '/api/preferences') preferences++;
            return { ok: true, status: 200, json: async () => ({}) };
        });
        h.api.prefs(); await assert.rejects(h.api.controlJob('job-one', 'resume'), /JOB_REVIEW/);
        await flushPreferences(h);
        assert.equal(preferences, 1); assert.equal(resumes, 1); assert.equal(h.node('preference-state').hidden, true);
    });
    await check('Unconfirmed retry autosave clears only after the server confirms a workspace reconnect', async () => {
        const h = harness(); let preferences = 0, releaseSwitch, switchStarted;
        h.respond(url => { if (url === '/api/job-control') throw new Error('Lost retry response'); if (url === '/api/preferences') { preferences++; return {}; } return baseRead(url); });
        h.api.prefs(); await assert.rejects(h.api.controlJob('job-one', 'resume'), /reconnect/);
        h.respondRaw(async url => url === '/api/workspace' ? { ok: false, status: 400, json: async () => ({ error: { code: 'BUSY', message: 'A current worker owns this workspace' } }) } : { ok: true, status: 200, json: async () => baseRead(url) });
        await assert.rejects(h.api.activateWorkspace('/next', 'reviewed'), /BUSY/);
        assert(h.node('preference-state').textContent.includes('retry unconfirmed')); h.api.prefs(); await flushPreferences(h); assert.equal(preferences, 0);
        const switching = new Promise(resolve => { switchStarted = resolve; });
        h.respondRaw(async url => {
            if (url === '/api/workspace') { switchStarted(); return new Promise(resolve => { releaseSwitch = () => resolve({ ok: true, status: 200, json: async () => ({ workspace_generation: 'confirmed-new-binding' }) }); }); }
            if (url === '/api/preferences') preferences++;
            return { ok: true, status: 200, json: async () => baseRead(url) };
        });
        const pending = h.api.activateWorkspace('/next', 'reviewed'); await switching;
        assert(h.node('preference-state').textContent.includes('retry unconfirmed'));
        releaseSwitch(); await pending;
        assert.equal(h.node('preference-state').hidden, true);
        h.api.prefs(); await flushPreferences(h); assert.equal(preferences, 1);
    });
    await check('A changed build goes through a new review and preserves exact package scope', async () => {
        const h = harness(), args = {plan_id: 'plan-one', packages: ['P000002'], output: '/stage'};
        const report = {action:'build', may_retry:false, approval_matches:false, guidance:'Staging evidence changed.', next_action:'review_build',
            build_arguments:args, review:{plan_id:args.plan_id, output:args.output, approval:'old'}};
        h.respond(url => url === '/api/job-control' ? report : baseRead(url));
        h.respondWork(action => action === 'preflight_build' ? Object.assign({}, args, {approval:'updated'}) : {state:'COMPLETE'});
        h.api.view('archive');
        await h.api.reviewJobRetry('job-one');
        assert.equal(h.node('dialog-submit').textContent, 'Review build again…');
        assert.equal(posted(h,'preflight_build').length, 0);
        await submit(h);
        assert.deepEqual(posted(h,'preflight_build')[0].args,args);
        assert.equal(posted(h,'build').length, 0);
        assert.equal(h.node('dialog-submit').textContent, 'Confirm build');
        assert.equal(h.requests.filter(r => r.url === '/api/job-control').length, 1);
        const before = h.requests.length;
        await submit(h);
        assert.equal(posted(h, 'build').length, 1);
        for (const list of ['builds', 'replicas']) {
            assert.equal(h.requests.slice(before).filter(call => readAction(call) === list).length, 1);
        }
    });
    await check('Failed reconciliation exposes the reason and provides no executable retry', async () => {
        const h = harness(); h.respond(url => url === '/api/job-control' ? { may_retry: false, guidance: 'Destination identity changed; request a new preflight.' } : []);
        await h.api.reviewJobRetry('job-one'); assert(h.node('dialog-body').textContent.includes('Destination identity changed')); assert.equal(h.node('dialog-submit').hidden, true); assert.equal(h.requests.filter(r => r.url === '/api/job-control').length, 1);
    });
    await check('Pause request remains visibly running until a safe checkpoint is recorded', async () => {
        const h = harness(), progress = { phase: 'Encoding', done: 1, total: 5, unit: 'bytes', elapsed_seconds: 2, idle_seconds: 0, events: [], pause_requested: true };
        h.respond(url => url === '/api/job-control' ? { state: 'RUNNING', pause_requested: true } : [{ id: 'job-one', action: 'build', state: 'RUNNING', control: 'PAUSE', progress }]);
        await h.api.controlJob('job-one', 'pause'); assert(h.node('jobs-list').textContent.includes('Running · pause requested')); assert(h.node('notice').textContent.includes('Pause requested for job-one'));
        h.api.renderProgress({ id: 'job-one', action: 'build', state: 'RUNNING', progress }); assert.equal(h.node('pause-task').disabled, true); assert.equal(h.api.S.active, 'job-one');
    });
    await check('Stop notices follow their own acknowledged state and respect dismissal or replacement', async () => {
        for (const next of ['acknowledge', 'dismiss', 'replace']) {
            const h = harness(), progress = { phase: 'Scan', done: 0, unit: 'items', elapsed_seconds: 1, idle_seconds: 0 };
            const worker = { id: 'one', action: 'scan', state: 'RUNNING', progress };
            const other = { id: 'two', action: 'scan', state: 'CANCELLED', progress };
            h.respond((url, options) => url === '/api/job-control' ?
                (JSON.parse(options.body).id === 'one' ? worker : other) : [other, worker]);
            await h.api.controlJob('one', 'pause');
            await h.api.polling();
            assert(h.node('notice').textContent.includes('Pause requested for one'));
            if (next === 'dismiss') h.node('notice-dismiss').onclick();
            if (next === 'replace') await h.api.controlJob('two', 'cancel');
            worker.state = 'PAUSED';
            await h.api.polling();
            if (next === 'dismiss') assert(h.node('notice-bar').hidden);
            else assert.equal(h.node('notice').textContent, next === 'replace' ? 'Job two · cancelled' : 'Job one · paused');
        }
    });
    await check('Paused and resource-waiting jobs release foreground promises without implicit retries', async () => {
        for (const state of ['PAUSED', 'WAITING', 'INTERRUPTED']) {
            const h = harness(), progress = { phase: state, done: 1, total: null, unit: 'items', elapsed_seconds: 1, idle_seconds: 20, events: [] }, task = { id: 'stopped', action: 'build', state, progress }; let rejected;
            h.api.waitingTasks.set(task.id, { reject: error => { rejected = error; }, resolve() { throw new Error('Stopped job must not be reported complete'); } });
            h.respond(url => url === '/api/tasks' ? [task] : task); await h.api.polling();
            assert(rejected.message.includes('Open Jobs')); assert.equal(h.api.waitingTasks.size, 0); assert.equal(h.api.S.active, null); assert(onlyReads(h.requests));
        }
    });
    await check('Job details and event pagination read bounded evidence without controls', async () => {
        const h = harness(); h.respond(url => readAction(url) === 'job' ? { id: 'job-one', action: 'scan', state: 'COMPLETE', attempts: [{ ordinal: 1, state: 'COMPLETE', started: 'before', completed: 'after' }] } : { events: [{ created: 'now', kind: 'CHECKPOINT', data: { phase: 'Inventory' } }], next_cursor: 101, has_more: !readArgs(url).after });
        await h.api.showJob('job-one'); assert.equal(h.node('job-details').hidden, false); assert(h.node('job-attempts').textContent.includes('COMPLETE'));
        const next = descendants(h.node('job-event-pages'), 'BUTTON').find(node => node.textContent === 'Next events'); await next.listeners.click[0]();
        const pages = h.requests.filter(row => readAction(row) === 'job_events'); assert.equal(pages.length, 2); assert.equal(readArgs(pages[0]).limit, 100); assert.equal(readArgs(pages[1]).after, 101); assert(onlyReads(h.requests));
    });
    await check('Unconfirmed job controls show uncertainty and are never automatically repeated', async () => {
        const h = harness(); h.respond(() => { throw new Error('Network lost after acceptance'); });
        await assert.rejects(h.api.controlJob('job-one', 'cancel'), /may already have been accepted/); assert.equal(h.requests.length, 1);
    });
    await check('Navigation preferences cannot overwrite an appearance changed by another settings client', async () => {
        const h = harness(); h.respond(() => ({}));
        h.api.prefs(); await flushPreferences(h);
        let writes = h.requests.filter(row => row.url === '/api/preferences').map(row => JSON.parse(row.options.body));
        assert.equal(writes.length, 1); assert.equal(writes[0].appearance, undefined);
        h.node('appearance').onclick(); await flushPreferences(h);
        assert.equal(h.document.documentElement.dataset.appearance, 'dark');
        assert.equal(h.node('appearance').getAttribute('aria-label'), 'Switch to light mode');
        h.node('appearance').onclick();
        assert.equal(h.document.documentElement.dataset.appearance, 'light');
        writes = h.requests.filter(row => row.url === '/api/preferences').map(row => JSON.parse(row.options.body));
        assert.equal(writes.length, 1); assert.equal(writes[0].view, undefined);
    });
    await check('Observation comparison keeps one source identity and shows recorded evidence limits', async () => {
        const h = harness(), selected = { id: 'scan-new', source_id: 'stable-source', state: 'COMPLETE', backend: 'filesystem' };
        Object.assign(h.api.S, { scan: selected.id, scanRecord: selected, scans: [selected, { ...selected, id: 'scan-old' }, { ...selected, id: 'other', source_id: 'unrelated' }] });
        h.respond(baseRead); h.respondWork((action, args) => { assert.equal(action, 'scan_diff'); return { ...args, requires_reconciliation: true,
            coverage: { before: { state: 'INCOMPLETE', issues: 3, errors: 2, excluded: 1 }, after: { state: 'UNPROVEN', issues: 0, errors: 0, excluded: 0 } },
            counts: { added: 1, removed: 0, changed: 0, unchanged_metadata: 2 }, rows: [{ path: '<script>.txt', change: 'added', fields: [], content_evidence: 'path_absent_from_earlier_observation' }], total: 1, basis: 'Recorded observations only. Equal size/mtime does not prove equal contents.' }; });
        h.api.compareObservationDialog(); assert.equal(input(h, 'Baseline observation').children.length, 1); assert.equal(input(h, 'Baseline observation').value, 'scan-old');
        await submit(h); const request = posted(h, 'scan_diff')[0]; assert.deepEqual(request.args, { snapshot_id: 'scan-new', target_snapshot_id: 'scan-old', limit: 100, offset: 0 });
        assert(h.node('scan-comparison').textContent.includes('Baseline coverage incomplete · Issues 3 · Errors 2 · Excluded 1'));
        assert(h.node('scan-comparison').textContent.includes('Selected coverage unproven'));
        assert(h.node('scan-comparison').textContent.includes('does not prove equal contents')); assert(h.node('scan-comparison').textContent.includes('<script>.txt')); assert.equal(descendants(h.node('scan-comparison'), 'SCRIPT').length, 0);
    });
    await check('Late observation diff cannot replace the newly selected source report', async () => {
        const h = harness(); let release; h.api.S.scan = 'scan-old-selection'; h.respond(baseRead); h.respondWork(() => new Promise(resolve => { release = resolve; }));
        const pending = h.api.scanDiff({ snapshot_id: 'scan-old-selection', target_snapshot_id: 'baseline' }); await new Promise(resolve => setImmediate(resolve));
        h.api.S.scan = 'scan-other'; release({ counts: { added: 0, removed: 0, changed: 0, unchanged_metadata: 1 }, rows: [], total: 0 }); await pending;
        assert.equal(h.node('scan-comparison').textContent, '');
    });
    await check('A lone observation explains rescan or older-page choices without queuing a comparison', async () => {
        const h = harness(), selected = { id: 'only', source_id: 'stable-source', state: 'COMPLETE' }; Object.assign(h.api.S, { scan: selected.id, scanRecord: selected, scans: [selected] });
        await h.node('compare-source').onclick(); assert(h.node('notice').textContent.includes('Rescan it or load older scans')); assert.equal(h.requests.length, 0);
    });
    await check('Pool paging preserves edits and untouched members beyond the visible page', async () => {
        const h = harness(), disks = Array.from({length:201}, (_, i) => ({
            id:'disk-' + i, label:'Disk ' + i, path:'/mount/' + i, kind:'disk', enabled:true
        }));
        const pool = {id:'pool', label:'Existing', revision:12, members:[0,200].map(i => ({
            volume_id:disks[i].id, destination_label:disks[i].label, registered_disk:1,
            subdir:'stage/' + i, reserve:0
        }))};
        h.respond(url => {
            if (readAction(url) !== 'destinations') return baseRead(url);
            const {offset,limit} = readArgs(url);
            assert.equal(limit, 101);
            return disks.slice(offset, offset + limit);
        });
        h.respondWork((action,args) => {assert.equal(action, 'staging_pool_save'); return {...args};});
        await h.api.stagingPoolDialog(pool);
        input(h, 'Subdirectory for Disk 0').value = 'amended';
        descendants(h.node('dialog-body'), 'BUTTON').find(b => b.textContent === 'Next destinations').focus();
        await clickIn(h, 'dialog-body', 'Next destinations');
        const chosen = descendants(h.node('dialog-body'), 'INPUT').find(control => control.type === 'checkbox');
        assert(h.document.activeElement === chosen, 'continue at the first disk on the new page');
        chosen.checked = true; chosen.listeners.change[0]();
        input(h, 'Extra reserve for Disk 100 · bytes').value = '9007199254740993';
        await clickIn(h, 'dialog-body', 'Previous destinations');
        assert.equal(input(h, 'Subdirectory for Disk 0').value, 'amended');
        await submit(h);
        const args = posted(h, 'staging_pool_save')[0].args;
        assert.equal(args.expected_revision, 12);
        assert.deepEqual(args.members, [
            {destination_id:'disk-0', subdir:'amended', reserve:0},
            {destination_id:'disk-200', subdir:'stage/200', reserve:0},
            {destination_id:'disk-100', subdir:'Archivist-staging', reserve:'9007199254740993'}
        ]);
    });
    await check('Navigating copy destinations cannot silently select another medium', async () => {
        const h = harness(), disks = Array.from({length:101}, (_, i) => ({
            id:'disk-' + i,label:'Disk',path:'/mount/' + i,kind:'disk',enabled:true
        }));
        h.respond(url => {
            if (readAction(url) !== 'destinations') return baseRead(url);
            const {offset,limit} = readArgs(url);
            return disks.slice(offset,offset + limit);
        });
        await h.api.batchDialog({bundle:'/source'});
        const select = input(h, 'Batch destination');
        assert.equal(select.value, 'disk-0');
        await clickIn(h, 'dialog-body', 'Next destinations');
        assert.equal(select.value, 'disk-0');
        assert(select.children.some(option => option.value === 'disk-100'));
        select.value = 'disk-100';
        const label = input(h, 'Batch label');
        label.focus();
        await clickIn(h, 'dialog-body', 'Previous destinations');
        assert(h.document.activeElement === label, 'paging must not move focus out of the label');
        assert.equal(select.value, 'disk-100');
        assert(select.children.some(option => option.value === 'disk-100'));
        assert.equal(posted(h, 'batch_plan').length, 0);
    });
    await check('Pool creation passes explicit zero reserves and relative subdirectories through the shared service', async () => {
        const h = harness(); h.respond(url => readAction(url) === 'destinations' ? [{ id: 'disk-a', label: 'Stage A', kind: 'disk', enabled: true, path: '/a' }, { id: 'tape', label: 'Tape', kind: 'ltfs', enabled: true, path: '/tape' }] : baseRead(url));
        h.respondWork((action, args) => { assert.equal(action, 'staging_pool_save'); return { id: 'pool-new', ...args }; });
        await h.api.stagingPoolDialog(); const chosen = descendants(h.node('dialog-body'), 'INPUT').find(control => control.type === 'checkbox'); chosen.checked = true; chosen.listeners.change[0]();
        input(h, 'Staging pool label').value = 'Workshop'; input(h, 'Subdirectory for Stage A').value = 'retained/set'; input(h, 'Extra reserve for Stage A · bytes').value = '0';
        await submit(h); assert.deepEqual(posted(h, 'staging_pool_save')[0].args, { label: 'Workshop', members: [{ destination_id: 'disk-a', subdir: 'retained/set', reserve: 0 }] });
    });
    await check('Pool editing binds its revision and does not silently drop unavailable members', async () => {
        const h = harness(), pool = { id: 'pool', label: 'Existing', revision: 7, members: [{ volume_id: 'disk-a', destination_label: 'Stage A', subdir: 'set', reserve: 0 }] };
        h.respond(url => readAction(url) === 'destinations' ? [{ id: 'disk-a', label: 'Stage A', kind: 'disk', enabled: true, path: '/a' }] : baseRead(url)); h.respondWork((action, args) => args);
        await h.api.stagingPoolDialog(pool); await submit(h); assert.equal(posted(h, 'staging_pool_save')[0].args.expected_revision, 7);
        pool.members.push({ volume_id: 'missing', destination_label: 'Offline B' }); await h.api.stagingPoolDialog(pool); await submit(h);
        assert(h.node('dialog-error').textContent.includes('Re-register unavailable members')); assert.equal(posted(h, 'staging_pool_save').length, 1);
    });
    await check('A pool placement preview is read-only and carries its exact package selection', async () => {
        const h = harness(); h.api.S.plans = [plan]; h.api.S.plan = plan.id; h.respond(baseRead);
        h.respondWork((action, args) => { assert.equal(action, 'staging_allocate'); assert.deepEqual(args.packages, ['P000001']); assert(!Object.hasOwn(args, 'approval')); return { ...args, pool_revision: 2, placements: [], unallocated: ['P000001'], offline_members: [{}], retained_plan_reservation_bytes: '9007199254740993' }; });
        h.api.stagingBuildDialog({ id: 'pool', label: 'Two disks', revision: 2 }); input(h, 'Staging package IDs (optional)').value = 'P000001';
        await descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Preview placement').listeners.click[0]();
        assert(h.node('dialog-body').textContent.includes('This plan still reserves 9007199254740993 B'));
        assert(h.node('dialog-body').textContent.includes('Not allocated: P000001')); assert(h.node('dialog-body').textContent.includes('offline or changed')); assert.equal(posted(h, 'staging_build').length, 0);
    });
    await check('Pool build uses current approval and reports each destination before confirmation', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => action === 'preflight_staging_build' ? { ...args, approval: 'current-pool-approval', pool_revision: 3, placements: [{ volume_id: 'disk-a', output: '/a/set', used: 200, available_bytes: 500, packages: ['P000001'], reusable: [] }] } : { state: 'VERIFIED', sets: [] });
        await h.api.reviewAndRun('staging_build', { pool_id: 'pool', plan_id: plan.id });
        assert(!h.node('dialog-body').textContent.includes('This plan still reserves'));
        assert(h.node('dialog-body').textContent.includes('/a/set')); assert(h.node('dialog-body').textContent.includes('pool revision 3')); assert.equal(posted(h, 'staging_build').length, 0);
        await submit(h); assert.equal(posted(h, 'staging_build')[0].args.approval, 'current-pool-approval');
    });
    await check('Staging pool source scope uses one frozen receipt and renders compact placement counts', async () => {
        const h = harness(); h.api.S.plan = plan.id; h.api.S.plans = [plan];
        h.respond(url => readAction(url) === 'packages' ? { plan, sources: [{ snapshot_id: 'scan-one', label: 'Attached', root: '/a' }, { snapshot_id: 'scan-offline', label: 'Offline', root: '/b' }], packages: [], total: 15001 } : baseRead(url));
        h.respondSelection(args => selectionReceipt(args.plan_id, args.criteria, { matched_count: 15000, package_count: 15001 }));
        h.respondWork((action, args) => ({ approval: 'pool-current', ...args, pool_revision: 1, placements: [{ output: '/a/set', volume_id: 'disk-a', used: 4096, available_bytes: 8192, packages_count: 15001, packages_omitted: true, reusable_count: 14000, reusable_omitted: true }] }));
        h.api.stagingBuildDialog({ id: 'pool', label: 'Two disks', revision: 1 });
        await descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Load plan sources').listeners.click[0]();
        assert.equal(input(h, 'Staging source scan-one').checked, false); assert.equal(input(h, 'Staging source scan-offline').checked, false);
        input(h, 'Staging source scan-one').checked = true; await submit(h);
        const args = posted(h, 'preflight_staging_build')[0].args; assert.deepEqual(args.selection.criteria, { snapshot_ids: ['scan-one'] }); assert(!Object.hasOwn(args, 'packages'));
        assert(h.node('dialog-body').textContent.includes('15001 packages')); assert(h.node('dialog-body').textContent.includes('15,001 packages')); assert.equal(posted(h, 'staging_build').length, 0);
    });
    await check('Preservation controls follow the backend catalogue and do not invent unavailable profiles', async () => {
        const h = harness(); h.api.S.doctor.capabilities.preservation_profiles = ['logical-files-v1', 'apple-forks-v1'];
        const choice = h.api.preservationChoice('Profile', 'apple-forks-v1');
        assert.deepEqual(descendants(choice.label, 'OPTION').map(node => node.value), ['logical-files-v1', 'apple-forks-v1']);
        assert(choice.label.textContent.includes('Apple resource forks')); assert.throws(() => h.api.preservationChoice('Profile', 'windows-ads-v1'), /unavailable/);
        h.api.S.status.operational_settings = workspaceSettings({ 'defaults.build.preservation': 'apple-forks-v1' }); h.api.syncOperationChoices();
        assert.equal(h.node('report-preservation').value, 'apple-forks-v1'); assert(!h.node('report-preservation').textContent.includes('Windows alternate'));
    });
    await check('Native recovery uses saved defaults, retains explicit edits and never applies a new policy to continuation', async () => {
        const h = harness(); h.api.S.status.operational_settings = workspaceSettings({ 'defaults.restore.native_metadata': 'portable' }); h.api.syncOperationChoices();
        assert.equal(h.node('restore-native-metadata').value, 'portable'); assert.equal(h.node('collection-native-metadata').value, 'portable');
        h.node('restore-native-metadata').value = 'discard'; h.node('restore-native-metadata').listeners.change[0](); h.api.syncOperationChoices(); assert.equal(h.node('restore-native-metadata').value, 'discard');
        h.node('collection-mode').value = 'continue'; h.node('collection-session').value = '/session'; h.node('collection-native-metadata').value = 'discard';
        assert(!Object.hasOwn(h.api.collectionRestoreArgs(), 'native_metadata')); assert.equal(h.api.S.status.operational_settings.values['defaults.restore.native_metadata'], 'portable');
    });
    await check('Native recovery choices and expanded metadata requirements remain bound through review', async () => {
        const h = harness(); h.respond(baseRead); h.node('recover-source').value = '/archive'; h.node('recover-output').value = '/restored'; h.node('restore-native-metadata').value = 'portable';
        h.respondWork((action, args) => action === 'preflight_restore' ? { ...args, approval: 'native-current', native_metadata_requirements: { stream_bytes: 4096, allocation_bytes: 16384, portable_metadata_bytes: 1024, largest_file_bytes: 4096 } } : { state: 'RESTORED_VERIFIED', native_metadata_policy: args.native_metadata, native_metadata_representation: 'PORTABLE_EXPORT', native_metadata_applied: false });
        await h.node('restore-set').onclick(); assert(h.node('dialog-body').textContent.includes('Portable export metadata')); assert(h.node('dialog-body').textContent.includes('do not receive their native forks')); assert.equal(posted(h, 'restore').length, 0);
        h.node('restore-native-metadata').value = 'discard'; await submit(h); assert.equal(posted(h, 'restore')[0].args.native_metadata, 'portable');
        assert(h.node('recovery-result').textContent.includes('Portable metadata export preserved')); assert(!h.node('recovery-result').textContent.includes('were applied and verified'));
    });
    await check('Discarded native streams are reported as native loss without inventing discarded user xattrs', async () => {
        const h = harness(); h.api.showRecovery({ state: 'RESTORED_VERIFIED', packages: 1, members: 1, logical_bytes: 1, metadata_loss: true, native_metadata_representation: 'DISCARDED', native_metadata_applied: false });
        assert(h.node('recovery-result').textContent.includes('native forks, alternate streams')); assert(!h.node('recovery-result').textContent.includes('user xattrs were deliberately discarded'));
        h.api.showCollectionRecovery({ published: true, output: '/restored', session: '/session', packages: 1, expected_packages: 1, native_metadata_representation: 'PORTABLE_EXPORT', native_metadata_applied: false });
        assert(h.node('collection-result').textContent.includes('Portable metadata export preserved'));
    });
    await check('Collection continuation preserves session options instead of sending new unchecked defaults', async () => {
        const h = harness(); h.node('collection-mode').value = 'continue'; h.node('collection-session').value = '/restore.session'; h.node('collection-roots').value = '/disk-b/set\n/disk-b/set\n'; h.node('collection-output').value = '/wrong'; h.node('collection-packages').value = 'P999999'; h.node('collection-discard-xattrs').checked = true;
        assert.deepEqual(JSON.parse(JSON.stringify(h.api.collectionRestoreArgs())), { bundles: ['/disk-b/set'], session: '/restore.session' });
        h.node('collection-roots').value = ''; assert.deepEqual(JSON.parse(JSON.stringify(h.api.collectionRestoreArgs())), { bundles: [], session: '/restore.session' });
    });
    await check('New collection restore binds whole-package selection and explicit preservation choices', async () => {
        const h = harness(); h.node('collection-mode').value = 'new'; h.node('collection-roots').value = '/a\n/b'; h.node('collection-output').value = '/restored'; h.node('collection-packages').value = 'P000001, P000003'; h.node('collection-permissions').checked = true; h.node('collection-discard-xattrs').checked = false;
        assert.deepEqual(JSON.parse(JSON.stringify(h.api.collectionRestoreArgs())), { bundles: ['/a', '/b'], output: '/restored', packages: ['P000001', 'P000003'], permissions: true, discard_xattrs: false, native_metadata: 'native' });
        h.node('collection-roots').value = ''; assert.throws(() => h.api.collectionRestoreArgs(), /at least one/);
    });
    await check('Collection review shows missing coverage without stringifying package identity objects', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => ({ approval: 'collection-current', output: '/restored', session: '/session', packages: [{ id: 'P000001', sha256: 'a' }], selected_package_ids: ['P000001'], missing_packages: 1, missing_package_ids: ['P000002'], can_complete: false, intent: { discard_xattrs: false } }));
        await h.api.reviewAndRun('collection_restore', { bundles: ['/a'], output: '/restored' });
        assert(h.node('dialog-body').textContent.includes('P000001')); assert(h.node('dialog-body').textContent.includes('Missing package IDs: P000002')); assert(!h.node('dialog-body').textContent.includes('[object Object]'));
    });
    await check('Restore review reports destination allocation separately from logical bytes', async () => {
        const h = harness();
        const budget = { required_now_bytes: 4096, free_bytes: 8192, known_logical_bytes: 1,
            expanded_allocation_bytes: 1024, native_metadata_allocation_bytes: 512,
            directory_allowance_bytes: 2048, reserve_bytes: 512, allocation_unit_bytes: 512,
            allocation_basis: 'Reported filesystem fragment size' };
        const panel = h.api.reviewSpaces('restore', { output: '/restore', logical_bytes: 1, capacity: budget });
        assert(panel.textContent.includes('Additional space required now: 4.1 KB / 4 KiB'));
        assert(panel.textContent.includes('Known logical file contents'));
        assert(panel.textContent.includes('Native metadata allocation'));
        assert(panel.textContent.includes(budget.allocation_basis));
        assert(!panel.textContent.includes('Manifest cache'));
        const older = h.api.reviewSpaces('restore', { output: '/old', logical_bytes: 4096 });
        assert(older.textContent.includes('Additional space required now: 4.1 KB / 4 KiB'));
    });
    await check('Collection review separates current expanded space from missing future coverage', async () => {
        const h = harness(), panel = h.api.reviewSpaces('collection_restore', { output: '/restore', session: '/session', logical_bytes_available: 990000, missing_packages: 2, coverage_complete: false, capacity_ready: true, can_complete: false, capacity: { required_now_bytes: 4096, free_bytes: 8192, known_logical_bytes: 3000, verified_reusable_bytes: 2000, expanded_allocation_bytes: 2048, reserve_bytes: 1024, future_coverage_bytes_known: false } });
        assert(panel.textContent.includes('Additional space required now: 4.1 KB / 4 KiB')); assert(!panel.textContent.includes('990 KB'));
        assert(panel.textContent.includes('Package coverage: 2 packages')); assert(panel.textContent.includes('Space for current work: available'));
        assert(panel.textContent.includes('Future space is unknown')); assert(panel.textContent.includes('Already verified reusable contents'));
        const complete = h.api.reviewSpaces('collection_restore', { output: '/restore', session: '/session', missing_packages: 0, coverage_complete: true, capacity_ready: false, can_complete: false, capacity: { required_now_bytes: 4096, free_bytes: 0, future_coverage_bytes_known: true } });
        assert(complete.textContent.includes('all selected manifests are available')); assert(complete.textContent.includes('Space for current work: insufficient'));
        assert(!complete.textContent.includes('0 packages are still needed')); assert(!complete.textContent.includes('Future space is unknown'));
    });
    await check('Interrupted restore work is visible on review and return without increasing the budget', async () => {
        const h = harness(), retained = { files: 2, logical_bytes: 8192, complete: true };
        const review = { output: '/out', session: '/session', coverage_complete: true, capacity_ready: true, capacity: { free_bytes: 65536, required_now_bytes: 4096, retained_partials: retained } };
        const panel = h.api.reviewSpaces('collection_restore', review).textContent;
        assert(panel.includes('Additional space required now: 4.1 KB / 4 KiB'));
        assert(panel.includes('2 partial files (8.19 KB / 8 KiB logical)'));
        const result = { published: true, output: '/out', session: '/session', packages: 2, expected_packages: 2 };
        const show = value => {
            h.api.showCollectionRecovery({ ...result, retained_partials: value });
            return h.node('collection-result').textContent;
        };
        assert(show(retained).includes('2 partial files'));
        assert(show({ ...retained, allocated_bytes: 4096 }).includes('4.1 KB / 4 KiB allocated'));
        assert(show({ ...retained, allocated_bytes: 0 }).includes('0 B allocated'));
        assert(!show({ ...retained, allocated_bytes: null }).includes('allocated'));
        assert(show({ files: 1, logical_bytes: 0, complete: true }).includes('1 partial file ('));
        assert(show({ files: 0, logical_bytes: 0, complete: false }).includes('count is incomplete'));
        assert(!show({ files: 0, logical_bytes: 0, complete: true }).includes('partial file'));
        assert(!show(undefined).includes('partial file'));
    });
    await check('Empty LTFS correction requires opt-in and a fresh review before changing registration', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => action === 'preflight_destination_repair' ? { ...args, approval: 'empty-current', path: '/ltfs', previous_kind: 'disk', empty: true, marker_changes: false } : { state: 'REGISTRATION_CORRECTED' });
        h.api.destinationRepairDialog({ id: 'disk', label: 'Mounted tape', path: '/ltfs', kind: 'disk', enabled: true });
        const acknowledgement = descendants(h.node('dialog-body'), 'INPUT').find(node => node.type === 'checkbox'); assert.equal(acknowledgement.checked, false);
        await submit(h); assert(h.node('dialog-error').textContent.includes('Acknowledge')); assert.equal(posted(h, 'preflight_destination_repair').length, 0);
        acknowledgement.checked = true; await submit(h);
        assert.deepEqual(posted(h, 'preflight_destination_repair')[0].args, { destination: 'disk', kind: 'ltfs', experimental: true }); assert.equal(posted(h, 'destination_repair').length, 0);
        assert(h.node('dialog-body').textContent.includes('Marker bytes stay unchanged')); assert(h.node('dialog-body').textContent.includes('disk → ltfs')); assert(h.node('dialog-body').textContent.includes('not physical tape qualification'));
        await submit(h); assert.equal(posted(h, 'destination_repair')[0].args.approval, 'empty-current');
        assert.throws(() => h.api.destinationRepairDialog({ id: 'disk', kind: 'disk', enabled: false }), /currently bound/);
        assert.throws(() => h.api.destinationRepairDialog({ id: 'ltfs', kind: 'ltfs', enabled: true }), /currently bound/);
    });
    await check('Waiting collection recovery displays unpublished state and retains the session for continuation', async () => {
        const h = harness(); h.api.showCollectionRecovery({ state: 'WAITING_MEDIA', published: false, output: '/restored', session: '/session', packages: 1, expected_packages: 2, missing_package_ids: ['P000002'] });
        assert(h.node('collection-result').textContent.includes('has not been published')); assert.equal(h.node('collection-session').value, '/session'); assert.equal(h.node('collection-mode').value, 'continue'); assert.equal(h.node('collection-options').hidden, true);
    });
    await check('Large collection requests show a compact next range and expand the exact record only on demand', async () => {
        const h = harness(), out = h.node('collection-result');
        const result = { published: false, output: '/out', session: '/session', packages: 1, expected_packages: 1000000000000,
            missing_package_ids: Array.from({ length: 2000 }, (_, i) => 'P' + (1000001 + i)), missing_payload_ranges: [['P000001', 'P999999'], ['P1002001', 'P1000000000000']],
            next_media: { collection_id: 'c1', plan_id: 'p1', source_namespace: 'source-a' }, next_action: 'Attach a set containing P000001.' };
        h.api.showCollectionRecovery(result);
        assert(out.textContent.includes('P000001 through P999999')); assert(out.textContent.includes('1 more ranges'));
        assert(out.textContent.includes('source-a')); assert(out.textContent.includes('1988 more')); assert(!out.textContent.includes('P1002000'));
        const detail = out.querySelector('details');
        detail.open = true; detail.listeners.toggle[0]();
        assert(out.textContent.includes('P1002000'));
        detail.open = false; detail.listeners.toggle[0]();
        assert(!out.textContent.includes('P1002000'));
        h.api.showCollectionRecovery({ ...result, published: true, scope: 'PARTIAL_PLAN' });
        assert(out.textContent.includes('Selection restored and verified')); assert(!out.textContent.includes('Collection restored'));
    });
    await check('Collection results separate content, precision, permission and discard outcomes', async () => {
        const h = harness(), out = h.node('collection-result');
        const report = {
            state: 'RESTORED_VERIFIED', published: true, session: '/session', output: '/out',
            scope: 'SELECTED_PACKAGES', packages: 1, expected_packages: 1, metadata_loss: true,
            xattrs_discarded: true, native_metadata_representation: 'NOT_REQUESTED',
            metadata_application: {
                state: 'DEGRADED', timestamps_checked: 4, timestamp_mismatches: 1, modes_checked: 4, mode_mismatches: 2,
                read_only_reconciliation: true, examples_omitted: 1,
                examples: [
                    { path: 'A/<note>', field: 'mtime_ns', expected: '1800000000000000001', observed: '1800000000000000000' },
                    { path: 'B/data', field: 'mode', expected: 416, observed: 438 }
                ]
            }
        };
        h.api.showCollectionRecovery(report);
        assert(out.textContent.includes('A/<note>'));
        assert(out.textContent.includes('1800000000000000001'));
        assert(out.textContent.includes('0640') && out.textContent.includes('0666'));
        assert(out.textContent.includes('1 further metadata difference'));
        assert(out.textContent.includes('user xattrs'));
        assert(out.textContent.includes('without changing'));
        assert(h.node('notice').textContent.includes('Selection') && h.node('notice').textContent.includes('metadata loss'));
        h.api.showCollectionRecovery({ ...report, xattrs_discarded: false, metadata_application: { state: 'VERIFIED' }, metadata_loss: false });
        assert(!out.textContent.includes('user xattrs') && !out.textContent.includes('A/<note>'));
        assert(!h.node('notice').textContent.includes('metadata loss'));
        h.api.showCollectionRecovery({ ...report, state: 'WAITING_MEDIA', published: false, missing_packages: 1 });
        assert(!out.textContent.includes('A/<note>') && !h.node('notice').textContent.includes('restored'));
    });
    await check('Only a mounted tape requests acknowledgement and returning to disk clears the choice', async () => {
        const h = harness();
        h.api.destDialog();
        const kind = input(h, 'Adapter');
        const ack = descendants(h.node('dialog-body'), 'INPUT').find(node => node.type === 'checkbox');
        assert(ack.parentElement.hidden);
        kind.value = 'ltfs'; kind.listeners.change[0]();
        assert(!ack.parentElement.hidden && !ack.checked);
        ack.checked = true;
        kind.value = 'disk'; kind.listeners.change[0]();
        assert(ack.parentElement.hidden && !ack.checked);
    });
    await check('Destination registration carries each exact byte through review and execution', async () => {
        const h = harness(); h.respond(baseRead);
        h.respondWork(action => action === 'preflight_destination' ? { approval: 'approved', path: '/disk' } : { id: 'dest-one' });
        h.api.destDialog(); input(h, 'Destination directory').value = '/disk';
        input(h, 'Capacity budget · GB (optional)').value = '8000000000000.000000001';
        input(h, 'Additional free-space reserve · GB').value = '0.000000001';
        input(h, 'Maximum file size · GB (optional)').value = '1000000000.000000001';
        await submit(h); await submit(h);
        for (const op of ['preflight_destination', 'destination']) {
            const args = posted(h, op)[0].args;
            assert.equal(args.capacity, '8000000000000000000001');
            assert.equal(args.reserve, 1); assert.equal(args.max_file, '1000000000000000001');
        }
    });
    await check('Media input carries 300 exact zettabyte capacities without allocating an impossible request', async () => {
        const h = harness();
        h.node('media-count').value = '300'; h.node('media-reserve').value = '0.001';
        h.node('media-capacity').value = '8000000000000.000000001';
        const list = h.api.mediaSettings();
        assert.equal(list.length, 300); assert.equal(list[299].id, 'Medium 300');
        assert.equal(list[299].capacity, '8000000000000000000001');
        assert.equal(list[0].reserve, '0.001%');
        h.node('media-capacity').value = '0.000000001';
        assert.equal(h.api.mediaSettings()[0].capacity, 1);
        h.node('media-count').value = '1000000000';
        assert.throws(() => h.api.mediaSettings(), /desktop request/);
    });
    await check('Large allocations page media panels without changing or resubmitting the plan', async () => {
        const h = harness(); h.api.S.plan = plan.id;
        h.node('media-count').value = '300'; h.node('media-capacity').value = '100';
        h.respond(url => ({media: readArgs(url).media.map(m => ({...m, reserve: 0, used: 0, packages: []})), unallocated: []}));
        await h.node('fit-media').onclick();
        const out = h.node('allocation-results');
        assert(out.textContent.includes('Medium 100')); assert(!out.textContent.includes('Medium 101'));
        const next = () => descendants(out, 'BUTTON').find(b => b.textContent === 'Next').listeners.click[0]();
        await next(); await next();
        assert(out.textContent.includes('Medium 300')); assert(!out.textContent.includes('Medium 100'));
        assert.equal(posted(h, 'freeze_allocation').length, 1);
    });
    await check('Mixed media retain distinct native capacity, reserve, occupancy, adapter and file limits', async () => {
        const h = harness(); h.node('media-entry').value = 'mixed'; h.node('media-capacity').value = '6000'; h.node('media-reserve').value = '5'; h.node('media-adapter').value = 'disk'; h.api.addMixedMedium(); h.api.addMixedMedium();
        const rows = h.node('mixed-media-rows').children;
        const controls = row => descendants(row, 'INPUT'); controls(rows[1])[1].value = '12000'; controls(rows[1])[3].value = '1'; controls(rows[1])[4].value = '4'; descendants(rows[1], 'SELECT')[0].value = 'ltfs';
        const result = JSON.parse(JSON.stringify(h.api.mediaSettings())); assert.equal(result[0].capacity, 6000000000000); assert.equal(result[1].capacity, 12000000000000); assert.equal(result[1].reserve, '5%'); assert.equal(result[1].occupied, 1000000000); assert.equal(result[1].max_file, 4000000000); assert.equal(result[1].kind, 'ltfs');
        controls(rows[1])[0].value = 'Medium 1'; assert.throws(() => h.api.mediaSettings(), /distinct planning label/);
    });
    await check('Archive registration verifies the chosen explicit scope before recording locations', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => { assert.equal(action, 'register_artifacts'); return { root: args.bundle, registered_packages: args.packages }; });
        h.api.registerArtifactsDialog('/staged'); input(h, 'Existing set package IDs (optional)').value = 'P000003'; await submit(h);
        assert.deepEqual(posted(h, 'register_artifacts')[0].args, { bundle: '/staged', packages: ['P000003'] }); assert(h.node('artifact-registration-result').textContent.includes('after verification'));
    });
    await check('Medium attachment history is bounded and does not claim physical reload qualification', async () => {
        const h = harness(); h.respond(url => { assert.equal(readAction(url), 'volume_history'); assert.deepEqual(readArgs(url), { volume_id: 'disk', limit: 100, offset: 100 }); return [{ attached: 'now', path: '/mounted', identity: { device: 3 } }]; });
        await h.api.volumeHistory({ id: 'disk', label: 'Disk' }, 100); assert(h.node('dialog-body').textContent.includes('no physical cartridge reload')); assert(h.node('dialog-body').textContent.includes('/mounted'));
    });
    await check('Diagnostics preview is read-only and paths remain an explicit export choice', async () => {
        const h = harness(), id = 'task-0000000000000001';
        h.respond(url => readAction(url) === 'diagnostics_report' ? { jobs: [{ id }], privacy: { paths_included: readArgs(url).include_paths }, evidence_basis: 'Recorded checkpoints; no hardware qualification' } : baseRead(url));
        h.respondWork((action, args) => { if (action === 'preflight_export_diagnostics') return { ...args, approval: 'diagnostic-export' }; assert.equal(action, 'export_diagnostics'); return { path: args.output, bytes: 3000, jobs: 1, paths_included: args.include_paths, sha256: 'a'.repeat(64) }; });
        h.api.diagnosticsDialog([id]); const paths = descendants(h.node('dialog-body'), 'INPUT').find(node => node.type === 'checkbox'); assert.equal(paths.checked, false);
        await descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Preview diagnostic report').listeners.click[0]();
        const request = h.requests.find(entry => readAction(entry) === 'diagnostics_report'); assert.deepEqual(readArgs(request), { limit: 20, include_paths: false, job_ids: [id] });
        assert(h.node('dialog-body').textContent.includes('filesystem paths omitted')); assert.equal(posted(h, 'export_diagnostics').length, 0);
        paths.checked = true; paths.listeners.change[0](); assert(h.node('dialog-body').textContent.includes('Report choices changed'));
        input(h, 'New diagnostic JSON file').value = '/support/new-report.json'; await submit(h); assert.equal(posted(h, 'export_diagnostics').length, 0); await submit(h);
        assert.deepEqual(posted(h, 'export_diagnostics')[0].args, { limit: 20, include_paths: true, job_ids: [id], output: '/support/new-report.json', approval: 'diagnostic-export' });
        assert.equal(h.node('dialog-title').textContent, 'Prepare support diagnostics'); assert(h.node('dialog-body').textContent.includes('Diagnostic report exported')); assert(h.node('dialog-body').textContent.includes('Review the file before sharing')); assert(h.node('diagnostics-receipt').textContent.includes('/support/new-report.json')); assert.equal(input(h, 'New diagnostic JSON file').value, '/support/new-report.json');
    });
    await check('Workspace import result remains in its request with no implicit workspace activation', async () => {
        const h=harness(); h.respond(baseRead); h.respondWork((action,args)=>action==='preflight_import'?{approval:'import-current',write_targets:[]}:{workspace:args.output,state:'IMPORTED'});
        await h.api.fileAction('import'); input(h,'Project file').value='/safe/old.ap20'; input(h,'New workspace directory').value='/safe/imported';
        await submit(h); assert.equal(posted(h,'import').length,0); await submit(h);
        assert.equal(posted(h,'import').length,1); assert.equal(h.node('dialog-title').textContent,'Open project copy');
        assert.equal(input(h,'New workspace directory').value,'/safe/imported'); assert(h.node('workspace-import-receipt').textContent.includes('/safe/imported'));
        assert.equal(h.requests.filter(r=>r.url==='/api/workspace').length,0);
    });
    await check('Diagnostics rejects unbounded or non-durable selection before submission', async () => {
        const h = harness(); h.api.diagnosticsDialog(); input(h, 'New diagnostic JSON file').value = '/report.json'; input(h, 'Diagnostic job IDs (optional)').value = 'operator free text';
        await submit(h); assert(h.node('dialog-error').textContent.includes('durable job IDs')); assert.equal(posted(h, 'export_diagnostics').length, 0);
        input(h, 'Diagnostic job IDs (optional)').value = ''; input(h, 'New diagnostic JSON file').value = ''; await submit(h); assert(h.node('dialog-error').textContent.includes('new diagnostic file'));
    });
    await check('SQL and finalization idle progress report counter age without inventing an I/O stall or ETA', async () => {
        const h = harness(), text = h.api.progressText({ state: 'RUNNING', progress: { phase: 'Finalizing SQL', unit: 'items', done: 0, idle_seconds: 20, elapsed_seconds: 21, eta_seconds: null } });
        assert(text.includes('no counter update')); assert(!text.includes('I/O')); assert(!text.includes('ETA'));
    });
    await check('Worker checkpoint and stale durable evidence remain distinct from a service response', async () => {
        const h = harness(), text = h.api.jobEvidence({ state: 'RUNNING', durable_status_stale: true, coordinator_responded_at: 'now', progress_source: 'WORKER_MEMORY', progress: { liveness: { worker_checkpoint_age_seconds: 15, counter_age_seconds: 31 } } });
        assert(text.includes('service is still responding')); assert(text.includes('current worker')); assert(text.includes('checkpoint age in this snapshot: 15s')); assert(text.includes('Counter age: 31s')); assert(!text.includes('I/O'));
        const limited = h.api.jobEvidence({ state: 'WAITING', arguments_omitted: true });
        assert(limited.includes('saved arguments'));
        const terminal = h.api.jobEvidence({ state: 'COMPLETE', details_incomplete: true, progress_source: 'CACHED_DURABLE' }); assert(terminal.includes('completion is awaiting a fresh read')); assert(!terminal.includes('current worker'));
    });
    await check('A terminal cached status cannot resolve a waiter before complete durable details arrive', async () => {
        const h = harness(), progress = { phase: 'Done', unit: 'items', done: 1, total: 1, elapsed_seconds: 1, idle_seconds: 0 }, task = { id: 'awaited', action: 'scan', state: 'COMPLETE', progress };
        let resolved = null, fresh = false; h.api.waitingTasks.set(task.id, { resolve: value => { resolved = value; }, reject: error => { throw error; } });
        h.respond(url => url === '/api/tasks' ? [task] : fresh ? { ...task, result: { snapshot_id: 'saved' } } : { ...task, durable_status_stale: true, details_incomplete: true });
        await h.api.polling(); assert.equal(resolved, null); assert(h.api.waitingTasks.has(task.id)); assert(h.node('connection-state').textContent.includes('awaiting durable details'));
        fresh = true; await h.api.polling(); assert.equal(resolved.result.snapshot_id, 'saved'); assert.equal(h.api.waitingTasks.size, 0);
    });
    await check('A refresh failure cannot promote a waiting collection to completed', async () => {
        const h = harness();
        h.respond(url => {
            if (readAction(url) === 'status') throw new Error('connection lost');
            return baseRead(url);
        });
        h.respondWork(() => ({ execution_state: 'WAITING', state: 'WAITING_MEDIA', published: false, session: '/session', output: '/restored', packages: 1, expected_packages: 2 }));
        const result = await h.api.work('collection_restore', { bundles: ['/a'], output: '/restored' }, h.api.showCollectionRecovery);
        assert.equal(result.state, 'WAITING_MEDIA');
        const notice = h.node('notice').textContent;
        assert(notice.includes('waiting for required media') && notice.includes('Refresh'), notice);
        assert(!notice.includes('completed'), notice);
        assert.equal(posted(h, 'collection_restore').length, 1);
    });
    await check('Partial collection WAITING results reach the session renderer without claiming completion', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork(() => ({ execution_state: 'WAITING', state: 'WAITING_MEDIA', published: false, session: '/session', output: '/restored', packages: 1, expected_packages: 2 }));
        const result = await h.api.work('collection_restore', { bundles: ['/a'], output: '/restored' }, h.api.showCollectionRecovery);
        assert.equal(result.state, 'WAITING_MEDIA'); assert(h.node('collection-result').textContent.includes('Collection waiting for media')); assert(h.node('notice').textContent.includes('waiting for required media')); assert(!h.node('notice').textContent.includes(': complete'));
    });
    await check('Retention requires an explicit copy policy and a separate permanent-removal choice', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => ({ ...args, approval: 'retention-current', original_path: '/staging', quarantine_path: '/quarantine', reclaim_bytes: 123 }));
        h.api.stagingRetentionDialog({ id: 'build', path: '/staging' }); await submit(h); assert(h.node('dialog-error').textContent.includes('explicit minimum')); assert.equal(posted(h, 'preflight_staging_retire').length, 0);
        const action = input(h, 'Staging retention action'); action.value = 'reclaim'; action.listeners.change[0](); input(h, 'Minimum qualifying independent copies').value = '2'; input(h, 'Qualifying replica IDs').value = 'replica-one replica-two';
        await submit(h); assert(h.node('dialog-error').textContent.includes('permanent staging removal')); assert.equal(posted(h, 'preflight_staging_retire').length, 0);
        descendants(h.node('dialog-body'), 'INPUT').find(node => node.type === 'checkbox').checked = true; await submit(h);
        assert.deepEqual(posted(h, 'preflight_staging_retire')[0].args, { build_id: 'build', action: 'reclaim', minimum_copies: 2, replica_ids: ['replica-one', 'replica-two'] }); assert(h.node('dialog-body').textContent.includes('cannot be undone'));
    });
    await check('Undo retirement omits a new replica policy and never accepts stale review over a newer dialog', async () => {
        const h = harness(); let release; h.respond(baseRead); h.respondWork((action, args) => new Promise(resolve => { release = () => resolve({ ...args, approval: 'old-review', original_path: '/staging' }); }));
        h.api.stagingRetentionDialog({ id: 'build', path: '/staging' }); const action = input(h, 'Staging retention action'); action.value = 'undo'; action.listeners.change[0]();
        const pending = submit(h); await new Promise(resolve => setImmediate(resolve)); h.api.dialog('Newer operator choice', new Element('p'), '', null); release(); await pending;
        assert.deepEqual(posted(h, 'preflight_staging_retire')[0].args, { build_id: 'build', action: 'undo' }); assert.equal(h.node('dialog-title').textContent, 'Newer operator choice'); assert.equal(posted(h, 'staging_retire').length, 0);
    });
    await check('Transport image creation retains explicit volumes and routes through current preflight', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => ({ ...args, approval: 'image-current', volumes: [{ id: 'First <image>', path: '/new-image/long literal path/\u96ea', groups: ['one', 'two'], required_bytes: 5000, image_required_bytes: 6000, capacity: 10000000, reserve: 1000 }, { id: 'Second image', path: '/second-image', groups: ['three'], required_bytes: 7000, image_required_bytes: 8000, capacity: 20000000, reserve: 2000 }], image_required_bytes: 14000 }));
        await h.node('transport-write').onclick(); input(h, 'Staged archive sets (one path per line)').value = '/one\n/two'; input(h, 'Image 1 directory').value = '/new-image'; input(h, 'Image 1 capacity (bytes)').value = '10000000';
        await submit(h); assert.deepEqual(posted(h, 'preflight_transport_write')[0].args, { bundles: ['/one', '/two'], media: [{ id: 'Volume 1', path: '/new-image', capacity: 10000000, reserve: 0 }] }); assert.equal(posted(h, 'transport_write').length, 0); assert(h.node('dialog-body').textContent.includes('including sidecars'));
        const cards = descendants(h.node('dialog-body'), 'SECTION').filter(node => node.className === 'transport-volume');
        assert.equal(cards.length, 2); assert.equal(descendants(h.node('dialog-body'), 'TABLE').length, 0);
        assert.equal(descendants(cards[0], 'H4')[0].textContent, 'Image: First <image>');
        assert.deepEqual(descendants(cards[0], 'DT').map(node => node.textContent), ['Directory', 'Complete groups', 'Tape bytes', 'Disk space including sidecars', 'Native capacity', 'Reserved tape capacity', 'Native budget after reserve']);
        const firstValues = descendants(cards[0], 'DD').map(node => node.textContent);
        assert.equal(firstValues[0], '/new-image/long literal path/\u96ea'); assert.equal(firstValues[1], '2');
        assert(firstValues[2].includes('5 KB')); assert(firstValues[3].includes('6 KB')); assert(firstValues[4].includes('10 MB')); assert(firstValues[5].includes('1 KB')); assert(firstValues[6].includes('10 MB'));
        assert.equal(descendants(cards[1], 'DD')[0].textContent, '/second-image');
        await submit(h); assert.equal(posted(h, 'transport_write')[0].args.approval, 'image-current');
    });
    await check('Native write starts with separate opt-ins off and never submits until both are selected', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => ({ ...args, approval: 'native-current', device: { identity: {} } }));
        await h.node('tape-write').onclick(); const checks = descendants(h.node('dialog-body'), 'INPUT').filter(node => node.type === 'checkbox'); assert.equal(checks.length, 2); assert(checks.every(node => !node.checked));
        input(h, 'Tape device').value = '/fixture/missing-device'; input(h, 'Drive serial').value = 'drive'; input(h, 'Cartridge serial').value = 'medium'; input(h, 'Transport image directory').value = '/image';
        await submit(h); assert(h.node('dialog-error').textContent.includes('experimental')); assert.equal(posted(h, 'preflight_tape_write').length, 0);
        checks[1].checked = true; await submit(h); assert(h.node('dialog-error').textContent.includes('empty cartridge')); assert.equal(posted(h, 'preflight_tape_write').length, 0);
        checks[0].checked = true; await submit(h); assert.deepEqual(posted(h, 'preflight_tape_write')[0].args, { device: '/fixture/missing-device', expected_drive_serial: 'drive', expected_medium_serial: 'medium', experimental: true, image: '/image', blank_medium: true }); assert.equal(posted(h, 'tape_write').length, 0);
    });
    await check('Native capture requires a bounded budget and retains explicit no-rewind behavior', async () => {
        const h = harness(); h.respond(baseRead); h.respondWork((action, args) => ({ ...args, approval: 'capture-current', device: { identity: {} } }));
        await h.node('tape-capture').onclick(); input(h, 'Tape device').value = '/fixture/missing-device'; input(h, 'Drive serial').value = 'drive'; input(h, 'Cartridge serial').value = 'medium'; input(h, 'Capture image directory').value = '/new-image'; input(h, 'Maximum tape bytes').value = '0';
        descendants(h.node('dialog-body'), 'INPUT').filter(node => node.type === 'checkbox')[1].checked = true; await submit(h); assert(h.node('dialog-error').textContent.includes('10240')); assert.equal(posted(h, 'preflight_tape_capture').length, 0);
        input(h, 'Maximum tape bytes').value = '10000000'; await submit(h); assert.equal(posted(h, 'preflight_tape_capture')[0].args.rewind, false); assert(h.node('dialog-body').textContent.includes('changes tape position'));
    });
    await check('Retired builds expose undo/reclaim while reclaimed builds expose evidence only', async () => {
        const h = harness(); h.api.S.builds = [{ id: 'retired', state: 'RETIRED', path: '/quarantine', plan_id: plan.id }, { id: 'gone', state: 'RECLAIMED', path: '/missing', plan_id: plan.id }]; h.api.renderBuilds();
        const rows = h.node('build-rows').children; assert.deepEqual(descendants(rows[0], 'BUTTON').map(button => button.textContent), ['Retention…', 'Evidence']); assert.deepEqual(descendants(rows[1], 'BUTTON').map(button => button.textContent), ['Evidence']);
        h.api.stagingRetentionDialog(h.api.S.builds[0]); assert.equal(input(h, 'Staging retention action').value, 'undo'); assert.equal(input(h, 'Staging retention action').children.length, 2);
    });
    await check('Batch editor retains exact frozen selections and reviews before any copy', async () => {
        const h = harness(), receipt = selectionReceipt('plan-one', {}, { package_count: 15000 }), targets = [{ id: 'dest-a', label: 'First disk', kind: 'disk', enabled: true }, { id: 'dest-b', label: 'Second disk', kind: 'disk', enabled: true }];
        let manifest;
        h.respond(url => readAction(url) === 'destinations' ? targets : baseRead(url));
        h.respondWork((action, args) => {
            if (action === 'batch_plan') { manifest = { format: 'ArchivistReplicationBatch/1', id: 'batch-one', label: args.label, purpose: args.purpose, items: args.copies.map((item, ordinal) => ({ id: 'item-' + ordinal, intent: item, source: { bundle: item.bundle, package_count: receipt.package_count }, destination: { id: item.destination } })) }; return { manifest }; }
            if (action === 'preflight_batch_copy') return { batch_id: manifest.id, label: manifest.label, purpose: manifest.purpose, ready: 1, waiting: 1, failed: 0, approval: 'current-review', items: [{ ordinal: 0, destination_id: 'dest-a', state: 'READY', mode: 'copy', source_evidence: { bundle: '/source', package_count: 15000, package_object_bytes: 12345 }, required_bytes: 20000 }, { ordinal: 1, destination_id: 'dest-b', state: 'WAITING', source_evidence: { bundle: '/source', package_count: 15000 }, error: { code: 'DEST_OFFLINE', message: 'Attach second disk' } }] };
            throw new Error('Unexpected write ' + action);
        });
        await h.api.batchDialog({ bundle: '/source', selection: receipt });
        await descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Add copy target').listeners.click[0]();
        input(h, 'Batch destination').value = 'dest-b';
        await descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Add copy target').listeners.click[0]();
        assert.equal(posted(h, 'batch_plan').length, 0);
        input(h, 'Batch purpose').value = 'migrate'; await submit(h);
        assert.equal(posted(h, 'batch_copy').length, 0);
        assert.deepEqual(posted(h, 'batch_plan')[0].args.copies, [{ destination: 'dest-a', bundle: '/source', selection: receipt }, { destination: 'dest-b', bundle: '/source', selection: receipt }]);
        assert.equal(posted(h, 'batch_plan')[0].args.purpose, 'migrate');
        assert.deepEqual(posted(h, 'preflight_batch_copy')[0].args.manifest, manifest);
        assert(h.node('dialog-body').textContent.includes('1 ready · 1 waiting · 0 failed'));
        assert(h.node('dialog-body').textContent.includes('Attach second disk'));
        assert(h.node('dialog-body').textContent.includes('Source archives remain retained'));
        assert.equal(h.node('dialog-submit').textContent, 'Confirm replication batch');
    });
    await check('Batch draft refuses an empty explicit scope and duplicate target without broadening selection', async () => {
        const h = harness(); h.respond(url => readAction(url) === 'destinations' ? [{ id: 'dest-a', kind: 'disk', label: 'A' }] : baseRead(url));
        await h.api.batchDialog({ bundle: '/archive' });
        input(h, 'Batch package scope').value = 'ids';
        const add = descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Add copy target');
        await add.listeners.click[0](); assert(h.node('notice').textContent.includes('at least one package')); assert.equal(posted(h, 'batch_plan').length, 0);
        input(h, 'Batch package IDs').value = 'P000002'; await add.listeners.click[0](); await add.listeners.click[0]();
        assert(h.node('notice').textContent.includes('already in the batch'));
        assert.equal(descendants(h.node('dialog-body'), 'BUTTON').filter(node => /^Remove target/.test(node.textContent)).length, 1);
    });
    await check('Large replication drafts retain off-page targets without rendering the entire collection', async () => {
        const h = harness(); h.respond(baseRead);
        await h.api.batchDialog({bundle:'/one'});
        const field = input(h, 'Registered destination ID');
        for (let i = 1; i <= 257; i++) {
            field.value = 'drive-' + i;
            await clickIn(h, 'dialog-body', 'Add copy target');
        }
        assert(h.node('dialog-body').textContent.includes('257 exact copy items'));
        const removals = () => descendants(h.node('dialog-body'), 'BUTTON').filter(b => /^Remove target /.test(b.textContent));
        assert.equal(removals().length, 57);
        await clickIn(h, 'dialog-body', 'Previous');
        assert.equal(removals().length, 100);
        await clickIn(h, 'dialog-body', 'Remove target 101');
        field.value = 'drive-1'; await clickIn(h, 'dialog-body', 'Add copy target');
        assert(h.node('notice').textContent.includes('already in the batch'));
        field.value = 'drive-101'; await clickIn(h, 'dialog-body', 'Add copy target');
        assert(h.node('dialog-body').textContent.includes('257 exact copy items'));
        assert.equal(removals().length, 57);
        assert.equal(posted(h, 'batch_plan').length, 0);
    });
    await check('Offline catalogue selections explain receipt boundaries without broadening scope', async () => {
        const h = harness(), receipt = selectionReceipt('plan-one', {}, { package_count: 15000 });
        h.respond(url => readAction(url) === 'destinations' ? [{ id: 'dest-a', kind: 'disk', label: 'A' }] : baseRead(url));
        await h.api.batchDialog({ catalogue_id: 'catalogue-one', selection: receipt });
        assert(h.node('dialog-body').textContent.includes('all cached packages or explicit package IDs'));
        const add = descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Add copy target');
        await add.listeners.click[0]();
        assert(h.node('notice').textContent.includes('require an attached archive-set path'));
        assert.equal(input(h, 'Batch package scope').value, 'receipt');
        assert.equal(input(h, 'Frozen batch selection JSON').value, JSON.stringify(receipt));
        assert.equal(descendants(h.node('dialog-body'), 'BUTTON').filter(node => /^Remove target/.test(node.textContent)).length, 0);
        assert.equal(posted(h, 'batch_plan').length, 0);
        input(h, 'Batch package scope').value = 'ids'; input(h, 'Batch package IDs').value = 'P000002'; await add.listeners.click[0]();
        assert.equal(descendants(h.node('dialog-body'), 'BUTTON').filter(node => /^Remove target/.test(node.textContent)).length, 1);
    });
    await check('A cancelled batch dialog cannot open a stale review after planning finishes', async () => {
        const h = harness(); let release; const pending = new Promise(resolve => { release = resolve; });
        h.respond(url => readAction(url) === 'destinations' ? [{ id: 'dest-a', kind: 'disk', label: 'A' }] : baseRead(url));
        h.respondWork((action) => { assert.equal(action, 'batch_plan'); return pending; });
        await h.api.batchDialog({ bundle: '/archive' });
        await descendants(h.node('dialog-body'), 'BUTTON').find(node => node.textContent === 'Add copy target').listeners.click[0]();
        const operation = submit(h); await new Promise(resolve => setImmediate(resolve));
        h.api.dialog('Another operation', 'Keep this current dialog', '', null);
        release({ manifest: { format: 'ArchivistReplicationBatch/1', id: 'late-plan' } }); await operation;
        assert.equal(h.node('dialog-title').textContent, 'Another operation'); assert.equal(posted(h, 'preflight_batch_copy').length, 0); assert.equal(posted(h, 'batch_copy').length, 0);
    });
    await check('Saved batch manifests retain exact identities and receive fresh approval', async () => {
        const h = harness(), manifest = { format: 'ArchivistReplicationBatch/1', id: 'batch-saved', label: 'Saved', purpose: 'duplicate', items: [] };
        h.respond(baseRead); h.respondWork((action, args) => ({ batch_id: args.manifest.id, label: 'Saved', purpose: 'duplicate', ready: 0, waiting: 0, failed: 0, items: [], approval: 'fresh' }));
        h.api.savedBatchDialog(); input(h, 'Saved batch manifest JSON').value = JSON.stringify({ manifest, approval: 'old-imported-value' });
        await submit(h); assert.deepEqual(posted(h, 'preflight_batch_copy')[0].args, { manifest }); assert.equal(posted(h, 'batch_copy').length, 0);
    });
    await check('Batch history and catalogue pages remain bounded and inspect offline evidence only', async () => {
        const h = harness(); h.respond(url => {
            const action = readAction(url), args = readArgs(url);
            if (action === 'batches') return { rows: [{ id: 'old-batch', state: 'WAITING', label: 'Older batch', local_authority: 1 }], total: 151 };
            if (action === 'catalogue_packages') return { rows: [{ package_id: 'P000101', source_namespace: 'older', codec: 'none', preservation: 'apple-forks-v1', members: 8, logical_bytes: 88, objects: [{}, {}] }], total: 151, source_accessed: false };
            return baseRead(url);
        });
        await h.api.loadBatches(100); assert.equal(readArgs(h.requests[0]).offset, 100); assert(h.node('batch-pages').textContent.includes('101–151'));
        await h.api.cataloguePackages('offline-catalogue', 100); assert.deepEqual(readArgs(h.requests[1]), { catalogue_id: 'offline-catalogue', limit: 100, offset: 100 });
        assert(h.node('catalogue-package-list').textContent.includes('No source payloads are read'));
        assert(h.node('catalogue-package-list').textContent.includes('apple-forks-v1')); assert.equal(posted(h, 'catalogue_adopt').length, 0);
    });
    await check('Browse offline paths one page at a time without trusting or applying the old location', async () => {
        const h = harness(), area = 'catalogue-package-list', id = 'offline-set', prefix = 'source/%_', path = prefix + ' one ';
        h.respond(url => {
            if (readAction(url) === 'catalogue_packages') return { rows: [], total: 0 };
            if (readAction(url) === 'catalogue_members') {
                const args = readArgs(url);
                assert.equal(args.catalogue_id, id); assert.equal(args.prefix, prefix); assert.equal(args.limit, 100);
                return { root: '/last-seen', state: 'HISTORICAL', rows: [{ name: args.after ? prefix + 'two' : path, kind: 'file', size: 0, package_id: 'P000012', package_object_bytes: 128 }], next_after: args.after ? null : path };
            }
            return baseRead(url);
        });
        await h.api.cataloguePackages(id);
        input(h, 'Stored path prefix', area).value = prefix;
        await clickIn(h, area, 'Find recorded names');
        assert(h.node(area).textContent.includes('/last-seen')); assert(h.node(area).textContent.includes('HISTORICAL'));
        await clickIn(h, area, 'Next recorded names');
        assert(h.node(area).textContent.includes(prefix + 'two'));
        await clickIn(h, area, 'First recorded names');
        h.node('collection-mode').value = 'continue';
        await clickIn(h, area, 'Add to collection restore'); assert.equal(h.node('collection-members').value, '');
        h.node('collection-mode').value = 'new'; h.node('collection-roots').value = '/fresh';
        await clickIn(h, area, 'Add to collection restore');
        assert.equal(h.node('collection-members').value, path); assert.equal(h.node('collection-roots').value, '/fresh');
        assert.equal(h.node('collection-catalogues').value, id);
        h.node('collection-output').value = '/new';
        assert.deepEqual(Array.from(h.api.collectionRestoreArgs().catalogue_ids), [id]);
        assert.equal(h.api.S.view, 'restore'); assert.equal(h.requests.some(row => row.url === '/api/task'), false);
    });
    await check('Sparse offline searches resume through empty pages with exact filter values', async () => {
        const h = harness(), area = 'catalogue-package-list';
        let resume, pages = 0;
        h.respond(url => {
            if (readAction(url) === 'catalogue_packages') return { rows: [], total: 0 };
            if (readAction(url) === 'catalogue_members') {
                const args = readArgs(url); pages++;
                assert.deepEqual(args.criteria, { query: 'PICTURE', min_bytes: '100000000000000001' });
                if (!args.after) return { rows: [], examined: 25, next_after: 'a' };
                assert.equal(args.after, 'a');
                if (pages === 2) return new Promise(resolve => { resume = resolve; });
                return { root: '/old', state: 'HISTORICAL', rows: [{ name: 'picture', kind: 'file', size: 1, package_id: 'P1000000', package_object_bytes: 1234 }] };
            }
            return baseRead(url);
        });
        await h.api.cataloguePackages('cat');
        input(h, 'Filename or path contains', area).value = 'PICTURE';
        input(h, 'Minimum size in bytes', area).value = '100000000000000001';
        const search = clickIn(h, area, 'Find recorded names');
        await new Promise(resolve => setImmediate(resolve));
        await clickIn(h, area, 'Pause search');
        resume({ rows: [], examined: 2, next_after: 'c' }); await search;
        assert(h.node(area).textContent.includes('Search paused.'));
        await clickIn(h, area, 'Continue search');
        assert(h.node(area).textContent.includes('P1000000')); assert.equal(pages, 3);
    });
    await check('Large reviews and results keep each target accessible with bounded rendering', async () => {
        const h = harness();
        const items = Array.from({length:201}, (_, ordinal) => ({
            ordinal, destination_id:'disk-' + ordinal, state:'COMPLETE',
            result:{replica_id:'copy-' + ordinal},
            source_evidence:{bundle:'/sealed-' + ordinal, package_count:1}
        }));
        const record = {id:'copies', label:'Real targets', local_authority:1, state:'COMPLETE', items};
        const review = {
            batch_id:'copies', label:record.label, items, ready:201, waiting:0, failed:0, approval:'current',
            write_targets:items.map(item => ({role:'archive', path:'/disk/' + item.ordinal, scope:'subtree'}))
        };
        h.respond(url => readAction(url) === 'batch' ? record : readAction(url) === 'batch_history' ? { rows:[], total:0 } : baseRead(url));
        h.respondWork(action => action === 'preflight_batch_copy' ? review : {});
        const manifest = { id:record.id, items:items.map(item => ({destination:item.destination_id})) };
        await h.api.reviewBatch({manifest});
        const body = h.node('dialog-body');
        assert.equal(descendants(body, 'H4').filter(el => el.textContent.startsWith('Target ')).length, 100);
        assert(!body.textContent.includes('/disk/200'));
        await clickIn(h, 'dialog-body', 'Next write targets');
        await clickIn(h, 'dialog-body', 'Next write targets');
        assert(body.textContent.includes('/disk/200'));
        assert(body.textContent.includes('Target 1 · disk-0'));
        await clickIn(h, 'dialog-body', 'Next copy targets');
        await clickIn(h, 'dialog-body', 'Next copy targets');
        assert(body.textContent.includes('Target 201 · disk-200'));
        assert.equal(posted(h, 'batch_copy').length, 0);
        await submit(h);
        const calls = posted(h, 'batch_copy');
        assert.equal(calls.length, 1);
        assert.deepEqual(calls[0].args.manifest, manifest);
        assert.equal(calls[0].args.approval, 'current');
        await h.api.showBatch('copies');
        const panels = h.node('batch-items');
        assert.equal(descendants(panels, 'H4').length, 100);
        assert(h.node('batch-facts').textContent.includes('201 of 201'));
        const detail = descendants(h.node('batch-facts'), 'DETAILS')[0];
        assert.equal(descendants(detail, 'PRE')[0].textContent, '');
        detail.open = true; detail.listeners.toggle[0]();
        assert.equal(JSON.parse(descendants(detail, 'PRE')[0].textContent).items.length, 201);
        detail.open = false; detail.listeners.toggle[0]();
        assert.equal(descendants(detail, 'PRE')[0].textContent, '');
        await clickIn(h, 'batch-items', 'Next recorded targets');
        await clickIn(h, 'batch-items', 'Next recorded targets');
        assert.equal(descendants(panels, 'H4').length, 1);
        assert(panels.textContent.includes('copy-200'));
        assert.equal(posted(h, 'batch_copy').length, 1);
    });
    await check('A memory-limited batch history preserves the attempt and explains omitted detail', async () => {
        const h = harness();
        const rows = [{id:'step-one', arguments:{ordinal:8, attempt:2}, state:'FAILED', details_omitted:true},
            {id:'step-two', arguments:null, state:'WAITING', details_omitted:true}];
        h.respond(url => readAction(url) === 'batch' ? {id:'summary', state:'PARTIAL', details_omitted:true, next_action:'Free memory.'}
            : readAction(url) === 'batch_history' ? {rows, total:2} : baseRead(url));
        await h.api.showBatch('summary');
        const history = h.node('batch-history').textContent;
        assert(history.includes('FAILED') && history.includes('step-two') && history.includes('WAITING'));
        assert(history.includes('Free memory') && !history.includes('NaN'));
        assert(!h.node('batch-facts').textContent.includes('0 of 0'));
        assert(!h.node('batch-facts').textContent.includes('Exact batch'));
    });
    await check('Partial batch evidence retains successful target and presents reconciliation independently', async () => {
        const h = harness(), record = { id: 'partial', label: 'Partially copied', state: 'PARTIAL', local_authority: 1, needs_reconciliation: true, manifest: { items: [{ source: { bundle: '/source' } }, { source: { bundle: '/other' } }] }, items: [{ ordinal: 0, destination_id: 'one', state: 'COMPLETE', result: { path: '/one/replica', replica_id: 'replica-one', verification: { state: 'CONTENTS_VERIFIED' } } }, { ordinal: 1, destination_id: 'two', state: 'FAILED', error: { code: 'COPY_HASH', message: '<changed contents>' } }] };
        h.respond(url => readAction(url) === 'batch' ? record : readAction(url) === 'batch_history' ? { rows: [], total: 0 } : baseRead(url));
        await h.api.showBatch('partial'); assert(h.node('batch-facts').textContent.includes('1 of 2 targets recorded complete')); assert(h.node('batch-facts').textContent.includes('may be interrupted'));
        assert(h.node('batch-items').textContent.includes('replica-one')); assert(h.node('batch-items').textContent.includes('COPY_HASH: <changed contents>'));
        assert.equal(h.document.activeElement, h.node('batch-details')); assert.equal(h.requests.some(row => row.url === '/api/task'), false);
        h.api.S.tasks = [{ action: 'batch_copy', state: 'RUNNING' }];
        assert.throws(() => h.api.cancelBatchDialog(record), /Jobs/); await assert.rejects(h.api.reviewBatch({ batch_id: 'partial' }), /queued or running/);
        assert.equal(h.requests.some(row => row.url === '/api/task'), false);
    });
    await check('Archive adoption sends the chosen source and label once then exposes offline packages', async () => {
        const h = harness(); h.respond(url => ['catalogues', 'catalogue_packages'].includes(readAction(url)) ? { rows: [], total: 0 } : baseRead(url));
        h.respondWork((action, args) => { assert.equal(action, 'catalogue_adopt'); return { catalogue_id: 'catalogue-one', state: 'CATALOGUE_VERIFIED', packages: 7, object_count: 28, source_modified: false, local_source_plan_created: false }; });
        h.api.catalogueAdoptDialog(); input(h, 'Archive directory to catalogue').value = '/external/archive'; input(h, 'Catalogue label').value = 'External copy';
        await submit(h); assert.deepEqual(posted(h, 'catalogue_adopt')[0].args, { bundle: '/external/archive', label: 'External copy' }); assert.equal(posted(h, 'catalogue_adopt').length, 1);
        assert(h.node('catalogue-result').textContent.includes('7 packages · 28 sealed objects')); assert.equal(h.node('catalogue-details').hidden, false);
    });
    await check('Catalogue reverification preserves the current label and intentional label edits', async () => {
        const h = harness(), current = { id: 'catalogue-one', root: '/current/archive', detail: { label: 'Named external archive' } };
        h.respond(url => readAction(url) === 'catalogue' ? current : ['catalogues', 'catalogue_packages'].includes(readAction(url)) ? { rows: [], total: 0 } : baseRead(url));
        h.respondWork((action, args) => { assert.equal(action, 'catalogue_adopt'); return { catalogue_id: current.id, packages: 2, object_count: 6, root: args.bundle }; });
        await h.api.catalogueAdoptDialog({ id: current.id, root: '/previous/archive' });
        assert.equal(input(h, 'Archive directory to catalogue').value, current.root);
        assert.equal(input(h, 'Catalogue label').value, current.detail.label);
        await submit(h);
        assert.deepEqual(posted(h, 'catalogue_adopt')[0].args, { bundle: current.root, label: current.detail.label, catalogue_id: current.id });
        await h.api.catalogueAdoptDialog({ id: current.id, root: current.root });
        input(h, 'Catalogue label').value = 'Intentionally renamed'; await submit(h);
        assert.equal(posted(h, 'catalogue_adopt')[1].args.label, 'Intentionally renamed');
    });
    await check('Only the last reverify request can open and leaving the page cancels the lookup', async () => {
        for (const navigate of [false, true]) {
            const h = harness(), waiting = [];
            h.respond(url => readAction(url) === 'catalogue' ? new Promise(resolve => waiting.push(resolve)) : baseRead(url));
            h.api.view('archive');
            const first = h.api.catalogueAdoptDialog({ id: 'old' });
            const second = h.api.catalogueAdoptDialog({ id: 'current' });
            await new Promise(resolve => setImmediate(resolve));
            if (navigate) h.api.view('library');
            waiting[0]({ id: 'old', root: '/old', detail: { label: 'Older request' } });
            await first;
            assert(!h.node('dialog').hasAttribute('open'));
            waiting[1]({ id: 'current', root: '/current', detail: { label: 'Latest request' } });
            await second;
            assert.equal(h.node('dialog').hasAttribute('open'), !navigate);
            if (!navigate) assert.equal(input(h, 'Catalogue label').value, 'Latest request');
            assert.equal(posted(h, 'catalogue_adopt').length, 0);
        }
    });
    await check('A late catalogue-label lookup cannot replace a newer dialog', async () => {
        const h = harness(); let release; const pending = new Promise(resolve => { release = resolve; });
        h.respond(url => readAction(url) === 'catalogue' ? pending : baseRead(url));
        const opening = h.api.catalogueAdoptDialog({ id: 'catalogue-one', root: '/archive' });
        await new Promise(resolve => setImmediate(resolve));
        h.api.dialog('Another operation', 'Keep this current dialog', '', null);
        release({ id: 'catalogue-one', root: '/archive', detail: { label: 'Checked label' } }); await opening;
        assert.equal(h.node('dialog-title').textContent, 'Another operation');
        assert.equal(posted(h, 'catalogue_adopt').length, 0);
    });
    await check('History maintenance reviews private export and exact bounded job scope before compaction', async () => {
        const h = harness(), job = 'task-' + 'a'.repeat(16); h.respond(baseRead);
        h.respondWork((action, args) => {
            if (action === 'preflight_history_compact') return { ...args, records: 24, records_to_compact: 20, already_compacted_records: 4, bounded_prefix: true, contains_private_history: true, retains: ['attempts', 'results'], space_effect: 'SQLite pages become reusable; database file size need not shrink', approval: 'reviewed-private-export' };
            if (action === 'history_compact') return { path: args.output, sha256: 'b'.repeat(64), removed_progress_records: 20, retained_authoritative_history: true };
            throw new Error('Unexpected operation: ' + action);
        });
        h.api.historyMaintenanceDialog(); input(h, 'Progress history export file').value = '/exports/history.jsonl'; input(h, 'Completed or cancelled job IDs (optional)').value = job; input(h, 'Recent phases and steps to keep per job').value = '1';
        await submit(h); assert.deepEqual(posted(h, 'preflight_history_compact')[0].args, { output: '/exports/history.jsonl', keep_steps: 1, job_ids: [job] }); assert.equal(posted(h, 'history_compact').length, 0);
        assert(h.node('dialog-body').textContent.includes('20 records to compact')); assert(h.node('dialog-body').textContent.includes('private export')); assert(h.node('dialog-body').textContent.includes('bounded prefix'));
        await submit(h); assert.equal(posted(h, 'history_compact').length, 1); assert.equal(posted(h, 'history_compact')[0].args.approval, 'reviewed-private-export');
        assert(h.node('history-maintenance-result').textContent.includes('20 old progress records compacted'));
    });
    await check('History maintenance rejects zero retention and duplicate jobs before submission', async () => {
        const h = harness(); h.respond(baseRead); h.api.historyMaintenanceDialog();
        input(h, 'Progress history export file').value = '/export'; input(h, 'Recent phases and steps to keep per job').value = '0'; await submit(h); assert(h.node('dialog-error').textContent.includes('1 and 10,000'));
        input(h, 'Recent phases and steps to keep per job').value = '100'; input(h, 'Completed or cancelled job IDs (optional)').value = 'task-aaaaaaaaaaaaaaaa task-aaaaaaaaaaaaaaaa'; await submit(h); assert(h.node('dialog-error').textContent.includes('distinct')); assert.equal(posted(h, 'preflight_history_compact').length, 0);
    });
    await check('Batch target progress is separate from inner package and byte completion', async () => {
        const h = harness(), progress = { phase: 'Verify copy', unit: 'bytes', done: 100, total: 100, elapsed_seconds: 3, idle_seconds: 0, rate: 0, overall: { done: 2, total: 2, unit: 'packages' }, package: { id: 'P000002', index: 2, total: 2 }, batch: { id: 'batch-one', target_index: 1, total: 3, completed: 0, destination_id: 'dest-one' } };
        h.api.renderProgress({ id: 'task-one', action: 'batch_copy', state: 'RUNNING', progress });
        assert.equal(h.node('task-batch').hidden, false); assert(h.node('task-batch').textContent.includes('0 of 3 targets recorded complete')); assert(h.node('task-overall').textContent.includes('2 of 2 packages')); assert(h.node('task-package').textContent.includes('P000002'));
        h.api.renderProgress({ id: 'task-two', action: 'scan', state: 'COMPLETE', progress: { ...progress, batch: null } }); assert.equal(h.node('task-batch').hidden, true); assert.equal(h.node('task-batch').textContent, '');
    });
    if (!records.length) throw new Error('No GUI checks matched ' + match);
    if (match) {
        for (const record of records) console.log('PASS ' + record.check);
        return;
    }
    console.log(JSON.stringify({ method: 'Shipped JavaScript handlers in a minimal DOM; not browser/CSS/CSP qualification', checks: records, count: records.length }, null, 2));
})().catch(error => { console.error(error); process.exitCode = 1; });
