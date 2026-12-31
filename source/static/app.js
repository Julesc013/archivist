'use strict';
const $ = id => document.getElementById(id), token = document.querySelector('meta[name=ap20-token]').content;
const workspaceMeta = document.querySelector('meta[name=ap20-workspace]');
let workspaceGeneration = workspaceMeta ? workspaceMeta.content : '';
const PAGE_SIZE = 100;
const REPORT_ACTIONS = ['archive_verify', 'plan_review', 'estimates', 'duplicates', 'recovery_find', 'allocate', 'collection_allocate', 'staging_allocate', 'scan_diff', 'export_diagnostics', 'package_selection', 'freeze_allocation', 'batch_plan', 'history_review', 'history_inspect'];
const S = { status: null, doctor: null, scans: [], plans: [], builds: [], replicas: [], destinations: [], view: 'sources', scan: null, scanRecord: null, node: null, parent: null, treeOffset: 0, plan: null, planRecord: null, packages: [], package: null, packageRecord: null, packagePlan: null, packageOffset: 0, memberOffset: 0, selected: new Set(), members: new Set(), tasks: [], active: null, appearance: 'system', offsets: {}, more: {}, recoveryPackages: null, recoverySearch: null, recoveryOffset: 0, report: null, snapshotOffset: 0 };
const listButtons = { scans: 'scan-load-more', plans: 'plan-load-more', builds: 'build-load-more', replicas: 'replica-load-more' };
const waitingTasks = new Map();
const submittedWork = new Map(), readVersions = {}, pendingLists = {};
const submissionReceipts = new Map();
const LEGACY_RECEIPTS = 'Archivist.PendingSubmissions/1', RECEIPT_PREFIX = 'Archivist.PendingSubmission/2/';
let submissionSerial = 0;
let settingsRecord = null, settingsSchema = null, settingsDirty = false, settingsBusy = false;
const settingsInputs = new Map();
const scanSummaryCache = new Map();
let scanComparison = null;
let jobRows = [], jobOffset = 0, selectedJob = null;
const jobCards = new Map();
const replicaRowViews = new Map(), buildRowViews = new Map();
let selectedReplicaHistory = null, selectedBuildEvidence = null;
let jobPageControls = null;
let stagingPoolOffset = 0, mixedMediaRows = [];
let batchOffset = 0, catalogueOffset = 0, selectedBatch = null, selectedCatalogue = null;
const jobControls = new Set(), unconfirmedResumes = new Set();
let pollingTimer = null, pollingBusy = false, serviceStopped = false;
let lastWorker = null;
let workspaceVersion = 0;
function beginRead(key) { readVersions[key] = (readVersions[key] || 0) + 1; return { version: readVersions[key], workspace: workspaceVersion }; }
function currentRead(key, ticket) { return ticket.workspace === workspaceVersion && ticket.version === readVersions[key]; }
function el(tag, text, cls) { const e = document.createElement(tag); if (text !== undefined)
    e.textContent = String(text); if (cls)
    e.className = cls; return e; }
function clear(e) { e.textContent = ''; return e; }
// HTTP uses decimal strings above the safe integer boundary. Keep the
// exact label and total, and round only the width of a rendered segment.
function byteAmount(n) {
    return Number.isSafeInteger(n) && n >= 0 || typeof n === 'string' && /^(0|[1-9][0-9]{0,38})$/.test(n);
}
// Canonical decimal strings compare by length first. Missing plan fields are automatic.
function moreBytes(left, right) {
    if (left === undefined || right === undefined) return false;
    const a = String(left), b = String(right);
    return a.length === b.length ? a > b : a.length > b.length;
}
function addBytes(left, right) {
    if (typeof left === 'number' && typeof right === 'number' && Number.isSafeInteger(left + right)) return left + right;
    const a = String(left), b = String(right);
    let sum = '', carry = 0;
    for (let i = a.length - 1, j = b.length - 1; i >= 0 || j >= 0 || carry; i--, j--) {
        const digit = (i >= 0 ? Number(a[i]) : 0) + (j >= 0 ? Number(b[j]) : 0) + carry;
        sum = String(digit % 10) + sum;
        carry = Math.floor(digit / 10);
    }
    return sum;
}
function size(value, compact = false) {
    if (typeof value === 'string' && /^[0-9]+$/.test(value) && !Number.isSafeInteger(Number(value))) return value + ' B';
    const bytes = Number(value);
    if (value === null || value === '' || !Number.isFinite(bytes)) return 'Unknown';
    function format(base, units) {
        let amount = bytes, unit = 0;
        while (amount >= base && unit < units.length - 1) {
            amount /= base;
            unit++;
        }
        return amount.toLocaleString(undefined, {maximumFractionDigits: 2}) + ' ' + units[unit];
    }
    const decimal = format(1000, ['B', 'KB', 'MB', 'GB', 'TB', 'PB']);
    if (compact || bytes < 1000) return decimal;
    return decimal + ' / ' + format(1024, ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']);
}
function byteLabel(value) { return size(value, true); }
// Use only this page of recorded rows. The picker also reaches zero-length,
// unknown and sub-pixel entries. Nothing here probes the attached storage.
function storageMap(id, basis, items, scope, activate) {
    const box = $(id), active = document.activeElement;
    const focus = active && box.contains(active) ? active.dataset.storageKey : null;
    const previous = box.dataset.selectedKey;
    clear(box); box.hidden = !items.length;
    if (!items.length) { delete box.dataset.selectedKey; return; }
    const measured = items.filter(item => byteAmount(item.bytes));
    const total = measured.reduce((value, item) => addBytes(value, item.bytes), 0);
    const summary = el('div', undefined, 'storage-summary'), track = el('div', undefined, 'storage-track');
    const picker = el('select'), detail = el('div', undefined, 'storage-detail');
    const buttons = new Map();
    picker.setAttribute('aria-label', 'Locate an entry · ' + basis);
    picker.dataset.storageKey = 'picker';
    track.setAttribute('role', 'group'); track.setAttribute('aria-label', basis);
    const label = item => item.label + ' · ' + (byteAmount(item.bytes) ? byteLabel(item.bytes) : 'Size unknown');
    const entry = key => items.find(item => String(item.key) === key);
    const selected = () => entry(box.dataset.selectedKey);
    const caption = () => selected() ? label(selected()) : scope + (items.length > measured.length ? ' · ' + (items.length - measured.length) + ' unknown sizes omitted' : '');
    const choose = item => {
        const key = String(item.key);
        box.dataset.selectedKey = key; picker.value = key; detail.textContent = label(item);
        buttons.forEach((node, name) => node.setAttribute('aria-pressed', String(name === key)));
        return activate(item);
    };
    const start = el('option', 'Locate an entry…'); start.value = ''; start.disabled = true; picker.append(start);
    for (const item of items) {
        const option = el('option', label(item)); option.value = String(item.key); picker.append(option);
    }
    for (const item of measured) {
        if (!Number(item.bytes) || !Number(total)) continue;
        const key = String(item.key), segment = button('', () => choose(item), 'storage-segment');
        segment.dataset.storageKey = key;
        segment.style.flexGrow = String(item.bytes / total * 10000);
        segment.title = label(item) + ' (' + item.bytes.toLocaleString() + ' bytes)';
        segment.setAttribute('aria-label', segment.title);
        segment.setAttribute('aria-pressed', String(key === previous));
        segment.tabIndex = -1; // The adjacent native picker is the single keyboard stop.
        segment.addEventListener('mouseenter', () => { detail.textContent = label(item); });
        segment.addEventListener('mouseleave', () => { detail.textContent = caption(); });
        buttons.set(key, segment); track.append(segment);
    }
    picker.value = selected() ? previous : '';
    if (!selected()) delete box.dataset.selectedKey;
    picker.onchange = safe(() => { const item = entry(picker.value); if (item) return choose(item); });
    detail.textContent = caption();
    const title = basis + ' · ' + (measured.length ? byteLabel(total) : 'Size unknown');
    summary.append(el('strong', title), picker); box.append(summary);
    if (Number(total)) box.append(track);
    box.append(detail);
    if (focus === 'picker') picker.focus();
    else if (buttons.has(focus)) buttons.get(focus).focus();
}
function highlightStorageRow(rows, row) {
    for (const other of Array.from(rows.children)) other.classList.toggle('storage-focus', other === row);
    row.tabIndex = 0; row.focus();
    if (typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
function pageScope(offset, count, total) {
    return 'Entries ' + (offset + 1) + '–' + (offset + count) + ' of ' + total + ' · This page only';
}
function progressByteDetail(p) {
    if (p.unit !== 'bytes' || !Number.isFinite(p.done)) return '';
    return p.done.toLocaleString() + ' bytes processed' + (Number.isFinite(p.total) ? ' of ' + p.total.toLocaleString() + ' bytes' : ' · total not yet measured');
}
function duration(n) { if (n === null || n === undefined)
    return '—'; if (n < 60)
    return `${Math.round(n)}s`; if (n < 3600)
    return `${Math.floor(n / 60)}m ${Math.round(n % 60)}s`; return `${Math.floor(n / 3600)}h ${Math.floor(n % 3600 / 60)}m`; }
function notice(text, error = false) {
    const box = $('notice'), bar = $('notice-bar');
    box.hidden = bar.hidden = false; box.className = bar.className = error ? 'error' : '';
    delete box.dataset.stopJob;
    box.textContent = text;
    // The frame keeps notices visible at normal sizes. In document-flow
    // windows make an operation error visible even when deep in a view.
    if (error && !$('app-shell').hidden && !dialogOpen() && typeof bar.scrollIntoView === 'function') bar.scrollIntoView({ block: 'nearest' });
}
$('notice-dismiss').onclick = () => { $('notice-bar').hidden = true; $('notice').hidden = true; };
const READ_TIMEOUT_MS = 5000, WRITE_RESPONSE_TIMEOUT_MS = 15000, MAX_PENDING_READS = 16;
const pendingReads = new Set();
function requestProblem(code, message) { const error = new Error(message); error.code = code; return error; }
async function request(url, body, policy = {}) {
    const generation = workspaceGeneration, readOnly = body === undefined || policy.passive === true;
    const payload = body === undefined ? undefined : JSON.stringify(body);
    if (readOnly && Array.from(pendingReads).some(entry => entry.expired && entry.generation === generation && entry.url === url && entry.payload === payload)) throw requestProblem('READ_PENDING', 'The previous read is still pending. Status is stale; no overlapping read was started.');
    if (readOnly && pendingReads.size >= MAX_PENDING_READS) throw requestProblem('READ_BUSY', 'The bounded read queue is waiting for earlier requests. Status is stale.');
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const opts = { headers: { 'X-AP20-Token': token, 'X-AP20-Workspace': generation } };
    if (url === '/api/tasks') opts.headers['X-AP20-Desktop'] = '1';
    if (controller) opts.signal = controller.signal;
    if (body !== undefined) { opts.method = 'POST'; opts.headers['Content-Type'] = 'application/json'; opts.body = payload; }
    const entry = { generation, url, payload: readOnly ? payload : undefined, expired: false }; let timer;
    if (readOnly) pendingReads.add(entry);
    const exchange = (async () => {
        const response = await fetch(url, opts), value = await response.json();
        if (!response.ok || value.error && !value.id) {
            const error = new Error(value.error ? `${value.error.code}: ${value.error.message}` : `HTTP ${response.status}`);
            error.code = value.error ? value.error.code : 'HTTP'; error.status = response.status; error.detail = value.error || null;
            if (error.code === 'WORKSPACE_CHANGED' && generation === workspaceGeneration && !workspaceSwitching) stopUncertainWorkspace('The local service changed workspace. Reload this tab before more work. Existing work was not resubmitted.');
            throw error;
        }
        return value;
    })();
    // Keep the underlying read counted until it actually settles. A browser
    // without AbortController, or an uncooperative transport, cannot accumulate
    // an unbounded sequence of abandoned reads after each deadline.
    exchange.then(() => pendingReads.delete(entry), () => pendingReads.delete(entry));
    const deadline = new Promise((resolve, reject) => {
        timer = setTimeout(() => {
            entry.expired = true;
            const error = requestProblem(readOnly ? 'READ_TIMEOUT' : 'RESPONSE_TIMEOUT', readOnly ? 'The read exceeded its response deadline. Status is stale; reconnecting does not replay work.' : 'The response deadline expired. Acceptance is unknown; the operation may already be running. No work was resubmitted.');
            error.uncertain = !readOnly;
            reject(error);
            if (controller) { try { controller.abort(); } catch (ignored) { /* The original request stays counted until settled. */ } }
        }, policy.timeout || (readOnly ? READ_TIMEOUT_MS : WRITE_RESPONSE_TIMEOUT_MS));
    });
    try { return await Promise.race([exchange, deadline]); }
    finally { clearTimeout(timer); }
}
const read = (action, args = {}) => request('/api/read', { action, args }, { passive: true });
function readWorkspaceReview(path, protectedSources) {
    const body = { path };
    if (protectedSources.length) body.protected_sources = protectedSources;
    return request('/api/workspace-review', body, { passive: true });
}
const safe = fn => (...args) => Promise.resolve().then(() => fn(...args)).catch(e => notice(e.message, true));
function button(text, fn, cls) { const b = el('button', text, cls); b.type = 'button'; b.addEventListener('click', safe(fn)); return b; }
function exactRecord(record, title = 'Exact evidence record', defer = false) {
    const details = el('details'), body = el('pre');
    details.append(el('summary', title), body);
    if (defer) {
        details.addEventListener('toggle', () => {
            body.textContent = details.open ? JSON.stringify(record, null, 2) : '';
        });
    } else body.textContent = JSON.stringify(record, null, 2);
    return details;
}
function reportTable(headers, rows, stack = false) {
    const scroll = el('div', undefined, 'table-scroll'), table = el('table'), head = el('thead'), titles = el('tr'), body = el('tbody');
    scroll.tabIndex = 0; scroll.setAttribute('role', 'region'); scroll.setAttribute('aria-label', headers.join(' · '));
    headers.forEach(title => titles.append(el('th', title))); head.append(titles);
    if (stack) table.classList.add('stacked-report');
    rows.forEach(values => {
        const row = el('tr');
        values.forEach((value, index) => {
            const cell = el('td');
            if (stack) cell.setAttribute('data-label', headers[index]);
            if (value !== null && typeof value === 'object') cell.append(value);
            else cell.textContent = value === undefined || value === null ? '—' : String(value);
            row.append(cell);
        });
        body.append(row);
    });
    table.append(head, body); scroll.append(table); return scroll;
}
function closeContextPanel(id) {
    const panel = $(id); panel.hidden = true; clear(panel);
    if (panel.parentElement) panel.parentElement.classList.remove('has-evidence');
}
function openContextPanel(id, title, nodes, trigger = document.activeElement, focus = true) {
    const panel = $(id), workspace = workspaceVersion, heading = el('h3', title), content = el('div', undefined, 'context-content');
    heading.id = id + '-title'; heading.tabIndex = -1;
    const actions = el('div', undefined, 'toolbar');
    const context = { panel, content, heading,
        current: () => workspace === workspaceVersion && !panel.hidden && panel.contains(content),
        close: () => {
            if (!context.current()) return;
            closeContextPanel(id);
            if (context.onClose) context.onClose();
            if (trigger && document.documentElement.contains(trigger)) trigger.focus();
            else if (panel.parentElement) { const fallback = panel.parentElement.querySelector('button'); if (fallback) fallback.focus(); }
        } };
    actions.append(heading, button('Close ' + title.toLowerCase(), context.close, 'end'));
    content.append(...(Array.isArray(nodes) ? nodes : [nodes]));
    clear(panel).append(actions, content); panel.hidden = false;
    panel.setAttribute('aria-labelledby', heading.id);
    if (panel.parentElement) panel.parentElement.classList.add('has-evidence');
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(panel);
    if (focus) heading.focus();
    return context;
}
function contextTask(id, title, fields, submitText, action, argumentsNow, completed, trigger, scopeCurrent = () => true) {
    const status = el('p', '', 'review-note'), result = el('div');
    status.setAttribute('role', 'status'); result.setAttribute('aria-live', 'polite');
    const panel = openContextPanel(id, title, [...fields, status, result], trigger);
    const current = () => panel.current() && scopeCurrent();
    const needsReview = action === 'revise' || action === 'sample';
    // Review errors belong to this form. A correction must not leave a
    // second, stale banner or clear an unrelated service warning.
    if (needsReview) panel.content.addEventListener('input', () => {
        if (status.className === 'error') status.textContent = '';
    });
    const submit = button(submitText, async () => {
        if (submit.disabled || !current()) return;
        let args;
        try { args = argumentsNow(); } catch (error) { status.className = 'error'; status.textContent = error.message; return; }
        submit.disabled = true; status.className = 'review-note'; status.textContent = needsReview ? 'Checking your choices…' : 'Running the explicitly requested operation…';
        const inputs = Array.from(panel.content.querySelectorAll('input,select,textarea')).map(node => [node, node.disabled]);
        for (const [node] of inputs) node.disabled = true;
        try {
            const finish = async value => {
                if (!current()) return;
                status.className = 'muted';
                status.textContent = action === 'sample' ? 'Measurement saved in Jobs. The plan is unchanged.' : 'Result recorded in Jobs.';
                if (completed) await completed(value, result, args);
                if (action === 'sample' && current() && S.view === 'plan' && !dialogOpen()) {
                    const heading = $('sample-results').querySelector('h3');
                    if (heading && (document.activeElement === document.body ||
                        document.activeElement === trigger || panel.panel.contains(document.activeElement))) {
                        heading.tabIndex = -1;
                        heading.focus();
                        if (heading.scrollIntoView) heading.scrollIntoView({block: 'nearest'});
                    }
                }
            };
            if (needsReview) {
                await reviewAndRun(action, args, finish, () => current() && explanationKey(args) === explanationKey(argumentsNow()));
                if (current()) status.textContent = '';
            } else await work(action, args, finish);
        } catch (error) {
            if (current()) {
                status.textContent = error.message; status.className = 'error';
                if (needsReview && !error.uncertain && error.code !== 'WORKSPACE_CHANGED') {
                    if (typeof status.scrollIntoView === 'function') status.scrollIntoView({ block: 'nearest' });
                    return;
                }
            }
            notice(error.message, true);
        } finally {
            if (current()) { submit.disabled = false; for (const [node, disabled] of inputs) node.disabled = disabled; }
        }
    }, 'primary');
    const toolbar = el('div', undefined, 'toolbar');
    toolbar.append(submit, operationDetailsButton(action, argumentsNow, { current }));
    panel.content.insertBefore(toolbar, status);
    return panel;
}
function packageIds(value) {
    const ids = value.trim().split(/[\s,]+/).filter(Boolean);
    if (ids.some(id => !/^P\d{6,}$/.test(id))) throw new Error('Package IDs must look like P000001, separated by commas or spaces.');
    return Array.from(new Set(ids));
}
function optionalBytes(value, label) {
    if (!value.trim()) return null;
    const bytes = Number(value);
    if (!Number.isSafeInteger(bytes) || bytes < 0) throw new Error(label + ' must be a nonnegative whole number of bytes within JavaScript’s exact integer range.');
    return bytes;
}
const preservationLabels = { 'logical-files-v1': 'Ordinary files and paths', 'posix-user-xattrs-v1': 'Ordinary files + POSIX user xattrs', 'apple-forks-v1': 'Ordinary files + Apple resource forks / Finder metadata', 'windows-ads-v1': 'Ordinary files + Windows alternate data streams' };
function preservationOptions() {
    const definition = settingsSchema && settingsSchema.fields.find(item => item.key === 'defaults.build.preservation');
    const profiles = definition ? definition.choices : S.doctor && S.doctor.capabilities && S.doctor.capabilities.preservation_profiles;
    if (!Array.isArray(profiles) || !profiles.length || profiles.some(value => typeof value !== 'string')) throw new Error('Reload the backend preservation capabilities before selecting a profile.');
    return profiles.map(value => [value, preservationLabels[value] || value]);
}
function preservationChoice(title, value = 'logical-files-v1') {
    const options = preservationOptions();
    if (!options.some(option => option[0] === value)) throw new Error('The recorded preservation profile is unavailable in this backend. Check the profile and environment before continuing.');
    return select(title, options, value);
}
const nativeMetadataLabels = { native: 'Apply native forks and alternate streams', portable: 'Keep a portable metadata export', discard: 'Discard native metadata · accepts loss' };
function nativeMetadataPolicy(id) {
    const value = $(id).value || defaultOption('defaults.restore.native_metadata');
    if (!Object.prototype.hasOwnProperty.call(nativeMetadataLabels, value)) throw new Error('Choose a supported native metadata recovery policy.');
    return value;
}
function nativeMetadataText(policy) {
    return policy === 'portable' ? 'Preserves a portable export representation for later native recovery. Restored files do not receive their native forks or alternate streams in this run.' : policy === 'discard' ? 'Recorded native forks, alternate streams and associated native attributes will be discarded. This explicitly accepts metadata loss.' : 'Applies the recorded native metadata through compatible host APIs and checks it. An incompatible host or destination refuses; choose portable export explicitly if needed.';
}
function syncOperationChoices() {
    if (!S.status || !S.status.operational_settings) return;
    for (const id of ['restore-native-metadata', 'collection-native-metadata']) {
        if (!$(id).dataset.userChoice) $(id).value = defaultOption('defaults.restore.native_metadata');
        $(id + '-note').textContent = nativeMetadataText(nativeMetadataPolicy(id));
    }
    restoreOptionSummary();
    if (S.doctor && S.doctor.capabilities && S.doctor.capabilities.preservation_profiles) {
        const control = $('report-preservation'), value = control.dataset.userChoice ? control.value : defaultOption('defaults.build.preservation'), options = preservationOptions();
        clear(control); for (const [key, label] of options) { const option = el('option', label); option.value = key; control.append(option); }
        if (!options.some(option => option[0] === value)) { const option = el('option', value + ' · unavailable'); option.value = value; control.append(option); }
        control.value = value;
    }
}
for (const id of ['restore-native-metadata', 'collection-native-metadata']) $(id).addEventListener('change', () => { $(id).dataset.userChoice = 'true'; $(id + '-note').textContent = nativeMetadataText(nativeMetadataPolicy(id)); });
$('report-preservation').addEventListener('change', () => { $('report-preservation').dataset.userChoice = 'true'; });
function nativeMetadataReview(review) {
    const policy = review.native_metadata || review.intent && review.intent.native_metadata;
    if (!policy) return null;
    const panel = el('section', undefined, 'space-review'), requirements = review.native_metadata_requirements || {};
    panel.append(el('h3', 'Native metadata recovery'), el('p', nativeMetadataLabels[policy] || policy), el('p', nativeMetadataText(policy), policy === 'discard' ? 'error' : 'muted'));
    const rows = [['Recorded native stream contents', requirements.stream_bytes], ['Portable export metadata', requirements.portable_metadata_bytes], ['Additional native metadata allocation', requirements.allocation_bytes], ['Largest native metadata output', requirements.largest_file_bytes]].filter(row => row[1] !== undefined);
    if (rows.length) panel.append(reportTable(['Capacity component', 'Bytes'], rows.map(row => [row[0], size(row[1])])));
    return panel;
}
function nativeMetadataResult(result) {
    const representation = result.native_metadata_representation;
    if (!representation || representation === 'NOT_REQUESTED') return null;
    const panel = el('section', undefined, 'native-metadata-result'); panel.append(el('h3', 'Native metadata outcome'));
    if (representation === 'PORTABLE_EXPORT') panel.append(el('p', 'Portable metadata export preserved. Native forks and alternate streams were not applied to the restored files.', 'review-note'));
    else if (representation === 'DISCARDED') panel.append(el('p', 'Metadata loss accepted: recorded native forks, alternate streams and associated native attributes were discarded.', 'error'));
    else if (representation === 'NATIVE' && result.native_metadata_applied === true) panel.append(el('p', 'Native forks, alternate streams or native attributes were applied and verified through the compatible host APIs.', 'good'));
    else panel.append(el('p', 'Representation: ' + representation + '. Review the exact native metadata result before accepting preservation.', 'review-note'));
    return panel;
}
function storageReport(record) {
    const panel = el('section', undefined, 'storage-observation'), fs = record.filesystem || {}, facts = el('dl', undefined, 'review-facts');
    panel.append(el('h3', 'Storage observations'));
    const rows = [
        ['Requested path', record.requested_path],
        ['Observed directory', record.existing_ancestor],
        ['Filesystem', fs.name || 'unknown'],
        ['Evidence', fs.basis || 'unknown'],
        ['Read-only mount', record.read_only === true ? 'Yes' : record.read_only === false ? 'No · write access is checked during the operation' : 'Unknown'],
        ['Available bytes', record.free_bytes === null || record.free_bytes === undefined ? 'Unknown' : size(record.free_bytes)],
        ['Individual file limit', record.max_file_bytes === null || record.max_file_bytes === undefined ? 'Unknown · no limit has been established' : size(record.max_file_bytes)]
    ];
    for (const [label, value] of rows) if (value !== undefined && value !== null) facts.append(el('dt', label), el('dd', value));
    panel.append(facts);
    if (record.observation_scope === 'nearest_existing_ancestor') panel.append(el('p', 'This path does not exist yet. The observation describes its nearest existing ancestor; execution rechecks the actual output location.', 'review-note'));
    for (const warning of record.warnings || []) panel.append(el('p', warning.code + ': ' + warning.message, 'review-note'));
    panel.append(el('p', record.support_boundary || 'Read-only filesystem information does not establish publication, write permission, metadata fidelity or hardware durability.', 'muted'));
    panel.append(exactRecord(record, 'Exact storage evidence'));
    return panel;
}
function inspectStorage(input, role) {
    const panel = el('div', undefined, 'storage-inspector'), result = el('div'); let version = 0;
    result.setAttribute('aria-live', 'polite');
    const inspect = button('Inspect storage', async () => {
        const path = input.value.trim(), requestVersion = ++version, workspace = workspaceVersion, opened = dialogVersion;
        if (!path) throw new Error('Enter a path before inspecting storage.');
        inspect.disabled = true; clear(result).append(el('p', 'Reading filesystem information…', 'muted'));
        try {
            const record = await read('storage_inspect', { path, role });
            if (requestVersion !== version || workspace !== workspaceVersion || opened !== dialogVersion || path !== input.value.trim()) return;
            clear(result).append(storageReport(record));
            if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(result);
        } catch (error) {
            if (requestVersion === version && workspace === workspaceVersion && opened === dialogVersion) clear(result).append(el('p', error.message, 'error'));
        } finally { if (requestVersion === version) inspect.disabled = false; }
    });
    input.addEventListener('input', () => { version++; inspect.disabled = false; clear(result); });
    panel.append(inspect, operationDetailsButton('storage_inspect', () => ({ path: input.value.trim(), role }), { preserveForm: true, label: 'inspect storage' }), result); return panel;
}
function badge(value) {
    const state = String(value || 'UNKNOWN'), tone = /FAILED|BLOCKED|CORRUPT|ERROR|DEGRADED/.test(state) ? 'blocked'
        : /REVIEW|SMALL|INTERRUPTED|PARTIAL|WAITING|PENDING|CANCEL|HISTORICAL|UNBOUND|UNVERIFIED|STALE|UNCERTAIN/.test(state) ? 'review'
        : ['COMPLETE', 'VERIFIED', 'READY', 'VALID', 'COMMITTED'].includes(state) ? 'ready' : 'neutral';
    return el('span', state, 'badge ' + tone);
}
function localDate(iso) {
    const date = new Date(iso);
    return Number.isFinite(date.getTime()) ? date.toLocaleString() : iso;
}
function planLabel(p) {
    const created = localDate(p.created || '');
    return `${p.label} · ${p.counts.packages} packages · ${p.state} · ${created} · ${p.id}`;
}
function reasonText(reason) {
    return ({
        SMALL_GROUPS_COMBINED: 'Compatible small groups were combined within the maximum. Original paths are preserved.',
        SMALL_SOURCE: 'All compatible files fit together. The source is smaller than the minimum.',
        SMALL_POLICY: 'The custom grouping threshold keeps this small archive separate.',
        SMALL_ENCODING: 'No other group uses this encoding. Review compression if you want to combine them.',
        SMALL_NO_CAPACITY: 'No compatible group has enough space for this whole group. Review the maximum or split it manually.',
        READER_MEMBER_LIMIT: 'Split to keep each archive within the restore tool’s file count limit.',
        CONTAINER_HEADER_LIMIT: 'Split because the file names and header records would exceed the restore tool’s limit.',
        CONTAINER_SIZE_LIMIT: 'Split to fit the size allowance for the selected archive format.',
        DIRECT_FILES_TOGETHER: 'Direct files kept together.', LOOSE_FILES_SPLIT_LOCALLY: 'Loose files split within their parent directory to meet the package target.', WHOLE_DIRECTORY: 'A complete directory fits within the package limit.', WHOLE_SIBLINGS_COMBINED: 'Small sibling directories kept whole and grouped together.', DIRECTORY_METADATA: 'Directory structure and metadata recorded separately.', MANUAL_CODEC: 'Encoding changed in a saved revision.', MANUAL_MERGE: 'Packages merged by the operator.', MANUAL_SPLIT: 'Split in saved file order.', MANUAL_MOVE: 'Membership changed by the operator.' })[reason] || String(reason || '').replace(/_/g, ' ').toLowerCase();
}
let scanAttempt = null;
// Keep an older selection visible even if its list is back on page one.
function withSelection(rows, id, record) {
    return record && record.id === id && !rows.some(row => row.id === id) ? [record, ...rows] : rows;
}
function usableScan(scan) {
    return scan.state === 'COMPLETE' || scan.state === 'REVIEW';
}
function eligibleScans() {
    return withSelection(S.scans, S.scan, S.scanRecord).filter(usableScan);
}
function copyWarning(row) {
    const check = row.last_check;
    const outcome = row.check_outcome || (check && check.outcome);
    if (!outcome || outcome === 'VERIFIED') return '';
    if (!check && outcome === 'REVIEW') return 'Verify this copy to check its recovery files. Keep staging.';
    return outcome === 'DEGRADED'
        ? 'PAR2 protection is degraded. Keep staging and check the missing or damaged recovery files.'
        : 'Latest check needs review (' + check.state + '). Keep staging and inspect History.';
}
// Derive the next action from the selected plan and recorded evidence. No
// workflow flag survives a restart and no button asserts a drive is attached.
function archiveGuide() {
    const plan = S.planRecord && S.planRecord.id === S.plan ? S.planRecord : S.plans.find(p => p.id === S.plan);
    const ready = !!plan && !temporaryPlan(plan.id);
    const builds = S.builds.filter(b => ready && b.plan_id === plan.id);
    const complete = builds.filter(b => b.state === 'COMPLETE');
    const partial = builds.filter(b => b.state === 'PARTIAL_PLAN');
    function copies() {
        const selected = chosen();
        if (!selected) return [];
        return S.replicas.filter(row => {
            const verified = row.detail && row.detail.verification;
            return row.readback_recorded === true && row.build_id === selected.id && verified
                && verified.archive_set_scope === 'COMPLETE_PLAN'
                && selected.detail && selected.detail.catalogue_sha256 === verified.catalogue_sha256;
        });
    }
    const blocked = ready && plan.state === 'BLOCKED';
    const canPlan = !!(temporaryPlan(S.plan) || S.plans.length || eligibleScans().length || ramStatus.project);
    const earlier = ready && !blocked ? 'Stage' : canPlan ? 'Plan' : 'Sources';
    const nextStep = earlier === 'Stage' ? 'Stage this plan to make archives you can copy.'
        : blocked ? 'Resolve the blocked groups or scan errors in Plan.'
        : temporaryPlan(S.plan) || ramStatus.project && !S.plan ? 'Continue your plan on disk before staging.'
        : S.plans.length ? 'Select a saved plan to choose which files to stage.'
        : canPlan ? 'Create a plan from your recorded scans. You can leave the source drives unplugged until staging.'
        : 'Scan a folder or drive, then decide how to group the files into archives.';
    const main = $('build-plan'), next = $('stage-copy'), multi = $('stage-multiple');
    $('archive-guide').hidden = libraryView;
    $('stage-actions').hidden = !!copyView || !ready || blocked;
    $('copy-actions').hidden = !copyView;
    $('stage-choice').hidden = !copyView || !complete.length;
    $('stage-choices').hidden = !copyView || complete.length < 2;
    $('stage-more').hidden = !!copyView;
    $('archive-go-plan').hidden = !!copyView || ready && !blocked;
    $('archive-go-plan').textContent = $('stage-back').textContent = 'Go to ' + earlier;
    $('archive-go-plan').onclick = $('stage-back').onclick = safe(() =>
        navigateView(earlier === 'Stage' ? 'archive' : earlier === 'Plan' ? 'plan' : 'sources'));
    $('archive-context').hidden = !S.plan && !S.plans.length;
    $('copy-allocation').hidden = !ready;
    $('copy-connected').hidden = $('copy-plan').hidden = !ready || blocked;
    $('stage-sets').classList.toggle('no-records', !S.builds.length);
    $('connected-results').hidden = !copyView;
    $('copy-connected').disabled = $('copy-plan').disabled = !ready || blocked;
    $('open-build').disabled = !!blocked || !S.plan || temporaryPlan(S.plan);
    main.disabled = multi.disabled = !!blocked || !ready;
    next.hidden = !complete.length && !partial.length;
    main.classList.toggle('primary', next.hidden);
    main.textContent = complete.length ? 'Stage another set…' : 'Choose staging folder…';
    $('stage-back').hidden = !copyView || !!complete.length;
    $('stage-back').classList.toggle('primary', !partial.length);
    $('copy-connected').classList.toggle('primary', !complete.length && !!partial.length);
    const current = $('stage-choices').value;
    const picker = clear($('stage-choices'));
    for (const item of complete) {
        const option = el('option', item.path); option.value = item.id; picker.append(option);
    }
    picker.value = complete.some(b => b.id === current) ? current : complete.length ? complete[0].id : '';
    const chosen = () => complete.find(b => b.id === picker.value);
    const workspace = workspaceVersion;
    // List reads settle independently. A fresh copy of the same row can
    // arrive before the other reads finish and redraw the stage picker.
    function currentStage() {
        const shown = chosen();
        if (!shown || workspace !== workspaceVersion || S.plan !== shown.plan_id) return null;
        const latest = S.builds.find(row => row.id === shown.id);
        if (!latest || latest.state !== 'COMPLETE' || latest.plan_id !== shown.plan_id || latest.path !== shown.path) return null;
        const digest = row => row.detail && row.detail.catalogue_sha256;
        return digest(latest) === digest(shown) ? latest : null;
    }
    let offeredCopy = null;
    const summary = $('archive-summary'), instruction = $('archive-instruction'), detail = $('archive-location');
    function update() {
        if (copyView) {
            const item = chosen();
            const recorded = copies();
            const warning = recorded.some(copyWarning);
            const copy = !warning && !S.more.replicas && recorded.length === 1 ? recorded[0] : null;
            offeredCopy = copy;
            $('copy-recover').hidden = !copy;
            $('stage-choice').classList.toggle('primary', !copy);
            summary.textContent = warning ? 'Review copy history' : copy ? 'Full copy read back' : recorded.length ? 'Choose a verified copy below' : item ? 'Ready to copy' : partial.length ? 'Archives on several disks' : 'Choose a staged set';
            detail.textContent = copy ? copy.path : item ? item.path : '';
            instruction.textContent = warning ? 'A later check needs attention. Keep staging. Open History in Stored copies and verify the affected copy again.' :
                copy ? 'Recover into a new folder to check the copy independently. Keep the staging set.' :
                S.more.replicas && item ? 'Select a location in Stored copies or choose Load older copies to check earlier records.' :
                recorded.length ? 'Several complete copies are recorded. Select the location you want to recover from in Stored copies.' :
                item ? 'Choose a destination for the whole set or divide it across media. The originals can stay disconnected.' :
                partial.length ? 'Reconnect the staging disks. Plan the available archives together and review any missing groups.' :
                nextStep + (S.builds.length ? ' You can also choose a recorded set below.' : ' Already staged elsewhere? Register the set below.');
        } else {
            const count = ready && plan.counts;
            summary.textContent = ready ? plan.label : earlier === 'Plan' ? 'Prepare your plan' : 'Start with a source';
            detail.textContent = count && byteAmount(count.files) && byteAmount(count.packages) ? [count.files.toLocaleString() + ' files', size(count.logical_bytes), count.packages.toLocaleString() + ' archives and metadata groups'].join('  ·  ') : '';
            instruction.textContent = !ready || blocked ? nextStep :
                complete.length ? 'A complete set is recorded. Connect the staging disk to copy it. You can disconnect the original drives.' :
                partial.length ? 'Some groups are staged. Continue a build below, or check coverage across your staging disks.' :
                'Connect the original drives. Choose a separate folder for the archives. Archivist will package, hash and verify the files in one operation.';
        }
    }
    picker.onchange = update; update();
    $('stage-choice').onclick = safe(() => {
        const item = currentStage();
        if (!item) throw new Error('Refresh the staged sets before copying.');
        return copyDialog(item.path);
    });
    $('copy-recover').onclick = safe(async () => {
        const matches = copies(), item = matches.length === 1 && matches[0];
        if (!currentStage() || !item || !offeredCopy || item.id !== offeredCopy.id || item.path !== offeredCopy.path ||
            S.more.replicas || copyWarning(item)) throw new Error('Refresh the copy list before recovery.');
        await navigateView('restore');
        setRecoverySource(item.path, item.detail.verification.catalogue_sha256);
    });
}
function openCopies(showStored = false) {
    // The view changes synchronously. Waiting for its data before scrolling
    // can move a control between the user's pointer press and release.
    const refresh = navigateView('copy');
    if (copyView && S.view === 'archive' && !dialogOpen()) {
        const title = $(showStored && !$('stored-copies').hidden ? 'stored-copies-title' : 'stage-title');
        title.focus();
        title.scrollIntoView({block:'start'});
    }
    return refresh;
}
$('stage-copy').onclick = $('guide-copy').onclick = safe(() => openCopies());
$('guide-check-copies').onclick = safe(() => openCopies(true));
function openPanel(id) {
    const panel = $(id);
    panel.open = true;
    panel.querySelector('summary').focus();
    panel.scrollIntoView({block:'start'});
}
$('guide-destinations').onclick = () => openPanel('destination-section');
$('guide-transport').onclick = () => openPanel('sequential-transport');
$('stage-multiple').onclick = safe(() => stagingPoolDialog(null, true));
$('copy-plan').onclick = safe(() => {
    $('media-all-staged').checked = true;
    $('media-all-staged').dispatchEvent(new Event('change', {bubbles: true}));
    mediaChanged();
    openPanel('allocation');
});
function workflowGuidance() {
    const eligible = eligibleScans().length > 0, scans = S.scans.length > 0;
    const incomplete = S.scanRecord && S.scanRecord.id === S.scan && !usableScan(S.scanRecord);
    const ready = eligible && !scanAttempt && !incomplete;
    const failed = !!(scanAttempt && scanAttempt.failed);
    $('retry-scan').hidden = !failed;
    $('source-browse').hidden = !!scanAttempt;
    for (const id of ['source-table', 'source-issues', 'observation-comparison']) $(id).hidden = !!(scanAttempt || incomplete);
    $('view-plan').classList.toggle('no-plan', !S.plan);
    $('source-inspection').hidden = !S.scan && !scans && !scanAttempt;
    $('source-bind').hidden = !scans;
    const start = !scans && !S.scan && !scanAttempt;
    $('source-empty').hidden = !start;
    $('use-plan').hidden = start;
    const target = $(start ? 'scan-start' : 'source-actions');
    if ($('new-scan').parentElement !== target) target.insertBefore($('new-scan'), start ? null : $('use-plan'));
    $('survey-source').disabled = !S.scan || !!(scanAttempt || incomplete);
    $('new-plan').disabled = !eligible; $('use-plan').disabled = !ready;
    $('use-plan').classList.toggle('primary', ready);
    $('new-scan').classList.toggle('primary', !ready && !failed);
    $('tree-up').disabled = !S.scan || S.parent === null;
    $('source-title').textContent = failed ? 'Review the failed scan' : scanAttempt ? 'Scanning your source' : scans ? 'Your sources' : 'Choose your source';
    $('new-scan').disabled = !!scanAttempt && !failed;
    $('plan-title').textContent = S.plan ? 'Review your plan' : 'Plan your archives';
    $('new-plan').classList.toggle('primary', !S.plan);
    $('adjust-plan').hidden = !S.plan || temporaryPlan(S.plan);
    $('open-build').hidden = !S.plan || temporaryPlan(S.plan);
    $('stage-title').textContent = libraryView ? 'Archive library' : copyView ? 'Copy from staging' : 'Stage your archives';
    $('sources-next').textContent = failed ? 'Check the failed attempt in Jobs. Edit its inputs or explicitly select an earlier scan.'
        : scanAttempt ? 'The new scan is running. Previous observations are listed separately.'
        : incomplete ? 'This scan is incomplete. Check Jobs, rescan or select another recorded scan.' : eligible
        ? 'Review files and exclusions. Add another source or create your plan offline.'
        : scans ? 'No usable observation is loaded. Review scan issues, load older scans or rescan a source.' : 'Start with the files you want to back up. Your originals stay in place.';
    $('plan-go-sources').hidden = eligible;
    ramPlanGuidance();
    $('plan-selection').hidden = !S.plan && !S.plans.length;
    $('bulk-codec').hidden = !S.plan;
    $('new-plan').hidden = !eligible;
    $('plan-go-sources').classList.toggle('primary', !S.plan && !S.plans.length);
    $('archive-next').hidden = !libraryView;
    archiveGuide();
    $('archive-next').textContent = 'Browse staged archives and copies. Connect the recorded media to verify them.';
}
$('plan-go-sources').onclick = () => view('sources');
function planActions() {
    $('bulk-codec').disabled = !S.plan;
    $('merge-packages').disabled = !S.plan || S.selected.size < 2;
    const temporary = temporaryPlan(S.plan);
    const saved = !!S.plan && !temporary;
    $('plan-analysis').hidden = $('allocation').hidden = temporary;
    for (const id of ['review-plan', 'estimate-plan', 'duplicate-plan', 'export-review', 'export-handoff', 'archive-context-handoff', 'archive-context-refresh']) $(id).disabled = !saved;
    const selected = S.packageRecord && S.packagePlan === S.plan && S.packageRecord.id === S.package;
    const payload = selected && S.packageRecord.kind === 'data';
    const locked = payload && S.packageRecord.locked;
    $('edit-codec').disabled = !payload || !!locked;
    $('sample-codec').disabled = !payload;
    $('move-members').disabled = !selected || !S.members.size || !!locked;
    $('split-package').disabled = !payload || !!locked || S.packageRecord.file_count < 2;
    $('lock-package').disabled = !payload;
    $('lock-package').textContent = locked ? 'Unlock group' : 'Lock group';
}
function clearPackage() {
    S.package = S.packageRecord = S.packagePlan = null;
    S.members.clear(); S.memberOffset = 0;
    $('package-name').textContent = 'Select a package';
    $('package-reason').textContent = 'Inspect its original paths before changing encoding or membership.';
    for (const id of ['member-rows', 'member-pages', 'sample-results']) clear($(id));
    for (const id of ['encoding-editor', 'sample-panel']) closeContextPanel(id);
}
function groupEditing(editing) {
    $('view-plan').classList.toggle('editing-groups', editing);
    $('edit-groups').setAttribute('aria-pressed', String(editing));
    $('edit-groups').textContent = editing ? 'Done selecting' : 'Edit groups';
    if (!editing) {
        S.selected.clear(); S.members.clear();
        for (const box of document.querySelectorAll('#member-rows input, #package-rows input')) box.checked = false;
    }
}
$('edit-groups').onclick = () => {
    groupEditing($('edit-groups').getAttribute('aria-pressed') !== 'true');
    planActions();
};
function selectPlan(id) {
    if (id !== S.plan) clear($('connected-results'));
    groupEditing(false);
    beginRead('packages'); beginRead('members'); beginRead('plan-report'); beginRead('allocation');
    S.report = null;
    S.plan = id || null; S.planRecord = null; S.packages = [];
    S.packageOffset = 0; clearPackage();
    for (const target of ['plan-space', 'package-rows', 'package-pages', 'plan-summary', 'plan-revision-note', 'allocation-results', 'plan-report', 'plan-report-pages']) clear($(target));
    workflowGuidance();
    planActions();
}
async function packageDetail() {
    if (!S.plan || !S.package) throw new Error('Select a package.');
    const plan = S.plan, id = S.package, workspace = workspaceVersion;
    if (S.packagePlan === plan && S.packageRecord && S.packageRecord.id === id) return S.packageRecord;
    const value = await read('package', { plan_id: plan, package_id: id });
    if (S.plan !== plan || S.package !== id || workspace !== workspaceVersion) throw new Error('Package selection changed; try the action again.');
    S.packageRecord = value; S.packagePlan = plan; planActions();
    return value;
}
async function loadList(kind, append = false) {
    if (append && pendingLists[kind]) return pendingLists[kind];
    const ticket = beginRead('list-' + kind);
    const offset = append ? (S.offsets[kind] || 0) : 0;
    const request = read(kind, { limit: PAGE_SIZE, offset }).then(rows => {
        if (!currentRead('list-' + kind, ticket)) return rows;
        S[kind] = append ? [...new Map([...S[kind], ...rows].map(r => [r.id, r])).values()] : rows;
        S.offsets[kind] = offset + rows.length; S.more[kind] = rows.length === PAGE_SIZE;
        $(listButtons[kind]).hidden = !S.more[kind]; return rows;
    });
    pendingLists[kind] = request;
    try { return await request; } finally { if (pendingLists[kind] === request) delete pendingLists[kind]; }
}
function field(title, value = '', type = 'text', hint = '') { const label = el('label', title); const input = el('input'); input.type = type; input.setAttribute('aria-label', title); if (type === 'number') input.step = 'any'; input.value = value; if (hint)
    input.title = hint; label.append(input); if (hint) label.append(el('span', hint, 'field-help')); return { label, input }; }
function useDirectory(input, path, child) {
    const separator = path.startsWith('/') ? '/' : '\\';
    input.value = child ? path + (path.endsWith(separator) ? '' : separator) + child : path;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
    input.focus();
}
function drivePicker(group, input, child) {
    const panel = el('div', undefined, 'drive-picker');
    panel.hidden = true;
    function close() {
        panel.hidden = true; clear(panel);
        open.setAttribute('aria-expanded', 'false');
    }
    const open = button('Drives…', async () => {
        if (!panel.hidden) { close(); return; }
        if (input.disabled || open.disabled) return;
        const workspace = workspaceVersion, opened = dialogVersion, value = input.value;
        const current = () => workspace === workspaceVersion && opened === dialogVersion &&
            !input.disabled && input.value === value && document.documentElement.contains(input);
        open.disabled = true;
        try {
            const result = await request('/api/drives', {}, { passive: true });
            if (!current()) return;
            const other = el('details'), list = el('div', undefined, 'drive-list');
            other.append(el('summary', 'System paths and devices without a direct mount'));
            let count = 0, hidden = 0;
            for (const row of result.locations) {
                const option = row.path ? button(row.path, () => {
                    close();
                    if (current()) useDirectory(input, row.path, child);
                }, 'drive-path') : el('div', row.label, 'drive-path');
                option.append(el('small', row.path ? row.label + (row.readonly ? ' · Read only' : '') : 'No direct mount path'));
                if (row.other || !row.path) { other.append(option); hidden++; }
                else { list.append(option); count++; }
            }
            clear(panel).append(el('p', child ? 'Choose a parent drive. You can edit the proposed folder.' : 'Choose a path or browse to a folder. Availability is checked during review.', 'muted'));
            if (count) panel.append(list);
            else panel.append(el('p', 'No separate mounted drives listed. Enter a path or use the folder chooser.'));
            if (hidden) panel.append(other);
            panel.append(button('Refresh drives', () => { close(); open.click(); }));
            panel.hidden = false;
            open.setAttribute('aria-expanded', 'true');
        } catch (error) {
            if (current()) {
                clear(panel).append(el('p', error.message + ' Enter a path or use the folder chooser.', 'review-note'));
                panel.hidden = false;
                open.setAttribute('aria-expanded', 'true');
            }
        } finally { open.disabled = false; }
    }, 'choose-folder');
    open.setAttribute('aria-expanded', 'false');
    open.setAttribute('aria-label', 'Drives for ' + input.getAttribute('aria-label'));
    group.addEventListener('input', close);
    group.append(open, panel);
    return open;
}
function folderButton(input, child = '', archive = false) {
    const label = archive ? 'Choose file…' : child ? 'Choose parent…' : 'Choose folder…';
    const choose = button(label, async () => {
        if (input.disabled || choose.disabled) return;
        const workspace = workspaceVersion, opened = dialogVersion, original = input.value;
        choose.disabled = true; choose.textContent = 'Choosing…';
        try {
            const result = await request(archive ? '/api/choose-archive' : '/api/choose-folder', {}, { passive: true, timeout: 125000 });
            if (!result.path || workspace !== workspaceVersion || opened !== dialogVersion ||
                input.disabled || input.value !== original || !document.documentElement.contains(input)) return;
            useDirectory(input, result.path, child);
        } catch (error) {
            if (workspace === workspaceVersion && opened === dialogVersion) {
                const message = error.message + ' You can enter the path directly.';
                if (dialogOpen()) $('dialog-error').textContent = message;
                else if ($('app-shell').hidden) $('workspace-approval-state').textContent = message;
                else notice(message, true);
            }
        } finally { choose.disabled = false; choose.textContent = label; }
    }, 'choose-folder');
    choose.title = archive ? 'Choose a TAR, ZIP or non-solid 7z file on this computer.' : child ? 'Choose the parent folder. Edit the proposed new folder name before reviewing.' : 'Open the folder chooser on the computer running Archivist.';
    choose.setAttribute('aria-label', label + ' ' + input.getAttribute('aria-label'));
    return choose;
}
function directoryField(title, value = '', type = 'text', hint = '', child = '') {
    const control = field(title, value, type, hint);
    const group = el('div', undefined, 'directory-field');
    const choose = folderButton(control.input, child);
    group.append(control.label, choose);
    return { label: group, input: control.input, choose, drives: drivePicker(group, control.input, child) };
}
function select(title, options, value) { const label = el('label', title), input = el('select'); input.setAttribute('aria-label', title); for (const [key, name] of options) {
    const o = el('option', name);
    o.value = key;
    input.append(o);
} input.value = value; label.append(input); return { label, input }; }
function checkbox(title, value = false) { const label = el('label', undefined, 'check'), input = el('input'); input.type = 'checkbox'; input.checked = value; label.append(input, document.createTextNode(title)); return { label, input }; }
let onSubmit = null, submitBusy = false, dialogVersion = 0, dialogReturnFocus = null;
let operationDetailsState = null, surfaceKind = 'modal', activeFormContext = null, reviewDraft = null, inspectionReturn = null;
const suspendedDrafts = new Map();
let draftNumber = 0;
function dialogOpen() { return $('dialog').hasAttribute('open'); }
function focusDialog() {
    const target = Array.from($('dialog-body').querySelectorAll('input:not(:disabled), select:not(:disabled), textarea:not(:disabled), button:not(:disabled)')).find(control => !control.hidden && control.getClientRects().length);
    (target || $('dialog-close')).focus();
}
function resetDialogScroll() { $('dialog').scrollTop = $('dialog-content').scrollTop = 0; }
function clearTaskInspector() {
    const inspector = $('task-inspector');
    inspector.hidden = true; clear(inspector);
    $('dialog-content').classList.remove('split-inspection');
}
function hideSurface() {
    const node = $('dialog');
    if (typeof node.close === 'function' && dialogOpen()) node.close(); else node.removeAttribute('open');
    $('dialog-backdrop').hidden = true; $('app-shell').removeAttribute('aria-hidden'); $('workspace-onboarding').removeAttribute('aria-hidden');
    document.body.classList.remove('modal-open'); document.body.classList.remove('task-open');
    clearTaskInspector();
    node.classList.remove('report-page'); node.classList.remove('task-page'); node.setAttribute('role', 'dialog'); node.setAttribute('aria-modal', 'true');
}
function presentSurface(kind) {
    const node = $('dialog'), real = typeof window !== 'undefined' && typeof document.createElement === 'function';
    // A live task uses normal navigation rather than a modal top layer. Older
    // browsers and the modal path continue using the existing fallback.
    const task = kind === 'task' && !$('app-shell').hidden;
    if (dialogOpen()) hideSurface();
    surfaceKind = task ? 'task' : 'modal';
    node.classList.remove('fallback-dialog');
    if (task && real) {
        $('main').append(node); node.classList.add('task-page'); node.setAttribute('role', 'region'); node.setAttribute('aria-modal', 'false');
        document.body.classList.add('task-open');
        if (typeof node.show === 'function') node.show(); else node.setAttribute('open', '');
    } else if (task) {
        node.classList.add('task-page'); node.setAttribute('role', 'region'); node.setAttribute('aria-modal', 'false'); node.setAttribute('open', '');
        document.body.classList.add('task-open');
    } else {
        if (real) document.body.append(node);
        document.body.classList.add('modal-open');
        if (typeof node.showModal === 'function') node.showModal();
        else { node.setAttribute('open', ''); node.classList.add('fallback-dialog'); $('dialog-backdrop').hidden = false; $('app-shell').setAttribute('aria-hidden', 'true'); $('workspace-onboarding').setAttribute('aria-hidden', 'true'); }
    }
}
function formKey(nodes) {
    const values = [];
    for (const node of nodes) {
        const controls = node.querySelectorAll ? Array.from(node.querySelectorAll('input, select, textarea')) : [];
        if (['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName)) controls.unshift(node);
        for (const input of controls) values.push([input.value, !!input.checked, !!input.disabled]);
    }
    return JSON.stringify(values);
}
function captureForm(recordKey = true) {
    const nodes = Array.from($('dialog-body').childNodes || $('dialog-body').children);
    return { nodes, key: recordKey ? formKey(nodes) : null, revision: activeFormContext && activeFormContext.revision,
        title: $('dialog-title').textContent, handler: onSubmit, submit: $('dialog-submit').textContent,
        hidden: $('dialog-submit').hidden, error: $('dialog-error').textContent,
        cancel: $('dialog-cancel').textContent, cancelClick: $('dialog-cancel').onclick,
        detailsHidden: $('dialog-operation-details').hidden, detailsClick: $('dialog-operation-details').onclick,
        operationStyle: $('dialog').classList.contains('operation-dialog'), surface: surfaceKind,
        context: activeFormContext, workspace: workspaceVersion, view: activeRoute(), focus: document.activeElement,
        returnFocus: dialogReturnFocus, scroll: $('dialog-content').scrollTop || 0 };
}
function restoreForm(saved) {
    if (!saved || saved.workspace !== workspaceVersion) throw new Error('Workspace changed; open a new task.');
    dialogVersion++; submitBusy = false; operationDetailsState = null; reviewDraft = null; inspectionReturn = null; activeFormContext = saved.context;
    presentSurface(saved.surface);
    clear($('dialog-body')).append(...saved.nodes); $('dialog-title').textContent = saved.title;
    $('dialog-error').textContent = saved.error; $('dialog-status').textContent = ''; $('dialog-submit').textContent = saved.submit;
    $('dialog-submit').hidden = saved.hidden; $('dialog-submit').disabled = false; onSubmit = saved.handler;
    $('dialog-cancel').textContent = saved.cancel; $('dialog-cancel').onclick = saved.cancelClick;
    $('dialog-edit').hidden = true; $('dialog-operation-details').hidden = saved.detailsHidden;
    $('dialog-operation-details').onclick = saved.detailsClick; $('dialog-operation-details').disabled = false;
    $('dialog').classList.toggle('operation-dialog', saved.operationStyle);
    dialogReturnFocus = saved.returnFocus;
    $('dialog-content').scrollTop = saved.scroll;
    if (saved.focus && $('dialog').contains(saved.focus)) saved.focus.focus(); else focusDialog();
    refreshTrialClose(ramStatus);
}
function releaseDraft(key) {
    const entry = suspendedDrafts.get(key);
    if (!entry) return;
    suspendedDrafts.delete(key);
    const box = $('task-drafts');
    box.removeChild(entry.row);
    if (!suspendedDrafts.size) clear(box).hidden = true;
}
function draftRow(key, title) {
    // Keep callbacks independent of the form, even if focus still references a button.
    const row = el('span', undefined, 'draft-actions');
    const label = 'Draft ' + (++draftNumber);
    row.setAttribute('role', 'group'); row.setAttribute('aria-label', label);
    row.append(el('span', label, 'muted'), button('Resume ' + title, () => {
        const entry = suspendedDrafts.get(key);
        if (!entry) return;
        if (dialogOpen() && surfaceKind === 'task') suspendTask();
        if (dialogOpen()) throw new Error('Close the current decision before resuming a task.');
        releaseDraft(key);
        view(entry.saved.view);
        restoreForm(entry.saved);
    }), button('Discard ' + title, () => releaseDraft(key)));
    return row;
}
function retainDraft(saved) {
    // Only unsubmitted inputs survive navigation. A review key can duplicate a large form.
    const key = saved.context, box = $('task-drafts');
    const prior = suspendedDrafts.get(key);
    if (!suspendedDrafts.size) draftNumber = 0;
    const row = prior ? prior.row : draftRow(key, saved.title);
    if (!suspendedDrafts.size) {
        box.hidden = false;
        box.append(el('span', 'Unsubmitted drafts · in this tab only', 'muted'));
    }
    if (!prior) box.append(row);
    suspendedDrafts.set(key, { row, saved: Object.assign({}, saved, { key: null }) });
}
function releaseSurface() {
    hideSurface();
    clear($('dialog-body'));
    $('dialog-edit').onclick = $('dialog-cancel').onclick = $('dialog-operation-details').onclick = null;
    dialogVersion++; onSubmit = null; submitBusy = false; operationDetailsState = null;
    reviewDraft = null; inspectionReturn = null; activeFormContext = null;
}
function suspendTask() {
    if (!dialogOpen() || surfaceKind !== 'task') return;
    if ($('dialog').classList.contains('report-page')) { closeDialog(); return; }
    if (inspectionReturn) inspectionReturn(false);
    retainDraft(reviewDraft || captureForm(false));
    releaseSurface();
    dialogReturnFocus = null;
}
function dialog(title, body, submit = 'Continue', handler = null, kind = 'modal') {
    if (!dialogOpen()) dialogReturnFocus = document.activeElement;
    dialogVersion++; submitBusy = false; operationDetailsState = null; reviewDraft = null; inspectionReturn = null; activeFormContext = { revision: 0 };
    $('dialog').classList.remove('operation-dialog'); clearTaskInspector();
    $('dialog-operation-details').hidden = true; $('dialog-operation-details').disabled = false; $('dialog-edit').hidden = true;
    $('dialog-cancel').textContent = handler ? 'Cancel' : 'Close'; $('dialog-cancel').onclick = closeDialog;
    $('dialog-title').textContent = title; clear($('dialog-body')).append(...(Array.isArray(body) ? body : [body]));
    $('dialog-error').textContent = ''; $('dialog-status').textContent = ''; $('dialog-submit').textContent = submit; $('dialog-submit').hidden = !handler; $('dialog-submit').disabled = false; onSubmit = handler;
    presentSurface(kind);
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures($('dialog-body'));
    resetDialogScroll(); focusDialog();
}
function taskPage(title, body, submit = 'Continue', handler = null) {
    dialog(title, body, submit, handler, 'task');
}
function closeDialog() {
    releaseSurface();
    $('dialog-edit').hidden = true;
    if (dialogReturnFocus && document.documentElement.contains(dialogReturnFocus)) dialogReturnFocus.focus();
    dialogReturnFocus = null;
}
$('dialog-close').onclick = () => inspectionReturn ? inspectionReturn() : closeDialog();
$('dialog-cancel').onclick = closeDialog;
$('dialog').addEventListener('cancel', e => { e.preventDefault(); if (inspectionReturn) inspectionReturn(); else closeDialog(); });
document.addEventListener('keydown', e => {
    if (!dialogOpen()) {
        if (e.key === 'Escape') { $('file-menu').open = false; beginRead('catalogue-reverify'); }
        return;
    }
    if (e.key === 'Escape') { e.preventDefault(); if (inspectionReturn) inspectionReturn(); else closeDialog(); return; }
    if (e.key !== 'Tab' || surfaceKind === 'task') return;
    const controls = Array.from($('dialog').querySelectorAll('button, input, select, textarea, summary, a[href], [tabindex]')).filter(x => !x.disabled && !x.hidden && x.tabIndex !== -1 && x.getClientRects().length);
    if (!controls.length) { e.preventDefault(); $('dialog').focus(); return; }
    const first = controls[0], last = controls[controls.length - 1];
    if (e.shiftKey && (document.activeElement === first || !$('dialog').contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (document.activeElement === last || !$('dialog').contains(document.activeElement))) { e.preventDefault(); first.focus(); }
});
document.addEventListener('focusin', e => { if (dialogOpen() && surfaceKind === 'modal' && !$('dialog').contains(e.target)) focusDialog(); });
function taskInputsChanged() {
    if (activeFormContext && !reviewDraft) activeFormContext.revision++;
    if (operationDetailsState && !$('task-inspector').hidden) operationDetailsCurrent();
}
$('dialog-body').addEventListener('input', taskInputsChanged);
$('dialog-body').addEventListener('change', taskInputsChanged);
$('dialog-form').addEventListener('submit', async (e) => {
    e.preventDefault(); if (!onSubmit || submitBusy || $('dialog-submit').disabled) return;
    const handler = onSubmit, version = dialogVersion; submitBusy = true; $('dialog-submit').disabled = true;
    try { await handler(); }
    catch (error) { if (dialogOpen() && version === dialogVersion) {
        const problem = $('dialog-error'); problem.textContent = error.message;
        if (typeof problem.scrollIntoView === 'function') problem.scrollIntoView({ block: 'nearest' });
    } else notice(error.message, true); }
    finally { if (version === dialogVersion) { submitBusy = false; $('dialog-submit').disabled = false; } }
});
// Passive explanations use their own bounded transport. They never submit a job,
// run a preflight, resolve a package selection by writing it, or grant authority.
function explanationInput(action, argumentsValue, draft = {}) {
    if (typeof action !== 'string' || !/^[a-z_]{1,80}$/.test(action)) throw new Error('Choose a known operation to describe.');
    const value = typeof argumentsValue === 'function' ? argumentsValue() : argumentsValue;
    if (value && typeof value.then === 'function') throw new Error('Operation details require a passive argument reader.');
    const args = value || {};
    return JSON.parse(JSON.stringify({ action, arguments: args, draft: typeof draft === 'function' ? draft() : draft || {} }));
}
function explanationKey(value) { return JSON.stringify(canonicalArguments(value)); }
function explanationSettingsRevision() { return S.status && S.status.operational_settings ? S.status.operational_settings.revision : null; }
async function describeOperation(input) {
    const report = await request('/api/describe', input, { passive: true });
    if (!report || report.format !== 'ArchivistOperationExplanation/1' || report.action !== input.action || !Array.isArray(report.procedure) || !Array.isArray(report.effects) || !report.command || !report.copy || typeof report.copy.summary !== 'string' || typeof report.copy.structured !== 'string') throw new Error('The service did not return a supported operation explanation. No operation was submitted.');
    return report;
}
function operationVisible(value) {
    return String(value === undefined || value === null ? '' : value).replace(/[\u0000-\u001f\u007f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, character => '\\u' + ('0000' + character.charCodeAt(0).toString(16)).slice(-4));
}
function explanationMessage(value) { return operationVisible(typeof value === 'string' ? value : value && (value.message || value.detail || value.label || value.code) || ''); }
function operationRoleLabel(role) {
    return ({ workspace: 'Control workspace', scratch: 'Working scratch', source: 'Source', archive_source: 'Archive input', protected_source: 'Protected source', staging: 'Staging output', restore: 'Restore output', export: 'Export output', snapshot: 'Snapshot', destination: 'Destination', replica: 'Recorded copy', device: 'Device', 'recovery-state': 'Recovery state', 'tape-write': 'Tape output', 'source-observations': 'Recorded sources' })[role] || operationVisible(role);
}
function operationAccessLabel(access) {
    return ({ read: 'Read only', control: 'Control writes need workspace approval', 'temporary-write-after-workspace-approval': 'Temporary writes need workspace approval', 'write-after-current-approval': 'Writes need current approval', 'reviewed-operation': 'Access checked at current review', 'read-and-disclosed-control': 'Read and disclosed device control', 'resolve-during-current-review': 'Resolved during current review', 'control-write-after-current-workspace-approval': 'Control writes need current workspace approval', 'excluded-from-writes-after-reviewed-designation': 'Write exclusion needs reviewed designation' })[access] || operationVisible(access);
}
function operationExplanation(report, options = {}) {
    const panel = el('section', undefined, 'operation-explanation'), status = el('p', (options.current ? 'Current operation review' : report.status === 'STALE' ? 'Stale explanation' : 'Draft explanation') + ' · ' + report.action.replace(/_/g, ' '), 'operation-status');
    status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    panel.append(status);
    if (!options.current) panel.append(el('p', 'Describes the selected inputs and available control records. It does not inspect source media, run the operation, or grant write permission.', 'muted'));
    const scope = report.scope || {};
    if (scope.selection) panel.append(el('p', 'Selection: ' + (typeof scope.selection === 'string' ? scope.selection : JSON.stringify(scope.selection)), 'operation-scope'));
    const consequences = el('div', undefined, 'operation-consequences');
    for (const item of report.blockers || []) consequences.append(el('p', explanationMessage(item), 'error'));
    for (const item of report.warnings || []) consequences.append(el('p', explanationMessage(item), 'review-note'));
    if (consequences.children.length) panel.append(consequences);
    if ((report.roles || []).length) {
        const roles = el('dl', undefined, 'operation-roles');
        for (const role of report.roles) roles.append(el('dt', operationRoleLabel(role.role || role.id)), el('dd', operationVisible([role.path || role.reference || role.id, operationAccessLabel(role.access)].filter(Boolean).join(' · '))));
        panel.append(roles);
    }
    const effects = el('ul', undefined, 'operation-effects');
    for (const effect of report.effects) effects.append(el('li', operationVisible(effect.label || effect.code)));
    if (effects.children.length) panel.append(effects);
    for (const effect of report.effects.filter(item => ['host_read_effects', 'deletion', 'device_control', 'tape_motion', 'tape_write'].indexOf(item.code) !== -1)) panel.append(el('p', operationVisible([effect.detail, effect.condition && 'When: ' + effect.condition].filter(Boolean).join(' ')), 'operation-material-effect review-note'));
    const procedure = el('ol', undefined, 'operation-procedure');
    for (const step of report.procedure) {
        const item = el('li'); item.append(el('strong', step.title || step.id || 'Step'));
        if (step.detail) item.append(document.createTextNode(' — ' + step.detail));
        if (step.condition) item.append(el('span', ' When: ' + step.condition, 'muted'));
        procedure.append(item);
    }
    panel.append(el('h3', 'Procedure'), procedure);
    const command = report.command, commandBox = el('section', undefined, 'operation-command'), shell = ({ 'posix-sh': 'POSIX shell · Linux / macOS', powershell: 'PowerShell · Windows' })[command.shell] || command.shell || 'Canonical arguments';
    const code = el('pre'), codeText = el('code', operationVisible(command.text || (command.argv ? JSON.stringify(command.argv, null, 2) : 'No equivalent command is available for these inputs.')));
    code.append(codeText); code.tabIndex = 0;
    const copyStatus = el('p', '', 'operation-copy-status'); copyStatus.setAttribute('role', 'status'); copyStatus.setAttribute('aria-live', 'polite');
    const fallback = el('textarea'); fallback.hidden = true; fallback.readOnly = true; fallback.rows = 5; fallback.setAttribute('aria-label', 'Selectable copy text'); fallback.spellcheck = false;
    const commandCopy = button('Copy command', () => copyOperationText(report.copy.command, panel, 'Command copied. Local paths are included.', true));
    commandCopy.disabled = command.copyable !== true || typeof report.copy.command !== 'string' || report.status === 'STALE';
    const commandHeading = el('div', undefined, 'toolbar'); commandHeading.append(el('h3', 'Equivalent Archivist command'), commandCopy);
    if (command.file_exportable === true && command.decoded_intent) {
        const save = el('details'), path = field('New execution file path'), result = el('div'), saveButton = button('Review file export', async () => {
            if (!operationDetailsCurrent()) throw new Error('The original operation is stale; describe it again.');
            const workspace = workspaceVersion, version = dialogVersion, chosen = path.input.value.trim();
            if (!chosen) throw new Error('Choose a new file on this host outside protected storage.');
            const args = { output: chosen, intent: command.decoded_intent };
            const reviewed = await work('preflight_export_intent', args);
            if (workspace !== workspaceVersion || version !== dialogVersion || path.input.value.trim() !== chosen || !operationDetailsCurrent()) return;
            if (!Array.isArray(reviewed.write_targets) || !reviewed.approval) throw new Error('File export has no current write review.');
            const confirm = button('Save execution file', async () => {
                if (workspace !== workspaceVersion || version !== dialogVersion || path.input.value.trim() !== chosen || !operationDetailsCurrent()) throw new Error('The file export review expired. Review again.');
                confirm.disabled = true;
                try { const exported = await work('export_intent', Object.assign({}, args, { approval: reviewed.approval }));
                    clear(result).append(el('p', 'Saved: ' + exported.path, 'path'), el('p', 'No operation executed. Run archivist invoke --intent-file with the saved file and fresh approval.', 'review-note'));
                } catch (error) { confirm.disabled = false; throw error; }
            }, 'primary');
            clear(result).append(writeTargetsReview(reviewed), confirm);
        });
        path.input.addEventListener('input', () => clear(result));
        save.append(el('summary', 'Save execution file…'), el('p', 'Host-bound, complete data only. The saved file contains local paths and never grants execution approval.', 'muted'), path.label, saveButton, result);
        commandBox.append(save);
    }
    commandBox.append(commandHeading, el('p', shell, 'muted'), code, el('p', command.copyable ? 'Contains exact local paths. ' + (command.explanation || 'Running this command still requires the current workspace and operation approvals.') : command.reason || 'Review information only. Missing inputs or an unsupported shell prevent runnable copying.', command.copyable ? 'muted' : 'review-note'));
    panel.append(commandBox);
    const parameters = report.parameters || [];
    if (parameters.length) {
        const changed = parameters.filter(item => item.changed), main = (changed.length ? changed : parameters).slice(0, 3), rows = values => values.map(item => [operationVisible(item.name), item.display_value || operationVisible(typeof item.value === 'string' ? item.value : JSON.stringify(item.value)), operationVisible(item.origin), operationVisible(item.reason || '')]);
        panel.append(el('h3', changed.length ? 'Chosen values' : 'Effective values'), reportTable(['Parameter', 'Resolved value', 'Origin'], rows(main).map(row => row.slice(0, 3))));
        const all = el('details'); all.append(el('summary', 'All resolved values and choice explanations (' + parameters.length + ')'), reportTable(['Parameter', 'Resolved value', 'Origin', 'Reason'], rows(parameters))); panel.append(all);
    }
    const advanced = el('details'); advanced.append(el('summary', 'Complete effects, native steps and evidence'));
    if ((report.roles || []).length) advanced.append(el('h4', 'Role scope and identity limits'), reportTable(['Role', 'Path or reference', 'Access', 'Scope'], report.roles.map(role => [operationVisible(role.role || role.id), operationVisible(role.path || role.reference || role.id), operationVisible(role.access), operationVisible(role.scope)])));
    if (report.effects.length) advanced.append(el('h4', 'Complete effects'), reportTable(['Effect', 'Detail', 'Condition'], report.effects.map(effect => [operationVisible(effect.label || effect.code), operationVisible(effect.detail), operationVisible(effect.condition)])));
    for (const item of report.native_commands || []) {
        advanced.append(el('h4', item.title || (item.kind === 'internal' ? 'Performed internally by Archivist' : 'Native child process')));
        if (item.condition) advanced.append(el('p', item.condition, 'muted'));
        if (item.argv) advanced.append(el('pre', JSON.stringify(item.argv.map(operationVisible), null, 2)), el('p', 'Native fragment for review only; the Archivist command supplies the required guards.', 'muted'));
        if (item.routing) advanced.append(el('p', operationVisible(item.routing), 'muted'));
        if (item.reason) advanced.append(el('p', operationVisible(item.reason), 'muted'));
    }
    if (report.interruption) advanced.append(el('p', [report.interruption.summary, report.interruption.retry].filter(Boolean).join(' ')));
    if (report.outcome) advanced.append(el('p', [report.outcome.completion, report.outcome.limits].filter(Boolean).join(' ')));
    advanced.append(exactRecord({ format: report.format, version: report.version, digest: report.digest, authority: report.authority, privacy: report.privacy, scope: report.scope }, 'Explanation provenance and scope'));
    panel.append(advanced);
    const copies = el('div', undefined, 'toolbar operation-copy-actions');
    copies.append(button('Copy review summary', () => copyOperationText(report.copy.summary, panel, 'Redacted review summary copied.')),
        button('Copy structured details', () => copyOperationText(report.copy.structured, panel, 'Redacted structured details copied. This representation is not executable.')));
    panel.append(copies, el('p', 'Shared summaries and structured details are redacted by default. Copying does not send anything to another app or person.', 'muted'), copyStatus, fallback);
    panel.operationParts = { status, commandCopy, copyStatus, fallback, report };
    return panel;
}
function operationDetailsCurrent() {
    const state = operationDetailsState;
    if (!state) return true;
    let same = !state.stale && state.workspace === workspaceVersion && state.generation === workspaceGeneration && state.settings === explanationSettingsRevision();
    try { same = same && state.key === explanationKey(state.input()) && (!state.current || state.current()); } catch (error) { same = false; }
    if (!same) {
        state.stale = true;
        state.panel.operationParts.status.textContent = 'Stale explanation · inputs, settings or workspace changed. Return to the form and open Operation details again.';
        state.panel.operationParts.commandCopy.disabled = true;
    }
    return same;
}
async function copyOperationText(text, panel, acknowledgement, executable = false) {
    if (typeof text !== 'string' || !text) throw new Error('There is no complete text to copy.');
    if (executable && (!operationDetailsCurrent() || panel.operationParts.commandCopy.disabled)) throw new Error('This command is incomplete or stale. Reopen Operation details for the current inputs.');
    const parts = panel.operationParts; parts.fallback.hidden = true;
    try {
        if (typeof navigator === 'undefined' || !navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') throw new Error('Clipboard unavailable');
        await navigator.clipboard.writeText(text); parts.copyStatus.textContent = acknowledgement;
    } catch (error) {
        parts.fallback.value = text; parts.fallback.hidden = false; parts.copyStatus.textContent = 'Clipboard access was unavailable. Select and copy the exact text below.'; parts.fallback.focus();
        if (typeof parts.fallback.select === 'function') parts.fallback.select();
    }
}
async function showOperationDetails(action, argumentsValue, options = {}) {
    const workspace = workspaceVersion, generation = workspaceGeneration, version = dialogVersion, settings = explanationSettingsRevision();
    const input = () => explanationInput(action, argumentsValue, options.draft), submitted = input(), key = explanationKey(submitted), trigger = options.trigger || document.activeElement;
    const report = await describeOperation(submitted);
    if (workspace !== workspaceVersion || generation !== workspaceGeneration || version !== dialogVersion || settings !== explanationSettingsRevision() || key !== explanationKey(input()) || options.current && !options.current()) throw new Error('The inputs, settings or workspace changed while the explanation loaded. Open Operation details again.');
    const panel = operationExplanation(report), preserve = options.preserveForm && dialogOpen();
    if (preserve && surfaceKind === 'task' && !reviewDraft) {
        if (inspectionReturn) inspectionReturn(false);
        const inspector = $('task-inspector'), submit = $('dialog-submit'), cancel = $('dialog-cancel'), detail = $('dialog-operation-details');
        const saved = { handler: onSubmit, hidden: submit.hidden, disabled: submit.disabled,
            cancel: cancel.textContent, cancelClick: cancel.onclick, detailsHidden: detail.hidden,
            scroll: $('dialog-content').scrollTop || 0 };
        // Keep the actual draft nodes in the page. It is still editable, but
        // an inspection never submits it. Any edit permanently stales this
        // particular explanation until the current form is described again.
        const heading = el('h3', operationVisible(report.title || 'Operation details'));
        heading.id = 'task-inspector-title'; heading.tabIndex = -1;
        inspector.hidden = false; clear(inspector).append(heading, panel);
        $('dialog-content').classList.add('split-inspection');
        onSubmit = null; submit.hidden = true; detail.hidden = true; cancel.textContent = 'Back to form';
        inspectionReturn = (restoreFocus = true) => {
            inspectionReturn = null; operationDetailsState = null; clearTaskInspector();
            onSubmit = saved.handler; submit.hidden = saved.hidden; submit.disabled = saved.disabled;
            cancel.textContent = saved.cancel; cancel.onclick = saved.cancelClick; detail.hidden = saved.detailsHidden;
            $('dialog-content').scrollTop = saved.scroll;
            if (restoreFocus && trigger && $('dialog').contains(trigger)) trigger.focus();
            else if (restoreFocus) focusDialog();
        };
        cancel.onclick = () => inspectionReturn();
        operationDetailsState = { panel, workspace, generation, settings, key, input, current: options.current };
        if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(panel);
        heading.focus();
        return report;
    } else if (preserve) {
        const body = $('dialog-body'), saved = { nodes: Array.from(body.childNodes || body.children), title: $('dialog-title').textContent, handler: onSubmit, submit: $('dialog-submit').textContent, hidden: $('dialog-submit').hidden, disabled: $('dialog-submit').disabled, error: $('dialog-error').textContent, cancel: $('dialog-cancel').textContent, cancelClick: $('dialog-cancel').onclick, detailsHidden: $('dialog-operation-details').hidden, operationStyle: $('dialog').classList.contains('operation-dialog'), surface: surfaceKind };
        if (saved.surface === 'task') presentSurface('modal');
        clear(body).append(panel); $('dialog-title').textContent = operationVisible(report.title || 'Operation details'); $('dialog-error').textContent = ''; onSubmit = null;
        $('dialog-submit').hidden = true; $('dialog-operation-details').hidden = true; $('dialog-cancel').textContent = 'Back to form';
        inspectionReturn = () => {
            inspectionReturn = null; operationDetailsState = null; if (saved.surface === 'task') presentSurface('task'); clear(body).append(...saved.nodes); $('dialog-title').textContent = saved.title; onSubmit = saved.handler;
            $('dialog-submit').textContent = saved.submit; $('dialog-submit').hidden = saved.hidden; $('dialog-submit').disabled = saved.disabled; $('dialog-error').textContent = saved.error;
            $('dialog-cancel').textContent = saved.cancel; $('dialog-cancel').onclick = saved.cancelClick; $('dialog-operation-details').hidden = saved.detailsHidden; $('dialog').classList.toggle('operation-dialog', saved.operationStyle);
            syncQuitButton();
            if (trigger && $('dialog').contains(trigger)) trigger.focus(); else focusDialog();
        };
        $('dialog-cancel').onclick = inspectionReturn;
    } else dialog(operationVisible(report.title || 'Operation details'), panel, '', null);
    $('dialog').classList.add('operation-dialog');
    operationDetailsState = { panel, workspace, generation, settings, key, input, current: options.current };
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(panel);
    $('dialog-close').focus(); resetDialogScroll();
    return report;
}
function setDialogOperation(action, args, options = {}) {
    const control = $('dialog-operation-details'); control.hidden = false; control.disabled = false;
    control.onclick = safe(async () => {
        if (control.disabled) return;
        control.disabled = true;
        try { return await showOperationDetails(action, args, Object.assign({}, options, { preserveForm: true, trigger: control })); }
        finally { control.disabled = false; }
    });
}
function operationDetailsButton(action, args, options = {}) {
    const control = button('Operation details', () => showOperationDetails(action, args, Object.assign({}, options, { trigger: control })));
    control.setAttribute('aria-label', 'Operation details · ' + (options.label || action.replace(/_/g, ' '))); return control;
}

function pager(container, total, offset, step, fn, noun = '') {
    clear(container);
    const count = total ? (offset + 1) + '–' + Math.min(total, offset + step) + ' of ' + total.toLocaleString() : '0 records';
    const suffix = noun ? ' ' + noun : '', range = el('span', count + suffix);
    container.append(range);
    if (!offset && total <= step) return range;
    const prev = button('Previous' + suffix, () => fn(Math.max(0, offset - step)));
    const next = button('Next' + suffix, () => fn(offset + step));
    prev.disabled = offset === 0; next.disabled = offset + step >= total;
    container.append(prev, next);
    return range;
}
function targetPanels(container, entries, noun, build) {
    if (entries.length <= PAGE_SIZE) {
        for (const item of entries) container.append(build(item));
        return;
    }
    const pages = el('div', undefined, 'pager'), panels = el('div');
    container.append(pages, panels);
    function render(offset) {
        const navigating = pages.contains(document.activeElement);
        const range = pager(pages, entries.length, offset, PAGE_SIZE, render, noun);
        clear(panels);
        for (const item of entries.slice(offset, offset + PAGE_SIZE)) panels.append(build(item));
        if (navigating) { range.tabIndex = -1; range.focus(); }
    }
    render(0);
}
let preferenceTimer = null, preferenceWrite = null, preferencePending = false;
let pendingSubmissions = 0, preferenceFailure = null, workspaceSwitching = false;
function preferenceDiagnostic(error, workspace) {
    if (workspace !== workspaceVersion) return;
    preferenceFailure = error ? { code: error.code || 'PREFERENCES', message: error.message, unconfirmed: !error.status } : null;
    renderPreferenceDiagnostic();
}
function renderPreferenceDiagnostic() {
    const state = $('preference-state');
    state.hidden = !preferenceFailure && !unconfirmedResumes.size;
    state.textContent = unconfirmedResumes.size ? 'Settings autosave paused · retry unconfirmed' : preferenceFailure ? 'Settings not saved · see Activity' : '';
    state.title = unconfirmedResumes.size ? 'A retry response was not confirmed. Check Jobs, then explicitly reconnect the workspace before settings autosave resumes. No retry was repeated.' : preferenceFailure ? preferenceFailure.message : '';
    const evidence = clear($('activity-diagnostics'));
    evidence.hidden = !preferenceFailure && !unconfirmedResumes.size;
    if (preferenceFailure) evidence.append(el('h2', 'Interface settings were not saved'), el('p', preferenceFailure.message, 'error'), exactRecord(preferenceFailure, 'Settings failure evidence'));
    if (unconfirmedResumes.size) evidence.append(el('p', state.title, 'error'), el('p', 'Unconfirmed jobs: ' + Array.from(unconfirmedResumes).join(', '), 'path'));
}
function beginSubmission() {
    pendingSubmissions++;
    clearTimeout(preferenceTimer);
    preferenceTimer = null;
    syncQuitButton();
}
function finishSubmission() {
    pendingSubmissions--;
    syncQuitButton();
    schedulePreferences();
}
function preferencesReady() {
    return preferencePending && !preferenceWrite && !pendingSubmissions && !unconfirmedResumes.size && !workspaceSwitching && !S.active && !serviceStopped;
}
function schedulePreferences() {
    clearTimeout(preferenceTimer);
    preferenceTimer = null;
    if (preferencesReady()) preferenceTimer = setTimeout(() => {
        preferenceTimer = null;
        if (preferencesReady()) return savePreferences();
    }, 350);
}
function savePreferences() {
    preferencePending = false;
    const workspace = workspaceVersion;
    const values = { selected_plan: temporaryPlan(S.plan) ? null : S.plan, selected_snapshot: S.scan };
    // Keep the actual in-flight request so foreground work can drain it once.
    // Failed settings remain visible; they never trigger a user-work retry.
    const pending = request('/api/preferences', values).then(
        () => preferenceDiagnostic(null, workspace),
        error => preferenceDiagnostic(error, workspace)
    );
    preferenceWrite = pending;
    pending.then(() => {
        if (preferenceWrite === pending) preferenceWrite = null;
        schedulePreferences();
    });
    return pending;
}
function prefs() {
    preferencePending = true;
    schedulePreferences();
}
// Quit and switch reserve the workspace first, so the timer cannot race them.
async function finishPreferences() {
    const flushSelection = preferencePending && !S.active && !unconfirmedResumes.size;
    clearTimeout(preferenceTimer);
    preferenceTimer = null;
    if (preferenceWrite) await preferenceWrite;
    if (flushSelection && !preferenceFailure) await savePreferences();
}
// The two buttons represent one session choice. Never use the settings
// writer for navigation, OS theme changes or toggling an in-progress task.
const systemDark = typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(prefers-color-scheme: dark)') : null;
function darkMode() {
    return S.appearance === 'dark' || (S.appearance === 'system' && !!systemDark && systemDark.matches);
}
function showThemeAction() {
    const dark = darkMode(), label = dark ? 'Switch to light mode' : 'Switch to dark mode';
    for (const id of ['appearance', 'startup-appearance']) {
        const control = $(id);
        control.classList.toggle('show-sun', dark);
        control.title = label; control.setAttribute('aria-label', label);
    }
}
function appearance(value) {
    S.appearance = ['dark', 'light'].includes(value) ? value : 'system';
    if (S.appearance === 'system') document.documentElement.removeAttribute('data-appearance');
    else document.documentElement.dataset.appearance = S.appearance;
    showThemeAction();
}
$('startup-appearance').onclick = $('appearance').onclick = () => appearance(darkMode() ? 'light' : 'dark');
if (systemDark) {
    if (systemDark.addEventListener) systemDark.addEventListener('change', showThemeAction);
    else if (systemDark.addListener) systemDark.addListener(showThemeAction);
}
appearance('system');

function setNavigation(open, restoreFocus = false) {
    $('workflow').classList.toggle('open', open);
    $('navigation-shade').hidden = !open;
    $('navigation-toggle').setAttribute('aria-expanded', String(open));
    if (open) ($('workflow').querySelector('[aria-current=page]') || $('navigation-close')).focus();
    else if (restoreFocus) $('navigation-toggle').focus();
}
$('navigation-toggle').onclick = () => setNavigation(true);
$('navigation-close').onclick = $('navigation-shade').onclick = () => setNavigation(false, true);
document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !$('navigation-shade').hidden) {
        event.preventDefault(); event.stopImmediatePropagation(); setNavigation(false, true);
    }
}, true);
document.addEventListener('focusin', event => {
    if (!$('navigation-shade').hidden && !$('workflow').contains(event.target)) setNavigation(false);
});
if (typeof window !== 'undefined' && window.matchMedia) {
    const narrow = window.matchMedia('(max-width:940px)');
    const closeNavigation = () => setNavigation(false);
    if (narrow.addEventListener) narrow.addEventListener('change', closeNavigation);
    else if (narrow.addListener) narrow.addListener(closeNavigation);
}
// Stage and Copy share the same records and review services. Keep their
// presentation separate without inventing a second persisted workspace mode.
let copyView = false, libraryView = false;
function activeRoute() {
    return copyView ? 'copy' : libraryView ? 'library' : S.view;
}
function view(name, push = true) {
    if (dialogOpen() && surfaceKind === 'task' && name !== activeRoute()) return;
    const copy = name === 'copy', library = name === 'library', screen = copy || library ? 'archive' : name;
    const changed = S.view !== screen || copy !== copyView || library !== libraryView;
    if (changed) { beginRead('catalogue-reverify'); beginRead('catalogue-members'); }
    // Completions, draft resumption and the sidebar use the same browser
    // history. Back and Forward repaint without creating another entry.
    if (changed && push && typeof window !== 'undefined' && window.history && routeView() !== name)
        window.history.pushState(null, '', '#view=' + name);
    copyView = copy; libraryView = library; S.view = screen;
    $('view-archive').classList.toggle('library-view', library);
    if (library) $('archive-catalogues').open = true;
    $('view-archive').classList.toggle('copy-view', copy);
    const allocationHome = $(copy ? 'copy-allocation' : 'plan-allocation');
    if ($('allocation').parentElement !== allocationHome) {
        allocationHome.append($('allocation'));
        $('allocation').open = false;
    }
    document.querySelectorAll('.view').forEach(x => x.hidden = x.id !== 'view-' + screen);
    document.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-current', b.dataset.view === name ? 'page' : 'false'));
    workflowGuidance();
    if (changed) { $('main').scrollTop = 0; if (typeof window !== 'undefined' && typeof window.scrollTo === 'function') window.scrollTo(0, 0); }
}
const ROUTE_VIEWS = ['sources', 'plan', 'archive', 'copy', 'restore', 'library', 'media', 'jobs', 'settings'];
function routeView() {
    if (typeof window === 'undefined' || !window.location) return null;
    const match = /^#view=(sources|plan|archive|copy|restore|library|media|jobs|settings)$/.exec(window.location.hash || '');
    return match && match[1];
}
async function navigateView(name, push = true) {
    if (!ROUTE_VIEWS.includes(name)) return;
    if (dialogOpen() && surfaceKind === 'task') suspendTask();
    if (dialogOpen()) return;
    const drawer = !$('navigation-shade').hidden;
    if (drawer) setNavigation(false);
    view(name, push);
    if (drawer) $('main').focus();
    if (name === 'plan') previewArchive();
    await loadCurrentView();
}
async function loadCurrentView() {
    if (S.view === 'archive') return archiveView();
    if (S.view === 'settings') return openSettings();
    if (S.view === 'jobs') return openJobs();
    if (S.view === 'media') {
        await loadList('builds');
        if (S.view === 'media') renderMediaOverview();
    }
}
document.querySelectorAll('[data-view]').forEach(b => b.onclick = safe(() => navigateView(b.dataset.view)));
if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('popstate', safe(() => navigateView(routeView() || 'sources', false)));
function defaultOption(key) {
    const record = S.status && S.status.operational_settings;
    if (!record || !record.values || !Object.prototype.hasOwnProperty.call(record.values, key)) throw new Error('Reload workspace settings before starting new work.');
    return record.values[key];
}
function settingsChanged() {
    if (settingsBusy) return;
    settingsDirty = true;
    $('settings-state').textContent = 'Unsaved edits · Save opens a review. Cancel discards these edits.';
    $('settings-save').disabled = settingsBusy;
    $('settings-cancel').disabled = settingsBusy; $('settings-reset').disabled = true;
}
function renderSettings() {
    const body = clear($('settings-fields')), groups = new Map(); settingsInputs.clear();
    $('settings-workspace').textContent = settingsRecord.workspace + ' · revision ' + settingsRecord.revision;
    const labels = { filesystem: 'Filesystem traversal', everything: 'Everything · required, no implicit fallback', auto: 'Automatic · explicitly allow fallback', report: 'Report unknown index coverage', 'require-complete': 'Require complete coverage · fail when unproven', reconcile: 'Reconcile through filesystem traversal', none: 'Plain PAX TAR', gzip: 'gzip', zstd: 'Zstandard', 'zip-store': 'ZIP Store', 'zip-deflate': 'ZIP Deflate', 'logical-files-v1': 'Ordinary files and paths', 'posix-user-xattrs-v1': 'Ordinary files + POSIX user xattrs', system: 'System', light: 'Light', dark: 'Dark', native: nativeMetadataLabels.native, portable: nativeMetadataLabels.portable, discard: nativeMetadataLabels.discard, 'apple-forks-v1': preservationLabels['apple-forks-v1'], 'windows-ads-v1': preservationLabels['windows-ads-v1'] };
    for (const definition of settingsSchema.fields) {
        let group = groups.get(definition.group);
        if (!group) { group = el('fieldset', undefined, 'panel settings-group'); group.append(el('legend', definition.group)); groups.set(definition.group, group); body.append(group); }
        const uniqueLabels = { 'interface.appearance': 'Workspace appearance', 'defaults.build.preservation': 'Default preservation profile', 'defaults.plan.level': 'Default compression level' };
        const title = (uniqueLabels[definition.key] || definition.label) + (definition.unit ? ' · ' + definition.unit : ''), value = settingsRecord.values[definition.key];
        let control;
        if (definition.kind === 'choice') control = select(title, definition.choices.map(choice => [choice, definition.key === 'defaults.plan.codec' && choice === 'auto' ? 'Automatic compression heuristic' : labels[choice] || choice]), value);
        else if (definition.kind === 'boolean') control = checkbox(title, value);
        else if (definition.unit === 'bytes') {
            control = field(title, value === null ? '' : String(value));
            control.input.inputMode = 'numeric';
        } else control = field(title, value === null ? '' : value, definition.kind === 'string' ? 'text' : 'number');
        if (value === null) control.input.placeholder = 'Automatic';
        control.input.setAttribute('aria-label', title);
        control.input.setAttribute('data-setting-key', definition.key);
        if (definition.kind === 'integer') control.input.step = '1';
        if (definition.minimum !== null && definition.minimum !== undefined) control.input.min = String(definition.minimum);
        if (definition.maximum !== null && definition.maximum !== undefined) control.input.max = String(definition.maximum);
        control.input.addEventListener('input', settingsChanged); control.input.addEventListener('change', settingsChanged);
        const row = el('div', undefined, 'setting-row');
        row.append(control.label, el('p', definition.description, 'muted'), el('small', (settingsRecord.origins[definition.key] === 'workspace' ? 'Saved workspace default' : 'Built-in default') + ' · ' + definition.key, 'setting-origin'));
        group.append(row); settingsInputs.set(definition.key, { input: control.input, definition });
    }
    settingsDirty = false;
    $('settings-save').disabled = true; $('settings-cancel').disabled = true; $('settings-reset').disabled = settingsBusy;
    $('settings-state').textContent = 'Saved revision ' + settingsRecord.revision + '. Changes affect new work only.';
}
async function openSettings(reload = false) {
    if (settingsBusy) return;
    if (settingsRecord && !reload) {
        const saved = S.status && S.status.operational_settings;
        if (!saved || saved.revision === settingsRecord.revision) return;
        if (settingsDirty) {
            $('settings-state').textContent = 'Saved settings changed to revision ' + saved.revision + '. Your draft is retained; reload saved settings before saving it.';
            return;
        }
        // A clean form can follow a newer observed revision on re-entry.
        // Never replace a draft when a different client changes a saved default.
    }
    const ticket = beginRead('settings'); $('settings-state').textContent = 'Loading workspace settings…';
    if (preferenceWrite) await preferenceWrite;
    if (!currentRead('settings', ticket)) return;
    const results = await Promise.all([read('settings'), read('settings_schema')]);
    if (!currentRead('settings', ticket)) return;
    settingsRecord = results[0]; settingsSchema = results[1];
    if (!settingsRecord || !settingsRecord.values || !settingsSchema || !Array.isArray(settingsSchema.fields)) throw new Error('The service did not return a supported settings document.');
    if (S.status) S.status.operational_settings = settingsRecord;
    syncOperationChoices(); renderSettings();
}
async function withSettingsLock(workspace, callback) {
    settingsBusy = true; $('settings-save').disabled = true; $('settings-cancel').disabled = true; $('settings-reload').disabled = true; $('settings-reset').disabled = true;
    for (const control of settingsInputs.values()) control.input.disabled = true;
    try {
        return await callback();
    } catch (error) {
        if (workspace === workspaceVersion) $('settings-state').textContent = (error.code && !error.message.includes(error.code) ? error.code + ' · ' : '') + error.message + ' Your draft is retained; reload saved settings to review a newer revision.';
        throw error;
    } finally {
        if (workspace === workspaceVersion) { settingsBusy = false; for (const control of settingsInputs.values()) control.input.disabled = false; $('settings-save').disabled = !settingsDirty; $('settings-cancel').disabled = !settingsDirty; $('settings-reload').disabled = false; $('settings-reset').disabled = settingsDirty; }
    }
}
async function settingsReview(action, args) {
    const review = await read('preflight_' + action, args);
    if (!review || review.operation !== action || !review.approval || !Array.isArray(review.changes) ||
            !Array.isArray(review.write_targets) || review.write_targets.length || review.settings_revision !== args.expected_revision) {
        throw new Error('Incomplete workspace settings review. Reload settings before saving.');
    }
    return review;
}
async function applySettings(action, args, review, workspace) {
    if (workspace !== workspaceVersion || !settingsRecord || args.expected_revision !== settingsRecord.revision) throw new Error('Workspace or saved revision changed. Review settings again.');
    const result = await work(action, Object.assign({}, args, { approval: review.approval }));
    if (workspace !== workspaceVersion) return;
    settingsRecord = result;
    if (S.status) S.status.operational_settings = result;
    if (review.changes.some(change => change.key === 'interface.appearance')) appearance(result.values['interface.appearance']);
    renderSettings();
}
async function saveSettings() {
    if (settingsBusy || !settingsDirty || !settingsRecord || dialogOpen()) return;
    const args = settingsDraftArguments(), workspace = workspaceVersion, opened = dialogVersion;
    const review = await withSettingsLock(workspace, () => settingsReview('settings_update', args));
    if (workspace !== workspaceVersion || opened !== dialogVersion || !settingsDirty) return;
    const changes = reportTable(['Setting', 'Saved value', 'New value'], review.changes.map(change => [change.label, String(change.before), String(change.after)]));
    const body = [el('p', 'Save defaults for future operations in ' + review.workspace + '. Existing plans and queued jobs keep their choices.'), changes];
    if (args.changes['defaults.scan.hash_files']) body.push(el('p', 'Hashing reads the contents of every file during acquisition.'));
    dialog('Review workspace settings', body, 'Confirm settings', async () => {
        if (workspace !== workspaceVersion || !settingsDirty || JSON.stringify(args) !== JSON.stringify(settingsDraftArguments())) throw new Error('The draft changed. Review settings again.');
        closeDialog();
        await withSettingsLock(workspace, () => applySettings('settings_update', args, review, workspace));
    });
    setDialogOperation('settings_update', () => args);
}
function resetSettingsDialog() {
    if (settingsBusy || !settingsRecord || !settingsSchema) throw new Error('Load saved settings and wait for the current settings operation.');
    if (settingsDirty) throw new Error('Save or cancel the current draft before resetting saved defaults.');
    const workspace = workspaceVersion, revision = settingsRecord.revision;
    const groups = Array.from(new Set(settingsSchema.fields.map(definition => definition.group)));
    const scope = select('Reset scope', [['group', 'One settings group'], ['key', 'One setting'], ['all', 'All saved defaults']], 'group');
    const group = select('Settings group', groups.map(value => [value, value]), groups[0]);
    const key = select('Setting to reset', settingsSchema.fields.map(definition => [definition.key, definition.label + ' · ' + definition.key]), settingsSchema.fields[0].key);
    const preview = el('div'); let keys = [];
    function update() {
        group.label.hidden = scope.input.value !== 'group'; key.label.hidden = scope.input.value !== 'key';
        const selected = settingsSchema.fields.filter(definition => settingsRecord.origins[definition.key] === 'workspace' && (scope.input.value === 'all' || scope.input.value === 'group' && definition.group === group.input.value || scope.input.value === 'key' && definition.key === key.input.value));
        keys = selected.map(definition => definition.key); clear(preview);
        preview.append(el('p', keys.length + ' saved override(s) will return to built-in values. Existing plans, queued jobs and archives keep their recorded choices.'));
        if (keys.length) preview.append(reportTable(['Setting', 'Saved value', 'Built-in value'], selected.map(definition => [definition.label, String(settingsRecord.values[definition.key]), String(definition.default)])));
        else preview.append(el('p', 'This scope already uses built-in defaults.', 'muted'));
        $('dialog-submit').disabled = !keys.length;
    }
    for (const control of [scope, group, key]) control.input.addEventListener('change', update);
    taskPage('Reset saved workspace defaults', [scope.label, group.label, key.label, preview], 'Reset selected defaults', async () => {
        if (workspace !== workspaceVersion || revision !== settingsRecord.revision) throw new Error('Workspace or saved revision changed; review the reset again.');
        if (!keys.length) throw new Error('Choose at least one saved override.');
        const args = { keys: keys.slice(), expected_revision: revision };
        closeDialog();
        await withSettingsLock(workspace, async () => {
            const review = await settingsReview('settings_reset', args);
            await applySettings('settings_reset', args, review, workspace);
        });
    });
    update();
    setDialogOperation('settings_reset', () => ({ keys: keys.slice(), expected_revision: revision }));
}
$('settings-reset').onclick = safe(resetSettingsDialog);
$('diagnostics-open').onclick = () => diagnosticsDialog();
function diagnosticsDialog(jobIds = []) {
    const workspace = workspaceVersion, receipt = el('section'), output = field('New diagnostic JSON file'), selected = field('Diagnostic job IDs (optional)', jobIds.join(', ')), limit = select('Recent jobs to include', [['20', '20 recent jobs + active work'], ['50', '50 recent jobs + active work']], '20'), paths = checkbox('Include recorded filesystem paths and filenames in this report'), preview = el('div');
    preview.setAttribute('aria-live', 'polite');
    const options = () => {
        const values = selected.input.value.trim().split(/[\s,]+/).filter(Boolean), args = { limit: Number(limit.input.value), include_paths: paths.input.checked };
        if (values.length) {
            if (values.length > 50 || values.some(id => !/^task-[0-9a-f]{16}$/.test(id)) || new Set(values).size !== values.length) throw new Error('Enter at most 50 distinct durable job IDs, as shown in Jobs.');
            args.job_ids = values;
        }
        return args;
    };
    const inspect = button('Preview diagnostic report', async () => {
        const opened = dialogVersion, ticket = beginRead('diagnostics'), args = options(); inspect.disabled = true;
        try {
            const record = await read('diagnostics_report', args);
            if (workspace !== workspaceVersion || opened !== dialogVersion || !currentRead('diagnostics', ticket)) return;
            clear(preview).append(el('h3', 'Diagnostic preview'), el('p', record.jobs.length + (record.jobs.length === 1 ? ' recorded job · ' : ' recorded jobs · ') + (record.privacy.paths_included ? 'filesystem paths included by request' : 'filesystem paths omitted')), el('p', record.evidence_basis, 'muted'), exactRecord(record, 'Inspect all report fields and omission policy'));
        } finally { inspect.disabled = false; }
    });
    for (const control of [selected.input, limit.input, paths.input]) for (const event of ['input', 'change']) control.addEventListener(event, () => { beginRead('diagnostics'); clear(preview).append(el('p', 'Report choices changed. Preview again to inspect this scope.', 'muted')); });
    taskPage('Prepare support diagnostics', [el('p', 'The report contains bounded runtime facts, typed settings origins and durable job counters. It is not a workspace backup and does not read source contents or probe drives.', 'muted'), selected.label, limit.label, paths.label, el('p', 'Disclosing paths can reveal account names and filenames. Even with paths enabled, job arguments, approval and session tokens, free-text errors, events and setting strings remain excluded.', 'muted'), inspect, operationDetailsButton('diagnostics_report', options, { label: 'diagnostic preview', preserveForm: true }), preview, output.label, el('p', 'Export creates one new JSON file outside the workspace and recorded source, archive and destination roots. Existing files are never replaced. It regenerates current evidence using these choices.', 'muted'), receipt], 'Export diagnostic report', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen diagnostics.');
        if (!output.input.value.trim()) throw new Error('Choose a new diagnostic file under an existing directory.');
        const args = Object.assign(options(), { output: output.input.value.trim() }), saved = captureForm();
        await reviewAndRun('export_diagnostics', args, result => {
            const facts = () => [el('p', result.path, 'path'), el('p', size(result.bytes) + ' · ' + result.jobs + (result.jobs === 1 ? ' recorded job' : ' recorded jobs')), el('p', result.paths_included ? 'Filesystem paths were explicitly included. Review the file before sharing.' : 'Filesystem paths were omitted. Arguments, tokens and free-text evidence are excluded.'), el('p', 'SHA-256: ' + result.sha256, 'path'), exactRecord(result, 'Export receipt')];
            openContextPanel('diagnostics-receipt', 'Diagnostic report exported', facts(), null, false);
            clear(receipt).append(el('h3', 'Diagnostic report exported'), ...facts());
            if (!dialogOpen() && activeRoute() === saved.view && workspace === workspaceVersion) {
                restoreForm(saved);
                if (typeof receipt.scrollIntoView === 'function') receipt.scrollIntoView({ block: 'nearest' });
            }
        });
    });
    setDialogOperation('export_diagnostics', () => Object.assign(options(), { output: output.input.value.trim() }));
}
function historyMaintenanceDialog() {
    const workspace = workspaceVersion, output = field('Progress history export file'), jobs = field('Completed or cancelled job IDs (optional)'), keep = field('Recent phases and steps to keep per job', '100', 'number');
    keep.input.step = '1'; keep.input.min = '1'; keep.input.max = '10000';
    taskPage('Export and compact progress history', [output.label, jobs.label, keep.label, el('p', 'Empty job IDs choose a bounded eligible group of completed or cancelled jobs. The next review lists the exact selection before any files or history change.', 'muted'), el('p', 'The export contains private progress history, including paths and event text. Choose a file outside source, archive, destination and workspace roots. A matching previous export can be verified for interrupted continuation; unrelated files are never replaced.', 'review-note'), el('p', 'Active, paused, waiting and interrupted job evidence is retained. Compaction makes SQLite pages reusable and does not promise that the database file shrinks.', 'muted')], 'Review history compaction', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen history maintenance.');
        const ids = jobs.input.value.trim().split(/[\s,]+/).filter(Boolean), count = Number(keep.input.value), path = output.input.value.trim();
        if (!path) throw new Error('Choose the progress-history export filename.');
        if (!Number.isInteger(count) || count < 1 || count > 10000) throw new Error('Keep between 1 and 10,000 recent phases and steps per job.');
        if (ids.length > 50 || new Set(ids).size !== ids.length || ids.some(id => !/^task-[0-9a-f]{16}$/.test(id))) throw new Error('Enter at most 50 distinct durable job IDs, as shown in Jobs.');
        const args = { output: path, keep_steps: count }; if (ids.length) args.job_ids = ids;
        await reviewAndRun('history_compact', args, result => {
            view('jobs'); const out = clear($('history-maintenance-result'));
            out.append(el('h3', 'Progress history exported and compacted'), el('p', result.path, 'path'), el('p', result.removed_progress_records + ' old progress records compacted. Authoritative job and archive evidence remains retained.'), el('p', 'SHA-256: ' + result.sha256, 'path'), el('p', 'Keep the verified private export with your workspace records. Database pages are reusable; file size need not shrink.', 'muted'), exactRecord(result, 'Compaction and export receipt'));
            out.append(button('Verify saved history export', () => work('history_inspect', { path: result.path }, checked => { out.append(el('p', 'Saved export verified: ' + size(checked.bytes) + ' · SHA-256 ' + checked.sha256, 'path')); })));
        });
    });
    setDialogOperation('history_compact', () => { const args = { output: output.input.value.trim(), keep_steps: Number(keep.input.value) }, ids = jobs.input.value.trim().split(/[\s,]+/).filter(Boolean); if (ids.length) args.job_ids = ids; return args; });
}
$('history-maintenance').onclick = safe(historyMaintenanceDialog);
$('settings-form').addEventListener('submit', async e => { e.preventDefault(); try { await saveSettings(); } catch (error) { $('settings-state').textContent = error.message + ' Your draft is retained. Review saved settings before retrying.'; } });
$('settings-cancel').onclick = () => { if (!settingsBusy && settingsRecord) renderSettings(); };
$('settings-reload').onclick = safe(() => openSettings(true));
$('settings-check').onclick = safe(async () => {
    const ticket = beginRead('settings-check'), body = clear($('settings-check-result')); $('settings-check').disabled = true;
    body.append(el('p', 'Checking the saved Everything configuration…', 'muted'));
    try {
        const report = await read('settings_check', { tool: 'everything', root: $('settings-check-root').value.trim() || null });
        if (!currentRead('settings-check', ticket)) return;
        clear(body).append(el('h3', String(report.status).replace(/_/g, ' ')), el('p', report.reason || 'IPC/version evidence is available. Coverage and freshness remain unproven.'), exactRecord(report, 'Readiness evidence and unknowns'));
    } catch (error) { if (currentRead('settings-check', ticket)) clear(body).append(el('p', error.message, 'error')); throw error; }
    finally { if (currentRead('settings-check', ticket)) $('settings-check').disabled = false; }
});
function jobState(record) {
    if (record.state === 'RUNNING' && (record.control === 'CANCEL' || record.cancel_requested || record.progress && record.progress.cancel_requested)) return 'Running · cancellation requested';
    if (record.state === 'RUNNING' && (record.control === 'PAUSE' || record.pause_requested || record.progress && record.progress.pause_requested)) return 'Running · pause requested';
    return String(record.state || 'unknown').toLowerCase();
}
function jobEvidence(record) {
    const parts = [], liveness = record.progress && record.progress.liveness;
    if (record.durable_status_stale) parts.push('Durable status is stale; the service is still responding.');
    if (record.progress_source === 'WORKER_MEMORY') parts.push('Progress comes from the current worker.');
    else if (record.progress_source) parts.push('Progress comes from a recorded checkpoint.');
    if (record.state === 'RUNNING' && liveness) {
        parts.push(Number.isFinite(liveness.worker_checkpoint_age_seconds) ? 'Worker checkpoint age in this snapshot: ' + duration(liveness.worker_checkpoint_age_seconds) + '.' : 'No worker checkpoint is recorded in this snapshot.');
        if (Number.isFinite(liveness.counter_age_seconds)) parts.push('Counter age: ' + duration(liveness.counter_age_seconds) + '.');
    }
    const space = record.result && record.result.control_space;
    if (space && space.peak_growth_bytes !== undefined) {
        parts.push('Sampled catalogue growth peaked at ' + byteLabel(space.peak_growth_bytes) +
            ' over ' + (space.elapsed_ms / 1000).toLocaleString() + ' s. Scratch and payloads excluded.');
        if (space.post_commit_warning) parts.push(space.post_commit_warning);
    }
    if (record.arguments_omitted && !record.details_incomplete) parts.push('Free memory and reopen this job to inspect its saved arguments.');
    if (record.result_omitted) parts.push('Free memory and reopen this job to inspect its saved result (' + byteLabel(record.result_bytes) + ').');
    if (record.details_incomplete) parts.push('Full durable details are unavailable; completion is awaiting a fresh read.');
    return parts.join(' ');
}
async function openJobs(offset = jobOffset) {
    const ticket = beginRead('jobs'), rows = await read('jobs', { limit: PAGE_SIZE, offset });
    if (!currentRead('jobs', ticket)) return;
    if (!Array.isArray(rows)) throw new Error('The service did not return a supported job page.');
    jobRows = rows; jobOffset = offset; renderJobs(); renderSubmissionReceipts();
}
function setText(node, value) {
    const text = String(value === undefined || value === null ? '' : value);
    if (node.textContent !== text) node.textContent = text;
}
function jobExpectation(record) {
    if (!record || record.control_generation === undefined) return {};
    return { expected_generation: record.control_generation, expected_state: record.state };
}
let jobCardSequence = 0;
function jobCard(id) {
    const card = el('article', undefined, 'panel job-card'), header = el('div', undefined, 'toolbar job-heading'), actions = el('div', undefined, 'toolbar job-actions');
    const nodes = { card, title: el('h2'), state: badge(''), identity: el('p', undefined, 'path job-identity'), facts: el('p', undefined, 'muted job-facts'), evidence: el('p', undefined, 'review-note job-evidence'), wait: el('p', undefined, 'review-note job-wait'), error: el('p', undefined, 'error job-error'), progress: el('p', undefined, 'muted job-progress'), bar: el('progress', undefined, 'job-progress-bar'), actions, controls: new Map() };
    card.setAttribute('data-job-id', id);
    // A tab stop needs the job context even when several scans share a verb.
    // Keep references stable as status changes and independent of imported IDs.
    const prefix = 'job-card-' + (++jobCardSequence);
    nodes.title.id = prefix + '-title';
    nodes.identity.id = prefix + '-identity';
    nodes.context = nodes.title.id + ' ' + nodes.identity.id;
    card.setAttribute('aria-labelledby', nodes.context);
    header.append(nodes.title, nodes.state);
    const controls = [
        ['job_pause', 'Request pause'], ['job_cancel', 'Request cancellation'],
        ['job_reconcile', 'Review stopped-job recovery'], ['job_resume', 'Resume after current review']
    ].map(([action, label]) => ({ action, label, get args() { return Object.assign({job_id: id}, nodes.expected); } }));
    controls.unshift({ action: 'job', args: {job_id: id}, label: 'Read job evidence' });
    actions.append(button('Details and events', () => showJob(id)), operationChoicesButton('Job controls', controls));
    for (const field of actions.querySelectorAll('button,select')) field.setAttribute('aria-describedby', nodes.context);
    card.append(header, nodes.identity, nodes.facts, nodes.evidence, nodes.wait, nodes.error, nodes.progress, nodes.bar, actions);
    return nodes;
}
function jobControl(nodes, label, visible, disabled, action) {
    let control = nodes.controls.get(label);
    if (!control && visible) {
        control = button(label, action);
        control.setAttribute('aria-describedby', nodes.context);
        nodes.controls.set(label, control);
        nodes.actions.append(control);
    }
    if (control) { control.hidden = !visible; control.disabled = !visible || disabled; }
}
function renderJobs() {
    const list = $('jobs-list'), desired = [];
    const historyIds = new Set(jobRows.map(record => record.id));
    const pinned = S.tasks.filter(record => ['RUNNING', 'QUEUED'].includes(record.state) && !historyIds.has(record.id));
    const range = jobRows.length ? 'Showing history jobs ' + (jobOffset + 1) + '–' + (jobOffset + jobRows.length) + '.' : 'No history jobs on this page.';
    setText($('jobs-summary'), range + (pinned.length ? ' ' + pinned.length + ' active job(s) outside this page shown first.' : '') + ' Completed results stay in the workspace.');
    for (const record of [...pinned, ...jobRows]) {
        let nodes = jobCards.get(record.id);
        if (!nodes) { nodes = jobCard(record.id); jobCards.set(record.id, nodes); }
        nodes.expected = jobExpectation(record);
        desired.push(nodes.card);
        setText(nodes.title, String(record.action).replace(/_/g, ' ')); setText(nodes.state, record.state);
        nodes.state.className = 'badge ' + (record.state === 'FAILED' ? 'blocked' : ['WAITING', 'INTERRUPTED', 'PAUSED'].includes(record.state) ? 'review' : 'ready');
        setText(nodes.identity, record.id + ' · ' + jobState(record));
        setText(nodes.facts, 'Created ' + (record.created || 'not recorded') + ' · attempts ' + (record.attempt_count || 0) + ' · settings revision ' + (record.settings_revision === null || record.settings_revision === undefined ? 'not recorded' : record.settings_revision));
        const evidence = jobEvidence(record); nodes.evidence.hidden = !evidence; if (evidence) setText(nodes.evidence, evidence);
        nodes.wait.hidden = !record.wait_reason;
        if (record.wait_reason) setText(nodes.wait, typeof record.wait_reason === 'string' ? record.wait_reason : record.wait_reason.message || record.wait_reason.code || 'Waiting for a required resource or operator decision.');
        nodes.error.hidden = !record.error;
        if (record.error) setText(nodes.error, record.error.code + ': ' + record.error.message);
        const hasProgress = record.progress && Number.isFinite(record.progress.done);
        nodes.progress.hidden = !hasProgress;
        nodes.bar.hidden = !hasProgress || !['RUNNING', 'QUEUED'].includes(record.state);
        if (hasProgress) {
            setText(nodes.progress, record.progress.phase + ' · ' + progressText(record));
            nodes.progress.title = progressByteDetail(record.progress);
            nodes.bar.setAttribute('aria-label', record.action + ' active step');
            if (Number.isFinite(record.progress.total) && record.progress.total > 0) { nodes.bar.max = record.progress.total; nodes.bar.value = Math.min(record.progress.done, record.progress.total); }
            else if (['RUNNING', 'QUEUED'].includes(record.state)) nodes.bar.removeAttribute('value');
            else { nodes.bar.max = 1; nodes.bar.value = record.state === 'COMPLETE' ? 1 : 0; }
        }
        jobControl(nodes, 'Pause', ['RUNNING', 'QUEUED'].includes(record.state), jobControls.has(record.id) || record.control === 'PAUSE' || record.control === 'CANCEL', () => controlJob(record.id, 'pause', nodes.expected));
        jobControl(nodes, 'Cancel', ['RUNNING', 'QUEUED', 'PAUSED', 'WAITING', 'INTERRUPTED'].includes(record.state), jobControls.has(record.id) || record.control === 'CANCEL', () => controlJob(record.id, 'cancel', nodes.expected));
        jobControl(nodes, 'Review recovery…', ['PAUSED', 'WAITING', 'INTERRUPTED', 'FAILED', 'CANCELLED'].includes(record.state), jobControls.has(record.id), () => reviewJobRetry(record.id, nodes.expected));
    }
    for (const [id, nodes] of jobCards) if (!desired.includes(nodes.card)) {
        // A new history page must not remove a control while the operator is using it.
        // At most the focused old card remains; it is removed after focus leaves.
        if (nodes.card.contains(document.activeElement)) desired.push(nodes.card);
        else { if (nodes.card.parentElement === list) list.removeChild(nodes.card); jobCards.delete(id); }
    }
    desired.forEach((card, index) => { if (list.children[index] !== card && !card.contains(document.activeElement)) list.insertBefore(card, list.children[index] || null); });
    if (!jobPageControls) {
        const previous = button('Newer jobs', () => openJobs(Math.max(0, jobOffset - PAGE_SIZE))), next = button('Older jobs', () => openJobs(jobOffset + PAGE_SIZE));
        $('jobs-pages').append(previous, next); jobPageControls = { previous, next };
    }
    jobPageControls.previous.disabled = jobOffset === 0; jobPageControls.next.disabled = jobRows.length < PAGE_SIZE;
}
function jobOutcome(id, result) { notice('Job ' + id + ' · ' + jobState(result)); }
function stopNotice(id, action, result) {
    if (['QUEUED', 'RUNNING'].includes(result.state)) {
        notice((action === 'pause' ? 'Pause' : 'Cancellation') + ' requested for ' + id + '. A running worker stops only at a safe checkpoint.');
        $('notice').dataset.stopJob = id;
    } else jobOutcome(id, result);
}
async function controlJob(id, action, expected = {}) {
    if (serviceStopped || workspaceSwitching) throw new Error('Reconnect the active workspace before controlling a job.');
    if (jobControls.has(id)) throw new Error('A control request for this job is still in flight.');
    if (action === 'resume' && unconfirmedResumes.has(id)) throw new Error('The previous retry is unconfirmed. Check Jobs and reconnect the workspace before retrying again; settings autosave remains paused.');
    const workspace = workspaceVersion, restarting = action === 'resume'; jobControls.add(id); renderJobs();
    // A reviewed retry starts payload work just like a new submission. Drain
    // our own preference writer before requeueing, while pause/cancel retain
    // their independent stop path and never wait for a preference request.
    if (restarting) beginSubmission();
    try {
        if (restarting) {
            if (preferenceWrite) await preferenceWrite;
            if (serviceStopped || workspaceSwitching || workspace !== workspaceVersion) throw new Error('Workspace changed before retry. Reopen the recovery review in the active workspace.');
            beginRead('job-status'); unconfirmedResumes.add(id);
        }
        let result;
        try { result = await request('/api/job-control', Object.assign({ id, action }, expected)); }
        catch (error) {
            // Only named pre-admission refusals prove no retry was queued.
            // Generic I/O errors can occur after a durable queue transition.
            const refused = error.status >= 400 && error.status < 500 && ['TOKEN', 'HOST', 'ORIGIN', 'WORKSPACE_CHANGED', 'CLOSED', 'JOB', 'JOB_CONTROL', 'JOB_ACTIVE', 'JOB_REVIEW', 'JOB_CHANGED', 'QUEUE_FULL'].includes(error.code);
            if (restarting && refused) unconfirmedResumes.delete(id);
            if (restarting && !refused) throw new Error('The retry request could not be confirmed and may already have been accepted. Check Jobs, then reconnect the workspace; settings autosave remains paused until reconnect. No retry was repeated. ' + error.message);
            if (!error.status) throw new Error('The control request could not be confirmed. Refresh Jobs before retrying; it may already have been accepted. ' + error.message);
            throw error;
        }
        if (workspace !== workspaceVersion) return result;
        if (action === 'pause' || action === 'cancel') stopNotice(id, action, result);
        else if (restarting) {
            if (!result || !['QUEUED', 'RUNNING'].includes(result.state)) throw new Error('The retry response did not confirm a queued attempt. Check Jobs and reconnect the workspace; settings autosave remains paused.');
            unconfirmedResumes.delete(id);
            // Ignore a status response started before this accepted transition.
            // Keep the known queued identity until a current poll observes it;
            // otherwise autosave can reopen the writer lane before polling.
            beginRead('job-status');
            if (['QUEUED', 'RUNNING'].includes(result.state)) { S.active = id; S.activeExpectation = jobExpectation(result); }
            notice('A new attempt was queued after recovery checks. Existing completed artifacts remain subject to verification.');
        }
        await openJobs(jobOffset); schedulePolling(0); return result;
    } finally {
        if (restarting) { finishSubmission(); renderPreferenceDiagnostic(); }
        jobControls.delete(id); if (workspace === workspaceVersion) renderJobs();
    }
}
async function reviewJobRetry(id, expected = {}) {
    const workspace = workspaceVersion, report = await controlJob(id, 'reconcile', expected);
    if (workspace !== workspaceVersion) return;
    if (expected.expected_generation !== undefined && report.control_generation !== expected.expected_generation) throw new Error('This job has changed. Refresh Jobs before retrying.');
    const reviewed = jobExpectation(report);
    const body = [el('strong', [report.action && String(report.action).replace(/_/g, ' '), id].filter(Boolean).join(' · ')),
        el('p', report.guidance || 'Review current evidence before another attempt.')];
    if (report.action === 'copy' && report.review && report.review.target) body.push(el('p', 'Destination · ' + operationVisible(report.review.target), 'path'));
    if (report.may_retry) body.push(el('p', 'Retry uses the original settings. The service checks the source, destination and approvals again.', 'muted'));
    const fresh = !report.may_retry && report.action === 'build' && report.next_action === 'review_build' &&
        report.approval_matches === false && report.build_arguments && report.review &&
        report.build_arguments.plan_id === report.review.plan_id && report.build_arguments.output === report.review.output &&
        !('approval' in report.build_arguments);
    if (fresh) body.push(el('p', 'Staging · ' + operationVisible(report.review.output), 'path'));
    body.push(exactRecord(report, 'Reconciliation evidence'));
    async function proceed() {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed. Review this job again.');
        if (fresh) return reviewAndRun('build', report.build_arguments);
        await controlJob(id, 'resume', reviewed); closeDialog();
    }
    dialog('Review job recovery', body, fresh ? 'Review build again…' : report.may_retry ? 'Retry this job' : '', fresh || report.may_retry ? proceed : null);
}
async function jobEventPage(id, after = 0) {
    const ticket = beginRead('job-events'), report = await read('job_events', { job_id: id, after, limit: PAGE_SIZE });
    if (!currentRead('job-events', ticket) || selectedJob !== id) return;
    const body = clear($('job-events'));
    if (report.events.length) body.append(reportTable(['Recorded (UTC)', 'Event', 'Evidence'], report.events.map(event => {
        const data = event.detail || event.data || event, evidence = el('div');
        if (data.phase) evidence.append(el('p', operationVisible(data.phase)));
        if (data.error && data.error.message) evidence.append(el('p', operationVisible([data.error.code, data.error.message].filter(Boolean).join(': ')), 'error'));
        else if (typeof data.message === 'string') evidence.append(el('p', operationVisible(data.message)));
        if (data.total !== undefined) evidence.append(el('p', data.total === null ? 'Total not measured' : (data.unit === 'bytes' ? size(data.total) : data.total.toLocaleString() + ' ' + (data.unit || 'items')), 'muted'));
        evidence.append(exactRecord(data, 'Event evidence'));
        return [event.created || event.time, event.kind || event.code, evidence];
    })));
    else body.append(el('p', 'No more recorded events on this page.', 'muted'));
    const pages = clear($('job-event-pages')), first = button('First events', () => jobEventPage(id, 0)), next = button('Next events', () => jobEventPage(id, report.next_cursor));
    first.disabled = after === 0; next.disabled = !report.has_more; pages.append(first, next);
}
function operationOutcome(report) {
    if (!report || report.format !== 'ArchivistOperationOutcome/1') return null;
    const panel = el('section', undefined, 'operation-outcome');
    panel.append(el('h3', 'Observed operation outcome'), el('p', operationVisible(report.evidence_basis || 'Recorded job evidence; unobserved steps remain explicit.'), 'muted'));
    const labels = { planned: 'Planned', conditional: 'Conditional', executed: 'Executed', skipped: 'Skipped', failed: 'Failed', uncertain: 'Uncertain', not_observed: 'Not observed', waiting: 'Waiting' }, steps = Array.isArray(report.steps) ? report.steps : [];
    if (steps.length) panel.append(reportTable(['Step', 'Recorded state', 'Evidence'], steps.slice(0, 16).map(step => [operationVisible(step.title || step.id), labels[String(step.state).toLowerCase()] || 'Unrecognized evidence state', typeof step.evidence === 'string' ? operationVisible(step.evidence) : exactRecord(step.evidence || {}, 'Recorded evidence')])));
    else panel.append(el('p', 'No procedure milestones were retained for this job. Missing evidence does not mean a step was skipped.', 'muted'));
    if (report.unobserved_procedure_steps) panel.append(el('p', 'This record covers observed milestones. Other procedure steps remain unobserved; a successful child exit is not archive verification or physical-media qualification.', 'muted'));
    const stepOmissions = Number(report.steps_omitted) || 0, commands = Array.isArray(report.native_commands) ? report.native_commands : [], commandOmissions = Number(report.commands_omitted) || 0;
    if (stepOmissions || steps.length > 16) panel.append(el('p', (stepOmissions + Math.max(0, steps.length - 16)) + ' additional milestone records are omitted from this bounded view.', 'review-note'));
    const native = el('details'); native.append(el('summary', 'Observed native launches (' + commands.length + ')'));
    native.append(el('p', 'Retained launch observations, not runnable commands. Arguments can include local paths. Environment values and process output are not recorded here.', 'muted'));
    const launchStates = { launch_requested: 'Launch requested', started: 'Started; completion not yet observed', exit_observed: 'Exit observed', launch_failed: 'Launch failed', failed_or_uncertain: 'Failed or uncertain', completion_unobserved: 'Completion unobserved' };
    for (const command of commands.slice(0, 16)) {
        native.append(el('h4', operationVisible(command.id || 'Native launch') + ' · ' + (launchStates[command.state] || 'Unrecognized launch state')));
        if (command.arguments_complete !== true) native.append(el('p', 'Argument evidence is incomplete. This retained prefix cannot reconstruct the full invocation.', 'review-note'));
        if (Array.isArray(command.argv)) native.append(el('pre', JSON.stringify(command.argv.map(operationVisible), null, 2)));
        native.append(exactRecord({ state: command.state, returncode: command.returncode, error_type: command.error_type, argument_count: command.argument_count, arguments_complete: command.arguments_complete, shell: command.shell, environment: command.environment, cwd: operationVisible(command.cwd), cwd_complete: command.cwd_complete, routing: command.routing, inherited_descriptor_count: command.inherited_descriptor_count }, 'Launch routing and observed return evidence'));
    }
    if (!commands.length) native.append(el('p', 'No native launch observations were retained. This does not establish that no child process ran.', 'muted'));
    if (commandOmissions || commands.length > 16) native.append(el('p', (commandOmissions + Math.max(0, commands.length - 16)) + ' additional native launch records are omitted.', 'review-note'));
    panel.append(native);
    if (report.recording_errors) panel.append(el('p', report.recording_errors + ' evidence recording errors were reported. Inspect the actual operation result and retained job history; this trace is incomplete.', 'review-note'));
    panel.append(exactRecord({ action: report.action, state: report.state, intent_digest: report.intent_digest, effective_intent_digest: report.effective_intent_digest, completion: report.completion, recording_errors: report.recording_errors }, 'Outcome binding and completion evidence'));
    return panel;
}
function updateJobDetail(record) {
    const panel = $('job-details');
    if (!record || panel.hidden || record.id !== panel.dataset.jobId || record.id !== selectedJob) return;
    const active = ['QUEUED', 'RUNNING'].includes(record.state);
    setText($('job-title'), String(record.action).replace(/_/g, ' ') + ' · ' + jobState(record));
    setText($('job-live'), active && record.progress ? record.progress.phase + ' · ' + progressText(record) : '');
    const changed = panel.dataset.state !== record.state || panel.dataset.attempt !== String(record.attempt_count);
    $('job-snapshot').hidden = !changed && !active && !record.durable_status_stale;
    setText($('job-snapshot'), changed
        ? 'The job changed. Refresh evidence to load its latest attempts and events.'
        : 'The details below show the last evidence you opened. Refresh to see new events.');
}
async function showJob(id) {
    selectedJob = id;
    const ticket = beginRead('job-details'), record = await read('job', { job_id: id });
    if (!currentRead('job-details', ticket) || selectedJob !== id) return;
    const panel = $('job-details');
    panel.hidden = false;
    panel.dataset.jobId = id;
    panel.dataset.state = record.state;
    panel.dataset.attempt = String(record.attempt_count);
    updateJobDetail(record);
    const facts = clear($('job-facts')), outcome = operationOutcome(record.operation_outcome);
    facts.append(el('p', record.id, 'path'));
    if (outcome) {
        const details = el('details');
        details.append(el('summary', 'Operation steps and recorded evidence'), outcome);
        facts.append(details);
    }
    facts.append(exactRecord(record, 'Arguments, resolved settings and result evidence'), button('Prepare redacted support report…', () => diagnosticsDialog([record.id])));
    if (record.action === 'collection_restore' && record.result && typeof record.result.session === 'string') facts.append(button('Continue collection recovery…', () => { view('restore'); $('collection-roots').value = ''; showCollectionRecovery(record.result); $('collection-session').focus(); }));
    const attempts = clear($('job-attempts')); attempts.append(el('h3', 'Attempts'));
    attempts.append(reportTable(['Attempt', 'State', 'Started', 'Completed'], (record.attempts || []).map(attempt => [attempt.ordinal, attempt.state, attempt.started, attempt.completed])));
    await jobEventPage(id); if (currentRead('job-details', ticket)) $('job-details').focus();
}
$('jobs-refresh').onclick = safe(() => openJobs(0));
$('job-refresh').onclick = safe(() => selectedJob && showJob(selectedJob));
$('job-close').onclick = () => { selectedJob = null; beginRead('job-details'); beginRead('job-events'); $('job-details').hidden = true; };
$('pause-task').onclick = safe(async () => { if (S.active) await controlJob(S.active, 'pause', S.activeExpectation); });
async function refresh({opening = false} = {}) {
    const ticket = beginRead('refresh');
    const [status, , , dest] = await Promise.all([read('status'), loadList('scans'), loadList('plans'), destinationPage()]);
    if (!currentRead('refresh', ticket)) return;
    S.status = status; useDestinations(dest); renderSubmissionReceipts(); syncOperationChoices(); operationDetailsCurrent();
    if (settingsRecord && status.operational_settings && settingsRecord.revision !== status.operational_settings.revision) $('settings-state').textContent = 'Saved settings changed to revision ' + status.operational_settings.revision + '. Reload saved settings before saving this draft.';
    $('app-version').textContent = status.version;
    $('app-version').title = status.source_commit || status.version;
    $('workspace-name').textContent = status.workspace; $('workspace-name').title = status.workspace;
    if (opening) {
        // Missing preferences mean first use. An explicit null keeps an
        // unavailable or cleared selection empty until the operator chooses.
        const pref = status.preferences || {};
        S.scan = pref.selected_snapshot === undefined ? (S.scans[0] && S.scans[0].id) || null : pref.selected_snapshot;
        selectPlan(pref.selected_plan === undefined ? (S.plans[0] && S.plans[0].id) || null : pref.selected_plan);
    }
    if (S.scan) await tree();
    if (!currentRead('refresh', ticket)) return;
    renderScans();
    if (S.plan) await packages();
    else renderPlanSelector();
    if (!currentRead('refresh', ticket)) return;
    await loadCurrentView();
    if (currentRead('refresh', ticket)) planActions();
}
$('refresh').onclick = safe(() => {
    if (!$('navigation-shade').hidden) setNavigation(false, true);
    return refresh();
});
function submissionWorkspace() { return S.status && S.status.workspace || ''; }
function saveSubmissionReceipt(record) {
    // Save only this request before posting. A reload makes every survivor uncertain.
    if (typeof window === 'undefined') return false;
    const {key, action, workspace, created, fingerprint} = record;
    try {
        window.sessionStorage.setItem(RECEIPT_PREFIX + key, JSON.stringify({key, action, workspace, created, fingerprint}));
        return true;
    } catch (error) { return false; }
}
function retireSubmissionReceipt(record) {
    submissionReceipts.delete(record.key);
    if (!record.persisted) return;
    try {
        const storage = window.sessionStorage;
        if (record.legacy) {
            const old = JSON.parse(storage.getItem(LEGACY_RECEIPTS) || '[]');
            const keep = old.filter(item => !item || item.key !== record.key);
            if (keep.length) storage.setItem(LEGACY_RECEIPTS, JSON.stringify(keep));
            else storage.removeItem(LEGACY_RECEIPTS);
        }
        storage.removeItem(RECEIPT_PREFIX + record.key);
    } catch (error) { notice('The saved request receipt could not be cleared. Check Jobs if it returns after reload.', true); }
}
function rememberSubmissionReceipt(record, expected) {
    if (!record || typeof record.key !== 'string' || !/^gui-[a-z0-9-]{1,120}$/.test(record.key) ||
        typeof record.action !== 'string' || !/^[a-z_]{1,80}$/.test(record.action) ||
        typeof record.workspace !== 'string' || (expected && record.key !== expected)) return false;
    // Permission to make a separate request belongs only to the current page.
    submissionReceipts.set(record.key, {
        key: record.key, action: record.action, workspace: record.workspace,
        created: String(record.created || '').slice(0,40),
        fingerprint: typeof record.fingerprint === 'string' && /^[0-9a-f]{64}$/.test(record.fingerprint) ? record.fingerprint : null,
        uncertain: true, persisted: true, legacy: !expected
    });
    return true;
}
function loadSubmissionReceipts() {
    if (typeof window === 'undefined') return;
    let unreadable = false;
    try {
        const storage = window.sessionStorage;
        const text = storage.getItem(LEGACY_RECEIPTS);
        if (text) {
            try {
                const records = JSON.parse(text);
                if (!Array.isArray(records)) unreadable = true;
                else for (const record of records) if (!rememberSubmissionReceipt(record)) unreadable = true;
            } catch (error) { unreadable = true; }
        }
        for (let i = 0; i < storage.length; i++) {
            const name = storage.key(i);
            if (!name || !name.startsWith(RECEIPT_PREFIX)) continue;
            try {
                const expected = name.slice(RECEIPT_PREFIX.length);
                if (!expected || !rememberSubmissionReceipt(JSON.parse(storage.getItem(name)), expected)) unreadable = true;
            } catch (error) { unreadable = true; }
        }
    } catch (error) { unreadable = true; }
    if (unreadable) notice('Some saved request receipts could not be read. Review Jobs before repeating earlier work.', true);
}
function canonicalArguments(value) {
    if (Array.isArray(value)) return value.map(canonicalArguments);
    if (value && typeof value === 'object') { const result = Object.create(null); Object.keys(value).sort().forEach(key => { result[key] = canonicalArguments(value[key]); }); return result; }
    return value;
}
async function submissionFingerprint(action, args) {
    if (typeof window === 'undefined' || !window.crypto || !window.crypto.subtle || typeof TextEncoder !== 'function') return null;
    try {
        const bytes = new TextEncoder().encode(JSON.stringify({ action, args: canonicalArguments(args) }));
        const digest = await window.crypto.subtle.digest('SHA-256', bytes);
        return Array.from(new Uint8Array(digest)).map(value => ('0' + value.toString(16)).slice(-2)).join('');
    } catch (error) { return null; }
}
function newSubmissionKey() {
    let random = Math.random().toString(36).slice(2);
    if (typeof window !== 'undefined' && window.crypto && window.crypto.getRandomValues) {
        const bytes = new Uint8Array(16); window.crypto.getRandomValues(bytes); random = Array.from(bytes).map(value => ('0' + value.toString(16)).slice(-2)).join('');
    }
    return 'gui-' + Date.now().toString(36) + '-' + (++submissionSerial).toString(36) + '-' + random;
}
async function lookupSubmission(record) {
    const result = await read('job_lookup', { idempotency_key: record.key }), job = result && result.job;
    if (!job) return null;
    if (typeof job.id !== 'string' || job.action !== record.action || job.idempotency_key !== record.key) throw new Error('The service returned a different request identity. Keep this receipt and inspect Jobs.');
    return job;
}
function *unconfirmedRequests() {
    const workspace = submissionWorkspace();
    for (const record of submissionReceipts.values()) {
        if (record.uncertain && record.workspace === workspace) yield record;
    }
}
function renderSubmissionReceipts(offset = S.offsets.receipts || 0) {
    const panel = $('submission-recovery'), body = clear($('submission-recovery-list'));
    const records = [];
    let total = 0;
    for (const record of unconfirmedRequests()) {
        if (total >= offset && records.length < PAGE_SIZE) records.push(record);
        total++;
    }
    if (offset && offset >= total) return renderSubmissionReceipts(Math.max(0, Math.ceil(total / PAGE_SIZE) - 1) * PAGE_SIZE);
    S.offsets.receipts = offset;
    panel.hidden = !total;
    if (total > PAGE_SIZE) {
        const pages = el('div', undefined, 'pager');
        pager(pages, total, offset, PAGE_SIZE, renderSubmissionReceipts);
        body.append(pages);
    }
    for (const record of records) {
        const row = el('article', undefined, 'pending-submission'), state = el('p', record.message || 'Acceptance has not been confirmed. A missing lookup is a current observation, not permission to replay the request.', 'review-note');
        row.append(el('h3', record.action.replace(/_/g, ' ') + ' · ' + record.created), el('p', record.key, 'path'), state);
        row.append(button('Check acceptance', async () => {
            const workspace = workspaceVersion, job = await lookupSubmission(record); if (workspace !== workspaceVersion) return;
            if (!job) { record.message = 'No committed job was found at this check. The original request could still commit. No work was submitted.'; setText(state, record.message); return; }
            retireSubmissionReceipt(record); renderSubmissionReceipts(); await openJobs(0); await showJob(job.id);
            notice('Recovered accepted job ' + job.id + '. No operation was submitted again.');
        }));
        row.append(button('Allow a separate request…', () => {
            const workspace = workspaceVersion;
            dialog('Start a separate request', [el('p', 'The earlier ' + record.action.replace(/_/g, ' ') + ' request may already exist. A separate request could duplicate work or encounter its owned output.'), el('p', 'This allows one new matching submission after its normal review. It does not cancel, resume or erase the earlier request; this receipt remains available.', 'review-note'), el('p', record.key, 'path')], 'Allow one separate request', () => {
                if (workspace !== workspaceVersion) throw new Error('Workspace changed; review this receipt again.');
                record.separateAllowed = true; closeDialog(); notice('One separate matching request is allowed. Reopen and review the intended operation; the earlier receipt remains in Jobs.');
            });
        }));
        if (!record.persisted) row.append(el('p', 'This receipt is in memory only. Keep this tab open until you check acceptance.', 'review-note'));
        if (!record.fingerprint) row.append(el('p', 'This browser could not persist an argument fingerprint. Matching-request protection is limited to this open tab; review this receipt before repeating work after reload.', 'muted'));
        body.append(row);
    }
}
function work(action, args, completed) {
    const key = workspaceVersion + ':' + action + ':' + JSON.stringify(canonicalArguments(args));
    if (submittedWork.has(key)) return submittedWork.get(key);
    const promise = runWork(action, args, completed);
    submittedWork.set(key, promise);
    promise.then(() => submittedWork.delete(key), () => submittedWork.delete(key));
    return promise;
}
// Select the newly saved record before the shared refresh. Fetching the old
// selection first can leave a stale page or fail after the job already succeeded.
function selectSavedResult(action, result, submittedPlan) {
    if (!result || result.plan_ref) return;
    if (['build', 'rebind_build', 'rebase_rebind'].includes(action)) return view('archive');
    if (['revise', 'revert'].includes(action) && S.plan !== submittedPlan) return;
    if (['scan', 'import_efu'].includes(action) && result.snapshot_id) {
        clearObservation();
        S.scan = result.snapshot_id;
        view('sources');
    } else if (['plan', 'revise', 'revert', 'handoff_bind'].includes(action)) {
        const plan = action === 'handoff_bind' ? result.plan_id : result.id;
        if (!plan) return;
        selectPlan(plan);
        view('plan');
    } else return;
    if (!preferenceFailure) prefs();
}
async function runWork(action, args, completed) {
    if (serviceStopped) throw new Error('Reload to confirm the local service and active workspace before submitting more work.');
    if (workspaceSwitching) throw new Error('Wait for the workspace switch and its refresh to finish before submitting work.');
    const workspace = workspaceVersion;
    // A measurement changes the project image while leaving this plan selected.
    // Capture the binding before the status poll can report a new project.
    const submittedPlan = args.plan_id || (args.project && args.project === ramStatus.project ? S.plan : null);
    // Reserve the foreground lane before the first await: a preference timer
    // must not acquire the writer lock between a click and task submission.
    beginSubmission();
    try {
        if (preferenceWrite) await preferenceWrite;
        if (serviceStopped) throw new Error('Reload to confirm the local service and active workspace before submitting more work.');
        if (workspace !== workspaceVersion) throw new Error('Workspace changed before submission. Reopen the operation in the current workspace.');
        const fingerprint = await submissionFingerprint(action, args);
        if (workspace !== workspaceVersion) throw new Error('Workspace changed before submission. Reopen the operation.');
        // Only retain a full argument string in memory if hashing is unavailable.
        let operationKey = fingerprint ? null : JSON.stringify(canonicalArguments(args));
        const matches = [];
        let index = 0;
        for (const record of unconfirmedRequests()) {
            if (record.action === action) {
                if (record.operationKey && !operationKey) operationKey = JSON.stringify(canonicalArguments(args));
                if ((record.operationKey && record.operationKey === operationKey) || (fingerprint && record.fingerprint === fingerprint)) {
                    if (!record.separateAllowed) {
                        renderSubmissionReceipts(Math.floor(index / PAGE_SIZE) * PAGE_SIZE);
                        throw new Error('Acceptance of a matching earlier request is unconfirmed. Open Jobs to check acceptance or explicitly allow one separate request. No operation was resubmitted.');
                    }
                    matches.push(record);
                }
            }
            index++;
        }
        for (const record of matches) record.separateAllowed = false;
        const receipt = { key: newSubmissionKey(), action, workspace: submissionWorkspace(), created: new Date().toISOString(), fingerprint, operationKey: fingerprint ? null : operationKey, uncertain: false };
        receipt.persisted = saveSubmissionReceipt(receipt);
        submissionReceipts.set(receipt.key, receipt);
        let response;
        try { response = await request('/api/task', { action, args, idempotency_key: receipt.key }); }
        catch (error) {
            if (error.status && error.status < 500) { retireSubmissionReceipt(receipt); throw error; }
            receipt.uncertain = true; renderSubmissionReceipts();
            let accepted = null;
            try { accepted = await lookupSubmission(receipt); } catch (lookupError) { receipt.message = 'Acceptance lookup failed: ' + lookupError.message; }
            if (accepted) response = { task_id: accepted.id };
            else throw new Error('Submission could not be confirmed. Open Jobs → Unconfirmed requests to check the saved receipt; the service may already have accepted it. ' + (receipt.persisted ? '' : 'This browser could not save the receipt across reload; keep this tab open. ') + error.message);
        }
        if (!response || typeof response.task_id !== 'string') { receipt.uncertain = true; renderSubmissionReceipts(); throw new Error('The service did not confirm a durable job ID. Review the saved request receipt in Jobs before repeating work.'); }
        retireSubmissionReceipt(receipt); renderSubmissionReceipts();
        if (action === 'scan' && scanAttempt && !scanAttempt.id) scanAttempt.id = response.task_id;
        // The activity footer follows the accepted job. Leave errors in
        // place until dismissed, and retire an older success receipt.
        if ($('notice').className !== 'error') $('notice-bar').hidden = true;
        const finished = new Promise((resolve, reject) => waitingTasks.set(response.task_id, { resolve, reject, absent: 0 }));
        schedulePolling(0);
        let t;
        try { t = await finished; }
        catch (error) {
            if (workspace === workspaceVersion && ['replica_verify', 'copy', 'batch_copy'].includes(action)) {
                // A failed readback is new evidence. Never keep offering a stale shortcut
                // if the workspace cannot be reached to refresh the recorded outcome.
                try { await loadList('replicas'); }
                catch (refreshError) { if (workspace === workspaceVersion) S.replicas = []; }
                if (workspace === workspaceVersion) { renderReplicas(); archiveGuide(); }
            }
            throw error;
        }
        if (workspace !== workspaceVersion) return t.result;
        if (temporaryPlan(S.plan) && submittedPlan === S.plan) {
            if (action === 'ram_discard') selectPlan(null);
            else if (t.result && t.result.plan_ref && t.result.retained) {
                selectPlan(t.result.plan_ref);
                renderRam({state: t.result.saved ? 'saved' : 'unsaved', project: t.result.project, plan_ref: t.result.plan_ref});
            }
        }
        let refreshError = null;
        try {
            if (t.state === 'COMPLETE') selectSavedResult(action, t.result, submittedPlan);
            if (!REPORT_ACTIONS.includes(action) && !action.startsWith('preflight_')) await refresh();
        } catch (error) { refreshError = error; }
        if (workspace !== workspaceVersion) return t.result;
        const waiting = t.state === 'WAITING';
        const outcome = action.replace(/_/g, ' ') + (waiting ? ' is waiting for required media or resources' : ' completed');
        if (waiting) notice(outcome + '.');
        if (completed) {
            try { await completed(t.result); }
            catch (error) { refreshError = error; }
        }
        if (refreshError && workspace === workspaceVersion) {
            notice(outcome + ', but the recorded view could not be refreshed. Use Refresh to reconnect. ' + refreshError.message, true);
        }
        return t.result;
    } finally {
        // Completion callbacks can change the saved selection. Flush only once
        // every submitted operation, refresh and completion callback is done.
        finishSubmission();
    }
}
function spaceReview(title, path, required, available, description) {
    const panel = el('section', undefined, 'space-review'); panel.append(el('h3', title));
    if (path) panel.append(el('p', path, 'path'));
    if (required !== undefined && required !== null) panel.append(el('p', `Additional space required now: ${size(required)}`));
    if (available !== undefined && available !== null) {
        panel.append(el('p', `Available for this operation: ${size(available)}`));
        if (required !== undefined && required !== null && available > 0) {
            const bar = el('div', undefined, 'fit-bar'), fill = el('span');
            fill.style.width = `${Math.min(100, 100 * required / available)}%`;
            bar.setAttribute('role', 'img'); bar.setAttribute('aria-label', `${size(required)} needed out of ${size(available)} available`); bar.append(fill); panel.append(bar);
        }
    }
    panel.append(el('p', description, 'muted')); return panel;
}
function ltfsObservation(observed) {
    const facts = el('dl', undefined, 'review-facts');
    for (const [label, value] of [['LTFS volume UUID', observed.volume_uuid], ['Index generation', observed.index_generation], ['Observed mount', observed.mount_path], ['Mount instance', observed.mount_instance && observed.mount_instance.mount_id]]) if (value !== undefined && value !== null) facts.append(el('dt', label), el('dd', value));
    return facts;
}
function durabilityEvidence(record, reviewing = false) {
    const evidence = record.durability; if (!evidence) return null;
    const panel = el('section', undefined, 'space-review'); panel.append(el('h3', 'Observed copy durability'));
    if (!reviewing && evidence.level === 'POST_REMOUNT_READBACK') panel.append(el('p', 'Post-remount readback recorded: finalized LTFS volume/index and a separately observed mount transition agree with this completed readback.', 'good'));
    else if (reviewing && evidence.post_remount_candidate === true) panel.append(el('p', 'The finalized LTFS volume/index and observed mount transition agree. Confirmation must still read back every selected package and declared parity before post-remount evidence is recorded.', 'review-note'));
    else panel.append(el('p', 'Mounted readback only. This does not establish a completed post-remount readback.', 'review-note'));
    if (evidence.reason) panel.append(el('p', evidence.reason, 'muted'));
    if (evidence.observed) panel.append(ltfsObservation(evidence.observed));
    panel.append(el('p', 'Physical cartridge reload, drive independence and power-loss behavior require separate hardware qualification. Operator notes cannot provide missing native mount/index observations.', 'muted'));
    return panel;
}
function showRetainedPartials(out, retained) {
    if (!retained || (!retained.files && retained.complete)) return;
    const count = retained.files;
    const observed = count ? `Review found ${count.toLocaleString()} partial ${count === 1 ? 'file' : 'files'} (${size(retained.logical_bytes)} logical) in the session’s work folder. ` : '';
    const allocation = count && retained.allocated_bytes != null ? `The filesystem reports ${size(retained.allocated_bytes)} allocated. ` : '';
    const caution = retained.complete ? '' : 'The partial file count is incomplete. ';
    out.append(el('p', observed + allocation + caution + 'These files stay separate from the restored output. They already affect free space. Keep the session while recovery is in progress.', 'review-note'));
}
function restoreSpaceBreakdown(budget) {
    const breakdown = el('details');
    breakdown.append(el('summary', 'Expanded restore space and reuse'));
    const rows = [
        ['Known logical file contents', budget.known_logical_bytes],
        ['Already verified reusable contents', budget.verified_reusable_bytes],
        ['Existing contents requiring verification', budget.unverified_reuse_bytes],
        ['Current expanded file allocation', budget.expanded_allocation_bytes],
        ['Native metadata allocation', budget.native_metadata_allocation_bytes],
        ['Manifest cache', budget.manifest_cache_bytes],
        ['Session and journal allowance', budget.session_state_allowance_bytes],
        ['Directory allowance', budget.directory_allowance_bytes],
        ['Working reserve', budget.reserve_bytes],
        ['Filesystem allocation unit', budget.allocation_unit_bytes],
        ['SQLite page size', budget.session_page_bytes]
    ].filter(row => row[1] !== undefined);
    breakdown.append(reportTable(['Component', 'Bytes'], rows.map(row => [row[0], size(row[1])])));
    if (budget.allocation_basis) breakdown.append(el('p', budget.allocation_basis, 'muted'));
    if (budget.basis) breakdown.append(el('p', budget.basis, 'muted'));
    return breakdown;
}
function reviewSpaces(action, review) {
    const panels = el('div', undefined, 'review-spaces'), capacity = review.capacity_breakdown || {};
    if (action === 'plan' && review.arguments && review.arguments.policy) {
        const p = review.arguments.policy;
        panels.append(el('p', 'Minimum goal ' + size(p.minimum) + ' · Target ' + size(p.target) + ' · Maximum ' + size(p.maximum) + '. This plan keeps these sizes when reopened.'));
    }
    if (action === 'scan' && review.arguments && review.arguments.workspace_reserve) {
        panels.append(el('p', 'Stop scanning at ' + size(review.arguments.workspace_reserve) + ' free on the control volume. Free space is sampled during work.', 'review-note'));
    } else if (action === 'destination') {
        panels.append(spaceReview('Destination registration', review.path, null, null, 'Creates only the selected directory and its identity marker. Registration does not grant permission for later archive writes.'));
    } else if (['export_review', 'export_diagnostics', 'export_inventory', 'export', 'import'].includes(action)) {
        panels.append(spaceReview(action === 'import' ? 'Imported control workspace' : 'Export output', review.output || review.path, null, null, action === 'import' ? 'Creates a new unbound control workspace from the selected evidence. Imported records grant no media write permission.' : 'Writes the reviewed additional output. Source payloads are not changed.'));
    } else if (action === 'build') {
        panels.append(spaceReview('Staging · retained archive set', review.output, review.estimated_required_bytes, review.free_bytes, 'All remaining selected packages and metadata are retained together. Staging is not just the largest package; completed artifacts are kept for later copies.'));
        panels.append(spaceReview('Final destination · separate copy', '', null, null, 'No destination write is part of this build. Choose a destination after building; copy preflight checks its identity, capacity, reserve and required metadata.'));
    } else if (action === 'history_compact') {
        const jobs = (review.job_ids || []).length, keep = review.keep_steps, records = review.records_to_compact;
        panels.append(spaceReview('Verified private progress-history export', review.output, null, null, 'Publishes and independently verifies the selected old phase and ended-step records before compacting them. Job intents, attempts, results, errors, lifecycle events, controls and recovery evidence stay retained.'));
        panels.append(el('p', records + ' record' + (records === 1 ? '' : 's') + ' to compact across ' + jobs + ' completed or cancelled job' + (jobs === 1 ? '' : 's') + '. Keep the latest ' + keep + ' phase' + (keep === 1 ? '' : 's') + ' and step' + (keep === 1 ? '' : 's') + ' per job.'));
        if (review.already_compacted_records) panels.append(el('p', review.already_compacted_records + ' records are already preserved in the matching export.', 'muted'));
        if (review.bounded_prefix) panels.append(el('p', 'This review covers a bounded prefix. More historical records remain; they are not silently deleted.', 'review-note'));
        panels.append(el('p', 'This private export can contain recorded paths and free-text progress. Store it with your workspace evidence and review it before sharing.', 'review-note'), el('p', review.space_effect || 'SQLite pages become reusable. The database file need not shrink.', 'muted'));
    } else if (action === 'batch_copy') {
        panels.append(batchReviewReport(review));
    } else if (action === 'copy') {
        const source = review.source_replica;
        panels.append(spaceReview(source ? 'Source copy · ' + operationVisible(source.media_id || source.destination_id) : 'Staging · existing source artifacts', review.archive_set, null, null,
            source ? 'Reading stored copy ' + source.replica_id + '. Keep it until you have checked the new copy independently.' : 'Verified artifacts are read from this archive set. They remain available for additional replicas.'));
        panels.append(spaceReview('Final destination · this replica', review.target, review.estimated_additional_bytes, review.observed_free_bytes, 'Available space is reported after the configured reserve. Package objects, recovery files and metadata headroom are charged; validated partial copies may reduce the additional requirement.'));
        if (capacity.checked_prefix_bytes > 0) panels.append(el('p', size(capacity.checked_prefix_bytes) + ' of the interrupted copy matched staging. Only the remaining bytes and required overhead count towards additional space. Retry verifies the finished copy.', 'review-note'));
        if (review.configured_remaining_bytes !== null && review.configured_remaining_bytes !== undefined) panels.append(el('p', `Configured destination budget remaining: ${size(review.configured_remaining_bytes)}. This is a separate limit from observed free space.`, 'muted'));
        if (review.metadata_completeness && review.metadata_completeness !== 'complete') panels.append(el('p', recoveryMetadataText(review), 'error'));
    } else if (['transport_write', 'transport_read', 'tape_write', 'tape_capture'].includes(action)) {
        panels.append(transportReview(action, review));
    } else if (action === 'staging_retire') {
        panels.append(spaceReview(review.action === 'reclaim' ? 'Permanent staging reclamation' : review.action === 'undo' ? 'Restore retired staging' : 'Reversible staging retirement', review.original_path, null, null, review.action === 'reclaim' ? 'Permanently deletes only inventoried retired staging objects after fresh verification of qualifying replicas. This operation cannot be undone.' : review.action === 'undo' ? 'Restores the owned quarantined set to its original path without replacing an existing directory.' : 'Moves the owned set to quarantine. No disk capacity is reclaimed by retirement.'));
        if (review.quarantine_path) panels.append(el('p', 'Quarantine: ' + review.quarantine_path, 'path'));
        if (review.minimum_copies) panels.append(el('p', 'Required qualifying copies: ' + review.minimum_copies + ' · chosen replicas: ' + (review.replica_ids || []).join(', ')));
        if (review.action === 'reclaim') panels.append(el('p', 'Permanent removal: ' + size(review.reclaim_bytes) + '. Original source files are outside this operation.', 'error'));
    } else if (action === 'staging_build') {
        panels.append(stagingPlacementReport(review));
    } else if (action === 'collection_restore') {
        const budget = review.capacity || {}, coverage = review.coverage_complete === true || (review.coverage_complete === undefined && review.can_complete === true);
        panels.append(spaceReview('Collection restore destination', review.output, budget.required_now_bytes, budget.free_bytes, 'Available packages are verified into an owned session. The budget covers current expanded files, session metadata, directory allowances and reserve. The final directory is published only when the selected package coverage is complete.'));
        panels.append(el('p', 'Owned session: ' + review.session, 'path'));
        showRetainedPartials(panels, budget.retained_partials);
        panels.append(el('p', coverage ? 'Package coverage: all selected manifests are available. Confirmation reads and verifies their contents.' : 'Package coverage: ' + review.missing_packages + ' packages are still needed. Attach the remaining archive sets and continue this same session after the available packages are restored.', coverage ? 'muted' : 'review-note'));
        if (review.capacity_ready !== undefined) panels.append(el('p', review.capacity_ready ? 'Space for current work: available at this review.' : 'Space for current work: insufficient. Free space or choose another destination before continuing.', review.capacity_ready ? 'muted' : 'error'));
        if (budget.future_coverage_bytes_known === false) panels.append(el('p', 'Future space is unknown for packages whose manifests are missing. This budget does not claim that the full collection will fit.', 'review-note'));
        if (Object.keys(budget).length) panels.append(restoreSpaceBreakdown(budget));
        if (review.catalogue_bindings) panels.append(el('p', 'Collection and plan match the recorded catalogues: ' + packagePreview(review.catalogue_bindings.map(item => item.catalogue_id)), 'path'));
        collectionMediaRequest(panels, review);
        if (review.intent && review.intent.discard_xattrs) panels.append(el('p', 'Recorded user xattrs will be discarded. This accepts metadata loss for this collection.', 'error'));
    } else if (action === 'destination_repair') {
        panels.append(spaceReview('Empty LTFS registration correction', review.path, null, null, 'Updates the workspace registration and attachment record from disk to mounted LTFS after rechecking this empty destination. It does not format media or change the ownership marker.'));
        panels.append(el('p', 'Registered medium: ' + review.destination, 'path'));
        panels.append(el('p', 'Adapter: ' + review.previous_kind + ' → ' + review.kind));
        panels.append(el('p', review.empty && review.marker_changes === false ? 'The directory contains only its original ownership marker. Marker bytes stay unchanged.' : 'Inspect the exact review record before confirming.', 'review-note'));
        panels.append(el('p', 'Mounted LTFS remains experimental and is not physical tape qualification.', 'review-note'));
    } else if (action === 'restore') {
        const budget = review.capacity || {};
        const needed = budget.required_now_bytes === undefined ? review.logical_bytes : budget.required_now_bytes;
        const free = budget.free_bytes === undefined ? review.free_bytes : budget.free_bytes;
        panels.append(spaceReview('Restore destination', review.output, needed, free, 'Restoration writes a new directory. The source archive remains in place.'));
        if (Object.keys(budget).length) panels.append(restoreSpaceBreakdown(budget));
        if (review.discard_xattrs) panels.append(el('p', 'Recorded user xattrs will be discarded. This accepts metadata loss for this restoration.', 'error'));
    } else if (action === 'snapshot_create') {
        panels.append(spaceReview('Snapshot container', review.output, null, null, 'Creates or reuses one owned read-only Btrfs snapshot on the same filesystem. Nested subvolumes are refused. This does not establish application consistency.'));
    } else if (action === 'snapshot_remove') {
        panels.append(spaceReview('Owned snapshot to remove', review.path || review.container, null, null, review.already_removed ? 'This snapshot is already recorded as removed.' : 'Deletes this snapshot after ownership and identity checks. Future builds from its recorded observation will fail until a suitable source is scanned again.'));
    } else if (action === 'replica_finalize') {
        panels.append(spaceReview('LTFS replica to finalize', review.path, null, null, 'Confirmation reads every selected package and declared parity, then requests an LTFS index sync on this observed mounted volume. It does not unmount or eject the cartridge.'));
        if (review.observed) panels.append(ltfsObservation(review.observed));
        panels.append(el('p', 'After successful finalization, unmount through the supported vendor procedure, record the absent mount, remount and perform a separate after-remount readback. Physical tape qualification remains separate.', 'review-note'));
    } else if (action === 'replica_verify') {
        panels.append(spaceReview('Replica readback', review.path, null, null, 'Reads and checks this recorded copy. Its original copy receipt is unchanged; a separate verification event is recorded.'));
        panels.append(el('p', 'Verification context: ' + String(review.kind || 'readback').replace(/_/g, ' ') + '. Reconnection and independent readback labels are operator declarations, not proof of a physical tape reload.', 'muted'));
        const observed = durabilityEvidence(review, true); if (observed) panels.append(observed);
        if (review.root_identity_changed) panels.append(el('p', 'The operating system identity changed. The registered medium marker and original copy receipt were checked; this does not rebind the destination for writes.', 'muted'));
    } else if (action === 'rebind_build' || action === 'rebase_rebind') {
        panels.append(spaceReview('Previously recorded staging location', review.old_path, null, null, 'This location belongs to the selected build. Reconnection updates its ownership marker and workspace record after verifying the existing archive contents.'));
        panels.append(spaceReview('Staging directory to reconnect', review.path, null, null, 'The review checks identity and metadata only. Confirmation reads back and decodes every committed package before updating the staging location. It does not build additional packages.'));
        panels.append(el('p', `Readback required: ${review.package_count} committed packages · ${size(review.encoded_bytes_to_verify)} encoded bytes. Continue build requires a fresh review afterward.`, 'review-note'));
        if (review.catalogue_anchor_state === 'WORKSPACE_DIGEST_NOT_RECORDED') panels.append(el('p', 'The workspace has no recorded catalogue digest proving this is the latest generation. Full readback validates the selected sealed set; its partial or interrupted state remains explicit.', 'review-note'));
        if (action === 'rebase_rebind') {
            panels.append(el('p', review.recovery_effect || 'Reads back the sealed archive, retains prior journal evidence and completes this freshly reviewed reconnect.', 'review-note'));
            if (review.superseded_binding) panels.append(exactRecord(review.superseded_binding, 'Previous interrupted attachment'));
            if (review.candidate_sha256) panels.append(el('p', 'Owned candidate retained by SHA-256: ' + review.candidate_sha256, 'path'));
        } else if (review.pending_rebind) panels.append(el('p', 'An owned reconnection transaction is pending. Retry requires the same observed target identity. If another remount changes that identity, reconnection is refused; the pending transaction is not rebound to a different target.', 'review-note'));
    }
    if (review.selection) panels.append(selectionSummary(review.selection));
    if (review.storage_inspection || review.storage) panels.append(storageReport(review.storage_inspection || review.storage));
    if (capacity.basis) panels.append(el('p', 'Capacity basis: ' + capacity.basis, 'muted'));
    if (review.member_paths && review.member_paths.length) {
        panels.append(el('h3', 'Partial restore'), el('p', 'Only these paths, their selected descendants and parent directories will be restored. The reader checks each selected package in full.'));
        for (const path of review.member_paths) panels.append(el('p', path, 'path'));
    }
    if (action === 'restore' || action === 'collection_restore') { const native = nativeMetadataReview(review); if (native) panels.append(native); }
    return panels;
}
function copySummary(review) {
    const source = review.source_replica, count = Array.isArray(review.packages) ? review.packages.length : null;
    const panel = el('section', undefined, 'space-review copy-summary');
    panel.append(el('h3', count === null ? 'Copy and check' : 'Copy and check ' + count.toLocaleString() + (count === 1 ? ' package' : ' packages')));
    const route = el('dl', undefined, 'review-facts');
    const medium = source && source.media_id !== source.destination_id && source.media_id;
    route.append(el('dt', source ? (medium ? 'Source copy · ' + operationVisible(medium) : 'Source copy') : 'From'),
        el('dd', operationVisible(review.archive_set), 'path'), el('dt', 'To'), el('dd', operationVisible(review.target), 'path'));
    if (byteAmount(review.estimated_additional_bytes)) route.append(el('dt', 'Space needed'), el('dd', size(review.estimated_additional_bytes)));
    panel.append(route, el('p', 'Archivist will read the destination back. Keep the source until you have checked the new copy independently.', 'muted'));
    return panel;
}
function writeTargetsReview(review, workspace = false) {
    const panel = el('section', undefined, 'space-review');
    panel.append(el('h3', workspace ? 'Control workspace write permission' : 'Write permission for this operation'));
    panel.append(el('p', workspace ? 'The selected control workspace may store its database, locks, temporary working files and job evidence for this session. Archive media remain read-only unless a separate operation is approved.' : 'Application write access starts denied. Confirmation authorizes only the manually selected targets and roles below for this operation. It does not permanently unlock a disk.', 'review-note'));
    const targets = review.write_targets;
    if (!Array.isArray(targets)) {
        panel.append(el('p', 'The service did not return the required write-target review. Request a fresh review before executing.', 'error'));
        return panel;
    }
    if (!targets.length) panel.append(el('p', 'No additional media write target is requested. The approved control workspace retains operation evidence.', 'muted'));
    if (targets.length > PAGE_SIZE) panel.append(el('p', 'Confirmation covers all ' + targets.length + ' write targets across all pages.', 'review-note'));
    targetPanels(panel, targets, 'write targets', target => {
        const entry = el('section'), facts = el('dl', undefined, 'review-facts');
        entry.append(el('h4', operationRoleLabel(target.role || 'Unspecified role')), el('p', operationVisible(target.path || 'Missing path'), 'path'));
        const fs = target.filesystem || {};
        const scope = [target.scope, fs.driver && 'Filesystem: ' + fs.driver, fs.mount_path && 'Mount: ' + fs.mount_path, target.existing === false && 'New path'].filter(Boolean);
        if (scope.length) entry.append(el('p', scope.map(operationVisible).join(' · ')));
        for (const [label, value] of [['Writable scope', target.scope], ['Existing identity anchor', target.anchor], ['Observed filesystem', target.read_only === true ? 'Read-only; this operation cannot write' : target.read_only === false ? 'Writable at operating-system level; application approval still required' : 'Read-only state unknown; no operating-system lock is claimed']]) if (value !== undefined && value !== null) facts.append(el('dt', label), el('dd', typeof value === 'object' ? JSON.stringify(value) : value));
        const detail = el('details'); detail.append(el('summary', 'Scope, identity and protection evidence'), facts);
        if (target.storage_identity || target.identity) detail.append(exactRecord({ identity: target.identity, storage_identity: target.storage_identity }, 'Bound storage identity'));
        entry.append(detail);
        return entry;
    });
    if (workspace && review.source_protection && Array.isArray(review.source_protection.assignments)) {
        const protectedRoots = review.source_protection.assignments;
        panel.append(el('h4', 'Protected original media'), el('p', protectedRoots.length ? protectedRoots.length + ' explicitly designated source root(s).' : 'No additional whole-media designation. Ordinary recorded-source folder protection remains.', protectedRoots.length ? 'muted' : 'review-note'));
        for (const item of protectedRoots) panel.append(el('p', operationVisible(item.root), 'path'));
    }
    panel.append(el('p', 'These are application permissions. Use operating-system read-only mounts or hardware write protection when those protections are required; Archivist does not clear them.', 'muted'));
    return panel;
}
async function reviewWorkspace(path, protectedSources = []) {
    const version = workspaceVersion, saved = dialogOpen() ? captureForm() : null, opened = dialogVersion, ticket = beginRead('workspace-review');
    const review = await readWorkspaceReview(path, protectedSources);
    if (version !== workspaceVersion) throw new Error('Workspace changed; request a new review.');
    if (opened !== dialogVersion || !currentRead('workspace-review', ticket)) { notice('Workspace review completed; reopen the task and review again.'); return; }
    if (saved && (formKey(saved.nodes) !== saved.key || saved.context && saved.context.revision !== saved.revision)) throw new Error('Workspace choices changed; request a new review.');
    if (!Array.isArray(review.write_targets) || !review.approval) throw new Error('The service did not return a complete workspace permission review.');
    taskPage('Review control workspace', [writeTargetsReview(review, true), exactRecord(review, 'Exact workspace review')], 'Approve control workspace', async () => {
        if (version !== workspaceVersion || saved && (formKey(saved.nodes) !== saved.key || saved.context && saved.context.revision !== saved.revision)) throw new Error('Workspace choices changed; request a new review.');
        await activateWorkspace(path, review.approval, protectedSources); closeDialog(); notice('Control workspace opened. Media writes require separate approval.');
    });
    if (saved) { reviewDraft = saved; $('dialog-edit').hidden = false; $('dialog-edit').onclick = () => { beginRead('workspace-review'); restoreForm(saved); }; }
}
// Saved scans bind the source and effective options without enumerating it.
// The plan review is still presentation-only until its shared policy is added.
function commandDisclosure(panel) {
    const box = el('details', undefined, 'review-command');
    box.append(el('summary', 'Show command and operation details'), panel);
    return box;
}
$('retry-scan').onclick = safe(() => {
    if (!scanAttempt || !scanAttempt.failed || scanAttempt.saved.workspace !== workspaceVersion) return;
    if (dialogOpen()) return;
    restoreForm(scanAttempt.saved);
});
function clearObservation(attempt = null) {
    scanAttempt = attempt; $('scan-live').hidden = true;
    $('source-issues').open = false;
    beginRead('tree'); beginRead('types'); beginRead('scan-diff');
    S.scan = S.scanRecord = S.node = S.parent = scanComparison = null; S.treeOffset = 0;
    for (const id of ['tree-path', 'tree-rows', 'tree-pages', 'source-space', 'scan-summary', 'type-list', 'issue-list', 'scan-comparison', 'scan-comparison-pages']) clear($(id));
    $('tree-up').disabled = $('compare-source').disabled = $('rescan-source').disabled = true;
    renderScans();
}
async function reviewRecord(action, args, description, completed) {
    const workspace = workspaceVersion, opened = dialogVersion, revision = explanationSettingsRevision();
    const saved = captureForm(), input = explanationInput(action, args);
    function unchanged() {
        return workspace === workspaceVersion && revision === explanationSettingsRevision() &&
            formKey(saved.nodes) === saved.key && (!saved.context || saved.context.revision === saved.revision);
    }
    const live = await read('preflight_' + action, input.arguments);
    if (workspace !== workspaceVersion || opened !== dialogVersion || !dialogOpen()) return;
    if (!unchanged()) throw new Error('Your inputs changed. Review them again.');
    if (!live || live.operation !== action || typeof live.approval !== 'string' || !live.approval ||
        !Array.isArray(live.write_targets) || live.write_targets.length || !live.arguments || Array.isArray(live.arguments) ||
        typeof live.arguments !== 'object' || Object.prototype.hasOwnProperty.call(live.arguments, 'approval')) throw new Error('The service did not return a complete ' + action + ' review. No work was submitted.');
    // Describe the exact service-resolved arguments, not the preflight draft.
    // In particular, resolved tool paths and defaults can differ from the form.
    const reviewedInput = explanationInput(action, live.arguments);
    const report = await describeOperation(reviewedInput);
    if (workspace !== workspaceVersion || opened !== dialogVersion || !dialogOpen()) return;
    if (!unchanged()) throw new Error('Your inputs changed. Review them again.');
    const panel = operationExplanation(report, { current: true });
    const target = el('section', undefined, 'record-review');
    target.append(el('h3', 'Save to the control workspace'), el('p', submissionWorkspace(), 'path'), el('p', description));
    const facts = Object.assign({}, live); delete facts.approval;
    if (action === 'scan') {
        target.append(el('p', 'Read from ' + live.source, 'path'));
        const enabled = [];
        if (live.arguments.hash_files) enabled.push('SHA-256');
        if (live.arguments.cache_fingerprints) enabled.push('metadata fingerprints');
        if (live.arguments.cache_extensions) enabled.push('file extensions');
        target.append(el('p', enabled.length ? 'Additional index data · ' + enabled.join(', ') : 'Essential inventory only'));
    }
    else if (action === 'bind') {
        target.append(el('p', 'Previous location · ' + live.source_binding.root, 'path'));
        target.append(el('p', 'New location · ' + live.source, 'path'));
    } else if (action === 'import_efu') {
        target.append(el('p', 'Listing · ' + live.source + ' · ' + byteLabel(live.source_identity.bytes), 'path'));
        target.append(el('p', 'Original Windows root · ' + live.arguments.root, 'path'));
    } else target.append(el('p', 'Recorded inputs only. Source disks can stay offline.', 'muted'));
    if (live.arguments.workspace_reserve) target.append(el('p', 'Stop at ' + size(live.arguments.workspace_reserve) + ' free in the workspace. Free space is sampled during work.', 'review-note'));
    const name = ({ bind: 'binding', import_efu: 'import' })[action] || action;
    target.append(exactRecord(facts, 'Reviewed inputs and resolved settings'));
    if (report.blockers && report.blockers.length) {
        for (const blocker of report.blockers) target.append(el('p', explanationMessage(blocker), 'error'));
    }
    taskPage('Review ' + name, [target, commandDisclosure(panel)], 'Confirm ' + name, async () => {
        if (!unchanged() || !operationDetailsCurrent()) throw new Error('This review expired. Return to edit and review again.');
        closeDialog();
        if (action === 'scan') {
            clearObservation({ saved, failed: false });
            $('scan-summary').textContent = 'Waiting for this scan to finish…';
        }
        try { await work(action, Object.assign({}, reviewedInput.arguments, { approval: live.approval }), completed); }
        catch (error) {
            if (action === 'scan' && workspace === workspaceVersion) {
                if (scanAttempt && scanAttempt.saved === saved) {
                    scanAttempt.failed = true; $('scan-live').hidden = true;
                    $('scan-summary').textContent = 'Scan did not complete. ' + error.message;
                    workflowGuidance();
                }
                try { await loadList('scans'); if (workspace === workspaceVersion) renderScans(); }
                catch (refreshError) { /* Keep the original operation error. */ }
            }
            throw error;
        }
    });
    reviewDraft = saved; $('dialog-edit').hidden = false;
    $('dialog-edit').onclick = () => restoreForm(saved);
    operationDetailsState = { panel, workspace, generation: workspaceGeneration, settings: revision, key: explanationKey(reviewedInput), input: () => reviewedInput, current: unchanged };
    $('dialog-close').focus();
}
async function reviewAndRun(action, args, completed, current = () => true) {
    const editing = action === 'revise' || action === 'revert';
    const catalogueReview = editing || action === 'sample';
    const workspace = workspaceVersion, saved = dialogOpen() ? captureForm() : null;
    const opened = dialogVersion, ticket = beginRead('operation-review');
    if (saved) { $('dialog-error').textContent = ''; $('dialog-status').textContent = 'Checking current conditions… Your inputs remain in this task.'; }
    let r;
    try { r = catalogueReview ? await read('preflight_' + action, args) : await work('preflight_' + action, args); }
    catch (error) {
        if (saved && workspace === workspaceVersion && opened === dialogVersion && currentRead('operation-review', ticket) && dialogOpen()) {
            const problem = $('dialog-error'); problem.textContent = error.message;
            notice(error.message, true);
            if (typeof problem.scrollIntoView === 'function') problem.scrollIntoView({ block: 'nearest' });
        }
        throw error;
    }
    finally { if (opened === dialogVersion) $('dialog-status').textContent = ''; }
    if (saved && opened === dialogVersion && (formKey(saved.nodes) !== saved.key || saved.context && saved.context.revision !== saved.revision)) throw new Error('Inputs changed during the check. Review the current choices again.');
    if (workspace !== workspaceVersion) return;
    if (opened !== dialogVersion || !currentRead('operation-review', ticket) || saved && !dialogOpen()) { notice('Review completed; reopen the operation to confirm its current evidence.'); return; }
    if (!Array.isArray(r.write_targets) || !r.approval) throw new Error('The service did not return a complete write-target review. No operation was approved.');
    if (catalogueReview && (!current() || r.operation !== action || r.write_targets.length || explanationKey(r.arguments) !== explanationKey(args))) throw new Error('This revision changed. Return to the plan and review it again.');
    const explanation = await describeOperation({ action, arguments: args, draft: {} });
    if (workspace !== workspaceVersion || opened !== dialogVersion || !currentRead('operation-review', ticket) || saved && !dialogOpen()) { notice('The current operation view changed. Reopen it before confirming.'); return; }
    if (action === 'restore' && !current()) throw new Error('Restore choices changed. Review the current archive, files and destination again.');
    if (saved && (formKey(saved.nodes) !== saved.key || saved.context && saved.context.revision !== saved.revision)) throw new Error('Inputs changed while the review loaded. Review again.');
    const pre = exactRecord(r, 'Exact review record', action === 'collection_restore' || action === 'batch_copy'), facts = el('dl', undefined, 'review-facts');
    const label = ({ compare_source: 'source comparison', archive_restore: 'data-only restore', revise: 'revision', revert: 'revert', source_media_update: 'source media protection', destination: 'destination registration', export_review: 'plan review export', export_intent: 'operation file export', handoff_export: 'portable plan export', handoff_bind: 'receiving source reconciliation', sealed_copy_manifest: 'sealed copy checksum export', export_diagnostics: 'diagnostic export', export_inventory: 'inventory export', export: args.project || args.root ? 'RAM project save' : 'workspace save', import: 'workspace import', history_compact: 'progress history compaction', batch_copy: 'replication batch', snapshot_create: 'snapshot creation', snapshot_remove: 'snapshot removal', replica_verify: 'replica verification', replica_finalize: 'LTFS index finalization', rebind_build: 'staging reconnection', rebase_rebind: 'interrupted staging reconnect recovery', staging_build: 'staging pool build', collection_restore: 'collection restoration', destination_repair: 'empty LTFS registration correction', staging_retire: 'staging retention', transport_write: 'transport image creation', transport_read: 'transport image recovery', tape_write: 'experimental native tape write', tape_capture: 'experimental native tape capture' })[action] || action;
    const selected = r.selected_package_ids || (Array.isArray(r.packages) && r.packages.every(id => typeof id === 'string') ? r.packages : null);
    for (const [title, value] of [['Action', label], ['Source', r.archive_set || r.plan_id || r.source], ['Build', r.build_id], ['Snapshot', r.id || r.reuse_snapshot_id], ['Replica', r.replica_id], ['Medium', r.media_id], ['Packages', selected && packagePreview(selected)], ['Excluded observations', r.excluded_observations], ['Preservation', r.preservation], ['PAR2 redundancy (%)', r.parity_percent], ['Operator note', r.note]]) {
        if (value !== undefined && value !== null) facts.append(el('dt', title), el('dd', value));
    }
    const currentEvidence = el('details'); currentEvidence.append(el('summary', 'Current capacity, identities and complete review evidence'), facts, reviewSpaces(action, r), pre);
    const explanationPanel = operationExplanation(explanation, { current: true });
    const target = writeTargetsReview(r);
    if (action === 'export' && (args.project || args.root)) {
        target.append(el('p', (args.project || args.retain ? 'The working project stays in RAM. ' : 'The RAM session ends after export. ') +
            'This compressed copy contains the scan and plans. Original files stay on the source.', 'review-note'));
    } else if (action === 'export') {
        target.append(el('p', 'This copy includes the disk workspace. Any separate RAM project stays in memory. Original files and archives stay where they are.', 'review-note'));
    }
    if (action === 'export' && r.save_space) {
        target.append(el('p', r.save_space.note, 'review-note'));
    }
    if (action === 'build' && args.from_archive) {
        const input = r.conversion;
        const expected = Array.isArray(args.from_archive) ? args.from_archive.length : 1;
        const locations = expected > 1 ? input && input.locations : [input];
        if (!input || input.original_payload_passes !== 0 || !Array.isArray(locations) || locations.length !== expected ||
            locations.some(item => !item || !item.path || !item.parent || !item.parent.catalogue_sha256)) throw new Error('Missing archive input evidence. Reopen the build and review again.');
        const reads = r.conversion_reads;
        if (!reads || !Number.isSafeInteger(reads.maximum_simultaneous_inputs) || reads.maximum_simultaneous_inputs < 1 || !Number.isSafeInteger(reads.maximum_passes_per_input) || reads.maximum_passes_per_input < 2 || !reads.distinct_input_packages || !/^[0-9]+$/.test(String(reads.input_payload_bytes_upper))) throw new Error('Missing archive read budget. Reopen the build and review again.');
        const counts = locations.map(() => 0);
        if (expected > 1) {
            const routes = Object.keys(reads.input_locations || {});
            if (routes.length !== reads.distinct_input_packages) throw new Error('Missing input package locations. Review the build again.');
            for (const key of routes) {
                const index = reads.input_locations[key];
                if (!Number.isInteger(index) || index < 0 || index >= counts.length) throw new Error('Invalid input package location.');
                counts[index]++;
            }
        }
        target.append(el('h3', expected > 1 ? 'Re-encode from ' + expected + ' sealed sets' : 'Re-encode from a sealed archive'));
        const revisions = input.parent && input.parent.plan_ids;
        if (Array.isArray(revisions)) target.append(el('p', 'Combining ' + revisions.length + ' plans from the same inventory. Each requested file has one recorded source.', 'review-note'));
        locations.forEach((location, index) => {
            if (Array.isArray(revisions)) target.append(el('p', 'Source plan · ' + location.parent.plan_id, 'path'));
            if (expected > 1) target.append(el('h4', 'Input ' + (index + 1) + ' · ' + counts[index] + (counts[index] === 1 ? ' selected package' : ' selected packages')));
            target.append(el('p', operationVisible(location.path), 'path'), el('p', 'Input catalogue SHA-256 · ' + location.parent.catalogue_sha256, 'path'));
        });
        if (expected > 1) target.append(el('p', 'The first location with matching evidence supplies each package. Keep all listed locations attached. A missing or conflicting input stops the build.', 'review-note'));
        target.append(el('p', reads.distinct_input_packages + (reads.distinct_input_packages === 1 ? ' input package' : ' input packages') + ' · up to ' + reads.maximum_simultaneous_inputs + ' open at once · up to ' + byteLabel(reads.input_payload_bytes_upper) + ' of payload reads · up to ' + reads.maximum_passes_per_input + ' passes per input'),
            el('p', 'Archive inputs are checked and decoded. No original file contents are read. Keep the inputs attached until the new set is verified.', 'review-note'));
        const scratch = reads.scratch;
        if (args.conversion_scratch || scratch) {
            if (!scratch || !args.conversion_scratch || scratch.limit_bytes !== args.conversion_scratch ||
                !scratch.path || !Array.isArray(scratch.inputs) || !Number.isSafeInteger(scratch.bytes) ||
                scratch.bytes < 0 || scratch.bytes > scratch.limit_bytes || !byteAmount(scratch.archive_read_bytes_saved) ||
                !byteAmount(scratch.read_bytes_upper)) throw new Error('Temporary space review is missing or inconsistent. Review the build again.');
            if (scratch.inputs.length) {
                target.append(el('h4', 'Temporary decoded data · ' + size(scratch.bytes)),
                    el('p', operationVisible(scratch.path), 'path'),
                    el('p', 'Limit ' + size(scratch.limit_bytes) + ' · Temporary reads up to ' + byteLabel(scratch.read_bytes_upper) + ' · Archive reads reduced by ' + byteLabel(scratch.archive_read_bytes_saved)),
                    el('p', 'The workspace holds uncompressed data during the build. Temporary storage is released when the last handle closes.', 'review-note'));
            } else target.append(el('p', 'No decoded data needs temporary storage within this limit.'));
        }
        if (reads.maximum_passes_per_input > 2) target.append(el('p', 'Splitting a package without temporary storage repeats both passes for each output that uses it, including omitted files.', 'review-note'));
    }
    if (action === 'compare_source') {
        if (r.format !== 'ArchivistSourceComparison/1' || r.write_targets.length || !Array.isArray(r.sources) || !r.sources.length || !r.catalogue_sha256) throw new Error('The comparison review is incomplete. No original files were read.');
        clear(target).append(el('h3', r.files + ' current files · up to ' + byteLabel(r.estimated_source_bytes)),
            el('p', 'Generation ' + r.generation + ' · ' + r.selected_packages + ' of ' + r.available_packages + ' staged packages · ' + r.scope.replace(/_/g, ' ')),
            el('p', r.stage, 'path'), el('p', r.effect, 'review-note'),
            reportTable(['Original root', 'Files to read', 'Original bytes', 'Scan SHA-256'], r.sources.map(item => [
                operationVisible(item.root), item.remaining_files, size(item.remaining_logical_bytes), item.scan_hashed ? 'Recorded' : 'Off'
            ])));
        if (r.resume_from) target.append(el('p', 'Only the remaining files will be compared. Results from ' + r.resume_from + ' remain separate.', 'review-note'));
    }
    if (action === 'archive_restore') {
        if (r.format !== 'ArchivistForeignDataRestoreReview/2' || !r.write_targets.length || !r.selection_sha256) throw new Error('Incomplete archive review. No files were restored.');
        target.append(el('h3', (r.members.length ? 'Selected files' : 'Complete archive') + ' · ' + r.files + ' files · ' + byteLabel(r.logical_bytes)),
            el('p', r.source, 'path'), el('p', 'Original dates, modes, ACLs and extended attributes will be lost. Files will be read back before publication.', 'review-note'));
        if (r.members.length) target.append(exactRecord(r.members, 'Selected paths'));
    }
    if (action === 'sample') {
        const coverage = args.planned ? (r.whole ? 'Whole package · ' : 'Partial sample · ') : '';
        const amount = byteLabel(r.read_bytes) + (r.read_bytes >= 1000 ? ' (' + r.read_bytes.toLocaleString() + ' bytes)' : '');
        clear(target).append(el('h3', coverage + 'Read ' + amount + ' from ' + r.files + (r.files === 1 ? ' original file' : ' original files')), el('p', r.source, 'path'),
            el('p', r.experiments.map(item => encodingLabel(item.codec, item.level)).join(' • ')),
            el('p', r.effect, 'review-note'));
        if (byteAmount(r.estimated_working_bytes)) target.append(el('p', 'Estimated working memory · ' + byteLabel(r.estimated_working_bytes), 'muted'));
    }
    if (editing) {
        if (!current()) throw new Error('Plan selection changed. Start a new review.');
        const decision = action === 'revert' ? 'Reuse the decisions from ' + args.target_plan_id : revisionDecision(args, r);
        clear(target).append(el('h3', r.temporary_plan ? 'Apply revision in memory' : 'Save a new revision'), el('p', decision), el('p', 'Parent ' + args.plan_id, 'path'), el('p', r.temporary_plan ? 'Job history · ' + r.workspace : r.workspace, 'path'), el('p', r.effect, 'muted'));
    }
    // Retire only the failed review just replaced. An unrelated job may have
    // posted its own warning while this task was waiting for the disk.
    if (saved && saved.error && $('notice').className === 'error' && $('notice').textContent === saved.error) {
        $('notice-dismiss').onclick();
        saved.error = '';
    }
    const body = [target, commandDisclosure(explanationPanel), currentEvidence];
    if (action === 'copy' && r.archive_set && r.target) body.unshift(copySummary(r));
    taskPage(`Review ${label}`, body, `Confirm ${label}`, async () => {
        if (catalogueReview && (!current() || !operationDetailsCurrent())) throw new Error('This review expired. Reopen the editor.');
        if (workspace !== workspaceVersion || saved && (formKey(saved.nodes) !== saved.key || saved.context && saved.context.revision !== saved.revision)) throw new Error('Inputs or workspace changed; return to edit and review again.');
        closeDialog();
        const closedVersion = dialogVersion;
        if (action === 'sample') clear($('sample-results'));
        try {
            await work(action, Object.assign({}, args, { approval: r.approval }), async result => {
                if (action === 'restore') showRecovery(result, 'recovery-result', args.bundle, args.discard_xattrs);
                else if (editing) {
                    // A saved revision replaces its editor before this notification.
                    notice(result.plan_ref ? 'Updated in memory. Previous proposals are retained.'
                        : 'Saved a new plan revision. Previous decisions remain unchanged.');
                } else if (result.state && !['export', 'export_inventory', 'collection_restore'].includes(action)) notice(`${action}: ${result.state}`);
                if (completed) await completed(result);
            });
        } catch (error) {
            if (action === 'batch_copy') { try { view('copy'); await loadBatches(batchOffset); await showBatch(r.batch_id); } catch (refreshError) { /* Preserve the original failure and its durable job evidence. */ } }
            // A refused approval is a recorded failed attempt, not permission to
            // replay it. Only restore the input form, never the old approval.
            if (saved && error.code === 'APPROVAL' && workspace === workspaceVersion) {
                const detail = error.detail && error.detail.detail || {};
                const prior = r.approval_components, current = detail.current_approval_components;
                const changed = prior && current ? Object.keys(prior).filter(key => prior[key] !== current[key]) : [];
                const labels = {staging_location: 'staging folder', storage_binding: 'staging volume'};
                const fields = changed.map(key => labels[key] || key.replace(/_/g, ' '));
                const poolIssue = changed.includes('storage_binding') && detail.current_pool_issues && detail.current_pool_issues.length;
                const message = [error.message, fields.length && 'Check changes to the ' + fields.join(' and ') + '.',
                    poolIssue && 'Archivist could not read all storage pool details. See Jobs for details.',
                    'Nothing was resubmitted. Review your choices before trying again.'].filter(Boolean).join(' ');
                const retained = Object.assign({}, saved, { error: message });
                if (!dialogOpen() && dialogVersion === closedVersion && activeRoute() === saved.view) { restoreForm(retained); notice(message, true); return; }
                if (saved.context) { retainDraft(retained); notice(message + ' Resume the retained draft to review it.', true); return; }
            }
            throw error;
        }
    });
    if (saved) {
        reviewDraft = saved; $('dialog-edit').hidden = false;
        $('dialog-edit').onclick = () => { beginRead('operation-review'); restoreForm(saved); };
    }
    $('dialog').classList.add('operation-dialog');
    const input = () => explanationInput(action, args);
    operationDetailsState = { panel: explanationPanel, workspace, generation: workspaceGeneration, settings: explanationSettingsRevision(), key: explanationKey(input()), input, current };
    $('dialog-close').focus(); resetDialogScroll();
}
function renderScans() {
    workflowGuidance();
    const box = clear($('scan-list'));
    const visible = withSelection(S.scans, S.scan, S.scanRecord);
    if (!visible.length) {
        box.append(el('p', scanAttempt && !scanAttempt.failed ? 'Your first inventory will appear here after the scan finishes.' : 'No completed scans in this workspace.', 'empty'));
        $('rescan-source').disabled = $('compare-source').disabled = true;
    }
    for (const scan of visible) {
        const selected = scan.id === S.scan;
        const b = button('', async () => {
            clearObservation();
            S.scan = scan.id; S.scanRecord = scan;
            await tree();
            prefs();
            renderScans();
        }, selected ? 'selected' : '');
        b.append(el('strong', scan.label || scan.id), el('small', scan.root || 'Recorded root unavailable', 'path'));
        b.append(el('small', [scan.backend, scan.state].filter(Boolean).join(' · ')));
        if (usableScan(scan)) b.append(el('small', (scan.counts.files || 0) + ' files · ' + byteLabel(scan.counts.eligible_bytes || 0)));
        if (scan.started) b.append(el('small', 'Observed ' + localDate(scan.started)));
        b.setAttribute('aria-pressed', String(selected));
        if (scan.provenance && scan.provenance.coverage) b.append(el('small', scan.provenance.coverage, 'review-note'));
        b.title = scan.root;
        box.append(b);
    }
}
async function tree() {
    if (!S.scan) return;
    const ticket = beginRead('tree'), scanId = S.scan;
    const known = S.scans.find(scan => scan.id === scanId) || (S.scanRecord && S.scanRecord.id === scanId ? S.scanRecord : null);
    // Interrupted and failed scans can retain partial rows. Never display
    // them as a finished inventory, including after reopening a workspace.
    const r = known && !usableScan(known) ? null : await read('browse', { snapshot_id: scanId, node_id: S.node, offset: S.treeOffset });
    if (S.scan !== scanId || !currentRead('tree', ticket)) return;
    const scan = S.scanRecord = r ? Object.assign({}, known, r.scan) : known;
    $('rescan-source').disabled = !scan.source_id || !scan.root || scan.state === 'RUNNING';
    $('compare-source').disabled = !scan.source_id || !usableScan(scan);
    if (!usableScan(scan)) {
        $('scan-summary').textContent = scan.state === 'FAILED' ? 'Failed scan. No complete observation was saved. Inspect Jobs before retrying.' : 'No complete inventory yet. Check progress in Jobs.';
        return;
    }
    S.node = r.directory.id;
    S.parent = r.directory.parent;
    $('tree-path').textContent = r.directory.path || '/';
    $('tree-up').disabled = S.parent === null;
    if (scanComparison && scanComparison.args.snapshot_id !== scanId) {
        scanComparison = null;
        beginRead('scan-diff');
        clear($('scan-comparison'));
        clear($('scan-comparison-pages'));
    }
    const summary = clear($('scan-summary'));
    for (const text of [scan.backend + ' acquisition', scan.counts.eligible_files + ' included files', scan.counts.excluded + ' excluded', scan.counts.errors + ' errors']) summary.append(el('span', text));
    const rows = clear($('tree-rows'));
    for (const n of r.rows) {
        const tr = el('tr'), name = el('td');
        if (n.kind === 'directory') name.append(button(n.name || '/', async () => { S.node = n.id; S.treeOffset = 0; await tree(); }, 'link'));
        else name.textContent = n.name;
        tr.append(name, el('td', n.kind), el('td', byteLabel(n.kind === 'directory' ? n.total_bytes : n.size)), el('td', n.eligible ? 'Yes' : 'Excluded'));
        rows.append(tr);
    }
    storageMap('source-space', 'Included bytes on this page', r.rows.map((n, i) => ({
        key: n.id, row: rows.children[i], label: n.name + (n.eligible ? '' : ' (excluded)'),
        bytes: n.eligible ? n.kind === 'directory' ? n.total_bytes : n.size : 0
    })), pageScope(S.treeOffset, r.rows.length, r.total), item => {
        const open = item.row.querySelector('button');
        if (open) open.click(); else highlightStorageRow(rows, item.row);
    });
    pager($('tree-pages'), r.total, S.treeOffset, 100, async (n) => { S.treeOffset = n; await tree(); });
    if ($('source-issues').open) await typesAndIssues();
    else { clear($('type-list')); clear($('issue-list')); }
}
$('source-issues').addEventListener('toggle', safe(async () => {
    if ($('source-issues').open) await typesAndIssues();
}));
$('tree-up').onclick = safe(async () => { S.node = S.parent; S.treeOffset = 0; await tree(); });
async function typesAndIssues() {
    if (!S.scan) return;
    const ticket = beginRead('types'), scanId = S.scan, key = workspaceVersion + ':' + scanId;
    const immutable = S.scanRecord && ['COMPLETE', 'REVIEW', 'FAILED'].includes(S.scanRecord.state);
    const request = (part, offset) => read(part, { snapshot_id: scanId, limit: PAGE_SIZE, offset })
        .then(value => ({ value }), error => ({ error }));
    let summary = immutable && scanSummaryCache.get(key);
    if (!summary) {
        // Attach both handlers immediately. An expensive or failed suffix report
        // must never hide exclusions and errors discovered during acquisition.
        summary = { types: request('types', 0), issues: request('issues', 0) };
        if (immutable) {
            scanSummaryCache.set(key, summary);
            while (scanSummaryCache.size > 8) scanSummaryCache.delete(scanSummaryCache.keys().next().value);
        }
    }
    const show = async (part, id, render, offset = 0, navigate = false) => {
        const target = clear($(id));
        target.append(el('p', 'Loading…', 'muted'));
        const response = offset ? await request(part, offset) : await summary[part];
        if (response.error && scanSummaryCache.get(key) === summary) scanSummaryCache.delete(key);
        if (S.scan !== scanId || !currentRead('types', ticket) || !$('source-issues').open) return;
        clear(target);
        if (response.error) {
            target.append(el('p', `Could not load ${part}. ${response.error.message} Reopen to retry.`, 'error'));
            return;
        }
        const total = render(target, response.value);
        if (total > PAGE_SIZE) {
            const pages = el('div', undefined, 'pager');
            pager(pages, total, offset, PAGE_SIZE, next => show(part, id, render, next, true));
            target.append(pages);
        }
        if (navigate) {
            const heading = target.querySelector('h2');
            heading.tabIndex = -1; heading.focus();
        }
    };
    await Promise.all([show('issues', 'issue-list', issueList), show('types', 'type-list', typeList)]);
}
function typeList(list, types) {
    list.append(el('h2', `${types.total} observed suffixes`));
    for (const t of types.rows) list.append(el('p', `${t.extension ? '.' + t.extension : '(no extension)'} · ${t.files.toLocaleString()} files · ${size(t.bytes)} · ${t.class}`));
    return types.total;
}
function issueList(errors, issues) {
    const count = S.scanRecord && S.scanRecord.counts.issues || 0;
    errors.append(el('h2', 'Recorded issues'));
    if (!issues.length) errors.append(el('p', 'No acquisition issues recorded. This does not establish full filesystem-metadata fidelity.'));
    for (const issue of issues) errors.append(el('p', `${issue.code} · ${issue.path} · ${issue.detail}`, issue.severity === 'error' ? 'error' : ''));
    return count;
}
$('new-scan').onclick = safe(() => newScan());
$('survey-source').onclick = safe(() => { if (S.scan && !scanAttempt) newSurvey({snapshot_id: S.scan}); });
let ramStatus = {state: 'empty'};
function temporaryPlan(id) { return typeof id === 'string' && id.indexOf('ram:') === 0; }
async function openTemporaryPlan(result) {
    if (!result.plan_ref || !result.retained) throw new Error('Open the current temporary plan again.');
    closeDialog();
    selectPlan(result.plan_ref);
    renderRam({state: result.saved ? 'saved' : 'unsaved', project: result.project, plan_ref: result.plan_ref});
    view('plan');
    await packages();
    if (S.plan === result.plan_ref && S.view === 'plan') $('plan-select').focus();
}
function ramPlanGuidance() {
    const temporary = temporaryPlan(S.plan);
    const available = temporary || !!ramStatus.project && !S.plan;
    $('plan-open-ram').textContent = temporary ? 'Save or continue…' : 'Open RAM plan…';
    $('plan-open-ram').hidden = !available;
    $('plan-open-ram').disabled = ['busy', 'unavailable'].includes(ramStatus.state);
    $('plan-next').textContent = temporary && ramStatus.state === 'unavailable' ? 'Reconnect to check your changes in memory.'
        : temporary ? 'Editing in memory. Save a copy before closing, or continue on disk to build.'
        : S.plan ? 'Select an archive to see its files. Adjust the plan to try different settings, or edit individual groups.'
        : available && ramStatus.state === 'unavailable' ? 'Reconnect to check the RAM project. Unsaved changes may be unavailable.'
        : available ? 'Open your temporary plan to adjust grouping or continue on disk for staging.'
        : eligibleScans().length ? 'Choose scanned folders or drives. Preview how the files fit together before connecting any staging storage.'
        : S.plans.length ? 'Select a saved plan below or scan a source to create a new plan.'
        : 'Scan a folder or drive first. You can then organise the files and try compression settings with the drive disconnected.';
}
function renderRam(status) {
    const changed = ramStatus.project !== status.project || ramStatus.state !== status.state;
    ramStatus = status;
    refreshTrialClose(status);
    if (temporaryPlan(S.plan) && !pendingSubmissions && status.state !== 'busy' && status.state !== 'unavailable' && S.plan !== (status.plan_ref || 'ram:' + status.project)) {
        selectPlan(null);
        renderPlanSelector();
        notice(status.project ? 'This plan changed in another tab. Reopen the current project.' : 'The temporary plan is closed.');
    }
    if (changed) ramPlanGuidance();
    const disconnected = status.state === 'unavailable';
    const preview = $('ram-changed');
    if (preview && preview.dataset.project && status.state !== 'busy') {
        const stale = preview.dataset.project !== status.project || preview.dataset.state !== status.state;
        preview.hidden = !stale;
        $('ram-summary').hidden = $('ram-actions').hidden = stale;
        if (stale) setText(preview, disconnected ? 'Earlier preview · Reconnect to check whether the project is still in RAM.' :
            status.state === 'empty' ? 'The RAM project was closed. This is an earlier preview.' : 'The RAM project changed. Open it again from the top bar to see the current version.');
    }
    const project = $('ram-project'), busy = status.state === 'busy', saved = status.state === 'saved';
    if (disconnected) {
        project.disabled = true;
        setText(project, 'RAM · Unknown');
        project.setAttribute('aria-label', 'RAM project status unavailable');
        project.title = 'Connection lost. Changes since the last save may be at risk.';
        return;
    }
    const present = saved || status.state === 'unsaved';
    const kind = busy ? 'Busy' : saved ? 'Copy saved' : 'Unsaved';
    project.hidden = !present && !busy;
    project.disabled = busy;
    project.dataset.state = status.state;
    setText(project, 'RAM · ' + kind);
    project.setAttribute('aria-label', 'Open RAM project · ' + kind);
    project.title = busy ? 'RAM operation in progress' : saved ? 'Saved to disk. The working project is still in RAM.' : 'Open this project to save it before quitting.';
}
async function openRam() {
    const ticket = beginRead('ram-open'), page = dialogVersion, screen = S.view;
    const current = await read('ram_current');
    if (!currentRead('ram-open', ticket) || page !== dialogVersion || screen !== S.view || serviceStopped) return;
    if (!current.retained) {
        renderRam({state: 'empty'});
        notice('The RAM project was closed. Open Source to start a new plan.');
        return;
    }
    if (dialogOpen() && surfaceKind === 'task') suspendTask();
    if (dialogOpen()) return;
    showTrial(current);
}
$('plan-open-ram').onclick = $('ram-project').onclick = safe(() => openRam());
$('rescan-source').onclick = safe(() => {
    if (!S.scanRecord || S.scanRecord.id !== S.scan || !S.scanRecord.source_id || !S.scanRecord.root) throw new Error('Select a recorded source observation before rescanning.');
    newScan(null, Object.assign({}, S.scanRecord));
});
async function scanDiff(args, offset = 0) {
    const ticket = beginRead('scan-diff'), result = await work('scan_diff', Object.assign({}, args, { limit: PAGE_SIZE, offset }));
    if (!currentRead('scan-diff', ticket) || S.scan !== args.snapshot_id) return;
    scanComparison = { args: Object.assign({}, args), result };
    const body = clear($('scan-comparison')), counts = result.counts;
    $('observation-comparison').open = true;
    if (result.requires_reconciliation) {
        const status = { ENUMERATED: 'enumerated', INCOMPLETE: 'incomplete', UNPROVEN: 'unproven', REVIEW: 'needs review' };
        for (const [side, title] of [['before', 'Baseline'], ['after', 'Selected']]) {
            const scan = result.coverage[side];
            body.append(el('p', title + ' coverage ' + (status[scan.state] || 'unknown') +
                ' · Issues ' + scan.issues + ' · Errors ' + scan.errors + ' · Excluded ' + scan.excluded, 'review-note'));
        }
    }
    body.append(el('p', `${counts.added} added · ${counts.removed} removed · ${counts.changed} changed metadata · ${counts.unchanged_metadata} unchanged metadata`));
    body.append(el('p', 'Baseline ' + result.target_snapshot_id + ' → selected ' + result.snapshot_id, 'path'), el('p', result.basis, 'review-note'));
    const evidence = { recorded_hash_equal: 'Recorded SHA-256 equal', recorded_hash_differs: 'Recorded SHA-256 differs', recorded_size_differs: 'Recorded size differs', contents_not_compared: 'Contents not compared', not_comparable_regular_files: 'Entry kinds are not comparable files', path_absent_from_later_observation: 'Absent from selected observation', path_absent_from_earlier_observation: 'Absent from baseline observation' };
    body.append(reportTable(['Recorded path', 'Change', 'Fields', 'Content evidence', 'Details'], result.rows.map(row => [row.path || '/', row.change, row.fields.join(', ') || '—', evidence[row.content_evidence] || row.content_evidence, exactRecord(row, 'Before and after')])));
    pager($('scan-comparison-pages'), result.total, offset, PAGE_SIZE, next => scanDiff(args, next));
}
function compareObservationDialog() {
    const selected = S.scanRecord, workspace = workspaceVersion;
    if (!selected || selected.id !== S.scan || !selected.source_id) throw new Error('Select a recorded source observation.');
    const choices = S.scans.filter(record => record.source_id === selected.source_id && record.id !== selected.id && ['COMPLETE', 'REVIEW'].includes(record.state));
    if (!choices.length) throw new Error('This source needs another completed observation. Rescan it or load older scans, then compare.');
    const baseline = select('Baseline observation', choices.map(record => [record.id, (record.started || '') + ' · ' + record.backend + ' · ' + record.id]), choices[0].id);
    taskPage('Compare source observations', [el('p', 'Selected observation: ' + selected.id, 'path'), baseline.label, el('p', 'Reads recorded metadata only. It does not reopen disks or prove that equal size and modification time mean equal contents. Existing observations and plans remain unchanged.', 'muted')], 'Compare', async () => {
        if (workspace !== workspaceVersion || S.scan !== selected.id) throw new Error('The workspace or source selection changed; reopen the comparison.');
        const args = { snapshot_id: selected.id, target_snapshot_id: baseline.input.value };
        closeDialog(); await scanDiff(args);
    });
    setDialogOperation('scan_diff', () => ({ snapshot_id: selected.id, target_snapshot_id: baseline.input.value, limit: PAGE_SIZE, offset: 0 }));
}
$('compare-source').onclick = safe(compareObservationDialog);
async function snapshotList(offset = 0) {
    const ticket = beginRead('snapshots'), result = await read('filesystem_snapshots', { limit: PAGE_SIZE, offset });
    if (!currentRead('snapshots', ticket)) return;
    S.snapshotOffset = offset;
    const out = clear($('snapshot-list'));
    out.append(el('p', `${result.total} recorded snapshots. Listing does not check present availability.`, 'muted'));
    const rows = result.rows.map(record => {
        const actions = el('div', undefined, 'table-actions');
        const scan = button('Scan snapshot…', () => newScan(record)); scan.disabled = record.state !== 'READY';
        const remove = button('Remove snapshot…', () => reviewAndRun('snapshot_remove', { snapshot_id: record.id }, () => snapshotList(S.snapshotOffset))); remove.disabled = record.state === 'REMOVED';
        actions.append(scan, remove, operationDetailsButton('snapshot_remove', { snapshot_id: record.id }, { label: 'snapshot removal' }), button('Details', () => openContextPanel('snapshot-evidence', 'Snapshot evidence', [el('p', record.id + ' · ' + record.state, 'path'), el('p', 'Recorded snapshot evidence; current attachment is not established by this view.', 'muted'), exactRecord(record)])));
        return [record.id, record.state, record.path, record.created_at, actions];
    });
    if (rows.length) out.append(reportTable(['Snapshot', 'Recorded state', 'Frozen path', 'Created', 'Actions'], rows));
    else out.append(el('p', 'No snapshots on this page.', 'empty'));
    pager($('snapshot-pages'), result.total, offset, PAGE_SIZE, snapshotList);
}
$('snapshot-refresh').onclick = safe(() => snapshotList());
$('snapshot-create').onclick = () => {
    const source = field('Btrfs source subvolume'), output = field('New snapshot container');
    taskPage('Create managed filesystem snapshot', [source.label, output.label, el('p', 'Linux Btrfs only. Choose an existing parent on the same filesystem, separate from the source and evidence workspace. No application pause is performed. VSS, APFS and other snapshot systems are not silently substituted.', 'muted')], 'Review snapshot creation', () => {
        if (!source.input.value.trim() || !output.input.value.trim()) throw new Error('Enter the source subvolume and new container path.');
        return reviewAndRun('snapshot_create', { source: source.input.value, output: output.input.value }, () => snapshotList());
    });
    setDialogOperation('snapshot_create', () => ({ source: source.input.value, output: output.input.value }));
};
function encodingLabel(codec, level) {
    const profiles = S.status && S.status.compression_profiles;
    const profile = profiles && profiles[codec];
    const label = profile ? profile.label : codec;
    return profile && profile.maximum && level ? label + ' · ' + level : label;
}

function encodingControls(initial, initialLevel, mode, trials) {
    const profiles = S.status.compression_profiles;
    const options = Object.keys(profiles).filter(key => mode === 'plan' || key !== 'auto');
    const method = select('Encoding', options.map(key => [key, profiles[key].label]), initial);
    const level = field('Compression level', 0, 'range');
    const readout = el('output'), hint = el('span', '', 'field-help');
    const panel = el('div', undefined, 'compression-controls');
    level.input.min = '0'; level.input.step = '1';
    level.label.append(readout, hint);
    const change = select('Change', [
        ['both', 'Method and level'], ['method', 'Method only · retain compatible levels'],
        ['level', 'Level only · retain each method']
    ], 'both');
    if (mode === 'plan') panel.classList.add('plan-codec');
    if (mode === 'bulk') panel.append(change.label);
    panel.append(method.label, level.label);
    const warning = el('p', '', 'review-note');
    panel.append(warning);
    const projection = el('output', '', 'review-note');
    if (trials) {
        projection.setAttribute('aria-live', 'polite');
        panel.append(projection);
    }
    function update() {
        const n = Number(level.input.value), profile = profiles[method.input.value];
        const mixed = change.input.value === 'level';
        const maximum = Number(level.input.max);
        readout.textContent = n ? n + ' / ' + maximum + (n === maximum ? ' · maximum' : !mixed && n === profile.default ? ' · default' : '') : 'Off · ' + (mixed ? 'keep container' : profiles[profile.store].label);
        level.input.setAttribute('aria-valuetext', readout.textContent);
        hint.textContent = mixed ? 'Zero turns compression off. A level above a method’s maximum cancels the entire edit. Uncompressed archives stay uncompressed.' :
            '0 · Off   —   ' + maximum + ' · Maximum';
        const notes = [];
        if (!level.label.hidden && n > 19) notes.push('Zstandard ultra uses extra memory and a single encoding thread.');
        if ((mixed || method.input.value === 'auto' || method.input.value === 'zstd') && (n || level.label.hidden)) {
            const missing = S.doctor && S.doctor.zstd && !S.doctor.zstd.path;
            notes.push(missing ? 'zstd was not found at the last check. Choose Plain TAR or install zstd before building and recovering Zstandard archives.' :
                'Building and recovering Zstandard archives requires zstd.');
        }
        if (!mixed && method.input.value === 'xz' && n >= 7) notes.push('High XZ levels can use substantial working memory.');
        if (!mixed && method.input.value.startsWith('7z-')) notes.push('7z stores ordinary files in separate streams. LZMA2 needs Python lzma. High levels use extra memory. Use PAX for native streams.');
        if (!mixed && method.input.value.startsWith('zip-')) notes.push('ZIP supports ordinary files. Use PAX to preserve native streams.');
        warning.textContent = notes.join(' '); warning.hidden = !notes.length;
        if (trials) {
            const selected = read();
            const tested = trials.find(row => row.codec === selected.codec && row.level === selected.level);
            projection.textContent = tested ? 'Projected archive · ' + size(tested.forecast_encoded_bytes) + ' from this sample. Space checks use the full budget.' :
                'This setting was not sampled. Use Try another setting to measure it.';
        }
    }
    function configure(first) {
        const profile = profiles[method.input.value], mixed = change.input.value === 'level';
        method.label.hidden = mixed;
        level.label.hidden = change.input.value === 'method' || (!mixed && !profile.maximum);
        level.input.max = String(mixed ? profiles.zstd.maximum : profile.maximum);
        level.input.value = String(!profile.maximum && !mixed ? 0 : first ? initialLevel : mixed ? profiles.zstd.default : profile.default);
        update();
    }
    const read = () => {
        const codec = method.input.value, n = Number(level.input.value);
        if (change.input.value === 'level') return { level: n };
        if (change.input.value === 'method') return { codec, keep_level: true };
        return n && profiles[codec].maximum ? { codec, level: n } : { codec: profiles[codec].store, level: 0 };
    };
    method.input.addEventListener('change', () => configure(false));
    change.input.addEventListener('change', () => configure(false));
    level.input.addEventListener('input', update);
    configure(true);
    return { panel, read };
}

function revisionDecision(args, review) {
    const lines = [];
    if (args.move) {
        const move = review.movement;
        const target = args.move.target || 'a new package';
        if (move) {
            lines.push(move.files + (move.files === 1 ? ' selected file · ' : ' selected files · ') + byteLabel(move.logical_bytes) + ' → ' + target + ' · ' + encodingLabel(move.codec, move.level));
            lines.push(move.examples.map(name => name || 'Entire source').join(', '));
            if (move.kept) {
                lines.push(move.kept.files + (move.kept.files === 1 ? ' file staying in place · ' : ' files staying in place · ') + byteLabel(move.kept.logical_bytes));
                lines.push('Kept entries include ' + move.kept.examples.join(', '));
            }
            if (move.directories) lines.push('All selected descendants across the plan keep their original paths. Directory metadata stays in place.');
        } else lines.push('Move ' + args.move.node_ids.length + ' selections to ' + target);
    }
    if (args.lock) {
        lines.push((args.lock.locked ? 'Lock ' : 'Unlock ') + args.lock.packages.join(', '));
        lines.push(args.lock.locked ? 'Keep the files and encoding together in later revisions. Whole-plan compression skips locked groups.' : 'These groups can be edited again. Their files and encoding stay the same.');
        if (review.lock) lines.push(review.lock.total + ' locked in the new revision');
    }
    if (args.split) {
        const split = review.split;
        lines.push('Split ' + args.split.package_id + ' after file ' + args.split.after);
        if (split) lines.push(split.files[0] + (split.files[0] === 1 ? ' file ending with ' : ' files ending with ') + split.last_kept + ' · ' + split.files[1] + ' starting with ' + split.first_moved,
            'Both keep ' + encodingLabel(split.codec, split.level) + ' and their original paths.');
    }
    if (args.merge) {
        const group = review.merge;
        lines.push('Merge ' + args.merge.join(', '));
        if (group) lines.push(group.files + ' files · ' + byteLabel(group.logical_bytes) + ' → ' + group.target + ' · ' + encodingLabel(group.codec, group.level),
            group.over_maximum ? 'The data alone exceed the hard maximum. This group will be blocked.' : 'The saved plan checks the hard maximum with archive overhead.');
    }
    if (args.compression) {
        const choice = args.compression;
        const count = choice.packages === 'all' ? 'All unlocked payload packages' : choice.packages.length + ' selected packages';
        lines.push(count + ' · ' + (choice.codec || 'Keep each method') + (choice.keep_level ? ' · retain compatible levels' : ' · level ' + choice.level));
    }
    if (args.codec_changes) {
        for (const [id, options] of Object.entries(args.codec_changes)) lines.push(id + ' · ' + (options.level ? options.codec + ' level ' + options.level : encodingLabel(options.codec, 0)));
    }
    if (review.encoding) {
        const r = review.encoding;
        if (r.locked_skipped) lines.push('Skipped ' + r.locked_skipped + (r.locked_skipped === 1 ? ' locked group' : ' locked groups'));
        lines.push((r.packages === 1 ? (r.changed ? 'Encoding changes' : 'Encoding stays the same') : r.changed + ' of ' + r.packages + ' recipes change') + ' across ' + r.files + (r.files === 1 ? ' file' : ' files'));
        for (const row of r.recipes) lines.push(row.packages + ' × ' + encodingLabel(row.codec, row.level));
    }
    return lines.join(' • ');
}

function depthSlider(control, title, zero, changed) {
    const box = el('div', undefined, 'depth-choice'), slider = el('input'), hint = el('small', undefined, 'muted');
    slider.type = 'range'; slider.min = '0'; slider.step = '1'; slider.setAttribute('aria-label', title);
    function refresh() {
        const n = Number(control.input.value);
        if (!Number.isInteger(n) || n < 0 || n > Number(control.input.max)) return;
        slider.max = String(Math.max(32, n, Number(slider.max) || 0)); slider.value = String(n);
        const text = n ? 'Depth ' + n : zero;
        slider.setAttribute('aria-valuetext', text); setText(hint, text);
    }
    slider.addEventListener('input', () => { control.input.value = slider.value; refresh(); if (changed) changed(); });
    control.input.addEventListener('input', () => { refresh(); if (changed) changed(); });
    box.append(control.label, slider, hint); refresh();
    return box;
}

function planControls(suggestion = null, held = null, inMemory = false, repeat = false) {
    const policyDefaults = {};
    for (const key of Object.keys(S.status.operational_settings.values)) if (key.startsWith('defaults.plan.')) policyDefaults[key.slice('defaults.plan.'.length)] = defaultOption(key);
    if (held) Object.assign(policyDefaults, {group_depth: 0}, held.plan.policy);
    const label = field('Plan name', held ? held.plan.label : 'Archive plan');
    function sizeInput(label, key, hint = '') {
        const value = policyDefaults[key];
        const digits = value === null ? '' : String(value).padStart(10, '0');
        const gb = digits ? (digits.slice(0, -9) + '.' + digits.slice(-9)).replace(/\.?0+$/, '') : '';
        const control = field(label, gb, 'text', hint);
        control.input.inputMode = 'decimal';
        if (value === null) control.input.placeholder = 'Automatic';
        return control;
    }
    const min = sizeInput('Minimum goal · GB', 'minimum'), target = sizeInput('Target · GB', 'target'), max = sizeInput('Maximum · GB', 'maximum');
    const encoding = encodingControls(policyDefaults.codec, policyDefaults.level, 'plan');
    const headers = select('TAR file headers', [['pax', 'PAX · full timestamps'], ['ustar', 'USTAR · strict names and sizes'], ['gnu', 'GNU TAR · long names']], held && held.plan.policy.tar_format || 'pax');
    const headerHelp = el('p', 'Applies to all TAR file groups in this plan. ZIP and 7z use their own headers. Directory metadata stays PAX. GNU and USTAR require ordinary files and store whole seconds. Use RESTORE.py to recover the full timestamps.', 'muted');
    const suggested = Number.isInteger(suggestion) && suggestion > 0;
    const group = field('Prefer grouping at depth', suggested ? suggestion : policyDefaults.group_depth || 0, 'number');
    const depthLimit = S.status.max_folder_depth;
    group.input.min = '0'; group.input.max = String(depthLimit); group.input.step = '1';
    const depth = field('Outer directory depth', policyDefaults.outer_depth, 'number'), whole = sizeInput('Keep whole subtree below · GB', 'keep_whole'), merge = sizeInput('Merge small packages below · GB', 'merge_below', 'Zero uses the flexible minimum. To combine 10 GB groups, choose a value above 10. This can join separate folders.');
    const fraction = field('Automatic text share · %', policyDefaults.text_fraction * 100, 'number'), textMin = sizeInput('Automatic text minimum · GB', 'text_minimum');
    depth.input.min = '0'; depth.input.max = String(depthLimit); depth.input.step = '1'; fraction.input.min = '0'; fraction.input.max = '100';
    const automatic = () => [min, target, max].some(item => !String(item.input.value).trim());
    const priorSlack = held && held.plan.policy.target_slack;
    const slack = field('Flexibility · %', !held && automatic() ? S.status.default_flexibility : held && priorSlack !== undefined ? priorSlack : '', 'number');
    slack.input.min = '0'; slack.input.max = '100'; slack.input.step = '1'; slack.input.placeholder = 'Whole folders';
    let keepPrior = !!held;
    function lowerSlack() {
        return keepPrior && Number(slack.input.value) === priorSlack ? held.plan.policy.minimum_slack || 0 : Number(slack.input.value);
    }
    const mix = checkbox('Cache the file mix for repeat forecasts', true);
    const match = checkbox('Match outer folders to grouping depth', suggested);
    function matchDepth() {
        depth.input.disabled = match.input.checked;
        if (match.input.checked) depth.input.value = group.input.value;
    }
    match.input.addEventListener('change', matchDepth); matchDepth();
    const groupBox = depthSlider(group, 'Grouping depth slider', 'Automatic grouping', matchDepth);
    const fit = el('p', undefined, 'muted');
    fit.setAttribute('role', 'status');
    function describeFit() {
        const value = String(slack.input.value).trim(), percent = Number(value);
        if (automatic()) {
            setText(fit, 'Blank sizes use the selected inventories. File count and archive overhead determine the target. Review the resolved sizes before saving. Set a maximum to constrain each package for your destination.');
            return;
        }
        let goal, wanted, hard, mergeBytes, wholeBytes;
        try {
            [goal, wanted, hard, mergeBytes, wholeBytes] = [min, target, max, merge, whole].map(item => mediaBytes(String(item.input.value)));
        } catch (error) { setText(fit, error.message); return; }
        if (!Number.isInteger(percent) || percent < 0 || percent > 100 || moreBytes(goal, wanted) || moreBytes(wanted, hard) || moreBytes(16384, hard)) {
            setText(fit, 'Check minimum ≤ target ≤ maximum and flexibility from 0 to 100%.');
            return;
        }
        if (![goal, wanted, hard, mergeBytes, wholeBytes].every(Number.isSafeInteger)) {
            setText(fit, 'Target ' + byteLabel(wanted) + ' · Maximum ' + byteLabel(hard) + '. Review the exact grouping thresholds before saving.');
            return;
        }
        // Scale the quotient and remainder separately to keep byte precision.
        const share = (bytes, rate) => Math.floor(bytes / 100) * rate + Math.floor(bytes % 100 * rate / 100);
        const threshold = mergeBytes || goal - share(goal, lowerSlack());
        const limit = value === '' ? hard : Math.min(hard, wanted + share(wanted, percent));
        const intact = typeof wholeBytes === 'string' ? limit : Math.min(limit, wholeBytes || limit);
        setText(fit, (threshold ? 'Try to merge below ' + byteLabel(threshold) + ' of data. ' : 'Automatic merging is off. ') +
            'Keep folders together up to ' + byteLabel(intact) + '. Larger folders can split. Hard maximum ' + byteLabel(hard) + ' including overhead.');
    }
    for (const item of [min, slack, max, target, whole, merge]) item.input.addEventListener('input', () => {
        if (item === slack) keepPrior = false;
        describeFit();
    });
    describeFit();
    const identity = el('div', undefined, 'plan-identity'); identity.append(label.label);
    const row = el('div', undefined, 'plan-limits'); row.append(min.label, target.label, max.label, slack.label);
    const advanced = el('details'); advanced.append(el('summary', 'Advanced grouping and compression'), headers.label, headerHelp, match.label, depth.label, whole.label, merge.label, fraction.label, textMin.label, el('p', 'Grouping starts at the chosen folder level. Zero selects automatically. Small groups can merge and large groups can split. Outer depth controls the folders shown outside archives. Both preserve the full source tree. Flexibility allows smaller payloads and larger groups around the minimum and target. Leave it blank to favour whole folders up to the hard maximum. A manual merge threshold takes priority.', 'muted'));
    const heuristic = el('p', undefined, 'muted');
    function describeHeuristic() {
        try {
            const amount = mediaBytes(String(textMin.input.value));
            setText(heuristic, 'Automatic compression uses filename extensions. Zstandard requires at least ' + size(amount) + ' of text-class files and a ' + Number(fraction.input.value) + '% text share. Other groups use plain TAR. Measure a sample to check the estimate.');
        } catch (error) { setText(heuristic, error.message); }
    }
    fraction.input.addEventListener('input', describeHeuristic); textMin.input.addEventListener('input', describeHeuristic); describeHeuristic();
    function bytes(control, name) {
        try { return mediaBytes(String(control.input.value)); }
        catch (error) { throw new Error(name + ' requires decimal GB to the nearest byte.'); }
    }
    if (inMemory) mix.input.checked = held ? held.plan.policy.cache_mix !== false : false;
    function selectedPolicy() {
        const extra = {minimum_slack: lowerSlack()};
        if (slack.input.validity && slack.input.validity.badInput) throw new Error('Enter a whole flexibility percentage or leave it blank.');
        if (String(slack.input.value).trim()) {
            extra.target_slack = Number(slack.input.value);
            if (!Number.isInteger(extra.target_slack) || extra.target_slack < 0 || extra.target_slack > 100) throw new Error('Flexibility must be a whole percentage from 0 to 100.');
        }
        if (held) {
            extra.cache_mix = mix.input.checked;
            if (!String(slack.input.value).trim()) extra.target_slack = null;
        } else if (!mix.input.checked) extra.cache_mix = false;
        const policy = Object.assign({}, policyDefaults, extra, encoding.read(), { tar_format: headers.input.value, outer_depth: Number(depth.input.value), group_depth: Number(group.input.value), keep_whole: bytes(whole, 'Whole-subtree threshold'), merge_below: bytes(merge, 'Merge threshold'), text_fraction: Number(fraction.input.value) / 100, text_minimum: bytes(textMin, 'Automatic text minimum') });
        for (const [key, item] of [['minimum', min], ['target', target], ['maximum', max]]) {
            if ((!held || repeat) && !String(item.input.value).trim() && !(item.input.validity && item.input.validity.badInput)) delete policy[key];
            else {
                policy[key] = bytes(item, key);
            }
        }
        return policy;
    }
    advanced.append(heuristic, mix.label, el('small', 'Off saves space. Forecasts can rebuild type totals from the saved names without opening source files.', 'muted'));
    function read() {
        const policy = selectedPolicy();
        if (!String(group.input.value).trim() || !Number.isInteger(policy.group_depth) || policy.group_depth < 0 || policy.group_depth > depthLimit) throw new Error('Grouping depth must be a whole number from 0 to ' + depthLimit + '.');
        if (!String(depth.input.value).trim() || !Number.isInteger(policy.outer_depth) || policy.outer_depth < 0 || policy.outer_depth > depthLimit) throw new Error('Outer directory depth must be a whole number from 0 to ' + depthLimit + '.');
        if (!String(fraction.input.value).trim() || !Number.isFinite(policy.text_fraction) || policy.text_fraction < 0 || policy.text_fraction > 1) throw new Error('Automatic text share must be from 0 to 100 percent.');
        if (moreBytes(policy.minimum, policy.target) || moreBytes(policy.minimum, policy.maximum) || moreBytes(policy.target, policy.maximum) || moreBytes(16384, policy.maximum) || moreBytes(policy.maximum, '9223372036854775807')) throw new Error('Require minimum ≤ target ≤ maximum. Use 16384 to 9223372036854775807 bytes for maximum.');
        return {label: label.input.value, policy};
    }
    const limits = el('details', undefined, 'group-options');
    limits.open = !!held || suggested;
    limits.append(el('summary', 'Size limits and folder grouping'), row, fit, groupBox);
    const fields = [identity, encoding.panel, limits, advanced];
    return {fields, read};
}

function newPlan(suggestion = null, held = null, repeat = null) {
    const workspace = workspaceVersion, eligible = held ? [] : repeat ? repeat.sources : eligibleScans();
    if (!held && !eligible.length) { view('sources'); notice('Scan a source or load an eligible recorded observation before creating a plan.'); return; }
    const chosen = el('div', undefined, 'object-checks plan-sources'), checks = [];
    const totals = el('div', undefined, 'source-totals');
    totals.setAttribute('role', 'status');
    function updateTotals() {
        const picked = checks.filter(([, control]) => control.input.checked);
        const sizes = picked.map(([scan]) => scan.counts && scan.counts.eligible_bytes);
        const bytes = sizes.length && sizes.every(byteAmount) ? ' · ' + size(sizes.reduce(addBytes, 0)) : '';
        totals.textContent = picked.length + ' of ' + checks.length + ' scans selected' + bytes;
    }
    for (const scan of eligible) {
        const control = checkbox('', !!repeat || scan.id === S.scan || (!scanAttempt && !S.scan && eligible.length === 1));
        const identity = el('span');
        identity.append(el('strong', scan.label), el('span', scan.root || 'Recorded root unavailable', 'path'));
        const record = el('small', repeat ? scan.snapshot_id : [size(scan.counts.eligible_bytes), localDate(scan.started || ''), scan.id].filter(Boolean).join(' · '));
        identity.append(record);
        control.label.append(identity);
        control.input.addEventListener('change', updateTotals);
        checks.push([scan, control]); chosen.append(control.label);
    }
    updateTotals();
    let latest;
    if (!repeat && checks.length > 1) {
        latest = button('Use the latest listed scan of each source', () => {
            const used = new Set();
            // An older explicitly loaded scan may precede the first page.
            const newest = checks.slice().sort((a, b) => Date.parse(b[0].started) - Date.parse(a[0].started));
            for (const [scan, control] of newest) {
                const key = scan.source_id || scan.id;
                control.input.checked = !used.has(key);
                used.add(key);
            }
            updateTotals(); taskInputsChanged();
        });
    }
    const settings = planControls(suggestion, held || repeat, !!held, !!repeat);
    const selection = el('details');
    selection.open = eligible.length > 1 || !checks.some(item => item[1].input.checked);
    if (!held) selection.append(el('summary', eligible.length > 1 ? 'Choose recorded sources' : 'Source · ' + (eligible[0].label || eligible[0].root)), chosen);
    if (checks.length > 1) selection.append(totals);
    if (latest) selection.append(latest);
    if (repeat) selection.insertBefore(el('p', 'This creates a separate plan from the original scans. Existing plans stay unchanged. New grouping replaces manual moves, locks and compression overrides in the new plan.', 'review-note'), chosen);
    const recorded = held ? el('p', 'Reuse ' + held.scan.counts.eligible_files.toLocaleString() + ' files offline. Changes stay in memory until you save.', 'muted') : selection;
    function inputs() {
        const source = held ? {project: held.project} : {snapshots: checks.filter(item => item[1].input.checked).map(item => repeat ? item[0].snapshot_id : item[0].id)};
        return Object.assign(source, settings.read());
    }
    taskPage(held ? 'Adjust grouping' : repeat ? 'Adjust your plan' : 'Plan your archives', [recorded, ...settings.fields], held ? 'Update plan' : 'Create plan', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed. Reopen this plan in the current workspace.');
        const args = inputs(), {policy, snapshots} = args;
        if (held) return startTrial(args);
        if (!snapshots.length) throw new Error('Select at least one completed scan.');
        await reviewRecord('plan', args, 'Save a new plan from ' + snapshots.length + ' recorded source(s). No archives will be built. ' + (policy.maximum === undefined ? 'Automatic sizing. ' : 'Maximum per archive is ' + size(policy.maximum) + '. ') + encodingLabel(policy.codec, policy.level) + '. TAR file headers · ' + policy.tar_format.toUpperCase());
    });
    setDialogOperation(held ? 'ram_plan' : 'plan', inputs);
}

$('adjust-plan').onclick = safe(async () => {
    const workspace = workspaceVersion, id = S.plan, opened = dialogVersion;
    if (!id || temporaryPlan(id)) return;
    const record = await read('packages', { plan_id: id, limit: 1 });
    if (workspace !== workspaceVersion || S.plan !== id || opened !== dialogVersion || S.view !== 'plan') return;
    if (!record.plan || record.plan.id !== id || !Array.isArray(record.sources) || !record.sources.length ||
        record.sources.some(row => !row.snapshot_id)) throw new Error('Reload the plan to check its recorded sources.');
    newPlan(null, null, {plan: record.plan, sources: record.sources});
});
$('new-plan').onclick = () => newPlan();
$('use-plan').onclick = () => newPlan();
function renderPlanSelector() {
    const sel = clear($('plan-select'));
    $('plan-selection-label').textContent = temporaryPlan(S.plan) ? 'Current plan' : 'Saved plan';
    sel.append(new Option('Select a saved plan', ''));
    if (temporaryPlan(S.plan)) sel.append(new Option('In memory · ' + (S.planRecord ? S.planRecord.label : 'Temporary plan'), S.plan));
    const visible = withSelection(S.plans, S.plan, temporaryPlan(S.plan) ? null : S.planRecord);
    for (const p of visible) sel.append(new Option(planLabel(p), p.id));
    sel.value = S.plan || ''; const archiveSelector = clear($('archive-plan-select'));
    archiveSelector.append(new Option('Select a saved plan', ''));
    for (const p of visible) archiveSelector.append(new Option(planLabel(p), p.id)); archiveSelector.value = temporaryPlan(S.plan) ? '' : S.plan || '';
    workflowGuidance();
}
$('plan-select').onchange = safe(async () => { selectPlan($('plan-select').value); await packages(); prefs(); });
$('scan-load-more').onclick = safe(async () => { await loadList('scans', true); renderScans(); });
$('plan-load-more').onclick = safe(async () => { await loadList('plans', true); renderPlanSelector(); });
async function compareRevision(plan) {
    const results = el('div'), status = el('p', '', 'muted'), navigation = el('div', undefined, 'pager');
    status.setAttribute('role', 'status');
    const request = { plan_id: plan.parent_plan, target_plan_id: plan.id, limit: PAGE_SIZE };
    taskPage('Changes from previous revision', [
        el('p', plan.parent_plan + ' → ' + plan.id, 'path'),
        el('p', 'Compares saved membership and encoding. Source disks stay offline.', 'muted'),
        status, navigation, results,
        button('Revert to previous revision…', () => reviewAndRun('revert', { plan_id: plan.id, target_plan_id: plan.parent_plan }, null, () => S.plan === plan.id))
    ]);
    const opened = dialogVersion;
    function profile(row, side) {
        const archive = row[side + '_package'], codec = row[side + '_codec'];
        if (!archive) return '—';
        return archive + ' · ' + (codec === 'none' ? 'Uncompressed' : codec + ' ' + row[side + '_level']);
    }
    async function page(cursor, exact) {
        const ticket = beginRead('revision-comparison');
        const current = () => currentRead('revision-comparison', ticket) && opened === dialogVersion && S.plan === plan.id;
        const args = Object.assign({}, request, { exact_total: exact });
        if (cursor) args.cursor = cursor;
        setDialogOperation('plan_diff', () => args);
        status.textContent = exact ? 'Counting all changes…' : 'Checking saved entries…';
        clear(navigation); clear(results);
        let response;
        try { response = await read('plan_diff', args); }
        catch (error) {
            if (!current()) return;
            status.textContent = error.message;
            navigation.append(button('Start again', () => page(null, false)));
            return;
        }
        if (!current()) return;
        const rows = response.rows, next = response.next_cursor;
        for (const change of response.lock_changes || []) results.append(el('p', (change.locked ? 'Locked ' : 'Unlocked ') + change.examples.join(', ') + (change.total > change.examples.length ? ' · ' + change.total + ' total' : ''), 'review-note'));
        const labels = { MOVED: 'Moved', ADDED: 'Added', REMOVED: 'Removed', ENCODING_CHANGED: 'Encoding' };
        if (rows.length) {
            status.textContent = 'Changes ' + (response.offset + 1) + '–' + (response.offset + rows.length)
                + (response.total === null ? '' : ' of ' + response.total.toLocaleString());
            results.append(reportTable(['Original path', 'Change', 'Before', 'After', 'Size'], rows.map(row =>
                [row.path, labels[row.change] || row.change, profile(row, 'before'), profile(row, 'after'), size(row.size)])));
        } else {
            status.textContent = next ? 'No changes in this range. More entries remain to check.'
                : response.offset ? 'All changes shown.' : 'No membership or encoding changes.';
        }
        if (next) navigation.append(button(rows.length ? 'Next changes' : 'Continue checking', () => page(next, false)));
        if (cursor) navigation.append(button('First page', () => page(null, false)));
        if (response.total === null) navigation.append(button('Count all changes', () => page(cursor, true)));
        if (cursor || exact) {
            status.tabIndex = -1;
            status.focus();
        }
    }
    return page(null, false);
}
async function packages() {
    if (!S.plan) return;
    const ticket = beginRead('packages'), planId = S.plan, offset = S.packageOffset;
    const r = await read('packages', { plan_id: planId, offset });
    if (S.plan !== planId || S.packageOffset !== offset || !currentRead('packages', ticket)) return;
    const temporary = temporaryPlan(planId);
    S.packages = r.packages;
    S.planRecord = r.plan;
    renderPlanSelector();
    const revision = clear($('plan-revision-note'));
    const origin = temporary ? 'In memory' : 'Saved ' + localDate(r.plan.created);
    const ancestry = r.plan.parent_plan ? 'Revision of ' + r.plan.parent_plan + '.' : 'Original plan.';
    revision.append(el('span', origin + '. ' + ancestry + ' TAR file headers · ' +
        (r.plan.policy && r.plan.policy.tar_format || 'pax').toUpperCase() +
        '. Directory metadata · PAX. Membership was checked when this revision was created.'));
    if (r.plan.parent_plan) {
        const current = Object.assign({}, r.plan, {id: planId});
        revision.append(button('Compare changes', () => compareRevision(current), 'link'));
        if (!temporary) revision.append(button('Open previous revision', async () => {
            selectPlan(r.plan.parent_plan); await packages(); prefs();
        }, 'link'));
    }
    const summary = clear($('plan-summary'));
    for (const text of [r.plan.state, r.plan.counts.files.toLocaleString() + ' files',
        byteLabel(r.plan.counts.logical_bytes), r.total + ' packages', r.plan.counts.excluded_observations + ' excluded'])
        summary.append(el('span', text));
    summary.append(resourcePanel('Size, time and tape estimates', () => temporary ?
        {project: ramStatus.project || planId.slice(4)} : {plan_id: planId}));
    const headings = Array.from($('package-head').children, cell => cell.textContent);
    const sourceNames = new Map((r.sources || []).map(src => [src.snapshot_id, src.label || src.namespace]));
    const rows = clear($('package-rows')); for (const p of r.packages) {
    const tr = el('tr');
    tr.dataset.select = p.id;
    if (S.package === p.id)
        tr.classList.add('selected');
    const box = el('input');
    box.type = 'checkbox';
    box.setAttribute('aria-label', `Select ${p.id}`);
    box.checked = S.selected.has(p.id); box.disabled = p.kind !== 'data';
    box.onclick = e => e.stopPropagation();
    box.onchange = () => { if (box.checked)
        S.selected.add(p.id);
    else
        S.selected.delete(p.id); planActions(); };
    const selectCell = el('td');
    selectCell.append(box);
    const name = el('td');
    const title = p.anchor || (p.kind === 'directories' ? 'Directory metadata' : p.reason === 'SMALL_GROUPS_COMBINED' ? 'Grouped files and folders' : 'Root files');
    name.append(el('strong', title), el('small', [sourceNames.get(p.snapshot_id), p.id].filter(Boolean).join(' · ')));
    if (p.locked) name.append(badge('Locked'));
    name.title = reasonText(p.reason);
    if (r.layout && r.layout[p.id]) {
        const preview = el('details');
        preview.append(el('summary', 'Staging path'), el('code', r.layout[p.id]));
        preview.onclick = e => e.stopPropagation();
        name.append(preview);
    }
    if (p.kind === 'data' && r.plan.policy && r.plan.policy.maximum > 0 && byteAmount(p.estimated_bytes)) {
        const gauge = el('progress');
        gauge.className = 'budget-meter'; gauge.max = Number(r.plan.policy.maximum);
        gauge.value = Math.min(gauge.max, p.estimated_bytes);
        gauge.title = byteLabel(p.estimated_bytes) + ' of ' + byteLabel(r.plan.policy.maximum) + ' grouping limit';
        gauge.setAttribute('aria-label', title + ' · ' + gauge.title);
        name.append(gauge);
        const advice = p.size_advice;
        if (advice && advice.over_limit_bytes) {
            name.append(el('small', 'Over hard maximum by ' + byteLabel(advice.over_limit_bytes) +
                (advice.single_file ? '. One file cannot split. Review a maximum of at least ' + byteLabel(p.estimated_bytes) + ' and check the medium.' : '. Split this group or review a larger maximum.')));
        } else if (advice && advice.above_preference) {
            name.append(el('small', 'Above the preferred size, within the hard maximum.'));
        }
    }
    tr.append(selectCell, name, el('td', p.file_count.toLocaleString()), el('td', byteLabel(p.logical_bytes)), el('td', encodingLabel(p.codec, p.level)));
    const status = el('td');
    status.append(badge(p.status));
    tr.append(status);
    headings.forEach((title, index) => tr.children[index].setAttribute('data-label', title));
    const inspect = button(p.kind === 'directories' ? 'View folders' : 'View files', () => {
        if (!S.packages.includes(p)) return;
        const loading = S.package === p.id ? null : inspectArchive(p);
        $('package-name').focus();
        $('inspector').scrollIntoView({ block: 'start' });
        return loading;
    }, 'plan-jump');
    inspect.setAttribute('aria-label', inspect.textContent + ' in ' + title + ' · ' + p.id);
    inspect.onclick = event => event.stopPropagation();
    name.append(inspect);
    tr.onclick = safe(() => inspectArchive(p));
    tr.tabIndex = 0;
    tr.onkeydown = e => { if (e.target === tr && (e.key === 'Enter' || e.key === ' ')) {
        e.preventDefault();
        tr.click();
    } };
    rows.append(tr);
}
    storageMap('plan-space', 'Grouping size on this page', r.packages.map((p, i) => ({
        key: p.id, row: rows.children[i], bytes: p.estimated_bytes,
        label: p.id + ' · ' + (p.anchor || (p.kind === 'directories' ? 'Directory records' : 'Root and grouped files'))
    })), pageScope(offset, r.packages.length, r.total), item => {
        item.row.click(); highlightStorageRow(rows, item.row);
    });
    pager($('package-pages'), r.total, S.packageOffset, 100, async n => { S.packageOffset = n; await packages(); });
    if (S.package && (!S.packageRecord || S.packagePlan !== S.plan)) await members();
    else await previewArchive();
    planActions();
}
$('return-to-groups').onclick = () => {
    const rows = $('package-rows');
    const active = Array.from(rows.children).find(row => row.dataset.select === S.package);
    const target = active || rows.children[0] || $('plan-select');
    target.focus();
    target.scrollIntoView({block:'center'});
};
// Inspect just one page of the saved inventory. Never tick a group or member
// on the user's behalf, replace an explicit choice, or open a source disk.
async function previewArchive() {
    if (S.view !== 'plan' || !S.plan || S.package || !S.packages.length) return;
    await inspectArchive(S.packages.find(p => p.kind === 'data') || S.packages[0]);
}
async function inspectArchive(record) {
    if (!S.plan || !S.packages.includes(record)) return;
    clearPackage();
    S.package = record.id;
    S.packageRecord = record;
    S.packagePlan = S.plan;
    $('package-name').textContent = record.id;
    $('package-reason').textContent = 'Loading saved paths…';
    document.querySelectorAll('#package-rows tr').forEach(row =>
        row.classList.toggle('selected', row.dataset.select === record.id));
    planActions();
    await members();
}
async function members() {
    if (!S.package) return;
    const ticket = beginRead('members'), planId = S.plan, packageId = S.package, offset = S.memberOffset;
    const current = () => S.plan === planId && S.package === packageId && S.memberOffset === offset && currentRead('members', ticket);
    let r, p;
    try {
        [r, p] = await Promise.all([read('members', { plan_id: planId, package_id: packageId, offset }), packageDetail()]);
    } catch (error) {
        if (current()) {
            clear($('member-rows')); clear($('member-pages'));
            $('package-reason').textContent = 'Could not load paths. Select the archive to retry. ' + error.message;
        }
        return;
    }
    if (!current()) return;
    const directories = p.kind === 'directories';
    $('package-name').textContent = (p.anchor || (directories ? 'Directory metadata' : 'Grouped files')) + ' · ' + packageId + (p.locked ? ' · Locked' : '');
    $('package-reason').textContent = directories ?
        'Choose Edit groups to move all files under a folder, including files assigned to other archives. Empty folders stay here.' :
        reasonText(p.reason) + ' · Grouping size ' + size(p.estimated_bytes) + '.';
    if (p.locked) $('package-reason').textContent += ' Choose Edit groups to unlock files and encoding.';
    $('move-members').textContent = directories ? 'Move selected folders…' : 'Move selected files…';
    const rows = clear($('member-rows')), shown = new Set();
    for (const m of r.rows) {
        const tr = el('tr'), cell = el('td'), box = el('input'), path = el('td', m.path || '/', 'path');
        const folder = m.kind === 'directory';
        box.type = 'checkbox';
        box.disabled = folder ? !m.total_files : m.kind !== 'file' || !!p.locked;
        box.checked = S.members.has(m.id);
        box.setAttribute('aria-label', 'Select ' + (m.path || 'entire source'));
        box.onchange = () => {
            if (box.checked) S.members.add(m.id);
            else S.members.delete(m.id);
            planActions();
        };
        cell.append(box);
        if (folder) path.append(el('small', m.total_files + ' files'));
        if (!p.locked && !folder && m.parent && m.path.includes('/') && !shown.has(m.parent)) {
            shown.add(m.parent);
            const parent = m.path.slice(0, m.path.lastIndexOf('/'));
            const move = button('Move folder…', () => moveMembers([m.parent], parent), 'link move-folder');
            move.setAttribute('aria-label', 'Move folder ' + parent + ' across the plan');
            path.append(move);
        }
        tr.append(cell, path, el('td', byteLabel(folder ? m.total_bytes : m.size)));
        rows.append(tr);
    }
    pager($('member-pages'), r.total, S.memberOffset, 100, async n => { S.memberOffset = n; await members(); });
    planActions();
}
$('edit-codec').onclick = safe(() => openEncoding());
async function openEncoding(suggestion, trials) {
    if (!S.package) throw new Error('Select a package.');
    const planId = S.plan, packageId = S.package, workspace = workspaceVersion;
    const p = await packageDetail();
    const current = () => workspace === workspaceVersion && S.plan === planId && S.package === packageId;
    if (!current() || p.id !== packageId) return;
    if (p.kind !== 'data') throw new Error('Directory metadata stays uncompressed.');
    if (p.locked) throw new Error('Unlock this group before changing its encoding.');
    if (suggestion) closeContextPanel('sample-panel');
    const recipe = suggestion || p;
    const encoding = encodingControls(recipe.codec, recipe.level, 'one', trials);
    const args = () => ({ plan_id: planId, codec_changes: { [packageId]: encoding.read() } });
    contextTask('encoding-editor', 'Encoding · ' + packageId, [
        el('p', 'Current archive budget · ' + size(p.estimated_bytes), 'review-note'),
        encoding.panel, el('p', 'Save a new revision using the same original paths and membership.', 'muted')
    ], temporaryPlan(planId) ? 'Review revision' : 'Save revision', 'revise', args, null, $('edit-codec'), current);
}
$('bulk-codec').onclick = safe(() => {
    const planId = S.plan, workspace = workspaceVersion, selected = [...S.selected];
    if (!planId) throw new Error('Select a plan.');
    const scopes = [['all', 'All unlocked packages · every page']];
    if (selected.length) scopes.unshift(['selected', 'Selected packages · ' + selected.length]);
    const scope = select('Apply to', scopes, scopes[0][0]);
    const policy = S.planRecord && S.planRecord.policy;
    const initial = policy && policy.codec && policy.codec !== 'auto' ? policy.codec : 'zstd';
    const encoding = encodingControls(initial, policy && policy.codec === initial ? policy.level : S.status.compression_profiles[initial].default, 'bulk');
    const current = () => workspace === workspaceVersion && S.plan === planId && (scope.input.value === 'all' || selected.length === S.selected.size && selected.every(id => S.selected.has(id)));
    const args = () => ({ plan_id: planId, compression: Object.assign({ packages: scope.input.value === 'all' ? 'all' : selected }, encoding.read()) });
    taskPage('Change archive compression', [scope.label, encoding.panel,
        el('p', 'Choose Edit groups to tick packages across pages. A plan-wide edit skips locked groups and directory metadata.', 'muted')
    ], 'Review revision', async () => {
        if (!current()) throw new Error('The selection changed. Reopen compression.');
        await reviewAndRun('revise', args(), null, current);
    });
    setDialogOperation('revise', args);
});
$('lock-package').onclick = safe(async () => {
    const plan = S.plan, record = S.packageRecord, workspace = workspaceVersion;
    const current = () => workspace === workspaceVersion && plan === S.plan && plan === S.packagePlan && record && record.id === S.package;
    if (!current() || record.kind !== 'data') throw new Error('Select a payload package.');
    await reviewAndRun('revise', { plan_id: plan, lock: { packages: [record.id], locked: !record.locked } }, null, current);
});
$('split-package').onclick = safe(() => {
    const plan = S.plan, record = S.packageRecord, workspace = workspaceVersion;
    const current = () => workspace === workspaceVersion && plan === S.plan && plan === S.packagePlan && record && record.id === S.package;
    if (!current() || record.kind !== 'data' || record.locked || record.file_count < 2) throw new Error('Choose an unlocked group with at least two files.');
    const total = record.file_count;
    const point = field('Files in first group', String(Math.ceil(total / 2)), 'number', 'Use the order in the saved file list, including all pages.');
    point.input.step = '1'; point.input.min = '1'; point.input.max = String(total - 1);
    const summary = el('p', '', 'review-note');
    summary.setAttribute('role', 'status');
    function counts() {
        const n = Number(point.input.value);
        const valid = Number.isSafeInteger(n) && n >= 1 && n < total;
        summary.textContent = valid ? n + ' in first group · ' + (total - n) + ' in second · both keep ' + encodingLabel(record.codec, record.level)
            : 'Choose a whole number from 1 to ' + (total - 1) + '.';
        return valid ? n : null;
    }
    point.input.addEventListener('input', counts); counts();
    const args = () => {
        const after = counts();
        if (!after) throw new Error(summary.textContent);
        return { plan_id: plan, split: { package_id: record.id, after } };
    };
    contextTask('encoding-editor', 'Split ' + record.id, [point.label, summary], 'Review split', 'revise', args, null, $('split-package'), current);
});
$('merge-packages').onclick = safe(async () => {
    const plan = S.plan, workspace = workspaceVersion, merge = [...S.selected];
    if (merge.length < 2) throw new Error('Select at least two payload packages from the same scan with the same encoding.');
    const current = () => workspace === workspaceVersion && S.plan === plan && merge.length === S.selected.size && merge.every(id => S.selected.has(id));
    await reviewAndRun('revise', { plan_id: plan, merge }, null, current);
});
$('move-members').onclick = safe(() => moveMembers([...S.members]));
function moveExceptions(plan, snapshot, roots, current) {
    const panel = el('div', undefined, 'move-exceptions');
    const kept = new Set(), covered = new Map();
    const status = el('p', '', 'muted'), browser = el('div');
    const summary = el('p', '', 'review-note'), reset = button('Clear exceptions', resetAll);
    let ticket = 0, shown = null;
    status.setAttribute('role', 'status'); summary.setAttribute('role', 'status');
    function changed() {
        reset.hidden = summary.hidden = kept.size === 0;
        summary.textContent = kept.size + (kept.size === 1 ? ' entry' : ' entries') + ' will stay in place. Review the file count and size before confirming.';
    }
    function resetAll() {
        kept.clear(); covered.clear(); changed();
        if (shown) render(shown);
    }
    async function load(location, offset = 0) {
        const request = ++ticket;
        const node = location.previous ? location.node : roots[location.root];
        const page = await read('browse', { plan_id: plan, snapshot_id: snapshot, node_id: node, offset, limit: PAGE_SIZE });
        if (request !== ticket || !current() || !$('dialog-body').contains(panel)) return;
        shown = { location, page, offset };
        render(shown);
        status.focus();
    }
    function render(view) {
        const { location, page, offset } = view;
        const { previous, root } = location;
        const head = el('div', undefined, 'pager'), list = el('div', undefined, 'exception-list'), pages = el('div', undefined, 'pager');
        status.textContent = 'Keep in place under ' + (page.directory.path || 'the source root');
        if (previous) {
            head.append(button('Up one folder', () => load(previous.location, previous.offset)));
        } else if (roots.length > 1) {
            pager(head, roots.length, root, 1, n => load({ root: n }));
        }
        for (const item of page.rows) {
            if (!item.eligible || (item.kind !== 'file' && item.kind !== 'directory')) continue;
            const folder = item.kind === 'directory';
            const label = folder ? item.name + ' · ' + item.total_files + ' files' : item.name + ' · ' + byteLabel(item.size);
            const row = el('div'), choice = checkbox(label, kept.has(item.id));
            choice.input.setAttribute('aria-label', 'Keep ' + item.path + ' in place');
            row.append(choice.label);
            let open;
            if (folder) {
                open = button('Open ' + item.name, () => load({ root, node: item.id, previous: { location, offset } }), 'link');
                open.disabled = choice.input.checked || !item.total_files;
                choice.input.disabled = !item.total_files || !!covered.get(item.id);
                if (covered.get(item.id)) row.append(el('small', 'Contains exceptions. Clear them before keeping the whole folder.'));
                row.append(open);
            }
            choice.input.onchange = () => {
                const selected = choice.input.checked;
                if (selected) kept.add(item.id);
                else kept.delete(item.id);
                if (open) open.disabled = selected;
                for (let level = location; level.previous; level = level.previous.location) {
                    const count = (covered.get(level.node) || 0) + (selected ? 1 : -1);
                    if (count) covered.set(level.node, count);
                    else covered.delete(level.node);
                }
                changed();
            };
            list.append(row);
        }
        pager(pages, page.total, offset, PAGE_SIZE, n => load(location, n));
        clear(browser).append(head, list, pages);
    }
    status.tabIndex = -1;
    panel.append(button('Choose exceptions…', () => load({ root: 0 })),
        el('p', 'Keep selected files or subfolders in their current packages. Browse the recorded scan without reconnecting the source.', 'muted'),
        status, browser, summary, reset);
    changed();
    return { panel, ids: () => [...kept] };
}

async function moveMembers(nodeIds, parent) {
    if (!nodeIds.length) throw new Error('Select files or folders first.');
    const planId = S.plan, packageId = S.package, workspace = workspaceVersion;
    const current = () => workspace === workspaceVersion && S.plan === planId && S.package === packageId;
    const source = await packageDetail();
    if (!current()) return;
    const folders = parent || source.kind === 'directories';
    const search = field('Find target package by ID or directory');
    const target = select('Target', [['', 'New package · saved plan defaults']], '');
    const pages = el('div', undefined, 'pager'), hint = el('p', 'Searching all compatible packages…', 'muted');
    const remembered = new Map(); let requestNumber = 0;
    async function loadTargets(offset = 0) {
        const current = ++requestNumber;
        const r = await read('packages', { plan_id: planId, kind: 'data', snapshot_id: source.snapshot_id, exclude_package_id: folders ? null : source.id, query: search.input.value.trim(), offset, limit: PAGE_SIZE });
        if (current !== requestNumber || S.plan !== planId || S.package !== packageId) return;
        const chosen = target.input.value;
        for (const p of r.packages) remembered.set(p.id, `${p.id} · ${p.anchor || 'Root files'} · ${encodingLabel(p.codec, p.level)}`);
        clear(target.input); target.input.append(new Option('New package · saved plan defaults', ''));
        if (chosen && !r.packages.some(p => p.id === chosen)) target.input.append(new Option(remembered.get(chosen), chosen));
        for (const p of r.packages) {
            const option = new Option(remembered.get(p.id) + (p.locked ? ' · Locked' : ''), p.id);
            option.disabled = !!p.locked;
            target.input.append(option);
        }
        target.input.value = chosen;
        hint.textContent = `${r.total.toLocaleString()} existing packages match. Search includes packages outside the visible plan page.`;
        pager(pages, r.total, offset, PAGE_SIZE, loadTargets);
    }
    search.input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); safe(() => loadTargets())(); } });
    const exceptions = folders ? moveExceptions(planId, source.snapshot_id, nodeIds, current) : null;
    const args = () => {
        const move = { node_ids: nodeIds, target: target.input.value || null };
        const keep = exceptions && exceptions.ids();
        if (keep && keep.length) move.keep_node_ids = keep;
        return { plan_id: planId, move };
    };
    const note = folders ? 'This includes every eligible file below ' + (parent || 'the selected folders') + ' across all archives in this plan. Empty folders and directory records stay in place.' : nodeIds.length + ' selected files.';
    taskPage(folders ? 'Move folder contents' : 'Move selected files', [el('p', note, 'review-note'), search.label,
        button('Search targets', () => loadTargets()), target.label, hint, pages,
        ...(exceptions ? [exceptions.panel] : []),
        el('p', 'Original paths stay unchanged. Only the new revision will use this assignment.', 'muted')
    ], 'Save revision', async () => {
        if (!current()) throw new Error('Reopen this selection on the current plan.');
        await reviewAndRun('revise', args(), null, current);
    });
    setDialogOperation('revise', args);
    await loadTargets();
}
$('sample-codec').onclick = safe(async () => {
    if (!S.package) throw new Error('Select a payload package.');
    const planId = S.plan, packageId = S.package, workspace = workspaceVersion;
    const current = () => workspace === workspaceVersion && S.plan === planId && S.package === packageId;
    const limit = field('Maximum original read', '', 'number', 'MiB. Leave blank for automatic sizing from available memory.');
    limit.input.placeholder = 'Automatic'; limit.input.min = String(1 / 1024);
    const estimate = el('section', undefined, 'package-estimate');
    estimate.setAttribute('role', 'status');
    const settings = el('details'), summary = el('summary');
    const mode = select('Measurement', [['planned', 'Estimate the planned setting automatically'], ['sample', 'Compare common settings'], ['whole', 'Measure the whole package at the planned setting']], 'planned');
    const help = el('p', '', 'field-help');
    const compare = checkbox('Try another setting on the same bytes');
    function explainMode() {
        const strategy = mode.input.value === 'planned' ? 'Automatic' : mode.input.value === 'whole' ? 'Whole package' : 'Common settings';
        setText(summary, 'Measurement options · ' + strategy + (limit.input.value ? ' · up to ' + limit.input.value + ' MiB' : ' · Read size from available memory') + (compare.input.checked ? ' · Extra setting' : ''));
        if (mode.input.value === 'planned') {
            setText(help, 'Test the planned setting once. Measure the whole package when the read allowance and available memory cover the data, headers and names. Otherwise sample by type and size within both budgets. Review the proposed read before starting.');
            return;
        }
        if (mode.input.value !== 'whole') {
            setText(help, 'Compare settings using one read. Measure all files when data, headers and names fit the read and memory budgets. Otherwise sample by file type and size. Review the proposed read before starting.');
            return;
        }
        const record = S.packageRecord;
        let message = 'Read the entire package once if the data, names and headers fit in memory.';
        if (record && record.id === packageId && S.packagePlan === planId) {
            const least = Math.ceil(Number(record.logical_bytes) / 1048576);
            if (!Number(record.logical_bytes)) message = 'This package contains no file data to measure.';
            else message = 'Read ' + byteLabel(record.logical_bytes) + ' once. ' + (limit.input.value && Number(limit.input.value) * 1048576 < Number(record.logical_bytes) ?
                'Select at least ' + least + ' MiB or choose a sample.' : 'Allow RAM for names, headers, encoding and verification. No archive is saved.');
        }
        setText(help, message);
    }
    help.setAttribute('role', 'status');
    mode.input.addEventListener('change', explainMode);
    // Update the wrapping summary before a pointer press can move focus to the next control.
    limit.input.addEventListener('input', explainMode);
    explainMode();
    compare.input.setAttribute('aria-label', 'Try another setting on the same bytes');
    const extra = encodingControls('gzip', S.status.compression_profiles.gzip.default, 'one');
    extra.panel.hidden = true;
    compare.input.onchange = () => { extra.panel.hidden = !compare.input.checked; explainMode(); };
    const args = () => {
        const request = { plan_id: planId, package_id: packageId };
        if (limit.input.validity && limit.input.validity.badInput) throw new Error('Enter a read size or leave it blank.');
        if (String(limit.input.value).trim()) {
            request.max_bytes = Number(limit.input.value) * 1048576;
            if (!Number.isSafeInteger(request.max_bytes) || request.max_bytes < 1024) throw new Error('Choose a whole-byte allowance of at least 1 KiB.');
        }
        if (mode.input.value === 'whole') request.whole = true;
        if (mode.input.value === 'planned') request.planned = true;
        if (compare.input.checked) request.trial = extra.read();
        return request;
    };
    settings.append(summary, mode.label, limit.label, compare.label, extra.panel, help);
    const panel = contextTask('sample-panel', 'Archive size', [
        estimate, el('p', temporaryPlan(planId) ?
            'Measuring needs the original files. Save a new copy to include the results.' :
            'Review the file count and bytes before measuring. Your plan stays unchanged.', 'field-help'), settings
    ], 'Review sample', 'sample', args, r => {
        estimate.hidden = true;
        settings.open = false;
        const previous = $('plan-summary').querySelector('details');
        if (previous) previous.open = false;
        const out = clear($('sample-results'));
        const warning = recoveryWarning(r);
        if (warning) out.append(el('p', warning, 'review-note'));
        const ranked = r.results.slice().sort((a, b) => a.forecast_encoded_bytes - b.forecast_encoded_bytes || a.encode_seconds - b.encode_seconds);
        const pick = r.recommendation;
        const reviewSetting = v => button('Review ' + encodingLabel(v.codec, v.level), async () => {
            if (!current()) throw new Error('Select the sampled package again.');
            await openEncoding(v, r.results);
        }, 'link');
        function showSignatures() {
            if (Array.isArray(r.content_signatures) && r.content_signatures.length) {
                out.append(el('h3', 'Sampled content signatures'), reportTable(['Path', 'Signature', 'Filename class', 'Prefix read'], r.content_signatures.map(item => [item.path, item.format || item.kind || 'Unknown', item.extension_class || 'unknown', size(item.bytes_inspected)])));
                if (r.content_sniffing) out.append(el('p', typeof r.content_sniffing === 'string' ? r.content_sniffing : JSON.stringify(r.content_sniffing), 'muted'));
                out.append(el('p', 'A recognized prefix does not validate an entire file or establish its future compression ratio. The plan has not changed.', 'muted'));
            }
        }
        if (!r.whole && ranked.length === 1 && ranked[0].planned) {
            const v = ranked[0];
            out.append(el('h3', 'Partial sample · ' + byteLabel(r.sample_bytes) + ' of ' + byteLabel(r.logical_bytes)),
                el('p', encodingLabel(v.codec, v.level) + ' · estimated archive ' + byteLabel(v.forecast_encoded_bytes), 'review-note'),
                el('p', v.recorded_layout ? 'Calculated from the recorded paths and sizes. The build keeps its full space allowance.' :
                    byteLabel(v.no_further_savings_bytes) + ' if unread data does not compress. Framing may vary. The build keeps its full space allowance.', 'muted'));
            if (v.shared_history_adjustment_bytes > 0) out.append(el('p', 'Assumes repetition continues. The straight sample ratio gives ' + byteLabel(v.linear_forecast_bytes) + '.', 'muted'));
            return;
        }
        if (r.whole) {
            out.append(el('h3', 'Whole package · ' + byteLabel(r.logical_bytes) + ' of file data'));
            for (const v of ranked) {
                const row = el('section', undefined, 'whole-result');
                const ratio = 100 * v.forecast_encoded_bytes / r.logical_bytes;
                row.append(el('strong', encodingLabel(v.codec, v.level) + (v.planned ? ' · Planned' : ' · Trial')),
                    el('p', v.forecast_encoded_bytes.toLocaleString() + ' bytes · ' + ratio.toFixed(2) + '% including archive framing.'));
                if (ranked.length > 1 && Number.isFinite(v.encode_seconds) && Number.isFinite(v.decode_seconds)) {
                    row.append(el('p', 'Encode ' + (v.encode_seconds * 1000).toFixed(1) + ' ms · Decode ' + (v.decode_seconds * 1000).toFixed(1) + ' ms', 'muted'));
                }
                if (!v.planned) row.append(reviewSetting(v));
                out.append(row);
            }
            if (pick) out.append(el('p', 'Suggested setting · ' + encodingLabel(pick.codec, pick.level)), el('p', pick.criterion, 'muted'));
            out.append(el('p', 'Checked in memory. The build still uses its full space allowance. No archive was saved.', 'muted'));
            showSignatures();
            return;
        }
        out.append(el('h3', 'Measured sample · ' + byteLabel(r.sample_bytes) + ' of ' + byteLabel(r.logical_bytes)));
        if (pick) out.append(el('p', 'Suggested setting · ' + encodingLabel(pick.codec, pick.level) + ' · ' + byteLabel(pick.forecast_encoded_bytes) + ' projected', 'review-note'), el('p', pick.criterion, 'muted'));
        if (pick && pick.within_two_percent && pick.within_two_percent.length > 1) {
            const choices = pick.within_two_percent.map(v => encodingLabel(v.codec, v.level) +
                (v.forecast_encoded_bytes === pick.minimum_forecast_bytes ? ' (smallest projection)' : ''));
            out.append(el('p', 'Within 2% of the smallest projection · ' + choices.join(', '), 'review-note'));
        }
        out.append(el('p', 'Smallest projected archive first. Review a setting before saving a new revision. Capacity checks keep the full budget.'),
            reportTable(['Method', 'Projected archive', 'If unread bytes do not compress', 'Sample output', 'Sample ratio', 'Encode', 'Decode', 'Revision'], ranked.map(v => [
                encodingLabel(v.codec, v.level) + (v.planned ? ' · planned' : '') + (v.trial ? ' · trial' : ''), byteLabel(v.forecast_encoded_bytes), byteLabel(v.no_further_savings_bytes), byteLabel(v.output_bytes), (100 * v.encoded_input_ratio).toFixed(1) + '%',
                (v.encode_seconds * 1000).toFixed(1) + ' ms', (v.decode_seconds * 1000).toFixed(1) + ' ms',
                v.planned ? 'Current' : reviewSetting(v)
            ])));
        const adjusted = ranked.filter(v => v.shared_history_adjustment_bytes > 0);
        if (adjusted.length) out.append(el('h3', 'Repetition in the sample'),
            el('p', 'The adjusted projection assumes that repetition found in the sample continues. Compare the straight ratio to see how much that assumption matters.'),
            reportTable(['Setting', 'Straight ratio', 'Adjusted projection'], adjusted.map(v => [encodingLabel(v.codec, v.level), byteLabel(v.linear_forecast_bytes), byteLabel(v.forecast_encoded_bytes)])));
        out.append(el('p', r.basis, 'muted'));
        out.append(el('p', 'The unread-bytes scenario keeps the assumed framing and removes predicted savings on the rest of the data. It is not a limit.', 'muted'));
        const planned = r.results.find(row => row.planned);
        if (planned && planned.bands) {
            out.append(el('h3', 'Sample coverage'), reportTable(['Type / size', 'Files sampled', 'Bytes sampled', 'Total bytes'], Object.keys(r.population.groups).map(key => {
                const group = r.population.groups[key], band = planned.bands[key] || {};
                return [key, (band.files || 0) + ' of ' + group.files, byteLabel(band.input_bytes || 0), byteLabel(group.bytes)];
            })));
        }
        showSignatures();
    }, $('sample-codec'), current);
    // Only price the selection. A slow catalogue lookup cannot overwrite a
    // fresh measurement, a different package, or a reopened inspector.
    estimate.append(el('p', 'Checking recorded data…'));
    const visible = () => current() && panel.current() && !estimate.hidden;
    try {
        const report = await read('estimates', {plan_id: planId, package_id: packageId});
        if (!visible()) return;
        const row = report.rows[0];
        if ((report.plan_ref || report.plan_id) !== planId || !row || row.package_id !== packageId) throw new Error('Reopen the selected package.');
        const basis = row.exact_observation ? 'Verified build' : row.basis === 'RECORDED' ? 'Recorded paths and sizes' : row.basis === 'SAMPLED' ?
            (['complete_tar', 'complete_container'].includes(row.projection_method) ? 'Whole package measured' : 'Sampled ' + byteLabel(row.sample_logical_bytes)) :
            row.basis === 'CALIBRATED' ? 'Similar builds' : row.codec === 'none' ? 'Recorded sizes and headers' : 'Estimated from file mix';
        const margin = row.codec_allowance_bytes ? ' including ' + byteLabel(row.codec_allowance_bytes) + ' for possible expansion' : '';
        clear(estimate).append(el('strong', byteLabel(row.forecast_encoded_bytes) + ' projected · ' + encodingLabel(row.codec, row.level)),
            el('p', basis + ' · No source read', 'field-help'),
            el('p', 'Archive budget ' + byteLabel(row.estimated_artifact_bytes) + margin + '.', 'field-help'));
        if (row.codec === 'none') estimate.append(el('p', 'Plain TAR stores the original bytes. Measure only if you want to check framing or compare compression.', 'field-help'));
    } catch (error) {
        if (visible()) setText(estimate, 'Offline estimate unavailable. ' + error.message);
    }
});
function mediaChanged() { beginRead('allocation'); clear($('allocation-results')); clear($('connected-results')); }
function addMixedMedium() {
    const row = { label: field('Medium label', 'Medium ' + (mixedMediaRows.length + 1)), kind: select('Medium adapter', [['disk', 'Disk directory'], ['ltfs', 'Mounted LTFS · experimental']], $('media-adapter').value || 'disk'), capacity: field('Medium capacity · GB', $('media-capacity').value), reserve: field('Medium reserve · percent', $('media-reserve').value || '0'), occupied: field('Medium occupied space · GB', '0'), maximum: field('Medium maximum file · GB (optional)', '') };
    row.panel = el('fieldset', undefined, 'mixed-medium'); row.panel.append(el('legend', row.label.input.value));
    const fields = el('div', undefined, 'row');
    for (const key of ['label', 'kind', 'capacity', 'reserve', 'occupied', 'maximum']) { fields.append(row[key].label); row[key].input.addEventListener('input', mediaChanged); row[key].input.addEventListener('change', mediaChanged); }
    row.panel.append(fields, button('Remove medium', () => { mixedMediaRows = mixedMediaRows.filter(item => item !== row); renderMixedMedia(); mediaChanged(); }));
    mixedMediaRows.push(row); $('mixed-media-rows').append(row.panel); mediaChanged();
}
function renderMixedMedia() { const body = clear($('mixed-media-rows')); mixedMediaRows.forEach(row => body.append(row.panel)); }
function mediaBytes(text) {
    // Decimal GB, exact to one byte, including older browsers without BigInt.
    const parts = /^([0-9]+)(?:\.([0-9]{1,9})0*)?$/.exec(text.trim());
    if (!parts) throw new Error('Enter decimal GB to the nearest byte.');
    const raw = (parts[1] + ((parts[2] || '') + '000000000').slice(0, 9)).replace(/^0+(?=\d)/, '');
    return exactBytes(raw);
}
function exactBytes(raw) {
    if (!byteAmount(raw)) throw new Error('Enter a nonnegative whole number of bytes.');
    return Number.isSafeInteger(Number(raw)) ? Number(raw) : raw;
}
function mediumDetails(id, kind, amount, percentage, used = '0', maximum = '') {
    const capacity = mediaBytes(amount), occupied = mediaBytes(used || '0'), maxFile = maximum.trim() ? mediaBytes(maximum) : capacity;
    const percent = percentage.trim() || '0';
    if (!capacity || !maxFile || !/^[0-9]+(?:\.[0-9]+)?$/.test(percent) || Number(percent.split('.')[0]) >= 100)
        throw new Error('Enter positive capacity and file limits, with a reserve below 100 percent.');
    return { id, kind, capacity, reserve: percent + '%', occupied, max_file: maxFile };
}
function mixedMediaSettings() {
    if (!mixedMediaRows.length) throw new Error('Add at least one medium.');
    const labels = new Set();
    return mixedMediaRows.map(row => {
        const id = row.label.input.value.trim();
        if (!id || labels.has(id)) throw new Error('Give each medium a distinct planning label.');
        labels.add(id);
        return mediumDetails(id, row.kind.input.value, row.capacity.input.value, row.reserve.input.value, row.occupied.input.value, row.maximum.input.value);
    });
}
$('media-entry').onchange = safe(() => {
    const mixed = $('media-entry').value === 'mixed'; $('mixed-media').hidden = !mixed;
    for (const id of ['media-adapter', 'media-capacity', 'media-count', 'media-reserve']) $(id).disabled = mixed;
    if (mixed && !mixedMediaRows.length) addMixedMedium(); mediaChanged();
});
$('add-mixed-medium').onclick = safe(addMixedMedium);
function mediaSettings() {
    if ($('media-entry').value === 'mixed') return mixedMediaSettings();
    const count = Number($('media-count').value);
    const medium = mediumDetails('Medium 1', $('media-adapter').value || 'disk', $('media-capacity').value, $('media-reserve').value);
    if (!Number.isSafeInteger(count) || count < 1) throw new Error('Enter a positive whole number of media.');
    // Even the shortest rows must fit the desktop job envelope before expansion.
    if (count * JSON.stringify(medium).length > 1024 * 1024) throw new Error('These media exceed the 1 MiB desktop request. Use a smaller selection.');
    return Array.from({ length: count }, (_, i) => Object.assign({}, medium, { id: 'Medium ' + (i + 1) }));
}
function reportArgs(action, offset = 0) {
    if (!S.plan) throw new Error('Choose a saved plan first.');
    const args = { plan_id: S.plan, limit: PAGE_SIZE, offset }, bundle = $('report-bundle').value.trim();
    if (action !== 'duplicates') args.preservation = $('report-preservation').value || 'logical-files-v1';
    if (action !== 'estimates' && bundle) args.bundle = bundle;
    if (action === 'plan_review' && $('review-media').checked) args.media = mediaSettings();
    if (action === 'duplicates') args.member_limit = 10;
    return args;
}
function invalidatePlanReport() {
    beginRead('plan-report'); S.report = null;
    clear($('plan-report')); clear($('plan-report-pages'));
}
async function planReport(action, offset = 0) {
    const args = reportArgs(action, offset), ticket = beginRead('plan-report'), identity = JSON.stringify(args);
    notice('Reading recorded plan evidence…');
    const result = await work(action, args);
    if (!currentRead('plan-report', ticket) || JSON.stringify(reportArgs(action, offset)) !== identity) return;
    S.report = { action, args, result };
    const out = clear($('plan-report'));
    if (action === 'plan_review') {
        out.append(el('h2', 'Plan review'), el('p', `${result.plan.label} · ${result.plan.id} · ${result.plan.state}`), el('p', `${result.packages.length} of ${result.total} packages shown; ${result.packages_omitted} omitted from this page. ${result.sources.length} of ${result.source_count} sources shown.`, 'muted'));
        out.append(reportTable(['Package', 'Directory / decision', 'Encoding', 'Logical bytes', 'TAR budget including profile'], result.packages.map(p => [p.id, (p.anchor || '(root)') + ' · ' + reasonText(p.reason), p.codec, size(p.logical_bytes), size(p.estimate ? p.estimate.conservative_tar_bytes : p.estimated_bytes)])));
        if (result.staging) out.append(el('p', result.staging_scope, 'muted'));
        for (const medium of result.media || []) {
            const section = el('section', undefined, 'space-review');
            section.append(el('h3', medium.id), el('p', `${size(medium.used)} allocated · ${medium.package_count} packages · ${medium.packages_omitted} omitted on this page`), el('pre', medium.packages.join(', ')), el('p', medium.selection_complete ? 'The displayed selection is complete for this medium.' : 'This is a partial selection. Do not use it as a full-medium copy list.', medium.selection_complete ? 'muted' : 'error'));
            out.append(section);
        }
        if (result.allocation) out.append(el('p', `${result.allocation.unallocated_count} unallocated packages. Metadata dependency completeness: ${result.allocation.metadata_dependencies_complete ? 'complete' : 'incomplete'}.`, result.allocation.unallocated_count || !result.allocation.metadata_dependencies_complete ? 'error' : 'muted'));
        out.append(el('p', result.basis, 'muted'));
    } else if (action === 'estimates') {
        out.append(el('h2', 'Compression estimates'), el('p', `${result.history_samples} measured history samples${result.history_truncated ? ' (history window truncated)' : ''}. Matching: ${result.sample_match}.`, 'muted'));
        const evidence = row => row.exact_observation ? 'Same package verified' :
            row.basis === 'RECORDED' ? 'Calculated from recorded paths and sizes' :
            row.basis === 'CALIBRATED' ? 'Forecast from measured history' :
            row.basis === 'SAMPLED' ? 'Sample · ' + byteLabel(row.sample_logical_bytes) + ' read' : 'Assumptions only';
        out.append(reportTable(['Package', 'Evidence basis', 'Projected archive', 'Archive budget', 'Extra PAX allowance', 'Matching samples'], result.rows.map(row => [row.package_id, evidence(row), size(row.forecast_encoded_bytes), size(row.estimated_artifact_bytes), size(row.extended_metadata_allowance_bytes), row.sample_count])));
        const compared = result.rows.filter(row => row.forecast_check);
        if (compared.length) {
            out.append(el('h3', 'Forecast accuracy'), el('p', 'Verified archive sizes compared with projections using the evidence available before calibration. A positive difference means more space was needed.', 'muted'),
                reportTable(['Package', 'Evidence', 'Projection', 'Verified size', 'Difference'], compared.map(row => {
                    const check = row.forecast_check, difference = check.actual_minus_projected_bytes;
                    return [row.package_id, check.basis, byteLabel(check.projected_bytes), byteLabel(check.actual_bytes), (difference > 0 ? '+' : difference < 0 ? '−' : '') + byteLabel(Math.abs(difference))];
                })));
        }
        out.append(el('p', 'Assumptions use extension families and size bands. Select an archive and sample it to compare levels. The archive budget excludes other set files and reserves.', 'muted'));
        for (const basis of new Set(result.rows.filter(row => row.extended_metadata_allowance_bytes).map(row => row.extended_metadata_allowance_basis))) if (basis) out.append(el('p', basis, 'muted'));
        out.append(el('p', result.uncertainty, 'muted'), el('p', result.allocation_policy, 'muted'));
    } else {
        const coverage = result.coverage;
        out.append(el('h2', 'Duplicate content evidence'), el('p', `${coverage.hashed_files} of ${coverage.files} file entries have recorded hashes; ${coverage.missing_hashes} lack hashes. ${result.total} duplicate groups; ${size(result.redundant_logical_bytes)} redundant logical bytes.`, coverage.complete ? '' : 'review-note'));
        out.append(el('p', result.basis, 'muted'), el('p', result.interpretation, 'muted'));
        const rows = result.groups.map(group => {
            const members = el('div'); group.members.forEach(member => members.append(el('p', member.package_id + ' · ' + member.path, 'path')));
            if (group.members_omitted) members.append(el('p', `${group.members_omitted} further members omitted.`, 'muted'));
            return [group.sha256, group.copies, size(group.size), members];
        });
        out.append(reportTable(['Recorded SHA-256', 'Copies', 'Bytes per file', 'Member sample (at most 10)'], rows));
        if (!rows.length) out.append(el('p', coverage.complete ? 'No duplicates in the recorded hash evidence.' : 'No duplicate groups in the available hashes. Missing hashes prevent a complete duplicate assessment.', 'empty'));
    }
    out.append(exactRecord(result, 'Exact bounded report'));
    pager($('plan-report-pages'), result.total, offset, PAGE_SIZE, n => planReport(action, n));
    notice('Plan evidence report ready. Membership is unchanged.');
}
$('review-plan').onclick = safe(() => planReport('plan_review'));
$('estimate-plan').onclick = safe(() => planReport('estimates'));
$('duplicate-plan').onclick = safe(() => planReport('duplicates'));
for (const id of ['report-preservation', 'report-bundle', 'review-media', 'media-adapter', 'media-capacity', 'media-count', 'media-reserve', 'media-all-staged']) {
    $(id).addEventListener('change', invalidatePlanReport);
    const invalidateAllocation = () => { beginRead('allocation'); clear($('allocation-results')); };
    $(id).addEventListener('change', invalidateAllocation); $(id).addEventListener('input', invalidateAllocation);
}
$('report-bundle').addEventListener('input', invalidatePlanReport);
$('export-review').onclick = safe(() => {
    const args = reportArgs('plan_review', S.report && S.report.action === 'plan_review' ? S.report.args.offset : 0), workspace = workspaceVersion;
    const output = field('New plan review filename'), format = select('Report format', [['html', 'Offline HTML'], ['json', 'JSON evidence']], 'html');
    taskPage('Export bounded plan review', [output.label, format.label, el('p', `Exports at most ${args.limit} packages from offset ${args.offset}, plus bounded source and media selections. Omitted counts are explicit. The current review is regenerated when exported; this is not an execution approval. Choose a new file outside sources, the workspace and archive set.`, 'muted')], 'Export review', async () => {
        if (workspace !== workspaceVersion || S.plan !== args.plan_id) throw new Error('Plan or workspace changed; reopen export.');
        if (!output.input.value.trim()) throw new Error('Enter a new report filename.');
        await reviewAndRun('export_review', Object.assign({}, args, { output: output.input.value, format: format.input.value }), result => notice(`Review exported: ${result.path} · ${result.packages_omitted} packages omitted · SHA-256 ${result.sha256}`));
    });
    setDialogOperation('export_review', () => Object.assign({}, args, { output: output.input.value, format: format.input.value }));
});
function allocationCount(group, name = 'packages') {
    return Number.isSafeInteger(group[name + '_count']) ? group[name + '_count'] : (group[name] || []).length;
}
function allocationPreview(group, name = 'packages') {
    const rows = group[name] || [], count = allocationCount(group, name);
    return rows.join(', ') + (count > rows.length ? ` · ${count - rows.length} further IDs retained in the exact selection` : '');
}
function validSelection(receipt, planId, criteria) {
    return receipt && receipt.format === 'ArchivistPackageSelection/1' && receipt.plan_id === planId
        && [receipt.plan_fingerprint, receipt.package_digest, receipt.selection_digest].every(value => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value))
        && Number.isSafeInteger(receipt.package_count) && receipt.package_count > 0
        && Number.isSafeInteger(receipt.matched_count) && receipt.matched_count > 0 && receipt.matched_count <= receipt.package_count
        && Number.isSafeInteger(receipt.metadata_count) && receipt.metadata_count >= 0 && receipt.metadata_count <= receipt.package_count
        && receipt.criteria && typeof receipt.criteria === 'object'
        && (criteria === undefined || JSON.stringify(canonicalArguments(receipt.criteria)) === JSON.stringify(canonicalArguments(criteria)))
        && JSON.stringify(receipt).length <= 65536;
}
function allocationHandoff(group, planId, medium) {
    const receipt = group.selection, binding = group.allocation_binding;
    if (!group.copy_ready || group.selection_state !== 'FROZEN' || group.metadata_completeness !== 'complete'
        || !validSelection(receipt, planId) || !binding || binding.format !== 'ArchivistAllocatedGroup/1'
        || binding.plan_id !== planId || binding.plan_fingerprint !== receipt.plan_fingerprint
        || binding.selection_digest !== receipt.selection_digest || binding.medium_label !== medium
        || binding.measurement_basis !== 'measured' || typeof binding.source_bundle !== 'string' || !binding.source_bundle
        || group.bundle && group.bundle !== binding.source_bundle
        || binding.payload_verified !== false || binding.execution_approved !== false
        || allocationCount(group) !== receipt.package_count
        || Object.keys(receipt.criteria).length !== 1 || typeof receipt.criteria.selection_id !== 'string') return null;
    return { plan_id: planId, medium, selection: JSON.parse(JSON.stringify(receipt)), allocation_binding: Object.assign({}, binding) };
}
function mediaFitPanel(m) {
    const panel = el('div', undefined, 'fit'), title = el('div', undefined, 'fit-title');
    title.append(el('strong', m.id), el('span', `${size(m.used)} of ${size(m.usable === undefined ? m.capacity : m.usable)} available · ${allocationCount(m).toLocaleString()} packages`));
    const bar = el('div', undefined, 'fit-bar'), fill = el('span');
    fill.style.width = `${100 * m.used / m.capacity}%`;
    fill.title = allocationPreview(m);
    const reserved = el('span', undefined, 'reserve');
    reserved.style.width = `${100 * m.reserve / m.capacity}%`;
    reserved.title = 'Configured reserve';
    bar.append(fill, reserved); panel.append(title, bar);
    return panel;
}
function mediaPanels(out, media, render) {
    const panels = el('div'), pages = el('div', undefined, 'toolbar');
    out.append(panels, pages);
    function show(offset) {
        clear(panels);
        for (const m of media.slice(offset, offset + PAGE_SIZE)) panels.append(render(m));
        if (media.length > PAGE_SIZE) pager(pages, media.length, offset, PAGE_SIZE, show);
    }
    show(0);
}
// Opening this chooser only reads registration records. Only the explicit calculation checks
// selected marker identities and available space. Each write still has its own review.
async function planConnected(planId, chosen = new Map()) {
    const workspace = workspaceVersion, opened = dialogVersion;
    const current = () => workspace === workspaceVersion && planId === S.plan && copyView;
    const first = await destinationPage();
    if (!current() || opened !== dialogVersion) return;
    function add() {
        if (!current()) throw new Error('Select your staging plan again.');
        destDialog(disk => {
            if (!current()) return;
            chosen.set(disk.id, disk.label);
            return planConnected(planId, chosen);
        });
    }
    if (!first.rows.length && !chosen.size) return add();
    const list = el('div'), selected = el('p', '', 'muted');
    const update = () => { selected.textContent = chosen.size ? 'Selected · ' + Array.from(chosen.values()).join(', ') : 'Choose the destinations to measure.'; };
    function display(page) {
        clear(list); destinationPages(list, page, display);
        for (const disk of page.rows) {
            const control = checkbox(disk.label + ' · ' + disk.path, chosen.has(disk.id));
            control.input.disabled = !disk.enabled && !chosen.has(disk.id);
            control.input.addEventListener('change', () => {
                if (control.input.checked) chosen.set(disk.id, disk.label);
                else chosen.delete(disk.id);
                update();
            });
            list.append(control.label);
        }
        update();
        return list.querySelector('input');
    }
    const args = () => ({plan_id:planId, media:Array.from(chosen.keys(), destination_id => ({destination_id})), collection:true});
    display(first);
    taskPage('Plan copies on connected drives', [
        el('p', 'Choose one destination per filesystem or storage pool. Include only the media you want to write to. Leave staging disks unselected.'),
        button('Add destination…', add), list, selected,
        el('p', 'Check the selected mounts, reserves and staged sets. Save the file groups in this workspace. No archives will be copied yet.', 'muted')
    ], 'Calculate fit', async () => {
        if (!chosen.size || !current()) throw new Error('Choose a registered destination for this plan.');
        mediaChanged();
        $('allocation').open = false;
        const ticket = beginRead('allocation'), request = args();
        closeDialog();
        const result = await work('freeze_allocation', request);
        if (!current() || !currentRead('allocation', ticket)) return;
        const out = clear($('connected-results'));
        collectionFit(result, out, planId, ticket);
        out.scrollIntoView({block:'start'});
    });
    setDialogOperation('freeze_allocation', args, {current});
}
$('copy-connected').onclick = safe(() => planConnected(S.plan));
// Only forward the backend proposal corresponding to the visible groups.
function connectedCopies(result, planId) {
    const copies = result.batch_copies;
    if (!Array.isArray(copies) || !copies.length || allocationCount(result, 'unbuilt_or_unavailable') || allocationCount(result, 'unallocated')) return [];
    let index = 0;
    for (const medium of result.media) {
        for (const group of medium.copy_groups) {
            const copy = copies[index++], context = allocationHandoff(group, planId, medium.id);
            if (!context || !copy || !copy.expected_archive || !copy.expected_attachment
                || copy.destination !== medium.destination_id || copy.bundle !== group.bundle
                || !copy.selection || copy.selection.selection_digest !== context.selection.selection_digest) return [];
        }
    }
    return index === copies.length ? copies : [];
}
function collectionFit(result, out, planId, ticket) {
    const copies = connectedCopies(result, planId);
    const targets = new Set(copies.map(copy => copy.destination)).size;
    const current = () => S.plan === planId && currentRead('allocation', ticket) && (!copies.length || copyView);
    if (copies.length > 1) {
        const review = button('Review all copies…', async () => {
            if (!current()) throw new Error('Recalculate fit for the selected plan.');
            await planAndReviewBatch({label:'Staged archives · ' + planId, purpose:'duplicate', copies}, current);
        }, 'primary');
        out.append(el('h3', 'Copy plan'), el('p', `${copies.length} groups on ${targets} ${targets === 1 ? 'destination' : 'destinations'}. Confirm once to copy and read back each group in order. Staging files stay in place.`), review);
    } else {
        out.append(el('p', `Measured from ${result.source_roots.length} staged sets. Review each group below before copying.`, 'muted'));
    }
    mediaPanels(out, result.media, medium => {
        const panel = mediaFitPanel(medium);
        for (const [index, group] of medium.copy_groups.entries()) {
            const item = el('section', undefined, 'copy-group'), context = allocationHandoff(group, planId, medium.id);
            const details = el('details');
            details.append(el('summary', 'Included packages and recovery details'), el('p', 'The size includes the recovery kit and space for publication. Package ID preview', 'muted'), el('pre', allocationPreview(group), 'medium-packages'));
            item.append(el('h4', `Group ${index + 1} · ${allocationCount(group).toLocaleString()} packages · ${size(group.required_bytes)}`), el('p', group.bundle, 'path'));
            if (context) {
                details.append(selectionSummary(context.selection));
                item.append(button('Copy this staged group…', () => {
                    if (!current()) throw new Error('The allocation changed. Calculate fit again before copying.');
                    return copyDialog(context.allocation_binding.source_bundle, context, medium.destination_id);
                }));
            } else item.append(el('p', 'Reconnect the staging disk or complete the missing metadata, then calculate fit again.', 'review-note'));
            item.append(details);
            panel.append(item);
        }
        if (medium.copy_groups.length) panel.append(el('p', medium.destination_id ? 'Destination selected. Its identity and space will be checked again during review.' : 'Choose the currently mounted destination for every group. The medium number is a planning label; copy review checks the actual cartridge or disk identity.', 'muted'));
        return panel;
    });
    const missing = allocationCount(result, 'unbuilt_or_unavailable'), unallocated = allocationCount(result, 'unallocated');
    if (missing) out.append(el('p', 'Not built or unavailable now: ' + allocationPreview(result, 'unbuilt_or_unavailable') + '. Historical offline measurements are not credited to this allocation.', 'error'));
    if (result.unavailable_roots && result.unavailable_roots.length) out.append(el('p', `${result.unavailable_roots.length} recorded staged roots are unavailable. Reconnect them and calculate fit again.`, 'review-note'));
    out.append(el('p', unallocated ? `${unallocated.toLocaleString()} unallocated packages: ` + allocationPreview(result, 'unallocated') : missing ? 'All currently available package objects fit. The missing packages above still need staging or reconnection.' : 'All package objects fit this capacity model. Copy preflight still checks the destination.', unallocated || missing ? 'review-note' : 'good'), el('p', result.basis, 'muted'), exactRecord(result, 'Exact collection allocation'));
}
$('fit-media').onclick = safe(async () => {
    if (!S.plan) throw new Error('Select a plan.');
    clear($('connected-results'));
    const ticket = beginRead('allocation'), planId = S.plan, collection = $('media-all-staged').checked,
        args = { plan_id: planId, media: mediaSettings(), collection }, bundle = $('report-bundle').value.trim();
    if (!collection) { args.preservation = $('report-preservation').value || 'logical-files-v1'; if (bundle) args.bundle = bundle; }
    const r = await work('freeze_allocation', args);
    if (S.plan !== planId || !currentRead('allocation', ticket)) return;
    const out = clear($('allocation-results'));
    if (collection) { collectionFit(r, out, planId, ticket); return; }
    mediaPanels(out, r.media, m => {
        const panel = mediaFitPanel(m), context = allocationHandoff(m, planId, m.id);
        panel.append(el('p', 'Package selection for this medium, including required directory metadata. Displayed IDs are a bounded preview:', 'muted'), el('pre', allocationPreview(m), 'medium-packages'));
        if (m.protocol_metadata_bytes) panel.append(el('p', `LTFS publication and object-ownership metadata budget: ${size(m.protocol_metadata_bytes)}. Final copy review checks the actual protocol overhead.`, 'muted'));
        if (m.directory_metadata_bytes !== undefined) panel.append(el('p', `Directory metadata charged on this medium: ${size(m.directory_metadata_bytes)}.`, 'muted'));
        if (allocationCount(m, 'replicated_metadata_package_ids')) panel.append(el('p', 'Metadata also present on other media: ' + allocationPreview(m, 'replicated_metadata_package_ids') + '. Each physical copy is charged.', 'muted'));
        if (allocationCount(m, 'missing_metadata_package_ids')) panel.append(el('p', `Directory metadata also needed: ${allocationPreview(m, 'missing_metadata_package_ids')}. This medium does not yet have a complete recovery selection.`, 'error'));
        if (context) {
            panel.append(selectionSummary(context.selection), button('Copy this medium…', () => {
                if (S.plan !== planId || !currentRead('allocation', ticket)) throw new Error('The allocation changed. Calculate fit again before copying.');
                return copyDialog(context.allocation_binding.source_bundle, context);
            }), el('p', 'Hands the complete stored selection to fresh copy review. Choose the mounted destination; the medium number is a planning label. Allocation does not read back the payload or approve copying.', 'muted'));
        } else panel.append(el('p', 'Build the selected plan, then calculate measured fit to copy a complete medium selection directly. Estimated, mixed or incomplete selections remain planning evidence.', 'muted'));
        return panel;
    });
    if (r.measurement && r.measurement.unbuilt_parity) out.append(el('p', typeof r.measurement.unbuilt_parity === 'string' ? r.measurement.unbuilt_parity : JSON.stringify(r.measurement.unbuilt_parity), 'review-note'));
    if (r.physical_replication) out.append(el('p', `Additional directory-metadata copies across media: ${r.physical_replication.additional_metadata_copies} · ${size(r.physical_replication.additional_metadata_bytes)}. Logical file membership remains exact once.`, 'muted'));
    const unallocated = allocationCount(r, 'unallocated');
    out.append(el('p', unallocated ? `${unallocated.toLocaleString()} unallocated packages: ${allocationPreview(r, 'unallocated')}` : 'All package objects fit this capacity model. Copy preflight still checks the destination.', unallocated ? 'error' : 'good'));
    if (r.metadata_dependencies_complete === false) out.append(el('p', 'Some media still need directory metadata copies for complete metadata-preserving recovery. Review the missing package IDs above.', 'error'));
    out.append(el('p', `Size basis: ${(r.measurement && r.measurement.basis) || 'estimated'}. ${r.basis}`, 'muted'));
});
async function frozenPackageSelection(planId, criteria, isCurrent) {
    if (!isCurrent()) throw new Error('The package selection review changed. Reopen it before freezing scope.');
    const receipt = await work('package_selection', { plan_id: planId, criteria });
    if (!isCurrent()) throw new Error('The package selection review changed. No build or copy was submitted.');
    const supported = validSelection(receipt, planId, criteria);
    if (!supported) throw new Error('The service did not return the complete frozen selection for these criteria. No operation was submitted.');
    return receipt;
}
async function sourcePackageSelection(planId, snapshotIds, isCurrent) {
    if (!snapshotIds.length || new Set(snapshotIds).size !== snapshotIds.length) throw new Error('Choose distinct source observations.');
    return frozenPackageSelection(planId, { snapshot_ids: snapshotIds.slice().sort() }, isCurrent);
}
function selectionSummary(receipt) {
    const panel = el('section', undefined, 'space-review');
    panel.append(el('h3', 'Frozen package selection'), el('p', receipt.package_count.toLocaleString() + ' packages including ' + receipt.metadata_count.toLocaleString() + ' directory-metadata packages · ' + receipt.matched_count.toLocaleString() + ' direct matches.'));
    if (Number.isSafeInteger(receipt.snapshot_count)) panel.append(el('p', receipt.snapshot_count + ' source observations · ' + receipt.namespace_count + ' archive namespaces.', 'muted'));
    panel.append(el('p', 'Exact membership and required directory metadata are bound to this immutable plan and checked again at execution. A compact receipt does not broaden an empty or changed selection.', 'muted'), el('p', 'Selection SHA-256: ' + receipt.selection_digest, 'path'));
    return panel;
}
function buildDialog(options = {}) {
    if (!options || typeof options !== 'object' || options.type) options = {};
    const planId = options.plan_id || S.plan;
    if (!planId) { notice('Choose or create a saved plan first.', true); view('plan'); return; }
    const workspace = workspaceVersion, output = directoryField('Staging output directory', options.path || '', 'text', 'New directory on your staging drive; separate from source roots. Reuse this exact directory to resume this plan.', 'Archivist-Stage'), accept = checkbox('I reviewed and accept this scan’s recorded exclusions', false),
        preservation = preservationChoice('Preservation profile', options.preservation || defaultOption('defaults.build.preservation')), parity = field('PAR2 redundancy (%) · 0 disables', String(options.parity_percent === undefined ? defaultOption('defaults.build.parity_percent') : options.parity_percent), 'number'),
        inputPaths = Array.isArray(options.from_archive) ? options.from_archive : [options.from_archive || ''],
        archiveInput = directoryField('Re-encode from archive (optional)', inputPaths[0], 'text', 'Leave blank to read original files. To combine partial sets, choose verified sets from the same scan in preferred order. Groups from different plans must cover distinct files. Use a separate output and retain the highest PAR2 percentage. Ordinary files only.'),
        scratch = field('Temporary space limit (MiB)', '0', 'number', 'Optional for wide merges and repeated splits. Zero keeps the decoded cache off disk. Use a private workspace for temporary file contents.'),
        moreInputs = el('div'), additional = [], addInput = button('Add input location', () => { taskInputsChanged(); addArchive('').input.focus(); }),
        scope = select('Build scope', [['all', 'All sources in this plan'], ['sources', 'Only the source observations I choose'], ['packages', 'Only the package IDs I choose']], 'all'),
        chosen = el('div', undefined, 'object-checks build-source-choices'), ids = field('Build package IDs', Array.from(S.selected).join(', '), 'text', 'Comma or space separated. The review adds required directory-metadata packages for these sources.'),
        scopeNote = el('p', 'For disks connected one at a time, choose source observations. Every chosen source is checked; nothing is silently skipped. Reuse this staging directory and these preservation/parity settings for later disks.', 'muted');
    let sourceChecks = null, sourceLoad = null, opened;
    parity.input.min = '0'; parity.input.max = '100'; parity.input.step = '1';
    function current() { return workspace === workspaceVersion && opened === activeFormContext && dialogOpen() && S.plan === planId; }
    function loadSources() {
        if (sourceChecks) return Promise.resolve();
        if (sourceLoad) return sourceLoad;
        clear(chosen).append(el('p', 'Loading recorded source observations…', 'muted'));
        sourceLoad = read('packages', { plan_id: planId, limit: 1 }).then(result => {
            if (!current()) return;
            if (!Array.isArray(result.sources) || !result.sources.length) throw new Error('No source observations were returned for this plan.');
            sourceChecks = []; clear(chosen);
            for (const source of result.sources) {
                const choice = checkbox(`${source.label} · ${source.root} · ${source.snapshot_id}`, false);
                choice.input.setAttribute('aria-label', 'Build source ' + source.snapshot_id);
                sourceChecks.push([source.snapshot_id, choice]); chosen.append(choice.label);
            }
            chosen.append(el('p', 'These are recorded locations, not an availability test. Select only the observations you intend to build now; preflight checks the selected originals or the specified input archive.', 'muted'));
        }).then(() => { sourceLoad = null; }, error => { sourceLoad = null; if (current()) clear(chosen).append(el('p', error.message, 'error')); throw error; });
        return sourceLoad;
    }
    function showScope() {
        chosen.hidden = scope.input.value !== 'sources'; ids.label.hidden = scope.input.value !== 'packages';
        if (!chosen.hidden) return loadSources();
        return Promise.resolve();
    }
    scope.input.addEventListener('change', safe(showScope));
    scratch.input.min = '0'; scratch.input.step = '1';
    function showScratch() {
        scratch.label.hidden = !archiveInput.input.value.trim();
        if (scratch.label.hidden) scratch.input.value = '0';
    }
    archiveInput.input.addEventListener('input', showScratch);
    showScratch();
    function buildKey() {
        return JSON.stringify([scope.input.value, output.input.value, archiveInput.input.value,
            additional.map(f => f.input.value), scratch.input.value, preservation.input.value, parity.input.value, accept.input.checked,
            (sourceChecks || []).filter(item => item[1].input.checked).map(item => item[0])]);
    }
    let nextLocation = 2;
    function addArchive(value) {
        const number = nextLocation++, field = directoryField('Input archive ' + number, value);
        const row = el('div');
        row.append(field.label, button('Remove input ' + number, () => {
            taskInputsChanged(); additional.splice(additional.indexOf(field), 1);
            moreInputs.removeChild(row); addInput.focus();
        }));
        additional.push(field); moreInputs.append(row);
        return field;
    }
    inputPaths.slice(1).forEach(addArchive);
    function buildArguments(percent) {
        const args = { plan_id: planId, output: output.input.value, accept_exclusions: accept.input.checked, preservation: preservation.input.value, parity_percent: percent };
        const paths = [archiveInput].concat(additional).map(field => field.input.value);
        if (paths.length > 1) {
            if (paths.some(path => !path.trim())) throw new Error('Choose every input archive directory or remove the unused location.');
            if (new Set(paths).size !== paths.length) throw new Error('Choose separate input locations.');
            args.from_archive = paths;
        } else if (paths[0].trim()) args.from_archive = paths[0];
        if (args.from_archive && scratch.input.value) {
            const limit = Number(scratch.input.value);
            if (!Number.isSafeInteger(limit) || limit < 0 || !Number.isSafeInteger(limit * 1048576)) throw new Error('Enter a whole temporary space limit in MiB or use zero to disable it.');
            if (limit) args.conversion_scratch = limit * 1048576;
        }
        return args;
    }
    const resumeNote = options.build_id ? el('p', `Continue ${options.build_id}. Settings came from the owned build marker; ${Array.isArray(options.completed_package_ids) ? options.completed_package_ids.length : 0} committed packages are recorded. This has not reverified their payload bytes. Choose a scope and request a fresh review.`, 'review-note') : el('p', `Plan: ${planId}`, 'muted');
    const estimate = resourcePanel('Estimate for the full plan', () => ({ plan_id: planId }));
    const reencode = el('details'), extras = el('details', undefined, 'build-extras');
    reencode.open = !!inputPaths[0];
    reencode.append(el('summary', 'Use existing archives instead of the originals'), archiveInput.label, moreInputs, addInput, scratch.label);
    extras.open = !!options.build_id || preservation.input.value !== 'logical-files-v1' || Number(parity.input.value) > 0;
    extras.append(el('summary', 'Extra metadata and repair files'), preservation.label, parity.label,
        el('p', 'PAR2 requires par2 and extra staging space. Additional metadata needs a compatible source and recovery filesystem.', 'muted'));
    const plan = S.planRecord && S.planRecord.id === planId ? S.planRecord : S.plans.find(p => p.id === planId);
    const recorded = plan && plan.counts;
    if (!options.build_id && recorded) resumeNote.textContent = plan.label + ' · ' + size(recorded.logical_bytes) + ' · ' + recorded.packages + ' groups';
    // Leave consent visible when exclusion counts are missing. Never pre-accept.
    accept.label.hidden = !!recorded && recorded.excluded_observations === 0;
    taskPage('Stage and verify archives', [resumeNote, output.label, scope.label, scopeNote, chosen, ids.label, accept.label,
        el('p', 'Each file is hashed as it enters the archive. Archivist reads the archive back before recording it as verified.', 'mode-note'),
        inspectStorage(output.input, 'staging'), estimate, extras, reencode], 'Review build', async () => {
        if (!current()) throw new Error('Plan or workspace changed; reopen this build.');
        const percent = Number(parity.input.value);
        if (!Number.isInteger(percent) || percent < 0 || percent > 100) throw new Error('PAR2 redundancy must be a whole percentage from 0 to 100.');
        if (!output.input.value.trim()) throw new Error('Enter the staging output directory.');
        const args = buildArguments(percent);
        if (scope.input.value === 'packages') {
            args.packages = packageIds(ids.input.value);
            if (!args.packages.length) throw new Error('Enter at least one package ID, or explicitly choose all sources.');
        } else if (scope.input.value === 'sources') {
            await loadSources();
            if (!current()) throw new Error('Plan or workspace changed; reopen this build.');
            const snapshots = sourceChecks.filter(item => item[1].input.checked).map(item => item[0]);
            if (!snapshots.length) throw new Error('Select at least one source observation, or explicitly choose all sources.');
            const key = buildKey();
            args.selection = await sourcePackageSelection(planId, snapshots, () => current() && buildKey() === key);
        } else if (scope.input.value === 'all') {
            const key = buildKey();
            args.selection = await frozenPackageSelection(planId, {}, () => current() && key === buildKey());
        } else throw new Error('Choose a supported build scope.');
        if (!current()) throw new Error('Plan or workspace changed; reopen this build.');
        return reviewAndRun('build', args);
    });
    opened = activeFormContext; showScope();
    setDialogOperation('build', () => {
        const args = buildArguments(Number(parity.input.value));
        if (scope.input.value === 'packages') args.packages = packageIds(ids.input.value);
        return args;
    }, { current, draft: () => scope.input.value === 'sources' ? { selection_scope: 'sources', source_snapshot_ids: (sourceChecks || []).filter(item => item[1].input.checked).map(item => item[0]) } : scope.input.value === 'packages' && !ids.input.value.trim() ? { selection_scope: 'unresolved_packages' } : {} });
}
async function resumeBuild(build) {
    const workspace = workspaceVersion, opened = dialogVersion, selectedPlan = S.plan;
    const settings = await read('build_resume', { build_id: build.id });
    if (workspace !== workspaceVersion || opened !== dialogVersion || selectedPlan !== S.plan) throw new Error('The workspace or selection changed. Choose Continue build again.');
    if (!settings || settings.build_id !== build.id || settings.plan_id !== build.plan_id || settings.path !== build.path || typeof settings.preservation !== 'string' || !Number.isInteger(settings.parity_percent)) throw new Error('The service did not return checked settings for this build.');
    selectPlan(settings.plan_id); await packages();
    if (workspace !== workspaceVersion || opened !== dialogVersion || S.plan !== settings.plan_id) throw new Error('The workspace or plan changed. Choose Continue build again.');
    buildDialog(settings);
}
function rebindBuildDialog(build, options = {}) {
    const recovery = options.recovery === true, workspace = workspaceVersion, buildId = build.id,
        path = directoryField('Current staging archive-set directory', options.path || build.path, 'text', 'Enter the directory containing this existing archive set after a move or reconnection. A matching name alone does not establish ownership.');
    const body = [el('p', `Selected build: ${buildId}`, 'review-note'), el('p', `Recorded location: ${build.path}`, 'path'), path.label, inspectStorage(path.input, 'staging')];
    const refusal = el('section'); refusal.setAttribute('aria-live', 'polite'); body.push(refusal);
    if (recovery) body.push(el('p', 'Recover an owned reconnect interrupted before completion and followed by another changed attachment. A fresh review must recognize the sealed archive and original journal. Confirmation reads every package, retains the previous journal and owned marker candidate in the workspace, and completes the new location transition. No additional archive packages are built.', 'review-note'));
    else {
        body.push(el('p', 'Use this when the staging disk has been remounted or its archive-set directory has moved. Review is read-only; confirmation verifies all committed contents before recording the new location. Source disks may remain disconnected. Additional packages require a separate Continue build review.', 'muted'));
        const advanced = el('details'); advanced.append(el('summary', 'An earlier reconnect was interrupted'), el('p', 'If another remount changed the reviewed attachment while a reconnect was pending, use its separate recovery review. Unknown or conflicting journals still refuse.', 'muted'), button('Recover pending reconnection…', () => rebindBuildDialog(build, { recovery: true, path: path.input.value })));
        body.push(advanced);
    }
    taskPage(recovery ? 'Recover interrupted staging reconnection' : 'Reconnect staging', body, recovery ? 'Review reconnect recovery' : 'Review reconnection', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen this reconnection.');
        if (!path.input.value.trim()) throw new Error('Enter the current staging archive-set directory.');
        clear(refusal); const saved = captureForm();
        try {
            return await reviewAndRun(recovery ? 'rebase_rebind' : 'rebind_build', { build_id: buildId, path: path.input.value }, result => {
                notice(`Staging reconnected · ${result.packages_verified} packages read back.` + (result.superseded_transaction ? ' Previous reconnect evidence retained in the workspace.' : '') + ' Use Continue build to review additional packages.');
            });
        } catch (error) {
            if (!recovery && workspace === workspaceVersion && ['BUILD_REBIND_CHANGED', 'BUILD_REBIND_JOURNAL'].includes(error.code)) {
                clear(refusal).append(el('h3', 'Staging reconnection needs review'), el('p', error.message, 'error'), el('p', 'No reconnect was replayed. Review the current attachment separately; only recognized owned pending evidence is recoverable, and a changed or foreign archive still refuses.', 'muted'), button('Review pending reconnection recovery…', () => rebindBuildDialog(build, { recovery: true, path: path.input.value })), exactRecord(error.detail || { code: error.code, message: error.message }, 'Recorded reconnect failure'));
                if (!dialogOpen() && activeRoute() === saved.view) restoreForm(saved);
                if (dialogOpen() && activeFormContext === saved.context && typeof refusal.scrollIntoView === 'function') refusal.scrollIntoView({ block: 'nearest' });
                return;
            }
            throw error;
        }
    });
    setDialogOperation(recovery ? 'rebase_rebind' : 'rebind_build', () => ({ build_id: buildId, path: path.input.value }));
}
$('open-build').onclick = safe(() => navigateView('archive'));
$('build-plan').onclick = buildDialog;
function rowActions(label, entries) {
    const details = el('details', undefined, 'row-actions-menu'), summary = el('summary', label), body = el('div', undefined, 'row-actions-list');
    for (const entry of entries) body.append(button(entry.label, () => { details.open = false; summary.focus(); return entry.run(); }, entry.danger ? 'danger' : undefined));
    details.append(summary, body); return details;
}
function archiveStorageMap(rows, id, basis, items, scope) {
    // Row identity includes every displayed fact and the workspace binding.
    // Replacing an unchanged segment between pointer down and up loses the click.
    const desired = items.map(item => item.row);
    if (desired.length && desired.length === rows.children.length &&
        desired.every((row, index) => rows.children[index] === row)) return;
    const retained = new Set(desired);
    for (const row of Array.from(rows.children)) if (!retained.has(row)) rows.removeChild(row);
    desired.forEach((row, index) => { if (rows.children[index] !== row) rows.insertBefore(row, rows.children[index] || null); });
    storageMap(id, basis, items, scope, item => highlightStorageRow(rows, item.row));
    // Reconcile a changed or reordered record by key without stealing focus.
    const key = $(id).dataset.selectedKey;
    for (const item of items) {
        const chosen = key === String(item.key);
        item.row.classList.toggle('storage-focus', chosen);
        if (chosen) item.row.tabIndex = 0;
        else item.row.removeAttribute('tabindex');
    }
}
function compareSourceDialog(buildId, prior = null) {
    const selected = field('Package IDs (optional)', prior && prior.packages ? prior.packages.join(', ') : '', 'text', 'Use commas to separate IDs. Leave blank for all staged data.');
    const resume = field('Continue from operation ID (optional)', prior ? prior.operation_id : '');
    const argumentsForComparison = () => {
        const args = { build_id: buildId }, raw = selected.input.value.trim();
        if (raw) {
            args.packages = raw.split(',').map(value => value.trim());
            if (!args.packages.every(value => /^P[0-9]{6,}$/.test(value)) || new Set(args.packages).size !== args.packages.length) throw new Error('Use distinct package IDs such as P000001, P000002.');
        }
        if (resume.input.value.trim()) args.resume_from = resume.input.value.trim();
        return args;
    };
    taskPage('Compare current source', [el('p', buildId, 'path'),
        el('p', 'This optional check reads original files again. Ordinary archive verification works with the originals offline.', 'review-note'),
        el('p', 'Review checks staged manifests and source root identities. Confirmation compares file contents and records the result here. Changes to metadata and newly added files are outside this check.'),
        selected.label, resume.label], 'Review additional reads', () => reviewAndRun('compare_source', argumentsForComparison(), showSourceComparison));
    setDialogOperation('compare_source', argumentsForComparison);
}
function showSourceComparison(result) {
    const target = clear($('archive-verification-result'));
    target.hidden = false;
    const title = ({ SOURCE_MATCH: 'Selected file contents match', CONTINUATION_MATCH: 'Remaining file contents match', SOURCE_DIFFERENCES: 'Original files differ or are missing', SOURCE_INDETERMINATE: 'Some files could not be compared' })[result.state] || 'Comparison stopped';
    target.append(el('h3', title), el('p', result.build_id + ' · generation ' + result.generation + ' · ' + size(result.source_bytes_read) + ' read'),
        el('p', result.basis, 'muted'), reportTable(['Outcome', 'Files', 'Logical bytes'], Object.keys(result.files_by_outcome).map(key => [key, result.files_by_outcome[key], size(result.bytes_by_outcome[key])])));
    if (result.examples.length) target.append(el('h4', 'First reported differences and errors'), reportTable(['Package', 'Member', 'Reason'], result.examples.map(row => [row.package_id, operationVisible(row.name) + (row.truncated ? '…' : ''), row.reason])));
    target.append(el('p', 'Operation ' + result.operation_id + ' · ' + result.observed_until, 'path'), exactRecord(result, 'Comparison evidence'));
    if (result.state === 'INCOMPLETE' && result.cursor && result.files_by_outcome.unchecked) target.append(button('Review continuation…', () => compareSourceDialog(result.build_id, result)));
    target.scrollIntoView({block: 'nearest'});
}
function renderBuilds() {
    const rows = $('build-rows'), desired = [], ids = new Set();
    for (const b of S.builds) {
        const key = JSON.stringify([workspaceVersion, workspaceGeneration, b]);
        let rendered = buildRowViews.get(b.id);
        if (!rendered || rendered.key !== key) {
        const tr = el('tr'), state = el('td'), actions = el('td'), primary = el('div', undefined, 'table-actions'); state.append(badge(b.state));
        const more = [];
        if (!['RETIRED', 'RECLAIMED'].includes(b.state)) {
            const complete = b.state === 'COMPLETE';
            primary.append(button(complete ? 'Copy…' : 'Continue build…', () => complete ? copyDialog(b.path) : resumeBuild(b), 'primary'), button('Verify', () => { $('archive-verification-result').hidden = true; return work('verify', buildRecoveryArgs(b), result => showRecovery(result, 'archive-verification-result', b.path)); }), button('Recover', () => { view('restore'); setRecoverySource(b.path, buildRecoveryArgs(b).expect_catalogue_sha256); }));
            if (complete || b.state === 'PARTIAL_PLAN') more.push({ label: 'Compare current source…', run: () => compareSourceDialog(b.id) });
            more.push({ label: complete ? 'Continue build…' : 'Copy…', run: () => complete ? resumeBuild(b) : copyDialog(b.path) }, { label: 'Reconnect staging…', run: () => rebindBuildDialog(b) }, { label: 'Calibrate…', run: () => calibrateDialog(b.path) }, { label: 'Export complete sealed checksums…', run: () => sealedCopyTask(b.path) }, { label: 'Operation details · verify', run: () => showOperationDetails('verify', buildRecoveryArgs(b)) });
        }
        if (b.state !== 'RECLAIMED') more.push({ label: 'Retention…', run: () => stagingRetentionDialog(b), danger: true });
        more.push({ label: 'Evidence', run: () => {
            selectedBuildEvidence = b.id;
            const context = openContextPanel('build-evidence', 'Build evidence', [el('p', b.id + ' · ' + b.state + ' · ' + b.path, 'path'), el('p', 'Recorded staging scope and committed attempt; verify current availability separately.', 'muted'), exactRecord(b)]);
            context.onClose = () => { selectedBuildEvidence = null; renderBuilds(); };
            renderBuilds();
        } });
        if (more.length === 1) primary.append(button(more[0].label, more[0].run));
        else primary.append(rowActions('More actions', more));
        actions.append(primary); tr.append(state, el('td', b.plan_id), el('td', b.path, 'path'), actions);
        rendered = { row: tr, key }; buildRowViews.set(b.id, rendered);
        }
        rendered.row.classList.toggle('selected', selectedBuildEvidence === b.id);
        rendered.row.setAttribute('aria-current', selectedBuildEvidence === b.id ? 'true' : 'false');
        ids.add(b.id); desired.push(rendered.row);
    }
    for (const id of buildRowViews.keys()) if (!ids.has(id)) buildRowViews.delete(id);
    archiveStorageMap(rows, 'stage-space', 'Recorded archive bytes', S.builds.map((b, i) => ({
        key: b.id, label: b.path, bytes: b.detail && b.detail.archive_bytes, row: desired[i]
    })), 'Loaded builds · Encoded archives only, excluding receipts and recovery files');
    $('stage-space').hidden = !S.builds.length;
    if (!S.builds.length) { const tr = el('tr'), td = el('td', 'No archive sets built yet. Choose a staging folder to review your staging output.', 'empty'); td.colSpan = 4; tr.append(td); rows.append(tr); }
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(rows);
}
function renderReplicas() {
    const rows = $('replica-rows'), desired = [], ids = new Set();
    for (const r of S.replicas) {
        const ltfs = isTapeReplica(r);
        const key = JSON.stringify([workspaceVersion, workspaceGeneration, r, ltfs]);
        let rendered = replicaRowViews.get(r.id);
        // An archive refresh can finish between pointer down and pointer up.
        // Keep unchanged controls attached, but never retain an old record or binding.
        if (!rendered || rendered.key !== key) {
            const row = el('tr'), state = el('td'), actions = el('td');
            if (r.readback_recorded === true) {
                const warning = copyWarning(r);
                if (warning) state.append(badge(r.check_outcome || r.last_check.outcome), el('p', warning, 'review-note'));
                else state.append(badge(r.state));
                if (ltfs) actions.append(button('LTFS lifecycle…', () => replicaLifecycleDialog(r)));
                actions.append(button('Verify copy…', () => replicaVerifyDialog(r)));
                if (!warning) actions.append(button('Copy from here…', () => copyDialog(r.path, null, null, r)));
            } else {
                state.append(badge('Readback unconfirmed'), el('p', 'Keep staging. Check the original receipt with the matching reader.'));
            }
            actions.append(button('History', () => replicaHistory(r.id)), button('Recover', () => { view('restore'); setRecoverySource(r.path, copyCatalogue(r)); }));
            row.append(state, el('td', r.id), el('td', r.path, 'path'), el('td', r.created), actions);
            rendered = { row, key }; replicaRowViews.set(r.id, rendered);
        }
        rendered.row.classList.toggle('selected', selectedReplicaHistory === r.id);
        rendered.row.setAttribute('aria-current', selectedReplicaHistory === r.id ? 'true' : 'false');
        ids.add(r.id); desired.push(rendered.row);
    }
    for (const id of replicaRowViews.keys()) if (!ids.has(id)) replicaRowViews.delete(id);
    archiveStorageMap(rows, 'copy-space', 'Readback logical bytes', S.replicas.map((r, i) => ({
        key: r.id, label: r.path, bytes: r.readback_recorded === true && r.detail && r.detail.verification ? r.detail.verification.logical_bytes : null, row: desired[i]
    })), 'Loaded copies · Repeated copies count separately');
    $('stored-copies').hidden = !S.replicas.length;
    if (!S.replicas.length) { const row = el('tr'), cell = el('td', 'No stored copies recorded yet.', 'empty'); cell.colSpan = 5; row.append(cell); rows.append(row); }
}
$('build-load-more').onclick = safe(async () => { await loadList('builds', true); renderBuilds(); archiveGuide(); });
$('replica-load-more').onclick = safe(async () => { await loadList('replicas', true); renderReplicas(); archiveGuide(); });
function transportText(title, value = '') {
    const label = el('label', title), input = el('textarea');
    input.setAttribute('aria-label', title); input.rows = 4; input.spellcheck = false; input.value = value; label.append(input);
    return { label, input };
}
function transportRequired(input, label) {
    const value = input.value.trim();
    if (!value) throw new Error(label + ' is required.');
    return value;
}
function transportBytes(input, label, minimum = 0) {
    const value = exactBytes(input.value.trim());
    if (moreBytes(minimum, value)) throw new Error(label + ' must be at least ' + minimum + ' bytes.');
    return value;
}
function transportFormCurrent(workspace) {
    if (workspace !== workspaceVersion) throw new Error('Workspace changed. Reopen this operation in the current workspace.');
}
function showTransportResult(result, title) {
    for (const id of ['transport-result', 'media-transport-result']) renderTransportResult(clear($(id)), result, title);
}
function renderTransportResult(panel, result, title) {
    panel.append(el('h3', title), el('p', result.state ? 'Recorded state: ' + result.state : 'Observation recorded.'));
    if (result.adapter) panel.append(el('p', 'Adapter: ' + result.adapter));
    if (result.image || result.output) panel.append(el('p', result.image || result.output, 'path'));
    if (result.physical_tape_qualified === false) panel.append(el('p', 'Physical tape qualification is not established by this operation.', 'review-note'));
    if (Array.isArray(result.volumes)) panel.append(reportTable(['Volume', 'Recorded state', 'Image directory'], result.volumes.map(volume => [volume.volume_id, volume.state, volume.image || volume.path])));
    if (Array.isArray(result.groups)) panel.append(reportTable(['Complete group', 'Bytes or content verification', 'Recovered archive-set directory'], result.groups.map(group => [group.group_id, group.bytes === undefined ? 'Verified contents' : size(group.bytes), group.output || 'Not extracted'])));
    const volume = result.volume || result;
    if ((volume.missing_group_ids || []).length) panel.append(el('p', 'Missing groups: ' + volume.missing_group_ids.join(', '), 'error'));
    for (const issue of volume.issues || []) panel.append(el('p', typeof issue === 'string' ? issue : JSON.stringify(issue), 'review-note'));
    if (result.state === 'ARCHIVE_GROUPS_VERIFIED' || result.state === 'PARTIAL_ARCHIVE_GROUPS_VERIFIED') panel.append(el('p', 'Recovered archive groups have been verified. Use their ARCHIVE.json directories in Recover or as inputs to collection recovery.'));
    panel.append(exactRecord(result));
}
function transportReview(action, review) {
    const panel = el('section', undefined, 'transport-review');
    if (action === 'transport_write') {
        panel.append(el('h3', 'Sequential transport images'), el('p', 'Complete archive groups are placed on the listed volumes. Each used image is created in a new directory; the staged archive sets are retained.'));
        for (const volume of review.volumes || []) {
            const card = el('section', undefined, 'transport-volume'), facts = el('dl', undefined, 'review-facts');
            card.append(el('h4', 'Image: ' + volume.id));
            for (const [label, value] of [
                ['Directory', volume.path],
                ['Complete groups', (volume.groups || []).length],
                ['Tape bytes', size(volume.required_bytes)],
                ['Disk space including sidecars', size(volume.image_required_bytes)],
                ['Native capacity', size(volume.capacity)],
                ['Reserved tape capacity', size(volume.reserve)],
                ['Native budget after reserve', size(volume.capacity - volume.reserve)]
            ]) facts.append(el('dt', label), el('dd', value, label === 'Directory' ? 'path' : undefined));
            card.append(facts); panel.append(card);
        }
        panel.append(el('p', 'Total image disk space: ' + size(review.image_required_bytes) + '. Shared filesystem capacity is checked across all image directories.', 'review-note'));
        panel.append(el('p', review.image_space_basis || 'Image space includes recovery readers, control records and filemarks.'));
    } else if (action === 'transport_read') {
        panel.append(spaceReview('Recover complete archive groups', review.output, review.required_bytes, null, 'Reads complete synchronized groups from this image into a new directory, then verifies the recovered archive contents. An incomplete tail is reported separately.'));
        panel.append(el('p', 'Source image: ' + review.image, 'path'), el('p', 'Volume state: ' + review.volume_state + ' · complete groups: ' + (review.groups || []).length));
        if ((review.missing_group_ids || []).length) panel.append(el('p', 'Unavailable groups: ' + review.missing_group_ids.join(', '), 'review-note'));
        for (const issue of review.issues || []) panel.append(el('p', typeof issue === 'string' ? issue : JSON.stringify(issue), 'review-note'));
    } else {
        const identity = review.device && review.device.identity || {}, facts = el('dl', undefined, 'review-facts');
        panel.append(el('h3', action === 'tape_write' ? 'Experimental native tape write' : 'Experimental native tape capture'));
        for (const [label, value] of [['Device', identity.node && identity.node.path], ['Drive serial', identity.drive && identity.drive.serial], ['Cartridge serial', identity.medium && identity.medium.serial], ['Recorded volume', review.volume_id || review.expected_volume]]) {
            if (value) facts.append(el('dt', label), el('dd', value));
        }
        panel.append(facts);
        if (action === 'tape_write') {
            panel.append(el('p', 'Source image: ' + review.image, 'path'), el('p', 'Sequential payload: ' + size(review.required_bytes)));
            panel.append(el('p', review.blank_medium_proof, 'review-note'), el('p', review.readback));
            panel.append(el('p', 'Confirmation can write the designated empty cartridge. Recorded staging and image files are retained.'));
        } else {
            panel.append(spaceReview('Capture image directory', review.output, review.image_required_bytes, null, 'The bounded capture budget includes filemark records and control files. Captured data remains an image until its complete groups are extracted and verified.'));
            panel.append(el('p', 'Maximum tape payload: ' + size(review.max_bytes) + '. ' + (review.rewind ? 'Rewind is explicitly requested before reading.' : 'Reading requires a known beginning-of-tape position.')));
            panel.append(el('p', 'This operation reads tape data and changes tape position. It does not request a tape data write.', 'review-note'));
        }
        panel.append(el('p', 'Physical tape qualification remains open. Interrupted native jobs require inspection and a new reviewed operation; generic job retry does not replay device control.', 'review-note'));
    }
    return panel;
}
$('transport-write').onclick = safe(() => {
    const workspace = workspaceVersion, bundles = transportText('Staged archive sets (one path per line)'), mediaBox = el('div'), rows = []; let serial = 0;
    function addMedium() {
        if (rows.length >= 1000) throw new Error('Use at most 1,000 image volumes in one operation.');
        serial++;
        const row = { number: serial, node: el('fieldset'), label: field('Image ' + serial + ' label', 'Volume ' + serial), path: field('Image ' + serial + ' directory'), capacity: field('Image ' + serial + ' capacity (bytes)', '', 'number'), reserve: field('Image ' + serial + ' reserve (bytes)', '0', 'number') };
        row.node.append(el('legend', 'Image ' + serial), row.label.label, row.path.label, row.capacity.label, row.reserve.label, button('Remove image ' + serial, () => {
            if (rows.length === 1) throw new Error('Keep at least one destination image.');
            rows.splice(rows.indexOf(row), 1); row.node.remove();
        }));
        rows.push(row); mediaBox.append(row.node);
    }
    addMedium();
    taskPage('Prepare transport images', [el('p', 'Select one or more verified staging sets and native byte budgets for one or more new image directories. Complete groups are never silently split. Use explicit capacity and reserve values; advertised compressed capacity is not a native budget.'), bundles.label, mediaBox, button('Add image volume', addMedium)], 'Review images', async () => {
        transportFormCurrent(workspace);
        const roots = bundles.input.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
        if (!roots.length) throw new Error('Enter at least one staged archive-set directory.');
        const media = rows.map(row => {
            const capacity = transportBytes(row.capacity.input, 'Image capacity', 1), reserve = transportBytes(row.reserve.input, 'Image reserve');
            if (!moreBytes(capacity, reserve)) throw new Error('Each image reserve must be smaller than its capacity.');
            return { id: transportRequired(row.label.input, 'Image label'), path: transportRequired(row.path.input, 'New image directory'), capacity, reserve };
        });
        await reviewAndRun('transport_write', { bundles: roots, media }, result => showTransportResult(result, 'Transport images created and read back'));
    });
    setDialogOperation('transport_write', () => ({ bundles: bundles.input.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean), media: rows.map(row => ({ id: row.label.input.value.trim(), path: row.path.input.value.trim(), capacity: row.capacity.input.value.trim() ? transportBytes(row.capacity.input, 'Image capacity', 1) : null, reserve: transportBytes(row.reserve.input, 'Image reserve') })) }));
});
function inspectImageTask(trigger, target) {
    const image = field('Transport image directory'), expected = field('Expected recorded volume ID (optional)');
    const args = () => {
        const value = { image: transportRequired(image.input, 'Transport image directory') };
        if (expected.input.value.trim()) value.expected_volume = expected.input.value.trim();
        return value;
    };
    contextTask(target, 'Inspect transport image', [el('p', 'Read the recorded volume, complete filemarks and group hashes. No destination is created. Incomplete tails remain explicit.', 'review-note'), image.label, expected.label],
        'Inspect image', 'transport_inspect', args, result => showTransportResult(result, 'Transport image inspection'), trigger);
}
$('image-inspect').onclick = safe(() => inspectImageTask($('image-inspect'), 'transport-inspector'));
$('media-image-inspect').onclick = safe(() => inspectImageTask($('media-image-inspect'), 'media-transport-inspector'));
$('image-read').onclick = safe(() => {
    const workspace = workspaceVersion, image = field('Transport image directory'), output = field('Recovered archive groups directory'), expected = field('Expected recorded volume ID (optional)');
    taskPage('Recover transport image', [el('p', 'Extract complete synchronized archive groups into a new directory under an existing parent. The recovered archive sets are then verified and can be used in Recover.'), image.label, output.label, expected.label], 'Review recovery', async () => {
        transportFormCurrent(workspace);
        const args = { image: transportRequired(image.input, 'Transport image directory'), output: transportRequired(output.input, 'Recovered archive groups directory') };
        if (expected.input.value.trim()) args.expected_volume = expected.input.value.trim();
        await reviewAndRun('transport_read', args, result => showTransportResult(result, 'Transport groups recovered and verified'));
    });
    setDialogOperation('transport_read', () => { const args = { image: image.input.value.trim(), output: output.input.value.trim() }; if (expected.input.value.trim()) args.expected_volume = expected.input.value.trim(); return args; });
});
function inspectTapeTask(trigger, target) {
    const device = field('Tape device');
    contextTask(target, 'Inspect native tape', [el('p', 'Query the explicit Linux non-rewinding /dev/nstN device. No rewind or payload write is requested. A status query can consume the recovered-error count reported by the driver. Access to the device and required kernel privileges are needed.', 'review-note'), device.label],
        'Inspect device', 'tape_inspect', () => ({ device: transportRequired(device.input, 'Tape device') }), result => showTransportResult(result, 'Native tape observation'), trigger);
}
$('tape-inspect').onclick = safe(() => inspectTapeTask($('tape-inspect'), 'transport-inspector'));
$('media-tape-inspect').onclick = safe(() => inspectTapeTask($('media-tape-inspect'), 'media-transport-inspector'));
function nativeTapeForm(capture) {
    const workspace = workspaceVersion, device = field('Tape device'), drive = field('Drive serial'), medium = field('Cartridge serial'), experimental = checkbox('Enable this experimental native operation'), image = field('Transport image directory'), blank = checkbox('Designate a new empty cartridge'), output = field('Capture image directory'), maximum = field('Maximum tape bytes', '', 'number'), rewind = checkbox('Rewind before capture'), expected = field('Expected recorded volume ID (optional)');
    const body = [el('p', capture ? 'Read a bounded sequential image from one explicitly identified Linux tape device. Reading changes tape position. Choose a new image directory and an explicit maximum payload size.' : 'Write a complete verified transport image to one explicitly identified new empty cartridge. The source image must have a matching successful creation or content-verification event in this workspace.'), device.label, drive.label, medium.label];
    if (capture) body.push(output.label, maximum.label, expected.label, rewind.label);
    else body.push(image.label, blank.label);
    body.push(experimental.label, el('p', 'These choices apply only to this operation. After interruption, inspect the device and recorded evidence before requesting another reviewed operation.', 'review-note'));
    taskPage(capture ? 'Capture native tape' : 'Write native tape', body, capture ? 'Review capture' : 'Review tape write', async () => {
        transportFormCurrent(workspace);
        if (!experimental.input.checked) throw new Error('Explicitly enable this experimental native operation.');
        const args = { device: transportRequired(device.input, 'Tape device'), expected_drive_serial: transportRequired(drive.input, 'Drive serial'), expected_medium_serial: transportRequired(medium.input, 'Cartridge serial'), experimental: true };
        if (capture) {
            args.output = transportRequired(output.input, 'Capture image directory');
            args.max_bytes = transportBytes(maximum.input, 'Maximum tape bytes', 10240);
            args.rewind = rewind.input.checked;
            if (expected.input.value.trim()) args.expected_volume = expected.input.value.trim();
        } else {
            if (!blank.input.checked) throw new Error('Explicitly designate a new empty cartridge.');
            args.image = transportRequired(image.input, 'Transport image directory'); args.blank_medium = true;
        }
        await reviewAndRun(capture ? 'tape_capture' : 'tape_write', args, result => showTransportResult(result, capture ? 'Native capture evidence' : 'Native write evidence'));
    });
    setDialogOperation(capture ? 'tape_capture' : 'tape_write', () => {
        const args = { device: device.input.value.trim(), expected_drive_serial: drive.input.value.trim(), expected_medium_serial: medium.input.value.trim(), experimental: experimental.input.checked };
        if (capture) { args.output = output.input.value.trim(); args.max_bytes = maximum.input.value.trim() ? transportBytes(maximum.input, 'Maximum tape bytes', 10240) : null; args.rewind = rewind.input.checked; if (expected.input.value.trim()) args.expected_volume = expected.input.value.trim(); }
        else { args.image = image.input.value.trim(); args.blank_medium = blank.input.checked; }
        return args;
    });
}
$('tape-write').onclick = safe(() => nativeTapeForm(false));
$('tape-capture').onclick = safe(() => nativeTapeForm(true));
function stagingRetentionDialog(build) {
    const workspace = workspaceVersion, action = select('Staging retention action', (build.state === 'RETIRED' ? [['undo', 'Undo retirement'], ['reclaim', 'Permanently reclaim retired staging']] : [['retire', 'Retire to reversible quarantine'], ['undo', 'Undo retirement'], ['reclaim', 'Permanently reclaim retired staging']]), build.state === 'RETIRED' ? 'undo' : 'retire'), minimum = field('Minimum qualifying independent copies', '', 'number'), ids = field('Qualifying replica IDs', '', 'text', 'Comma or space separated recorded replica IDs. Each is fully verified; distinct directory names do not establish independent storage.'), permanent = checkbox('I accept permanent removal of this staged set after fresh replica verification'), note = el('p', undefined, 'review-note');
    minimum.input.step = '1'; minimum.input.min = '1';
    const show = () => { const undo = action.input.value === 'undo', reclaim = action.input.value === 'reclaim'; minimum.label.hidden = ids.label.hidden = undo; permanent.label.hidden = !reclaim; permanent.input.checked = false; note.textContent = reclaim ? 'Reclaim permanently removes inventoried staging bytes after current replica and ownership checks. It cannot be undone. Source files are outside this operation.' : undo ? 'Undo restores this owned quarantined set to its original staging path after current identity checks. It does not overwrite another directory.' : 'Retire moves the owned set to reversible quarantine. It frees no disk capacity; retained replicas are checked against the explicit policy first.'; };
    action.input.addEventListener('change', show); show();
    taskPage('Staging retention', [el('p', build.id + ' · ' + build.path, 'path'), action.label, note, minimum.label, ids.label, permanent.label, el('p', 'Use replica IDs from Stored copies. Copies on the same observed filesystem as staging do not satisfy an independent-copy policy. Automatic eviction remains disabled.', 'muted')], 'Review retention', () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen retention review.');
        const args = { build_id: build.id, action: action.input.value };
        if (args.action !== 'undo') {
            const count = Number(minimum.input.value), replicas = ids.input.value.trim().split(/[\s,]+/).filter(Boolean);
            if (!Number.isSafeInteger(count) || count < 1) throw new Error('Choose an explicit minimum of at least one qualifying copy.');
            if (!replicas.length || new Set(replicas).size !== replicas.length) throw new Error('Choose distinct recorded replica IDs.');
            Object.assign(args, { minimum_copies: count, replica_ids: replicas });
        }
        if (args.action === 'reclaim' && !permanent.input.checked) throw new Error('Explicitly accept permanent staging removal before reviewing reclamation.');
        return reviewAndRun('staging_retire', args, result => { const out = clear($('staging-result')); out.append(el('h3', 'Staging retention: ' + result.state), exactRecord(result, 'Retention and replica verification evidence')); });
    });
    setDialogOperation('staging_retire', () => {
        const args = { build_id: build.id, action: action.input.value };
        if (args.action !== 'undo') Object.assign(args, { minimum_copies: minimum.input.value.trim() ? Number(minimum.input.value) : null, replica_ids: ids.input.value.trim().split(/[\s,]+/).filter(Boolean) });
        return args;
    });
}
function boundedPage(container, offset, count, load) {
    container.hidden = !count && offset === 0;
    clear(container).append(el('span', count ? `${offset + 1}–${offset + count}` : 'No records on this page'));
    const previous = button('Previous', () => load(Math.max(0, offset - PAGE_SIZE))), next = button('Next', () => load(offset + PAGE_SIZE));
    previous.disabled = offset === 0; next.disabled = count < PAGE_SIZE; container.append(previous, next);
}
async function loadStagingPools(offset = 0) {
    const ticket = beginRead('staging-pools'), rows = await read('staging_pools', { limit: PAGE_SIZE, offset });
    if (!currentRead('staging-pools', ticket)) return;
    if (!Array.isArray(rows)) throw new Error('The service did not return a staging pool page.');
    stagingPoolOffset = offset;
    const list = clear($('staging-pool-list'));
    for (const pool of rows) {
        const card = el('article', undefined, 'pool-card'), actions = el('div', undefined, 'toolbar');
        actions.append(el('h3', pool.label), button('Review pool build…', () => stagingBuildDialog(pool), 'primary'), button('Edit pool…', () => stagingPoolDialog(pool)), button('Reservations', () => stagingReservations(pool)));
        card.append(actions, el('p', pool.id + ' · revision ' + pool.revision + ' · retained staging', 'path'));
        card.append(reportTable(['Disk', 'Staging directory', 'Additional reserve', 'Binding'], pool.members.map(member => [member.destination_label, member.root, size(member.reserve), member.needs_rebind ? 'Reconnect required' : 'Checked again at review'])));
        list.append(card);
    }
    $('staging-pools').classList.toggle('has-records', !!rows.length);
    if (!rows.length) list.append(el('p', 'Register the staging disks under Destinations, then create a pool. Direct single-directory builds remain available above.', 'empty'));
    boundedPage($('staging-pool-pages'), offset, rows.length, loadStagingPools);
}
async function stagingPoolDialog(pool = null, guided = false, draft = null) {
    const workspace = workspaceVersion, opened = dialogVersion;
    const first = await destinationPage();
    if (workspace !== workspaceVersion || opened !== dialogVersion) return;
    const eligible = row => row.kind === 'disk' && row.enabled;
    function addDisk() {
        capture();
        const saved = {label:label.input.value, members};
        return destDialog(result => {
            if (workspace !== workspaceVersion) return;
            if (result.kind === 'disk' && result.enabled && !members.has(result.id))
                members.set(result.id, {subdir:'Archivist-staging', reserve:0});
            return stagingPoolDialog(pool, guided, saved);
        }, true);
    }
    const label = field('Staging pool label', draft ? draft.label : pool ? pool.label : 'Archive staging');
    const body = el('div', undefined, 'pool-member-editor'), members = draft ? draft.members : new Map();
    const unavailable = [];
    for (const member of pool ? pool.members : []) {
        if (member.registered_disk === 0 || (!first.more && !first.rows.some(disk => disk.id === member.volume_id && eligible(disk)))) {
            unavailable.push(member.destination_label);
        }
        if (!draft) members.set(member.volume_id, { subdir: member.subdir || '', reserve: member.reserve, needs_rebind: member.needs_rebind });
    }
    let fields = [];
    function capture() {
        for (const row of fields) {
            if (!row.chosen.input.checked) members.delete(row.id);
            else members.set(row.id, { subdir: row.subdir.input.value, reserve: row.reserve.input.value, needs_rebind: row.needs_rebind });
        }
    }
    function render(page) {
        capture(); fields = []; clear(body);
        destinationPages(body, page, render);
        if (unavailable.length) body.append(el('p', 'Re-register unavailable members before editing this pool. ' + unavailable.join(', '), 'error'));
        for (const disk of page.rows.filter(eligible)) {
            const old = members.get(disk.id), chosen = checkbox('Use ' + disk.label, !!old);
            const subdir = field('Subdirectory for ' + disk.label, old ? old.subdir : 'Archivist-staging');
            const reserve = field('Extra reserve for ' + disk.label + ' · bytes', old ? old.reserve : 0), row = el('fieldset');
            reserve.input.inputMode = 'numeric';
            row.append(el('legend', disk.label), chosen.label, el('p', disk.id + ' · ' + disk.path, 'path'), subdir.label, reserve.label);
            if (old && old.needs_rebind) row.append(el('p', 'The old root needs reconnection. Review this disk and supply its intended relative subdirectory.', 'review-note'));
            const enable = () => { subdir.input.disabled = reserve.input.disabled = !chosen.input.checked; };
            chosen.input.addEventListener('change', enable); enable();
            body.append(row); fields.push({ id: disk.id, chosen, subdir, reserve, needs_rebind: old && old.needs_rebind });
        }
        if (!fields.length) body.append(el('p', 'No enabled staging disks on this page.', 'muted'));
        return fields.length ? fields[0].chosen.input : null;
    }
    if (!first.more && !first.rows.some(eligible) && !pool && !draft) return addDisk();
    render(first);
    function poolArguments() {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed. Reopen the staging pool.');
        if (!label.input.value.trim()) throw new Error('Enter a pool label.');
        if (unavailable.length) throw new Error('Re-register unavailable members before editing this pool.');
        capture();
        if (!members.size) throw new Error('Choose at least one staging disk.');
        const args = { label: label.input.value.trim(), members: Array.from(members, ([id, member]) => {
            const reserve = exactBytes(String(member.reserve).trim());
            if (!member.subdir.trim()) throw new Error('Enter a relative staging subdirectory for ' + id + '.');
            return { destination_id: id, subdir: member.subdir.trim(), reserve };
        }) };
        if (pool) Object.assign(args, { pool_id: pool.id, expected_revision: pool.revision });
        return args;
    }
    taskPage(pool ? 'Edit staging pool' : guided ? 'Choose staging disks' : 'Create staging pool', [
        label.label, el('p', 'Choose the disks to use. Folders on the same filesystem share one space budget. You can adjust placement before building.', 'muted'),
        button('Add a staging disk…', addDisk), body], guided ? 'Save and plan placement' : 'Save pool', async () => {
        const args = poolArguments();
        const plan = S.plan;
        closeDialog();
        await work('staging_pool_save', args, async saved => {
            await loadStagingPools(0);
            if (guided && workspace === workspaceVersion && plan === S.plan && S.view === 'archive' && !copyView && !libraryView && !dialogOpen()) stagingBuildDialog(saved, true);
        });
    });
    setDialogOperation('staging_pool_save', poolArguments);
}
function stagingPlacementReport(report) {
    const out = el('div', undefined, 'staging-placement-report');
    out.append(el('h3', 'Staging placement'), el('p', report.plan_id + ' · pool revision ' + report.pool_revision, 'path'));
    for (const row of report.placements || []) {
        const panel = spaceReview(row.destination_label || row.label || row.volume_id, row.output, row.used, row.available_bytes, 'Complete packages include required directory metadata and sidecars. Reused packages are read back before acceptance.');
        const packageCount = Array.isArray(row.packages) ? row.packages.length : row.packages_count;
        const reuse = Array.isArray(row.packages) && Array.isArray(row.reusable) ? row.reusable.filter(id => row.packages.includes(id)).length + ' recorded reusable objects' : 'reuse counts are recorded in the exact placement evidence';
        panel.append(el('p', packageCount + ' packages · ' + reuse, 'muted'));
        panel.append(exactRecord({ package_ids: row.packages, package_count: packageCount, package_ids_omitted: !!row.packages_omitted, reusable_count: row.reusable_count, capacity_domain: row.capacity_domain, binding: row.binding }, 'Package selection and capacity domain')); out.append(panel);
    }
    if ((report.offline_members || []).length) out.append(el('p', report.offline_members.length + ' pool members are offline or changed. They do not contribute available capacity.', 'review-note'));
    if (report.retained_plan_reservation_bytes > 0) {
        out.append(el('p', 'This plan still reserves ' + size(report.retained_plan_reservation_bytes) + ' outside this placement. Check the reservations before releasing any unfinished work.', 'review-note'));
    }
    if ((report.unallocated || []).length) out.append(el('p', 'Not allocated: ' + report.unallocated.join(', ') + '. Attach the pinned disks, free capacity, or revise the selection before building.', 'error'));
    out.append(el('p', report.basis || 'Current identities and capacity are checked again at execution.', 'muted'));
    return out;
}
// Keep only explicit exceptions. Pages are loaded from the saved plan, so a
// disconnected source is never opened just to change its staging destination.
function placementEditor(pool, plan, invalidate, current) {
    const panel = el('details', undefined, 'group-placement'), body = el('div'), footer = el('div', undefined, 'pager');
    const choices = new Map(), summary = el('summary'), reset = button('Use automatic placement for all', () => clearChoices(true));
    let sequence = 0;
    function update() {
        summary.textContent = 'Choose disks for individual archives' + (choices.size ? ' · ' + choices.size + ' chosen' : '');
        reset.hidden = !choices.size;
    }
    async function load(offset) {
        const id = plan.value, ticket = ++sequence;
        const result = await read('packages', {plan_id:id, kind:'data', limit:PAGE_SIZE, offset});
        if (ticket !== sequence || id !== plan.value || !current()) return;
        const sources = new Map((result.sources || []).map(s => [s.snapshot_id, s.label]));
        clear(body);
        const destinations = [['', 'Automatic']].concat((pool.members || []).map(m => [m.volume_id, m.destination_label + ' · ' + m.root]));
        for (const row of result.packages) {
            const title = [sources.get(row.snapshot_id), row.anchor || 'Grouped files', row.id, size(row.logical_bytes)].filter(Boolean).join(' · ');
            const disk = select(title, destinations, choices.get(row.id) || '');
            disk.input.dataset.archive = row.id;
            disk.input.addEventListener('change', () => {
                if (ticket !== sequence || !current()) return;
                if (disk.input.value) choices.set(row.id, disk.input.value);
                else choices.delete(row.id);
                invalidate(); update();
            });
            body.append(disk.label);
        }
        boundedPage(footer, offset, result.packages.length, load);
    }
    function clearChoices(reload) {
        sequence++; choices.clear(); clear(body); clear(footer); invalidate(); update();
        if (reload && panel.open) return load(0);
    }
    panel.append(summary, el('p', 'Choose a disk only for archives you want to keep together. Their directory records travel with them. Other archives are placed automatically. Preview again after changing a disk.', 'muted'), body, footer, reset);
    panel.addEventListener('toggle', safe(() => panel.open && !body.children.length ? load(0) : null));
    plan.addEventListener('change', safe(() => clearChoices(true)));
    update();
    return {panel, values: () => choices.size ? {assignments: Array.from(choices)} : {}};
}
function stagingBuildDialog(pool, guided = false) {
    clear($('staging-result'));
    if (!S.plans.length) throw new Error('Create or load a saved plan before building into a pool.');
    const workspace = workspaceVersion, plan = select('Plan for staging pool', S.plans.map(record => [record.id, planLabel(record)]), S.plan || S.plans[0].id), selected = field('Staging package IDs (optional)', !guided && S.selected.size ? Array.from(S.selected).join(', ') : ''), preservation = preservationChoice('Staging preservation profile', defaultOption('defaults.build.preservation')), parity = field('Staging PAR2 redundancy · percent', defaultOption('defaults.build.parity_percent'), 'number'), accept = checkbox('Accept the selected observations’ recorded exclusions'), report = el('div'), sourcePanel = el('details'), sourceChoices = el('div', undefined, 'object-checks');
    let sourceChecks = [], sourcePlan = null;
    parity.input.step = '1'; parity.input.min = '0'; parity.input.max = '100'; let requestVersion = 0, opened;
    function invalidate() { requestVersion++; clear(report); preview.disabled = false; }
    const editor = placementEditor(pool, plan.input, invalidate, () => workspace === workspaceVersion && opened === activeFormContext);
    const choiceKey = () => JSON.stringify([editor.values(), plan.input.value, selected.input.value, preservation.input.value, parity.input.value, accept.input.checked, sourceChecks.filter(item => item[1].input.checked).map(item => item[0])]);
    const load = button('Load plan sources', async () => {
        const id = plan.input.value, version = ++requestVersion; load.disabled = true;
        try {
            const result = await read('packages', { plan_id: id, limit: 1 });
            if (workspace !== workspaceVersion || opened !== activeFormContext || id !== plan.input.value || version !== requestVersion) return;
            if (!Array.isArray(result.sources) || !result.sources.length) throw new Error('No source observations were returned for this plan.');
            sourceChecks = []; sourcePlan = id; clear(sourceChoices);
            for (const source of result.sources) {
                const choice = checkbox(source.label + ' · ' + source.root + ' · ' + source.snapshot_id); choice.input.setAttribute('aria-label', 'Staging source ' + source.snapshot_id);
                choice.input.addEventListener('change', () => { requestVersion++; clear(report); }); sourceChecks.push([source.snapshot_id, choice]); sourceChoices.append(choice.label);
            }
        } finally { load.disabled = false; }
    });
    sourcePanel.append(el('summary', 'Choose source observations for this pool build'), el('p', 'Load this plan’s recorded sources and check the observations to build now. Recorded paths do not prove availability. Clear package IDs when choosing sources.', 'muted'), load, sourceChoices);
    const args = async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen the pool build.');
        const amount = Number(parity.input.value), ids = packageIds(selected.input.value), snapshots = sourceChecks.filter(item => item[1].input.checked).map(item => item[0]), chosenKey = choiceKey();
        if (!Number.isInteger(amount) || amount < 0 || amount > 100) throw new Error('PAR2 redundancy must be a whole percentage from 0 to 100.');
        if (ids.length && snapshots.length) throw new Error('Choose package IDs or source observations, not both.');
        if (snapshots.length && sourcePlan !== plan.input.value) throw new Error('Reload source observations for the selected plan.');
        const value = { pool_id: pool.id, plan_id: plan.input.value, preservation: preservation.input.value, parity_percent: amount, accept_exclusions: accept.input.checked };
        Object.assign(value, editor.values());
        if (ids.length) value.packages = ids;
        else value.selection = await (snapshots.length ? sourcePackageSelection(value.plan_id, snapshots, () => workspace === workspaceVersion && opened === activeFormContext && chosenKey === choiceKey()) : frozenPackageSelection(value.plan_id, {}, () => workspace === workspaceVersion && opened === activeFormContext && chosenKey === choiceKey()));
        return value;
    };
    const preview = button('Preview placement', async () => {
        const version = ++requestVersion; preview.disabled = true;
        try { const values = await args(); delete values.accept_exclusions; const result = await work('staging_allocate', values); if (version === requestVersion && workspace === workspaceVersion && opened === activeFormContext) { clear(report).append(stagingPlacementReport(result)); if (result.selection) report.append(selectionSummary(result.selection)); } }
        finally { if (version === requestVersion) preview.disabled = false; }
    });
    for (const control of [plan, selected, preservation, parity, accept]) { control.input.addEventListener('input', invalidate); control.input.addEventListener('change', invalidate); }
    plan.input.addEventListener('change', () => { sourceChecks = []; sourcePlan = null; clear(sourceChoices); });
    const scope = el('details');
    scope.open = !guided || !!selected.input.value;
    scope.append(el('summary', 'Build only part of the plan or change preservation'), selected.label, sourcePanel, preservation.label, parity.label);
    taskPage('Build into staging pool', [el('p', pool.label + ' · revision ' + pool.revision, 'path'),
        plan.label, el('p', 'All archives are included by default. Each disk gets the directory records and recovery tools it needs.', 'muted'),
        scope, accept.label, editor.panel, preview, report], 'Review pool build', async () => reviewAndRun('staging_build', await args(), result => {
        view('archive'); const out = clear($('staging-result')); out.append(el('h3', 'Staging build: ' + result.state), el('p', (result.sets || []).length + ' archive sets retained. Create and verify separate destination copies next.'), exactRecord(result));
    })); opened = activeFormContext;
    setDialogOperation('staging_build', () => {
        const value = { pool_id: pool.id, plan_id: plan.input.value, preservation: preservation.input.value, parity_percent: Number(parity.input.value), accept_exclusions: accept.input.checked }, ids = packageIds(selected.input.value);
        if (ids.length) value.packages = ids; return Object.assign(value, editor.values());
    }, { draft: () => { const snapshots = sourceChecks.filter(item => item[1].input.checked).map(item => item[0]); return snapshots.length ? { selection_scope: 'sources', source_snapshot_ids: snapshots } : {}; } });
    if (guided) preview.click();
}
async function stagingReservations(pool, offset = 0) {
    const ticket = beginRead('staging-reservations'), rows = await read('staging_reservations', { pool_id: pool.id, limit: PAGE_SIZE, offset });
    if (!currentRead('staging-reservations', ticket)) return;
    const body = el('div'), pages = el('div', undefined, 'pager');
    body.append(el('p', pool.label + ' · recorded space claims and placement pins', 'muted'));
    body.append(reportTable(['Package', 'State', 'Reserved', 'Disk', 'Action'], rows.map(row => {
        const action = button('Release claim…', () => {
            taskPage('Release staging reservation', [el('p', row.package_id + ' · ' + row.id), el('p', 'Releases the reserved space and placement pin. Archive files remain owned and are not deleted. Later placement must still respect the existing archive directory.', 'review-note')], 'Release claim', async () => { closeDialog(); await work('staging_release', { reservation_ids: [row.id] }, () => stagingReservations(pool, offset)); });
            setDialogOperation('staging_release', { reservation_ids: [row.id] });
        }); action.disabled = row.state === 'BUILDING' || row.state === 'RELEASED';
        return [row.package_id, row.state, size(row.bytes), row.volume_id, action];
    })));
    boundedPage(pages, offset, rows.length, next => stagingReservations(pool, next)); body.append(pages);
    taskPage('Staging reservations', body, '', null); setDialogOperation('staging_reservations', { pool_id: pool.id, limit: PAGE_SIZE, offset });
}
async function volumeHistory(destination, offset = 0) {
    const ticket = beginRead('volume-history'), rows = await read('volume_history', { volume_id: destination.id, limit: PAGE_SIZE, offset });
    if (!currentRead('volume-history', ticket)) return;
    const body = el('div'), pages = el('div', undefined, 'pager');
    body.append(el('p', destination.label + ' · ' + destination.id, 'path'), el('p', 'Attachment records identify observed mount bindings. They are historical evidence; no physical cartridge reload or current readability is inferred.', 'muted'));
    body.append(reportTable(['Attached', 'Detached', 'Endpoint', 'Identity'], rows.map(row => [row.attached, row.detached || 'No detachment recorded', row.path, exactRecord(row.identity, 'Observed identity')])));
    boundedPage(pages, offset, rows.length, next => volumeHistory(destination, next)); body.append(pages); taskPage('Medium attachment history', body, '', null); setDialogOperation('volume_history', { volume_id: destination.id, limit: PAGE_SIZE, offset });
}
function registerArtifactsDialog(bundle = '') {
    const workspace = workspaceVersion, root = directoryField('Existing archive-set directory', bundle), selected = field('Existing set package IDs (optional)');
    taskPage('Register existing archive set', [root.label, selected.label, el('p', 'Fully reads and decodes the selected contents before recording their staging locations. The matching immutable plan must already exist in this workspace. Registration does not copy, modify, or adopt payloads by filename alone.', 'muted')], 'Verify and register', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen archive registration.');
        if (!root.input.value.trim()) throw new Error('Enter an archive-set directory.');
        const args = { bundle: root.input.value.trim() }, ids = packageIds(selected.input.value); if (ids.length) args.packages = ids;
        closeDialog(); await work('register_artifacts', args, result => { const out = clear($('artifact-registration-result')); out.append(el('h3', 'Archive locations recorded after verification'), el('p', (result.registered_packages || []).length + ' packages read back and registered.'), el('p', result.root, 'path'), exactRecord(result)); });
    });
    setDialogOperation('register_artifacts', () => { const args = { bundle: root.input.value.trim() }, ids = packageIds(selected.input.value); if (ids.length) args.packages = ids; return args; });
}
$('new-staging-pool').onclick = safe(() => stagingPoolDialog());
$('refresh-staging-pools').onclick = safe(() => loadStagingPools(0));
$('register-artifacts').onclick = () => registerArtifactsDialog();
// Archive fleet operations use the same immutable manifest and fresh review as the CLI.
function destinationName(id) {
    const row = S.destinations.find(item => item.id === id);
    return row ? row.label + ' · ' + row.id : id;
}
function batchReviewReport(review) {
    const out = el('section', undefined, 'batch-review');
    out.append(el('h3', review.label || 'Replication batch'), el('p', review.batch_id, 'path'));
    out.append(el('p', `${review.ready} ready · ${review.waiting} waiting · ${review.failed} failed · sequential execution`, review.waiting || review.failed ? 'review-note' : 'muted'));
    out.append(el('p', review.purpose === 'migrate' ? 'Byte-preserving migration: sealed package objects keep their encoding and metadata. Source archives remain retained.' : 'Duplicate sealed package objects. Every target has a separate readback; source archives remain retained.'));
    targetPanels(out, review.items || [], 'copy targets', item => {
        const source = item.source_evidence || {}, details = item.review || {}, panel = el('section', undefined, 'fleet-item');
        panel.append(el('h4', 'Target ' + (item.ordinal + 1) + ' · ' + destinationName(item.destination_id)), badge(item.state));
        panel.append(el('p', source.bundle || 'Recorded archive source', 'path'));
        if (details.target || details.path) panel.append(el('p', details.target || details.path, 'path'));
        panel.append(el('p', String(source.package_count === undefined ? 'Unknown' : source.package_count) + ' packages · ' + size(source.package_object_bytes) + ' sealed package objects'));
        if (item.required_bytes !== undefined) panel.append(el('p', 'Additional space: ' + size(item.required_bytes)));
        if (item.mode === 'verify') panel.append(el('p', 'Previously completed target: fresh readback is required before reuse. The original source may remain offline.', 'muted'));
        if (item.error) panel.append(el('p', item.error.code + ': ' + item.error.message, item.state === 'FAILED' ? 'error' : 'review-note'));
        return panel;
    });
    out.append(el('p', 'Missing resources retain waiting work. A target failure preserves completed copies and per-target evidence. Continuation requires another current review. Mounted LTFS copies need separate finalization and post-remount readback before retention eligibility.', 'muted'));
    return out;
}
async function loadBatches(offset = 0) {
    const ticket = beginRead('batches'), result = await read('batches', { limit: PAGE_SIZE, offset });
    if (!currentRead('batches', ticket)) return;
    batchOffset = offset; const out = clear($('batch-list')), rows = result.rows || [];
    if (!rows.length) out.append(el('p', 'No recorded replication batches on this page. Create a batch or review a saved manifest to begin.', 'empty'));
    else out.append(reportTable(['State', 'Batch', 'Last recorded update', 'Actions'], rows.map(row => {
        const actions = el('div', undefined, 'toolbar'); actions.append(button('Inspect batch', () => showBatch(row.id)));
        if (row.local_authority === 1) actions.append(button('Review and continue…', () => reviewBatch({ batch_id: row.id })));
        return [badge(row.state), row.label + ' · ' + row.id, row.updated, actions];
    })));
    pager($('batch-pages'), result.total || 0, offset, PAGE_SIZE, loadBatches);
}
async function batchHistory(id, offset = 0) {
    const ticket = beginRead('batch-history'), result = await read('batch_history', { batch_id: id, limit: PAGE_SIZE, offset });
    if (!currentRead('batch-history', ticket) || selectedBatch !== id) return;
    const rows = result.rows || [];
    clear($('batch-history')).append(reportTable(['Target', 'Attempt', 'State', 'Recorded', 'Result or failure'], rows.map(row => [
        row.arguments ? Number(row.arguments.ordinal) + 1 : row.id, row.arguments ? row.arguments.attempt : 'Unavailable', row.state, row.updated || row.created,
        row.details_omitted ? 'Details retained. Free memory and refresh this batch.' :
            row.error ? row.error.code + ': ' + row.error.message : row.result && row.result.path || 'Retained operation evidence'
    ])));
    pager($('batch-history-pages'), result.total || 0, offset, PAGE_SIZE, value => batchHistory(id, value));
}
async function showBatch(id) {
    selectedBatch = id; const ticket = beginRead('batch-details'), record = await read('batch', { batch_id: id });
    if (!currentRead('batch-details', ticket) || selectedBatch !== id) return;
    $('archive-fleet').open = true; $('batch-details').hidden = false; $('batch-title').textContent = record.label + ' · ' + record.state;
    const facts = clear($('batch-facts')), entries = record.items || [], manifest = record.manifest || {};
    facts.append(el('p', record.id, 'path'));
    if (record.details_omitted) facts.append(el('p', record.next_action, 'review-note'));
    else facts.append(el('p', `${entries.filter(item => item.state === 'COMPLETE').length} of ${entries.length} targets recorded complete. Each result retains its own verification evidence.`));
    if (record.needs_reconciliation || record.state === 'RUNNING') facts.append(el('p', 'Recorded running work may be interrupted. Check Jobs for the current worker; a historical state does not prove that an operation is still executing.', 'review-note'));
    if (record.local_authority !== 1) facts.append(el('p', 'Imported historical evidence. Create a new local batch with current destination registrations before copying.', 'review-note'));
    if (!record.details_omitted) facts.append(exactRecord(record, 'Exact batch and immutable manifest', true));
    targetPanels(clear($('batch-items')), entries, 'recorded targets', item => {
        const original = (manifest.items || [])[item.ordinal] || {}, source = original.source || {}, panel = el('section', undefined, 'fleet-item');
        panel.append(el('h4', 'Target ' + (item.ordinal + 1) + ' · ' + destinationName(item.destination_id)), badge(item.state), el('p', source.bundle || (original.intent || {}).bundle || '', 'path'));
        if (item.result) panel.append(el('p', item.result.path || '', 'path'), el('p', 'Copy: ' + (item.result.replica_id || 'see exact evidence') + ' · ' + ((item.result.verification || {}).state || 'inspect recorded verification'), 'muted'));
        if (item.error) panel.append(el('p', item.error.code + ': ' + item.error.message, item.state === 'FAILED' ? 'error' : 'review-note'));
        return panel;
    });
    const actions = clear($('batch-actions'));
    actions.append(button('Refresh this batch', () => showBatch(id)), button('Open Jobs', async () => { view('jobs'); await openJobs(); }));
    if (record.local_authority === 1) {
        actions.append(button('Review and continue…', () => reviewBatch({ batch_id: id })));
        if (!['COMPLETE', 'CANCELLED'].includes(record.state)) actions.append(button('Abandon remaining intent…', () => cancelBatchDialog(record)));
    }
    await batchHistory(id); if (currentRead('batch-details', ticket)) $('batch-details').focus();
}
function batchWorkerActive() {
    return S.tasks.some(job => job.action === 'batch_copy' && ['QUEUED', 'RUNNING', 'CANCEL_REQUESTED', 'PAUSE_REQUESTED'].includes(job.state));
}
async function planAndReviewBatch(args, current = () => true) {
    const workspace = workspaceVersion, opened = dialogVersion;
    const result = await work('batch_plan', args);
    if (workspace !== workspaceVersion || opened !== dialogVersion || !current()) {
        notice('The batch plan completed. Reopen the operation before confirming it.');
        return;
    }
    await reviewBatch({ manifest: result.manifest });
}
async function reviewBatch(args) {
    if (batchWorkerActive()) throw new Error('A replication batch is queued or running. Use Jobs to pause or cancel it and wait for the stopped state before reviewing another continuation.');
    await reviewAndRun('batch_copy', args, async result => {
        mediaChanged();
        view('copy'); await loadBatches(batchOffset); await showBatch(result.id);
        notice('Replication batch: ' + result.state + (result.execution_state === 'WAITING' ? ' · inspect waiting targets before continuing.' : ''));
    });
}
function cancelBatchDialog(record) {
    if (batchWorkerActive()) throw new Error('Use Jobs to pause or cancel the active replication worker first. Abandoning intent applies only after it has stopped.');
    const workspace = workspaceVersion;
    dialog('Abandon remaining batch intent', [el('p', record.label + ' · ' + record.id), el('p', 'Marks unfinished targets cancelled. Completed copies, sources, owned partials and all verification history stay in place. A future continuation still needs a new review.')], 'Abandon remaining intent', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen this batch.');
        if (batchWorkerActive()) throw new Error('A replication worker started. Stop it through Jobs before abandoning intent.');
        closeDialog(); await work('batch_cancel', { batch_id: record.id }, async result => { await loadBatches(batchOffset); await showBatch(result.id); });
    });
    setDialogOperation('batch_cancel', { batch_id: record.id });
}
async function batchDialog(seed = {}) {
    const workspace = workspaceVersion, opened = dialogVersion;
    const page = await destinationPage();
    if (workspace !== workspaceVersion || opened !== dialogVersion) return;
    const label = field('Batch label', 'Archive replication'), purpose = select('Batch purpose', [['duplicate', 'Duplicate archive copies'], ['migrate', 'Migrate without changing package bytes']], 'duplicate');
    const sourceKind = select('Batch source kind', [['bundle', 'Attached archive-set path'], ['catalogue_id', 'Recorded catalogue ID']], seed.catalogue_id ? 'catalogue_id' : 'bundle');
    const source = field('Batch source path or catalogue ID', seed.catalogue_id || seed.bundle || ''), destination = destinationPicker('Batch destination', page, true);
    const otherDestination = field('Registered destination ID'), scope = select('Batch package scope', [['all', 'All packages in this archive'], ['ids', 'Explicit package IDs'], ['receipt', 'Frozen package-selection receipt']], seed.selection ? 'receipt' : 'all');
    const packages = field('Batch package IDs'), selection = transportText('Frozen batch selection JSON', seed.selection ? JSON.stringify(seed.selection) : ''), scopeHelp = el('p', undefined, 'muted');
    const draft = [], keys = new Set(), draftList = el('div', undefined, 'batch-draft-items'), count = el('p', 'No targets added.', 'muted');
    const updateChoices = () => { otherDestination.label.hidden = destination.input.value !== ''; packages.label.hidden = scope.input.value !== 'ids'; selection.label.hidden = scope.input.value !== 'receipt'; scopeHelp.textContent = sourceKind.input.value === 'catalogue_id' ? 'A recorded catalogue supports all cached packages or explicit package IDs. Frozen workspace-selection receipts require an attached archive-set path.' : 'An attached archive-set path supports all packages, explicit package IDs or a frozen workspace-selection receipt.'; };
    for (const control of [destination, scope, sourceKind]) control.input.addEventListener('change', updateChoices); updateChoices();
    const key = item => JSON.stringify(canonicalArguments(item));
    const render = (offset = 0) => {
        clear(draftList); count.textContent = draft.length + ' exact copy items';
        const last = Math.max(0, Math.floor((draft.length - 1) / PAGE_SIZE) * PAGE_SIZE);
        const start = Math.min(offset, last);
        if (draft.length > PAGE_SIZE) {
            const pages = el('div', undefined, 'pager');
            pager(pages, draft.length, start, PAGE_SIZE, render);
            draftList.append(pages);
        }
        draft.slice(start, start + PAGE_SIZE).forEach((item, position) => {
            const index = start + position;
            const row = el('section'); row.append(el('strong', 'Target ' + (index + 1) + ' · ' + destinationName(item.destination)), el('p', item.bundle || item.catalogue_id, 'path'));
            row.append(el('p', item.selection ? 'Frozen selection: ' + item.selection.package_count + ' packages · ' + item.selection.selection_digest : item.packages ? item.packages.length + ' explicit packages plus required directory metadata' : 'All packages in this archive', 'muted'));
            row.append(button('Remove target ' + (index + 1), () => { keys.delete(key(item)); draft.splice(index, 1); render(start); })); draftList.append(row);
        });
    };
    const add = button('Add copy target', () => {
        const value = source.input.value.trim(), target = destination.input.value || otherDestination.input.value.trim();
        if (!value || !target) throw new Error('Enter the source and choose a registered destination before adding a target.');
        const item = { destination: target }; item[sourceKind.input.value] = value;
        if (scope.input.value === 'ids') { item.packages = packageIds(packages.input.value); if (!item.packages.length) throw new Error('Enter at least one package ID, or choose all packages explicitly.'); }
        if (scope.input.value === 'receipt') {
            if (sourceKind.input.value === 'catalogue_id') throw new Error('Frozen workspace-selection receipts require an attached archive-set path. For a recorded catalogue, choose all packages or explicit package IDs. Your selection has not been changed.');
            if (selection.input.value.length > 65536) throw new Error('The frozen selection receipt exceeds its 64 KiB bound.');
            try { item.selection = JSON.parse(selection.input.value); } catch (error) { throw new Error('Paste a valid frozen package-selection JSON receipt.'); }
            if (!item.selection || item.selection.format !== 'ArchivistPackageSelection/1') throw new Error('Use the complete ArchivistPackageSelection/1 receipt.');
        }
        const identity = key(item);
        if (keys.has(identity)) throw new Error('This exact source, target and selection are already in the batch.');
        keys.add(identity); draft.push(item); render(draft.length);
    });
    taskPage('Create replication batch', [label.label, purpose.label, el('p', 'Add each source/target pair, then review its exact package coverage, space and availability. Sources remain retained. Different folders can share one capacity budget.', 'muted'), sourceKind.label, source.label, destination.label, otherDestination.label, scope.label, scopeHelp, packages.label, selection.label, add, count, draftList], 'Plan and review batch', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen the batch.');
        if (!draft.length) throw new Error('Add at least one copy target.');
        if (!label.input.value.trim()) throw new Error('Enter a batch label.');
        const args = { label: label.input.value.trim(), purpose: purpose.input.value, copies: JSON.parse(JSON.stringify(draft)) };
        closeDialog();
        await planAndReviewBatch(args);
    });
    setDialogOperation('batch_plan', () => ({ label: label.input.value.trim(), purpose: purpose.input.value, copies: JSON.parse(JSON.stringify(draft)) }));
}
function savedBatchDialog() {
    const manifest = transportText('Saved batch manifest JSON', ''), workspace = workspaceVersion;
    taskPage('Review saved batch manifest', [el('p', 'Paste an ArchivistReplicationBatch/1 manifest or the complete CLI batch-plan result. Existing source and destination bindings are checked again; imported JSON grants no write permission.', 'muted'), manifest.label], 'Review saved batch', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen the manifest.');
        if (manifest.input.value.length > 1024 * 1024) throw new Error('The pasted document exceeds 1 MiB. Use the bounded batch manifest.');
        let record; try { record = JSON.parse(manifest.input.value); } catch (error) { throw new Error('Paste valid JSON from the batch plan.'); }
        if (record && record.manifest) record = record.manifest;
        if (!record || record.format !== 'ArchivistReplicationBatch/1') throw new Error('Use an ArchivistReplicationBatch/1 manifest.');
        await reviewBatch({ manifest: record });
    });
    setDialogOperation('batch_copy', () => { let record = manifest.input.value.trim() ? JSON.parse(manifest.input.value) : null; if (record && record.manifest) record = record.manifest; return { manifest: record }; });
}
async function loadCatalogues(offset = 0) {
    const ticket = beginRead('catalogues'), result = await read('catalogues', { limit: PAGE_SIZE, offset });
    if (!currentRead('catalogues', ticket)) return;
    catalogueOffset = offset; const out = clear($('catalogue-list')), rows = result.rows || [];
    if (!rows.length) out.append(el('p', 'No verified external archive catalogues on this page. Verify and catalogue an attached archive to keep its package records offline.', 'empty'));
    else out.append(reportTable(['Evidence', 'Archive location and ID', 'Last verified', 'Actions'], rows.map(row => {
        const actions = el('div', undefined, 'toolbar'); actions.append(button('Inspect recorded packages', () => cataloguePackages(row.id)), button('Create replication batch…', () => batchDialog({ catalogue_id: row.id })), button('Reverify catalogue…', () => catalogueAdoptDialog(row)));
        const location = el('div', operationVisible(row.root), 'path'), verified = el('time', localDate(row.verified));
        location.append(el('small', row.id)); verified.setAttribute('datetime', row.verified); verified.title = row.verified;
        return [badge(row.state), location, verified, actions];
    }), true));
    pager($('catalogue-pages'), result.total || 0, offset, PAGE_SIZE, loadCatalogues);
}
async function cataloguePackages(id, offset = 0) {
    beginRead('catalogue-members');
    selectedCatalogue = id; const ticket = beginRead('catalogue-packages'), result = await read('catalogue_packages', { catalogue_id: id, limit: PAGE_SIZE, offset });
    if (!currentRead('catalogue-packages', ticket) || selectedCatalogue !== id) return;
    $('archive-catalogues').open = true; $('catalogue-details').hidden = false; $('catalogue-title').textContent = 'Recorded packages · ' + id;
    const out = clear($('catalogue-package-list')); out.append(el('p', 'Offline catalogue evidence. No source payloads are read by this view; availability and freshness require a new verification.', 'muted'));
    out.append(catalogueMemberSearch(id));
    out.append(reportTable(['Package', 'Source namespace', 'Encoding', 'Preservation', 'Members', 'Logical bytes', 'Sealed objects'], (result.rows || []).map(row => [row.package_id, row.source_namespace, row.codec, row.preservation, row.members, size(row.logical_bytes), (row.objects || []).length]), true));
    pager($('catalogue-package-pages'), result.total || 0, offset, PAGE_SIZE, value => cataloguePackages(id, value)); $('catalogue-details').focus();
}
function catalogueMemberSearch(id) {
    const box = el('section'), results = el('div'), workspace = workspaceVersion;
    const query = field('Stored path prefix', '', 'text', 'Case sensitive, including the source namespace. Leave empty to browse from the start.');
    const filters = {
        query: field('Filename or path contains'),
        kind: select('Entry type', [['', 'All entries'], ['file', 'Files'], ['directory', 'Directories']], ''),
        min_bytes: field('Minimum size in bytes'), max_bytes: field('Maximum size in bytes'),
        since: field('Modified from (UTC)', '', 'date'), before: field('Modified before (UTC)', '', 'date'),
        sha256: field('Recorded SHA-256')
    };
    results.setAttribute('aria-live', 'polite');
    async function search(after = '') {
        const ticket = beginRead('catalogue-members'), prefix = query.input.value;
        const criteria = {};
        for (const key of Object.keys(filters)) if (filters[key].input.value) criteria[key] = filters[key].input.value;
        const current = () => currentRead('catalogue-members', ticket) && id === selectedCatalogue && prefix === query.input.value;
        let result, examined = 0, cursor = after;
        const status = el('p', 'Searching recorded names…');
        clear(results).append(status, button('Pause search', () => {
            beginRead('catalogue-members');
            clear(results).append(el('p', 'Search paused.'), button('Continue search', () => search(cursor)));
        }));
        while (current()) {
            try {
                result = await read('catalogue_members', { catalogue_id: id, prefix, after: cursor, limit: PAGE_SIZE, criteria });
            } catch (error) {
                if (!current()) return;
                clear(results).append(el('p', error.message, 'error'));
                return;
            }
            if (!current()) return;
            examined += result.examined || result.rows.length;
            if (result.rows.length || !result.next_after) break;
            if (result.next_after === cursor) throw new Error('Offline search did not advance. Reopen the catalogue.');
            cursor = result.next_after;
            status.textContent = 'Searched ' + examined + ' recorded names…';
        }
        if (!current()) return;
        clear(results).append(el('p', 'Last recorded at ' + operationVisible(result.root) + ' · ' + operationVisible(result.verified) + ' · ' + operationVisible(result.state), 'path'));
        results.append(el('p', 'These are recorded names. Check the attached archive before restoring. Package bytes include all sealed objects in that package. Shared packages count once. Other sets may be required.', 'muted'));
        if (result.rows.length) results.append(reportTable(['Stored path', 'Type', 'Modified (UTC)', 'File bytes', 'Package', 'Package bytes'], result.rows.map(row => {
            const path = el('div', operationVisible(row.name), 'path');
            if (!/[\r\n]/.test(row.name)) path.append(button('Add to collection restore', async () => {
                if (workspace !== workspaceVersion || id !== selectedCatalogue) throw new Error('Reopen this catalogue before selecting a path.');
                if ($('collection-mode').value === 'continue') throw new Error('A continuing session keeps its original selection. Choose a new restore session first.');
                const input = $('collection-members'), paths = restorePaths(input);
                if (!paths.includes(row.name)) paths.push(row.name);
                input.value = paths.join('\n');
                const required = $('collection-catalogues'), catalogues = restorePaths(required);
                if (!catalogues.includes(id)) catalogues.push(id);
                required.value = catalogues.join('\n');
                await navigateView('restore');
                $('collection-recovery').open = true; input.focus();
                notice('Stored path added. Enter the currently attached archive sets and review the selection before restoring.');
            }));
            else path.append(el('p', 'Use the command line for paths containing line breaks.'));
            if (row.sha256) path.append(exactRecord({ sha256: row.sha256, mtime_ns: row.mtime_ns }, 'Recorded file evidence', true));
            return [path, row.kind, row.modified_utc, row.kind === 'directory' ? '—' : byteLabel(row.size), row.package_id, byteLabel(row.package_object_bytes)];
        }), true));
        else results.append(el('p', after ? 'No further matches in this set.' : 'No matching names recorded in this set.'));
        if (result.next_after) results.append(button('Next recorded names', () => search(result.next_after)));
        if (after) results.append(button('First recorded names', () => search()));
    }
    const options = el('details');
    options.append(el('summary', 'Filter by type, size, date or SHA-256'));
    for (const control of [query, ...Object.values(filters)]) {
        control.input.addEventListener('input', () => { beginRead('catalogue-members'); clear(results); });
        if (control !== query && control !== filters.query) options.append(control.label);
    }
    box.append(filters.query.label, query.label, options, button('Find recorded names', () => search()), results);
    return box;
}
async function catalogueAdoptDialog(record = {}) {
    const workspace = workspaceVersion, opened = dialogVersion;
    if (record.id) {
        const ticket = beginRead('catalogue-reverify');
        const current = await read('catalogue', { catalogue_id: record.id });
        if (!currentRead('catalogue-reverify', ticket) || opened !== dialogVersion) return;
        if (!current || current.id !== record.id || !current.detail || typeof current.detail.label !== 'string') throw new Error('The current catalogue label could not be checked. Refresh the catalogue before verifying it again.');
        record = Object.assign({}, current, { label: current.detail.label, indexMembers: current.detail.indexed_members !== null });
    }
    const root = directoryField('Archive directory to catalogue', record.root || ''), label = field('Catalogue label', record.label || '');
    const names = checkbox('Keep an offline filename index', record.indexMembers !== false);
    const argumentsForCatalogue = () => {
        const args = { bundle: root.input.value.trim(), label: label.input.value.trim() };
        if (record.id) args.catalogue_id = record.id;
        if (!names.input.checked) args.index_members = false;
        return args;
    };
    taskPage(record.id ? 'Reverify external archive catalogue' : 'Verify and catalogue an external archive', [root.label, label.label, names.label, el('p', 'Indexing stores paths, sizes, dates and recorded hashes in the workspace. Clearing this option removes the previous name index for this set after successful verification. Package records remain available.', 'muted'), el('p', 'Reads and verifies the sealed catalogue, package contents and every required stream/parity object. Only successful verification records an offline catalogue. Source archives and their recovery helpers remain unchanged. This does not invent original source scans, plans or write approvals.', 'muted')], 'Verify and catalogue', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen archive adoption.');
        if (!root.input.value.trim()) throw new Error('Enter an archive-set directory.');
        const args = argumentsForCatalogue(); closeDialog();
        await work('catalogue_adopt', args, async result => {
            view(libraryView ? 'library' : 'copy'); $('archive-catalogues').open = true; await loadCatalogues(0); const out = clear($('catalogue-result'));
            out.append(el('h3', 'Catalogue verified'), el('p', result.catalogue_id, 'path'), el('p', result.packages + ' packages · ' + result.object_count + ' sealed objects recorded. Source files remain unchanged.'), exactRecord(result, 'Adoption verification evidence'));
            await cataloguePackages(result.catalogue_id);
        });
    });
    setDialogOperation('catalogue_adopt', argumentsForCatalogue);
}
$('new-batch').onclick = safe(() => batchDialog());
$('import-batch').onclick = safe(savedBatchDialog);
$('refresh-batches').onclick = safe(() => loadBatches(0));
$('batch-close').onclick = () => { selectedBatch = null; beginRead('batch-details'); beginRead('batch-history'); $('batch-details').hidden = true; };
$('adopt-catalogue').onclick = safe(() => catalogueAdoptDialog());
$('refresh-catalogues').onclick = safe(() => loadCatalogues(0));
$('catalogue-close').onclick = () => { selectedCatalogue = null; beginRead('catalogue-packages'); $('catalogue-details').hidden = true; };

async function archiveContext() {
    const visible = $('archive-context-facts'), plan = S.plan, ticket = beginRead('archive-context');
    if (!plan) { clear(visible).append(el('p', 'Create a plan from recorded source observations or inspect a portable plan. Existing independent recovery stays available.', 'empty')); return; }
    const record = await read('archive_overview', { plan_id: plan });
    if (!currentRead('archive-context', ticket) || S.plan !== plan) return;
    clear(visible).append(el('p', record.label + ' · ' + record.plan_id + ' · ' + record.state, 'path'),
        reportTable(['Recorded scope', 'Coverage'], [['Original observations', record.observations], ['Planned packages', record.planned_packages], ['Groups with recorded verified locations', record.verified_groups], ['Staging sets', record.staging_sets], ['Recorded copies linked to these builds', record.copies]]),
        el('p', record.next, 'review-note'), el('p', 'Recorded evidence is not a current media attachment or health check; use the relevant operation review.', 'muted'));
}
async function destinationPage(offset = 0) {
    const rows = await read('destinations', { limit: PAGE_SIZE + 1, offset });
    return { rows: rows.slice(0, PAGE_SIZE), offset, more: rows.length > PAGE_SIZE };
}
function visibleDestinations() {
    return { rows: S.destinations, offset: S.offsets.destinations || 0, more: S.more.destinations };
}
function useDestinations(page) {
    S.destinations = page.rows;
    S.offsets.destinations = page.offset;
    S.more.destinations = page.more;
}
function destinationPages(container, page, render) {
    if (!page.offset && !page.more) return;
    const pages = el('div', undefined, 'pager');
    const move = async offset => {
        if (pages.getAttribute('aria-busy') === 'true') return;
        const workspace = workspaceVersion, opened = dialogVersion;
        pages.setAttribute('aria-busy', 'true');
        try {
            const value = await destinationPage(offset);
            if (workspace !== workspaceVersion || opened !== dialogVersion || pages.isConnected === false) return;
            if (!value.rows.length && offset) throw new Error('The destination list changed. Reopen it to refresh.');
            // Replace the pager without pulling focus away from a later edit.
            const navigating = pages.contains(document.activeElement);
            const landing = render(value);
            if (navigating) {
                const target = landing || container.querySelector('.destination-range');
                if (target) target.focus();
            }
        } finally {
            pages.removeAttribute('aria-busy');
        }
    };
    const back = button('Previous destinations', () => move(Math.max(0, page.offset - PAGE_SIZE)));
    const next = button('Next destinations', () => move(page.offset + PAGE_SIZE));
    back.disabled = !page.offset; next.disabled = !page.more;
    const range = el('span', 'Destinations ' + (page.offset + 1) + '–' + (page.offset + page.rows.length), 'destination-range');
    range.tabIndex = -1;
    pages.append(back, range, next);
    container.append(pages);
}
function destinationPicker(title, first, manual = false, exclude = null) {
    const choice = select(title, [], ''), group = el('div'), pages = el('div');
    const input = choice.input;
    const render = page => {
        const selected = input.value;
        const previous = Array.from(input.children).find(option => option.value === selected);
        clear(input);
        const choices = page.rows.filter(row => row.id !== exclude);
        for (const row of choices) {
            const option = el('option', row.label + ' · ' + row.kind + ' · ' + row.path + (row.enabled ? '' : ' (unbound)'));
            option.value = row.id; input.append(option);
        }
        // Browsing another page must never substitute a different copy target.
        if (previous && selected && !page.rows.some(row => row.id === selected)) input.append(previous);
        if (manual) {
            const other = el('option', 'Enter another registered destination ID');
            other.value = ''; input.append(other);
        }
        input.value = previous ? selected : (choices.length ? choices[0].id : '');
        destinationPages(clear(pages), page, render);
        return input;
    };
    group.append(choice.label, pages);
    render(first);
    return { label: group, input };
}
function isTapeReplica(replica) {
    if (replica.destination_kind) return replica.destination_kind === 'ltfs';
    return S.destinations.some(destination => destination.id === replica.destination_id && destination.kind === 'ltfs');
}
function renderMediaOverview() {
    const out = clear($('media-overview'));
    const sources = Array.from(new Map(S.scans.filter(scan => scan.root).map(scan => [scan.root, scan])).values());
    out.append(el('h3', 'Recorded source roots'), el('p', 'Loaded observation page only. Paths do not establish current attachment or whole-volume protection; review the current policy separately.', 'muted'));
    if (sources.length) out.append(reportTable(['Source', 'Recorded path', 'Last loaded observation'], sources.map(scan => [scan.label, scan.root, scan.id])));
    else out.append(el('p', 'No recorded roots loaded.', 'empty'));
    out.append(el('h3', 'Recorded staging sets'));
    if (S.builds.length) out.append(reportTable(['Plan', 'Recorded location', 'State'], S.builds.map(build => [build.plan_id, build.path, build.state])));
    else out.append(el('p', 'No archive-set records loaded.', 'empty'));
    out.append(el('h3', 'Registered destinations'));
    destinationPages(out, visibleDestinations(), page => {
        useDestinations(page); renderMediaOverview();
    });
    if (!S.destinations.length) out.append(el('p', 'No registered destinations. Attach a suitable mounted disk or LTFS medium and review registration.', 'empty'));
    for (const d of S.destinations) {
        const row = el('section', undefined, 'destination-row');
        row.append(el('strong', d.label + ' · ' + d.kind), el('p', d.id + ' · ' + d.path, 'path'), el('p', d.enabled ? 'Bound record; current approval required for writes.' : 'Unbound historical registration.', 'muted'),
            button('Attachment history', () => volumeHistory(d)));
        out.append(row);
    }
}
$('archive-plan-select').onchange = safe(async () => { selectPlan($('archive-plan-select').value); await packages(); await archiveContext(); prefs(); });
$('archive-context-refresh').onclick = safe(archiveContext);
$('archive-context-packages').onclick = safe(() => navigateView('plan'));
$('archive-context-handoff').onclick = safe(exportHandoffTask);
$('archive-context-bind').onclick = safe(handoffTask);
$('media-register').onclick = () => destDialog(() => renderMediaOverview());
$('media-source-protection').onclick = safe(async () => { await navigateView('settings'); if (S.view === 'settings') await sourceMediaDialog(); });
$('media-staging-pools').onclick = safe(async () => { await navigateView('archive'); if (S.view === 'archive') { $('staging-pools').open = true; if (typeof $('staging-pools').scrollIntoView === 'function') $('staging-pools').scrollIntoView({block:'start'}); } });
$('media-prepare-images').onclick = () => $('transport-write').onclick();
$('media-native-write').onclick = () => nativeTapeForm(false);
$('media-native-capture').onclick = () => nativeTapeForm(true);
// Each disclosure owns its read. A closed panel must not delay the next
// step or make an unrelated list failure block access to an archive.
const archivePanels = [
    ['staging-pools', 'staging-pools', ['archive'], () => loadStagingPools(stagingPoolOffset)],
    ['archive-fleet', 'batches', ['copy'], () => loadBatches(batchOffset)],
    ['archive-catalogues', 'catalogues', ['copy', 'library'], () => loadCatalogues(catalogueOffset)],
    ['archive-history', 'history', ['archive', 'copy'], loadHistory]
];
for (const [id, , routes, load] of archivePanels) {
    $(id).addEventListener('toggle', safe(() => {
        if ($(id).open && routes.includes(activeRoute())) return load();
    }));
}
async function archiveView() {
    const ticket = beginRead('archive');
    // A page chosen while the main lists are loading takes precedence.
    const panels = archivePanels.filter(([id, , routes]) => $(id).open && routes.includes(activeRoute()))
        .map(([id, key, , load]) => {
            const page = beginRead(key);
            return () => $(id).open && currentRead(key, page) && load();
        });
    await Promise.all([loadList('builds'), loadList('replicas')]);
    if (!currentRead('archive', ticket)) return;
    renderBuilds(); renderReplicas(); archiveGuide();
    if (!libraryView) renderDestinations();
    if (!libraryView && !copyView) {
        if (S.plan && !temporaryPlan(S.plan)) panels.push(archiveContext);
        else clear($('archive-context-facts')).append(el('p', 'Choose a saved plan to see its recorded coverage.', 'empty'));
    }
    await Promise.all(panels.map(load => load()));
}
async function loadHistory() {
    const ticket = beginRead('history');
    const history = await read('history', { limit: 20 });
    if (!currentRead('history', ticket)) return;
    const hist = clear($('history-list'));
    if (history.some(entry => entry.details_omitted)) hist.append(historyBudgetNote());
    for (const h of history) {
        hist.append(el('p', `${h.created} · ${h.kind} · ${h.state}${h.error ? ' · ' + h.error.message : ''}`, h.state === 'FAILED' ? 'error' : ''));
        if (h.kind === 'compare_source' && h.result && h.result.format === 'ArchivistSourceComparison/1') hist.append(button('View comparison ' + h.id, () => { view('archive'); showSourceComparison(h.result); }));
    }
}
function renderDestinations() {
    const dests = clear($('destination-list'));
    if (!S.destinations.length) dests.append(el('p', 'No destinations registered. Choose Register destination to review a disk directory or mounted LTFS volume.', 'empty'));
    for (const d of S.destinations) {
        const row = el('div', undefined, 'destination-row');
        row.append(el('p', `${d.label} · ${d.kind} · ${d.enabled ? 'bound · writes require fresh approval' : 'unbound · read-only'}${d.media_id ? ' · medium ' + d.media_id : ''} · ${d.path}`, 'path'), button('Attachment history', () => volumeHistory(d)));
        if (d.enabled && d.kind === 'disk') {
            const details = el('details'); details.append(el('summary', 'Registration maintenance'), el('p', 'For an empty LTFS mount previously registered as a disk. Populated, referenced or changed destinations cannot use this correction.', 'muted'), button('Correct empty LTFS registration…', () => destinationRepairDialog(d)));
            row.append(details);
        }
        dests.append(row);
    }
    destinationPages(dests, visibleDestinations(), page => {
        useDestinations(page); renderDestinations();
    });
}
function destinationRepairDialog(destination) {
    if (!destination.enabled || destination.kind !== 'disk') throw new Error('Correction requires a currently bound disk registration. Refresh its current state.');
    const workspace = workspaceVersion, ack = checkbox('I understand that the mounted-LTFS adapter is experimental and not hardware-qualified');
    taskPage('Correct an empty LTFS registration', [el('p', destination.label + ' · ' + destination.id, 'path'), el('p', destination.path, 'path'), el('p', 'Use this only when an existing LTFS mount was registered as a disk. The review requires the original marker to be the only directory entry and no recorded archive or staging references. It changes the workspace registration, not files or media formatting.', 'muted'), ack.label], 'Review correction', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen the destination correction.');
        if (!ack.input.checked) throw new Error('Acknowledge the experimental mounted-LTFS adapter before review.');
        await reviewAndRun('destination_repair', { destination: destination.id, kind: 'ltfs', experimental: true });
    });
    setDialogOperation('destination_repair', () => ({ destination: destination.id, kind: 'ltfs', experimental: ack.input.checked }));
}
function destDialog(completed = null, staging = false) {
    const path = directoryField(staging ? 'Staging disk directory' : 'Destination directory');
    const label = field('Label', staging ? 'Staging disk' : 'Backup disk');
    const media = field('Cartridge barcode or disk ID (optional)');
    const kind = select('Adapter', [['disk', 'Disk directory'], ['ltfs', 'Mounted LTFS · Linux · experimental']], 'disk');
    const capacity = field('Capacity budget · GB (optional)');
    const reserve = field('Additional free-space reserve · GB', '0');
    const max = field('Maximum file size · GB (optional)');
    const ack = checkbox('I understand that the mounted-LTFS adapter is not hardware-qualified');
    const identity = el('div', undefined, 'plan-identity');
    identity.append(label.label, media.label);
    if (!staging) identity.append(kind.label);
    const limits = el('details'), sizes = el('div', undefined, 'plan-identity');
    sizes.append(capacity.label, reserve.label, max.label);
    limits.append(el('summary', 'Space reserve and size limits'),
        el('p', 'Leave the limits blank to use the available space. Set a smaller budget or reserve room for other files here.', 'field-help'), sizes);
    const isTape = () => !staging && kind.input.value === 'ltfs';
    function showAdapter() {
        ack.label.hidden = !isTape();
        if (!isTape()) ack.input.checked = false;
    }
    kind.input.addEventListener('change', showAdapter);
    showAdapter();
    function destinationArguments() {
        return {
            path: path.input.value, label: label.input.value,
            media_id: media.input.value.trim() || null, kind: kind.input.value,
            capacity: capacity.input.value.trim() ? mediaBytes(capacity.input.value) : null,
            max_file: max.input.value.trim() ? mediaBytes(max.input.value) : null,
            reserve: mediaBytes(reserve.input.value.trim() || '0'), experimental: isTape() && ack.input.checked
        };
    }
    const help = el('p', 'Choose a folder on the drive. After you confirm, Archivist can create the folder and save a small file that identifies the drive. You review the archive write separately.', 'muted');
    const fields = [help, path.label, inspectStorage(path.input, staging ? 'staging' : 'destination'),
        identity, ack.label, limits];
    taskPage(staging ? 'Add staging disk' : 'Register destination', fields, 'Review registration', async () => {
        if (!path.input.value.trim() || !label.input.value.trim()) throw new Error('Enter a destination directory and label.');
        await reviewAndRun('destination', destinationArguments(), typeof completed === 'function' ? completed : null);
    });
    setDialogOperation('destination', destinationArguments);
}
$('new-destination').onclick = destDialog;
function calibrateDialog(bundle = '') {
    const source = directoryField('Archive-set directory to calibrate', bundle);
    contextTask('calibration-panel', 'Measure a verified archive set', [source.label,
        el('p', 'Reads and decodes the archive set before recording compression measurements. The saved plan must exist in this workspace. Repeated measurements of the same artifact are counted once; plans and capacity limits are unchanged.', 'review-note')],
        'Verify and calibrate', 'calibrate', () => {
            if (!source.input.value.trim()) throw new Error('Enter an archive-set directory.');
            return { bundle: source.input.value };
        }, result => {
            const out = clear($('calibration-result')); out.append(el('h3', 'Compression evidence recorded'), el('p', `${result.recorded} new samples · ${result.already_recorded} already recorded · ${result.ignored_metadata_or_empty} directory or empty packages omitted.`), el('p', result.basis, 'muted'), exactRecord(result));
            notice('Calibration complete. Matching plan estimates can use these measured samples.');
        });
}
$('calibrate-set').onclick = () => calibrateDialog();
function replicaLifecycleDialog(replica, result = null) {
    if (!isTapeReplica(replica)) throw new Error('LTFS lifecycle controls require a replica registered with the mounted LTFS adapter.');
    const workspace = workspaceVersion, path = field('Current LTFS replica directory', replica.path), body = el('div');
    body.append(el('p', 'Replica ' + replica.id, 'path'));
    if (result) {
        body.append(el('h2', result.state === 'REPLICA_INDEX_FINALIZED' ? 'LTFS index finalization recorded' : result.state === 'REPLICA_DETACHED_OBSERVED' ? 'Absent mount recorded' : result.state));
        if (result.observed) body.append(ltfsObservation(result.observed));
        if (result.state === 'REPLICA_DETACHED_OBSERVED') body.append(el('p', 'The previous mount is absent according to native observations. Physical cartridge movement has not been observed.', 'review-note'));
        body.append(exactRecord(result, 'Recorded lifecycle outcome'));
    }
    const steps = el('ol');
    for (const text of ['Review and confirm index finalization while the LTFS volume is mounted writable.', 'Unmount using the installed LTFS or vendor procedure.', 'While the old filesystem is absent, record observed detachment here.', 'Remount the cartridge, preferably read-only for verification.', 'Review and run after-remount verification; inspect its observed evidence level.']) steps.append(el('li', text));
    body.append(steps, path.label, el('p', 'These controls never eject or mount media automatically. Each index sync and readback needs its own current review. A context label or note cannot replace native volume, index and mount observations.', 'review-note'));
    const current = () => { if (workspace !== workspaceVersion) throw new Error('Workspace changed; reopen the LTFS lifecycle.'); if (!path.input.value.trim()) throw new Error('Enter the current LTFS replica directory.'); return Object.assign({}, replica, { path: path.input.value.trim() }); };
    body.append(button('Review index finalization…', () => { const selected = current(); return reviewAndRun('replica_finalize', { replica_id: selected.id, path: selected.path, adapter: 'ltfs-sync-xattr-v1' }, outcome => replicaLifecycleDialog(selected, outcome)); }), button('Record detached mount', async () => {
        const selected = current(); closeDialog(); await work('replica_detached', { replica_id: selected.id }, outcome => replicaLifecycleDialog(selected, outcome));
    }), operationDetailsButton('replica_detached', { replica_id: replica.id }, { label: 'record detached mount', preserveForm: true }), button('Verify after remount…', () => replicaVerifyDialog(current(), 'after_remount')), button('Lifecycle history', () => replicaHistory(replica.id)));
    taskPage('LTFS copy lifecycle', body, '', null); setDialogOperation('replica_finalize', () => ({ replica_id: replica.id, path: path.input.value.trim(), adapter: 'ltfs-sync-xattr-v1' }));
}
function replicaVerifyDialog(replica, initialKind = 'readback') {
    const path = field('Current replica directory', replica.path), kind = select('Verification context', [['readback', 'Current readback'], ['after_remount', 'After remount · native evidence checked for LTFS'], ['independent_readback', 'Independent readback · operator declared']], initialKind), note = field('Verification note (optional)');
    taskPage('Verify recorded copy', [el('p', replica.id), path.label, kind.label, note.label, el('p', 'For LTFS, an after-remount result is promoted only when completed index finalization and independently observed mount/index evidence agree with full readback. An unchanged mount remains mounted readback. Physical reload or independent-drive labels alone are operator declarations. This operation never rebinds a destination for writes.', 'muted')], 'Review verification', () => reviewAndRun('replica_verify', { replica_id: replica.id, path: path.input.value, kind: kind.input.value, note: note.input.value }, result => {
        const verification = result.verification, degraded = verification.parity_state === 'DEGRADED';
        showRecovery(verification, 'recovery-result', path.input.value); const observed = durabilityEvidence(result); if (observed) $('recovery-result').append(observed);
        notice('Replica contents verified · ' + (result.durability && result.durability.level || result.kind.replace(/_/g, ' ')) + ' · separate event recorded.' + (degraded ? ' PAR2 protection is degraded.' : '') + (verification.metadata_loss ? ' Metadata loss recorded.' : ''), degraded || !!verification.metadata_loss);
        return replicaHistory(replica.id);
    }));
    setDialogOperation('replica_verify', () => ({ replica_id: replica.id, path: path.input.value, kind: kind.input.value, note: note.input.value }));
}
function historyBudgetNote() {
    return el('p', 'Some reports are too large for the available memory. The original records are saved. Free memory and reopen History to see more details.', 'review-note');
}
async function replicaHistory(replicaId, offset = 0, existing = null) {
    if (!existing && dialogOpen() && surfaceKind === 'task') {
        suspendTask(); view('copy');
    }
    const context = existing || openContextPanel('replica-history-panel', 'Replica verification history', []);
    if (!context.current()) return;
    if (!existing) {
        selectedReplicaHistory = replicaId; renderReplicas();
        context.onClose = () => { selectedReplicaHistory = null; renderReplicas(); };
    }
    if (context.loading && context.loading.parentElement === context.content) context.content.removeChild(context.loading);
    const ticket = beginRead('replica-history'), status = el('p', 'Reading recorded verification events…', 'muted');
    context.loading = status;
    status.setAttribute('role', 'status');
    const origin = document.activeElement;
    context.content.append(status);
    let result;
    try { result = await read('replica_history', { replica_id: replicaId, limit: PAGE_SIZE, offset }); }
    catch (error) {
        if (context.current() && currentRead('replica-history', ticket)) { status.textContent = error.message; status.className = 'error'; }
        throw error;
    }
    if (!currentRead('replica-history', ticket) || !context.current()) return;
    const body = el('div'), pages = el('div', undefined, 'pager');
    body.append(el('p', replicaId), el('p', 'Events are evidence from individual runs. Native LTFS finalization, observed detachment and corroborated post-remount readback remain separate steps. An operator context alone does not establish physical tape qualification.', 'muted'));
    if (result.rows.some(row => row.result && row.result.verification && row.result.verification.parity_state === 'DEGRADED')) body.append(el('p', 'A listed readback found degraded PAR2 protection. Its payload contents passed, but missing or corrupt repair sidecars still need attention.', 'error'));
    if (result.rows.some(row => row.details_omitted)) body.append(historyBudgetNote());
    body.append(reportTable(['Recorded', 'Operation state', 'Operation / context', 'Preservation / durability evidence', 'Operator note'], result.rows.map(row => {
        const value = row.result || {}, verification = value.verification, durability = value.durability;
        let evidence = verification ? (verification.metadata_loss ? 'Metadata loss recorded. ' : '') + (verification.parity_state === 'DEGRADED' ? 'Degraded PAR2 protection' : verification.parity_state === 'VERIFIED' ? 'PAR2 hashes verified' : verification.parity_state === 'NOT_PRESENT' ? 'No PAR2 sidecars' : 'See exact verification record') : 'No completed verification evidence';
        if (value.state === 'REPLICA_INDEX_FINALIZED') evidence = 'Index finalization recorded; a later mount transition and readback are still required.';
        else if (value.state === 'REPLICA_DETACHED_OBSERVED') evidence = 'Previous mount absence observed; physical reload not established.';
        if (durability) evidence += durability.level === 'POST_REMOUNT_READBACK' ? ' Post-remount readback corroborated by native volume/index and mount evidence.' : ' Mounted readback only.';
        const context = ({ replica_finalize: 'Index finalization', replica_detached: 'Observed detachment', copy: 'Copy retry', batch_item: 'Batch recheck' })[row.kind] || String((row.arguments || {}).kind || 'readback').replace(/_/g, ' ');
        return [row.created, row.state, context, row.details_omitted ? 'Report retained in workspace' : evidence, (row.arguments || {}).note || (row.error && row.error.message) || ''];
    })));
    if (!result.total) body.append(el('p', 'No additional verification events. The original copy receipt remains separate.', 'empty'));
    pager(pages, result.total, offset, PAGE_SIZE, n => replicaHistory(replicaId, n, context)); body.append(pages, exactRecord(result), operationDetailsButton('replica_history', { replica_id: replicaId, limit: PAGE_SIZE, offset }, { current: context.current }));
    clear(context.content).append(body); context.loading = null;
    if (S.view === 'archive' && (!origin || !document.documentElement.contains(origin))) context.heading.focus();
}
function healthTask(trigger, target) {
    const device = field('Device path'), tool = select('Health query tool', [['smartctl', 'smartctl · SMART or tape statistics'], ['sg_logs', 'sg_logs · read-only SCSI logs']], 'smartctl'), tape = checkbox('This is a tape drive'), deviceType = field('smartctl device type (optional)'), timeout = field('Query timeout · seconds', '15', 'number');
    timeout.input.min = '1'; timeout.input.max = '120';
    tool.input.addEventListener('change', () => { deviceType.input.disabled = tool.input.value !== 'smartctl'; });
    const args = () => {
        if (!device.input.value.trim()) throw new Error('Enter one explicit device path.');
        const seconds = Number(timeout.input.value);
        if (!Number.isFinite(seconds) || seconds <= 0 || seconds > 120) throw new Error('Choose a timeout above 0 and at most 120 seconds.');
        const value = { device: device.input.value, tool: tool.input.value, tape: tape.input.checked, timeout: seconds };
        if (tool.input.value === 'smartctl' && deviceType.input.value.trim()) value.device_type = deviceType.input.value.trim();
        return value;
    };
    contextTask(target, 'Observe one explicit device', [device.label, tool.label, tape.label, deviceType.label, timeout.label, el('p', 'Choose the exact operating-system device path. No device discovery or automatic tape query is performed. Read-only queries can wake a device. TapeAlert is not fetched because reading it can clear pending alerts; raw observations do not imply an overall health pass.', 'review-note')],
        'Read device health', 'drive_health', args, result => {
            for (const id of ['health-result', 'media-health-result']) {
                const out = clear($(id));
                out.append(el('h3', 'Device observation · ' + String(result.status || 'unknown').replace(/_/g, ' ')), el('p', result.device + ' · ' + result.tool), el('p', result.health_passed === true ? 'The tool reported a passing health field for this observation.' : result.health_passed === false ? 'The device reported a failing health field. Review the evidence below.' : 'No overall device health verdict was established.', result.health_passed === false ? 'error' : 'muted'));
                if (result.observed_at) out.append(el('p', 'Observed: ' + result.observed_at, 'muted'));
                for (const warning of result.warnings || []) out.append(el('p', warning, 'review-note'));
                if (result.capability && result.capability.status !== 'AVAILABLE') out.append(el('p', 'Tool capability: ' + result.capability.status + '. Check tools and install or configure the selected executable.', 'error'));
                if (result.error) out.append(el('p', typeof result.error === 'string' ? result.error : result.error.message || JSON.stringify(result.error), 'error'));
                out.append(exactRecord(result));
            }
            notice('Device observation: ' + result.status, ['ERROR', 'WARNING', 'MISSING', 'UNSUPPORTED'].includes(result.status));
        }, trigger);
}
$('drive-health').onclick = () => healthTask($('drive-health'), 'health-panel');
$('media-health').onclick = () => healthTask($('media-health'), 'media-health-panel');
function copyDialog(bundle, selection = null, target = null, replica = null) {
    const receipt = selection && selection.selection, binding = selection && selection.allocation_binding;
    if (selection && (receipt ? !validSelection(receipt, selection.plan_id) || !binding || binding.format !== 'ArchivistAllocatedGroup/1' || binding.source_bundle !== bundle
        || binding.plan_id !== selection.plan_id || binding.plan_fingerprint !== receipt.plan_fingerprint
        || binding.selection_digest !== receipt.selection_digest || binding.measurement_basis !== 'measured'
        || binding.medium_label !== selection.medium || binding.payload_verified !== false || binding.execution_approved !== false
        : !selection.plan_id || !Array.isArray(selection.packages) || !selection.packages.length || selection.packages.some(id => !/^P\d{6,}$/.test(id)))) throw new Error('The medium does not contain a complete supported package selection. Calculate fit again.');
    if (!target && !S.destinations.length) { destDialog(disk => copyDialog(bundle, selection, disk && disk.id, replica)); return; }
    const count = selection ? receipt ? receipt.package_count : selection.packages.length : null;
    const workspace = workspaceVersion, dest = target ? select('Destination', [[target, selection ? selection.medium : destinationName(target)]], target) : destinationPicker('Destination', visibleDestinations(), false, replica && replica.destination_id),
        source = directoryField('Archive-set directory', bundle), packages = field(receipt ? 'Frozen package selection' : 'Package IDs (optional)', receipt ? `${count.toLocaleString()} packages · ${receipt.criteria.selection_id}` : selection ? selection.packages.join(', ') : '', 'text', receipt ? 'Exact membership is resolved from its immutable workspace reference, including every required metadata package.' : 'Comma or space separated. Include the complete per-medium selection from Check fit on media; empty selects the full archive set.');
    if (target) dest.input.disabled = true;
    if (selection) source.input.disabled = packages.input.disabled = true;
    const context = selection ? el('p', `${selection.medium}: ${count.toLocaleString()} packages including required directory metadata. This exact selection and archive-set path are retained from the measured allocation. ${target ? 'Review the assigned destination below.' : 'Choose the mounted destination below.'} No tape is loaded automatically.`, 'review-note') : el('p', 'Copy the whole set to the destination below. To split it across drives, use Check fit on media before copying.', 'muted');
    const subset = el('details');
    subset.open = !!selection;
    subset.append(el('summary', selection ? 'Recorded allocation' : 'Copy selected archives only'), packages.label);
    const body = [context, source.label, dest.label];
    if (replica) body.unshift(el('p', 'Reading stored copy ' + replica.id + '. If the disk moved, choose its current archive-set directory. Archivist checks the disk marker and receipt before copying.', 'review-note'));
    if (!selection && !target) body.push(button('Add a destination…', () => destDialog(disk => copyDialog(source.input.value, null, disk.id, replica))));
    body.push(subset);
    const saved = S.builds.find(item => item.path === bundle && item.state === 'COMPLETE');
    if (!selection && saved) {
        const forecast = resourcePanel('Estimate for this complete set', () => ({ build_id: saved.id }));
        const match = () => { forecast.hidden = source.input.value !== bundle || !!packages.input.value.trim(); };
        source.input.addEventListener('input', match); packages.input.addEventListener('input', match);
        match(); body.push(forecast);
    }
    if (receipt) body.push(selectionSummary(receipt));
    body.push(el('p', 'Archivist reads the copy back and checks it. Keep the staged set until you have tested recovery. Tape finalization is separate.', 'muted'));
    const current = () => workspace === workspaceVersion && (!selection || S.plan === selection.plan_id);
    function copyArguments() {
        const args = { bundle: selection ? bundle : source.input.value, destination: dest.input.value };
        if (receipt) args.selection = receipt;
        else { const ids = selection ? selection.packages.slice() : packageIds(packages.input.value); if (ids.length) args.packages = ids; }
        if (selection) args.expected_plan_id = selection.plan_id;
        if (replica) args.source_replica_id = replica.id;
        return args;
    }
    taskPage('Copy verified artifacts', body, 'Review copy', () => {
        if (!current()) throw new Error('Plan or workspace changed. Reopen the copy selection.');
        if (!source.input.value.trim()) throw new Error('Enter the archive-set directory.');
        if (!dest.input.value || replica && dest.input.value === replica.destination_id) throw new Error('Choose or add a different destination for this copy.');
        return reviewAndRun('copy', copyArguments(), () => navigateView('copy'), current);
    });
    setDialogOperation('copy', copyArguments, { current });
}
function recoveryTitle(result) {
    if (!['RESTORED_VERIFIED', 'CONTENTS_VERIFIED'].includes(result.state)) return result.state || 'Recorded recovery result';
    const selection = result.scope === 'PARTIAL_PLAN' || result.scope === 'SELECTED_PACKAGES' || (result.member_paths || []).length;
    const subject = selection ? 'Selection' : result.scope === 'COMPLETE_PLAN' ? 'Full plan' : 'Archive contents';
    return subject + (result.state === 'RESTORED_VERIFIED' ? ' restored and verified' : ' verified');
}
function restoreMetadata(out, result, approvedDiscard = false) {
    const applied = result.metadata_application;
    const legacyDiscard = result.metadata_loss && approvedDiscard && result.xattrs_discarded === undefined &&
        !applied && !result.native_metadata_representation;
    if (result.xattrs_discarded || legacyDiscard) {
        out.append(el('p', 'Metadata loss accepted. You chose to discard user xattrs for this restore.', 'error'));
    } else if (result.metadata_loss && (!applied || applied.state !== 'DEGRADED') &&
               result.native_metadata_representation !== 'DISCARDED') {
        out.append(el('p', 'This restore reported metadata loss. Check the original recovery record for details.', 'error'));
    }
    if (!applied || applied.state === 'NOT_REQUESTED') return;
    out.append(el('h3', 'Destination metadata observations'));
    if (applied.read_only_reconciliation) out.append(el('p', 'Checked the existing restore without changing it.', 'muted'));
    if (applied.state === 'DEGRADED') out.append(el('p', 'File contents passed verification. The destination could not reproduce every recorded timestamp or requested permission mode exactly.', 'error'));
    const modes = applied.permissions_requested || applied.modes_checked ?
        (applied.modes_checked || 0) + ' permission modes checked, ' + (applied.mode_mismatches || 0) + ' different.' :
        'Permission checks were not requested.';
    out.append(el('p', (applied.timestamps_checked || 0) + ' timestamps checked, ' + (applied.timestamp_mismatches || 0) + ' different. ' + modes, 'muted'));
    if (Array.isArray(applied.examples) && applied.examples.length) {
        const rows = applied.examples.map(item => {
            const mode = item.field === 'mode';
            const display = value => mode && Number.isInteger(value) ? '0' + value.toString(8).padStart(3, '0') : value;
            const field = mode ? 'Permissions (octal)' : item.field === 'mtime_ns' ? 'Modified (ns)' : item.field;
            return [operationVisible(item.path), field, display(item.expected), display(item.observed)];
        });
        out.append(reportTable(['Path', 'Metadata field', 'Recorded', 'Observed'], rows, true));
    }
    const omitted = applied.examples_omitted;
    if (omitted) out.append(el('p', omitted + ' further metadata difference' + (omitted === 1 ? '' : 's') + ' included in the counts.', 'muted'));
}
function recoveryNotice(result, title) {
    const loss = result.metadata_loss || result.xattrs_discarded || result.native_metadata_representation === 'DISCARDED' ||
        (result.metadata_application && result.metadata_application.state === 'DEGRADED');
    const degraded = result.parity_state === 'DEGRADED';
    notice(title + (loss ? ' · metadata loss' : '') + (degraded ? ' · degraded PAR2 protection' : ''), !!loss || degraded);
}
function showRecovery(r, target = 'recovery-result', source = null, approvedDiscard = false) {
    const out = clear($(target)), title = recoveryTitle(r);
    out.hidden = false; out.dataset.state = r.state || '';
    out.append(el('h2', title));
    if (r.output) out.append(el('p', 'Restored to ' + r.output, 'path'));
    if (source) out.append(el('p', 'Archive folder · ' + source, 'path'));
    out.append(el('p', `${r.packages} ${r.packages === 1 ? 'package' : 'packages'} · ${r.members} ${r.members === 1 ? 'entry' : 'entries'} · ${size(r.logical_bytes)}`));
    if (r.archive_set_scope === 'PARTIAL_PLAN') out.append(el('p', 'This archive set covers only part of the plan. Use Recover across archive sets to include the other parts.', 'review-note'));
    if (r.metadata_completeness) out.append(el('p', recoveryMetadataText(r), r.metadata_completeness === 'complete' ? 'muted' : 'review-note'));
    restoreMetadata(out, r, approvedDiscard);
    if (r.parity_state === 'DEGRADED') out.append(el('p', 'PAR2 protection is degraded: a sidecar is missing or corrupt. Intact payload contents passed this run, but repair protection is incomplete. Keep the exact evidence and repair the sidecars before copying.', 'error'));
    else if (r.parity_state === 'VERIFIED') out.append(el('p', 'PAR2 sidecar lengths and SHA-256 hashes verified. This does not test a hypothetical future repair.', 'muted'));
    else if (r.parity_state === 'NOT_PRESENT') out.append(el('p', 'No PAR2 sidecars are present.', 'muted'));
    if (r.publication_state && r.publication_state !== 'NOT_REQUIRED') out.append(el('p', 'Replica publication: ' + r.publication_state, r.publication_state === 'COMMITTED' ? 'muted' : 'error'));
    const native = nativeMetadataResult(r); if (native) out.append(native);
    out.append(exactRecord(r, 'Exact verification and preservation evidence', true));
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(out);
    if (target === 'archive-verification-result' && source) {
        out.append(button('Recover from this set', () => { view('restore'); setRecoverySource(source, r.catalogue_sha256); }, 'primary'));
        if (S.view === 'archive' && typeof out.scrollIntoView === 'function') out.scrollIntoView({ block: 'nearest' });
    }
    recoveryNotice(r, title);
}
function clearRecoverySelection() {
    S.recoveryPackages = null;
    $('recovery-selection').textContent = $('recover-source').value ? 'All packages selected.' : 'All packages by default.';
    $('clear-recovery-selection').hidden = true;
}
function resetRecoverySearch() {
    beginRead('recovery');
    clearRecoverySelection(); S.recoverySearch = null; S.recoveryOffset = 0; $('restore-members').value = '';
    $('restore-paths').open = false; restorePathSummary();
    $('use-recovery-matches').disabled = true;
    for (const id of ['recovery-search-summary', 'recovery-space', 'recovery-matches', 'recovery-pages', 'recovery-result']) clear($(id));
}
$('restore-storage-inspector').append(inspectStorage($('recover-output'), 'restore'));
function copyCatalogue(row) {
    return row.readback_recorded && row.detail && row.detail.verification && row.detail.verification.catalogue_sha256;
}
function buildRecoveryArgs(row) {
    const digest = row.detail && row.detail.catalogue_sha256;
    return digest ? { bundle: row.path, expect_catalogue_sha256: digest } : { bundle: row.path };
}
// A removable set may come back on a different mount. Keep its identity
// through path edits until the operator explicitly chooses another set.
let recoveryCatalogue = null;
function expectRecoveryCatalogue(digest) {
    recoveryCatalogue = digest || null;
    const label = $('recovery-expected');
    label.textContent = digest ? 'Required catalogue · ' + digest.slice(0, 12) + '…' : '';
    label.title = digest || '';
    $('recovery-match').hidden = !digest;
}
function bindRecovery(args) {
    if (recoveryCatalogue) args.expect_catalogue_sha256 = recoveryCatalogue;
    return args;
}
function resetRecoveryInput() {
    beginRead('recovery-verification');
    $('recovery-result').hidden = true; resetRecoverySearch();
    const output = $('recover-output');
    output.value = ''; output.dispatchEvent(new Event('input'));
    $('restore-mode').checked = $('restore-discard-xattrs').checked = false;
    delete $('restore-native-metadata').dataset.userChoice;
    syncOperationChoices();
}
function setRecoverySource(path, digest = null) {
    $('recovery-records').open = false;
    for (const id of ['recover-query', 'recover-kind', 'recover-min', 'recover-max', 'recover-packages']) $(id).value = '';
    $('recover-match').value = 'substring';
    $('recover-source').value = path;
    expectRecoveryCatalogue(digest);
    resetRecoveryInput();
}
$('recover-source').addEventListener('input', resetRecoveryInput);
$('recovery-change').onclick = () => { setRecoverySource(''); $('recover-source').focus(); };
async function recoveryRecords(kind, offset = 0) {
    const id = 'recover-' + kind, ticket = beginRead(id), copies = kind === 'replicas';
    const list = clear($(id)), pages = clear($(id + '-pages'));
    list.append(el('p', 'Loading…'));
    const rows = await read(kind, { limit: PAGE_SIZE, offset });
    if (!currentRead(id, ticket)) return;
    clear(list);
    if (!rows.length && !offset) list.append(el('p', copies ? 'No recorded copies.' : 'No staged sets.', 'muted'));
    for (const row of rows) {
        const digest = copies ? copyCatalogue(row) : buildRecoveryArgs(row).expect_catalogue_sha256;
        const scope = copies ? digest && row.detail.verification.archive_set_scope : row.state;
        const usable = /^[0-9a-f]{64}$/.test(digest) && (copies || ['COMPLETE', 'PARTIAL_PLAN'].includes(scope));
        const line = el('div', undefined, 'toolbar'), info = el('div', undefined, 'grow');
        info.append(el('strong', row.path, 'path'));
        const coverage = scope === 'PARTIAL_PLAN' ? 'Part of the plan' : scope === 'COMPLETE_PLAN' || scope === 'COMPLETE' ? 'Full plan' : row.state;
        info.append(el('p', (usable ? coverage : 'Unavailable · ' + row.state) + ' · ' + localDate(row.created), 'muted'));
        const warning = copies && row.readback_recorded && copyWarning(row);
        if (warning) info.append(el('p', warning, 'review-note'));
        line.append(info);
        if (usable) {
            const choose = button(copies ? 'Use copy' : 'Use staged set', () => {
                if (!currentRead(id, ticket)) throw new Error('Reopen the recorded sets before choosing a location.');
                setRecoverySource(row.path, digest); $('recover-source').focus();
            });
            choose.setAttribute('aria-label', choose.textContent + ' ' + row.path);
            line.append(choose);
        }
        list.append(line);
    }
    boundedPage(pages, offset, rows.length, next => recoveryRecords(kind, next));
}
$('recovery-records').addEventListener('toggle', safe(() => {
    if ($('recovery-records').open) return Promise.all([recoveryRecords('replicas'), recoveryRecords('builds')]);
}));
function invalidateRecoverySearch() {
    beginRead('recovery'); S.recoverySearch = null; $('use-recovery-matches').disabled = true;
    for (const id of ['recovery-search-summary', 'recovery-space', 'recovery-matches', 'recovery-pages']) clear($(id));
}
for (const id of ['recover-query', 'recover-match', 'recover-kind', 'recover-min', 'recover-max', 'recover-packages']) {
    $(id).addEventListener('input', invalidateRecoverySearch); $(id).addEventListener('change', invalidateRecoverySearch);
}
function recoverySearchArgs() {
    const bundle = $('recover-source').value, query = $('recover-query').value.trim(), args = { bundle, query, mode: $('recover-match').value || 'substring' };
    if (!bundle) throw new Error('Enter the archive-set directory first.');
    if (!query && args.mode === 'subtree') throw new Error('Subtree matching requires an explicit archive path. Use contains matching for a filter-only search.');
    if ($('recover-kind').value) args.kind = $('recover-kind').value;
    const min = optionalBytes($('recover-min').value, 'Minimum'), max = optionalBytes($('recover-max').value, 'Maximum');
    if (min !== null) args.min_bytes = min;
    if (max !== null) args.max_bytes = max;
    if (min !== null && max !== null && min > max) throw new Error('Minimum bytes cannot exceed maximum bytes.');
    const ids = packageIds($('recover-packages').value);
    if (ids.length) args.package_ids = ids;
    if (!query && !args.kind && min === null && max === null && !ids.length) throw new Error('Enter a path/name or choose a member-kind, size or package filter.');
    return bindRecovery(args);
}
$('clear-recovery-selection').onclick = clearRecoverySelection;
function recoveryMetadataText(result) {
    if (result.metadata_completeness === 'complete') return 'Required directory metadata is available.';
    if (result.metadata_completeness === 'missing') return `Directory metadata is incomplete; missing packages: ${(result.missing_metadata_package_ids || []).join(', ') || 'not identified'}. Empty directories or their metadata may be absent.`;
    return 'Original directory metadata completeness is unknown for this archive set. Full directory recovery is not established by this search.';
}
function recoverySelectionText(result) {
    const summary = result.selection_summary;
    if (!summary) return '';
    let text = `Matches: ${summary.matched_members} members (${size(summary.matched_logical_bytes)}). Whole-package extraction: ${summary.whole_package_members} members (${size(summary.whole_package_logical_bytes)}), including ${summary.additional_members} additional members.`;
    if (summary.required_tools && summary.required_tools.length) text += ' Required decoder: ' + summary.required_tools.join(', ') + '.';
    if (summary.missing_tools && summary.missing_tools.length) text += ' Missing decoder tools: ' + summary.missing_tools.join(', ') + '.';
    return text;
}
async function findRecovery(offset = 0) {
    const args = recoverySearchArgs(), identity = JSON.stringify(args), ticket = beginRead('recovery');
    notice('Searching recorded member manifests…');
    const r = await work('recovery_find', Object.assign({}, args, { offset, limit: PAGE_SIZE }));
    if (!currentRead('recovery', ticket)) return;
    let current; try { current = JSON.stringify(recoverySearchArgs()); } catch (error) { return; }
    if (current !== identity) return;
    if (r.catalogue_sha256) expectRecoveryCatalogue(r.catalogue_sha256);
    S.recoverySearch = Object.assign({}, r, { bundle: args.bundle, query: args.query, identity: JSON.stringify(recoverySearchArgs()) }); S.recoveryOffset = offset;
    const rows = clear($('recovery-matches'));
    for (const m of r.rows) {
        const row = el('tr'), name = el('td', m.path, 'path');
        if (!/[\r\n]/.test(m.path)) name.append(button('Add to restore', () => {
            const input = $('restore-members'), paths = restorePaths(input);
            if (!paths.includes(m.path)) paths.push(m.path);
            input.value = paths.join('\n');
            $('restore-paths').open = true; restorePathSummary();
            notice('Added to the restore selection. Review the paths below before restoring.');
        }));
        else name.append(el('p', 'Use the command line for paths containing line breaks.'));
        row.append(name, el('td', m.kind || 'file'), el('td', m.package_id), el('td', byteLabel(m.size)));
        rows.append(row);
    }
    storageMap('recovery-space', 'Matching logical bytes on this page', r.rows.map((m,i) => ({
        key: m.package_id + '/' + m.path, label: m.path, bytes: m.size, row: rows.children[i]
    })), pageScope(offset, r.rows.length, r.total), item => highlightStorageRow(rows, item.row));
    $('recovery-search-summary').textContent = `${r.total.toLocaleString()} matching entries. ${r.package_ids.length} available packages in this lookup. ${recoveryMetadataText(r)} ${recoverySelectionText(r)} Payload contents have not been verified by this search.`;
    $('use-recovery-matches').disabled = !r.package_ids.length;
    pager($('recovery-pages'), r.total, offset, PAGE_SIZE, findRecovery);
    notice('Manifest search complete. Choose matching packages or keep the full archive set selected.');
}
$('find-recovery').onclick = safe(() => findRecovery());
$('recover-query').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); safe(() => findRecovery())(); } });
$('use-recovery-matches').onclick = safe(() => {
    const result = S.recoverySearch;
    if (!result || result.identity !== JSON.stringify(recoverySearchArgs())) throw new Error('Run the search again before choosing its packages.');
    if (!result.package_ids.length) throw new Error('No matching packages.');
    S.recoveryPackages = { bundle: result.bundle, ids: [...result.package_ids] };
    $('recovery-selection').textContent = `${result.package_ids.length} complete packages selected. ${recoveryMetadataText(result)} Other members will also be restored unless you specify paths below. ${recoverySelectionText(result)}`;
    $('clear-recovery-selection').hidden = false;
});
function recoveryArgs() {
    const bundle = $('recover-source').value;
    if (S.recoveryPackages && S.recoveryPackages.bundle !== bundle) throw new Error('Archive set changed. Choose packages again or select all packages.');
    return bindRecovery(S.recoveryPackages ? { bundle, packages: S.recoveryPackages.ids } : { bundle });
}
$('verify-set').onclick = safe(() => {
    const args = recoveryArgs(); $('recovery-result').hidden = true;
    const ticket = beginRead('recovery-verification');
    return work('verify', args, result => {
        if (!currentRead('recovery-verification', ticket) || args.bundle !== $('recover-source').value) return;
        if (recoveryCatalogue && result.catalogue_sha256 !== recoveryCatalogue) return;
        if (result.catalogue_sha256) expectRecoveryCatalogue(result.catalogue_sha256);
        showRecovery(result, 'recovery-result', args.bundle);
    });
});
function restorePaths(input) {
    // Spaces are data. Only line separators delimit archive names.
    return Array.from(new Set(input.value.split(/\r?\n/).filter(Boolean)));
}
function restorePathSummary() {
    const count = restorePaths($('restore-members')).length;
    $('restore-path-summary').textContent = count ? 'Restore only ' + count + (count === 1 ? ' path' : ' paths') : 'Restore specific files or folders';
}
function restoreOptionSummary() {
    const policy = $('restore-native-metadata').value, options = [];
    if ($('restore-mode').checked) options.push('Apply permission bits');
    if (policy === 'portable') options.push('Portable export');
    if ($('restore-discard-xattrs').checked) options.push('Discard user attributes');
    if (policy === 'discard') options.push('Discard native metadata');
    const summary = $('restore-option-summary');
    summary.textContent = ['Permissions and metadata', ...options].join(' · ');
    summary.classList.toggle('review-note', policy === 'discard' || $('restore-discard-xattrs').checked);
}
$('restore-members').addEventListener('input', restorePathSummary);
for (const id of ['restore-mode', 'restore-discard-xattrs', 'restore-native-metadata']) $(id).addEventListener('change', restoreOptionSummary);
function restoreArgs() {
    const args = Object.assign({}, recoveryArgs(), { output: $('recover-output').value, permissions: $('restore-mode').checked, discard_xattrs: $('restore-discard-xattrs').checked, native_metadata: nativeMetadataPolicy('restore-native-metadata') });
    const paths = restorePaths($('restore-members'));
    if (paths.length) args.member_paths = paths;
    return args;
}
function collectionMode() {
    const resume = $('collection-mode').value === 'continue';
    $('collection-output-label').hidden = resume; $('collection-session-label').hidden = !resume; $('collection-options').hidden = resume;
    $('collection-mode-note').textContent = resume ? 'Continue uses the session’s original destination, package selection, permissions and native metadata policy, including any accepted metadata loss. Enter any newly attached archive sets; the session rechecks its retained files before reuse.' : 'The review identifies missing packages. Available packages can be verified into the private session; the final directory is published only when the selected coverage is complete.';
}
function collectionRestoreArgs() {
    const roots = Array.from(new Set($('collection-roots').value.split(/\r?\n/).map(value => value.trim()).filter(Boolean)));
    const args = { bundles: roots };
    if ($('collection-mode').value === 'continue') {
        const session = $('collection-session').value.trim(); if (!session) throw new Error('Enter the owned restore session directory from the earlier attempt.');
        args.session = session;
    } else {
        if (!roots.length) throw new Error('Enter at least one currently available archive set.');
        const output = $('collection-output').value.trim(); if (!output) throw new Error('Enter a new collection restore directory.');
        Object.assign(args, { output, permissions: $('collection-permissions').checked, discard_xattrs: $('collection-discard-xattrs').checked, native_metadata: nativeMetadataPolicy('collection-native-metadata') });
        const paths = restorePaths($('collection-members')); if (paths.length) args.member_paths = paths;
        const catalogues = restorePaths($('collection-catalogues')); if (catalogues.length) args.catalogue_ids = catalogues;
        const ids = packageIds($('collection-packages').value); if (ids.length) args.packages = ids;
    }
    return args;
}
function packagePreview(ids) {
    // Presentation only. The full list stays available in the exact record.
    const shown = ids.slice(0, 12);
    return shown.join(', ') + (ids.length > shown.length ? ' … and ' + (ids.length - shown.length) + ' more' : '');
}
function collectionMediaRequest(out, record) {
    const target = record.next_media;
    if (record.next_action) out.append(el('p', operationVisible(record.next_action), 'review-note'));
    if (target) {
        out.append(el('p', 'Collection ' + operationVisible(target.collection_id) + ' · plan ' + operationVisible(target.plan_id), 'path'));
        if (target.source_namespace) out.append(el('p', 'Source namespace: ' + operationVisible(target.source_namespace), 'path'));
        if (target.last_seen_root) out.append(el('p', 'Previously seen at ' + operationVisible(target.last_seen_root) + '. The attached set will be checked again.', 'path'));
    }
    const ids = record.missing_package_ids || [], ranges = record.missing_payload_ranges || [];
    if (ids.length) out.append(el('p', 'Missing package IDs: ' + packagePreview(ids), 'path'));
    if (ranges.length) {
        const first = ranges[0];
        out.append(el('p', 'Missing payloads: ' + first[0] + ' through ' + first[1] +
            (ranges.length > 1 ? ' · ' + (ranges.length - 1) + ' more ranges in the exact record' : ''), 'path'));
    }
}
function showCollectionRecovery(result) {
    const out = clear($('collection-result'));
    const partial = result.scope === 'PARTIAL_PLAN' || result.scope === 'SELECTED_PACKAGES' || (result.member_paths || []).length;
    const restored = partial ? 'Selection restored and verified' : 'Collection restored and verified';
    out.append(el('h3', result.published ? restored : 'Collection waiting for media'));
    out.append(el('p', result.packages + ' of ' + result.expected_packages + ' packages processed for this restore.', result.published ? 'good' : 'review-note'));
    if (partial) out.append(el('p', 'Only the requested selection and required metadata are included.', 'review-note'));
    out.append(el('p', 'Final destination: ' + result.output, 'path'), el('p', 'Owned session: ' + result.session, 'path'));
    showRetainedPartials(out, result.retained_partials);
    if (!result.published) {
        collectionMediaRequest(out, result);
        if (!result.next_action) out.append(el('p', 'Attach the missing archive sets and review this same session to continue.'));
        out.append(el('p', 'The final destination has not been published. The private session retains completed work.', 'muted'));
        notice('Collection recovery is waiting for required media.');
    } else {
        restoreMetadata(out, result);
        const native = nativeMetadataResult(result); if (native) out.append(native);
        recoveryNotice(result, restored);
    }
    out.append(exactRecord(result, 'Collection recovery evidence', true));
    $('collection-recovery').open = true;
    $('collection-session').value = result.session; $('collection-mode').value = 'continue'; collectionMode();
}
$('collection-mode').onchange = collectionMode;
$('collection-review').onclick = safe(() => reviewAndRun('collection_restore', collectionRestoreArgs(), showCollectionRecovery));
$('restore-set').onclick = safe(() => {
    const args = restoreArgs();
    $('recovery-result').hidden = true;
    return reviewAndRun('restore', args, null, () => explanationKey(restoreArgs()) === explanationKey(args));
});
$('source-bind').onclick = safe(async () => {
    const sources = await read('sources');
    if (!sources.length) throw new Error('No sources recorded.');
    const selected = S.scanRecord && S.scanRecord.source_id;
    const source = select('Source', sources.map(s => [s.id, `${s.label} · ${s.root}`]),
        sources.some(s => s.id === selected) ? selected : sources[0].id);
    const root = directoryField('Current root directory');
    const args = () => ({ source_id: source.input.value, root: root.input.value });
    const detail = 'Change the registered location. Builds still recheck each recorded file and any scan hashes.';
    taskPage('Bind source location', [source.label, root.label, el('p', detail, 'muted')],
        'Review binding', () => reviewRecord('bind', args(), detail, refresh));
    setDialogOperation('bind', args);
});
function sealedCopyTask(bundle) {
    const output = field('New complete checksum file');
    const args = () => ({ bundle, output: output.input.value.trim() });
    taskPage('Export complete sealed object checksums', [el('p', bundle, 'path'), el('p', 'Reads every stored object and compares its sealed SHA-256. Exports a GNU checksum list to a new ordinary file. This does not copy or decode archive payloads and is not a tape recipe.', 'review-note'), output.label], 'Review checksum export', () => reviewAndRun('sealed_copy_manifest', args(), result => notice('Checksums saved: ' + result.path + ' · ' + result.objects + ' objects. Verify any independent copy and run the sealed reader.')));
    setDialogOperation('sealed_copy_manifest', args);
}
function exportHandoffTask() {
    if (!S.plan) throw new Error('Choose a saved immutable plan.');
    const plan = S.plan, workspace = workspaceVersion, output = field('New portable plan file'),
        scope = select('Build selection', [['all', 'Entire saved plan'], ['selected', 'Checked package IDs and required directory metadata']], 'all'),
        preservation = preservationChoice('Preservation profile', defaultOption('defaults.build.preservation')), parity = field('PAR2 redundancy (%) · 0 disables', String(defaultOption('defaults.build.parity_percent')), 'number'),
        exclusions = checkbox('I accept the recorded exclusions for a future build');
    function args() {
        if (workspace !== workspaceVersion || S.plan !== plan) throw new Error('Workspace or plan changed; reopen export.');
        if (!output.input.value.trim()) throw new Error('Choose a new portable file path.');
        const criteria = scope.input.value === 'selected' ? { package_ids: Array.from(S.selected).sort() } : {};
        if (criteria.package_ids && !criteria.package_ids.length) throw new Error('Select packages explicitly or export the whole plan.');
        return { plan_id: plan, output: output.input.value.trim(), criteria, preservation: preservation.input.value, parity_percent: Number(parity.input.value), accept_exclusions: exclusions.input.checked };
    }
    taskPage('Export complete portable plan', [el('p', 'Includes every recorded plan member, directory metadata, exclusions and protected-source designations. No original payloads or execution approval. A receiving host must reobserve its own sources.', 'review-note'), output.label, scope.label, preservation.label, parity.label, exclusions.label], 'Review export', () => reviewAndRun('handoff_export', args(), result => notice('Portable plan exported: ' + result.path + ' · ' + result.counts.packages + ' complete packages · SHA-256 ' + result.sha256)));
    setDialogOperation('handoff_export', args);
}
$('export-handoff').onclick = safe(exportHandoffTask);
function ordinaryRestore(request) {
    const output = field('New recovery folder'), folder = el('div', undefined, 'directory-field');
    folder.append(output.label, folderButton(output.input, 'Recovered'));
    const args = () => Object.assign({}, request, { output: output.input.value, data_only: true });
    const scope = request.members.length ? request.members.length + ' selected files' : 'All supported entries';
    taskPage('Recover files from an archive', [
        el('p', request.input, 'path'), el('p', scope),
        el('p', 'Data only. Original timestamps, permissions, ACLs and extended attributes will be lost. Keep the archive for its metadata.', 'review-note'),
        folder, el('p', 'Choose a new folder. Review reads the selected files. Confirmation reads them again and checks the recovered bytes before publishing the folder.', 'muted')
    ], 'Review data-only restore', async () => {
        if (!output.input.value) throw new Error('Choose a new recovery folder.');
        await reviewAndRun('archive_restore', args(), result => notice('Readback verified · ' + result.files + ' files · ' + result.output));
    });
    setDialogOperation('archive_restore', args);
}
function ordinaryActions(panel, request, container, selected) {
    const scope = el('p'), receipt = el('div'), buttons = el('div', undefined, 'toolbar');
    const reference = field('Previous selection SHA-256 (optional)');
    const args = () => ({ input: request.input, format: container, members: Array.from(selected) });
    const verifyArgs = () => {
        const value = args(), expected = reference.input.value.trim();
        if (expected) value.expect_sha256 = expected;
        return value;
    };
    const verify = button('Check contents', async () => {
        const context = activeFormContext, frozen = verifyArgs(), ticket = beginRead('ordinary-verification');
        verify.disabled = true;
        clear(receipt).append(el('p', 'Reading files… Progress and cancellation are available in Jobs.'));
        try {
            const result = await work('archive_verify', frozen);
            if (context !== activeFormContext || !currentRead('ordinary-verification', ticket)) return;
            clear(receipt).append(el('h3', result.state === 'REFERENCE_MATCH' ? 'Reference matched' : 'Contents read'),
                el('p', result.files_hashed + ' files · ' + byteLabel(result.bytes_hashed)),
                el('p', result.integrity), el('p', 'Selection SHA-256'), el('code', result.selection_sha256, 'path'),
                exactRecord(result, 'File hashes and coverage'));
        } catch (error) {
            if (currentRead('ordinary-verification', ticket)) clear(receipt).append(el('p', error.message, 'error'));
        } finally { verify.disabled = false; }
    });
    const restore = button('Restore files…', () => ordinaryRestore(args()));
    const options = el('details');
    options.append(el('summary', 'Compare with a previous check'), reference.label);
    receipt.setAttribute('role', 'status');
    buttons.append(verify, operationDetailsButton('archive_verify', verifyArgs, { preserveForm: true }), restore);
    clear(panel).append(scope, buttons, options, receipt);
    function changed() {
        beginRead('ordinary-verification'); clear(receipt);
        scope.textContent = selected.size ? selected.size + ' files selected across pages' : 'All files · select individual rows to narrow the scope';
    }
    reference.input.addEventListener('input', changed);
    changed();
    return row => {
        if (row.kind !== 'file') return '—';
        const box = el('input');
        box.type = 'checkbox'; box.checked = selected.has(row.path);
        box.setAttribute('aria-label', 'Select ' + row.path);
        box.onchange = () => {
            if (box.checked && selected.size >= 1000) {
                box.checked = false; $('dialog-error').textContent = 'Select up to 1,000 files, or check the whole archive.'; return;
            }
            if (box.checked) selected.add(row.path); else selected.delete(row.path);
            changed();
        };
        return box;
    };
}
function openOrdinaryArchive() {
    const path = field('Archive file'), location = el('div', undefined, 'directory-field');
    location.append(path.label, folderButton(path.input, '', true));
    const format = select('Archive format', [['auto', 'Detect automatically'], ['tar', 'TAR · plain or compressed'], ['zip', 'ZIP · Store or Deflate'], ['7z', '7z · non-solid Copy or LZMA2, plain headers']], 'auto');
    const status = el('p', '', 'muted'), list = el('div'), navigation = el('div', undefined, 'pager');
    status.setAttribute('role', 'status');
    const actions = el('section'), selected = new Set();
    let position = null;
    const args = () => {
        const values = { input: path.input.value, format: format.input.value, limit: PAGE_SIZE };
        if (position) values.cursor = position;
        return values;
    };
    const reset = () => {
        beginRead('ordinary-archive');
        beginRead('ordinary-verification'); selected.clear(); clear(actions);
        position = null; clear(status); clear(navigation); clear(list);
        $('dialog-submit').textContent = 'List entries';
        $('dialog-error').textContent = '';
    };
    async function load() {
        const ticket = beginRead('ordinary-archive'), context = activeFormContext, request = args();
        if (!request.input) throw new Error('Choose or enter an archive file.');
        const current = () => currentRead('ordinary-archive', ticket) && context === activeFormContext &&
            dialogOpen() && request.input === path.input.value && request.format === format.input.value;
        if (!position) selected.clear();
        beginRead('ordinary-verification'); clear(actions); clear(list); clear(navigation); $('dialog-error').textContent = '';
        status.textContent = 'Checking the archive listing…';
        let result;
        try { result = await read('archive_open', request); }
        catch (error) {
            if (!current()) return;
            reset(); throw error;
        }
        if (!current()) return;
        const rows = result.entries, start = result.offset;
        status.textContent = result.dialect + ' · ' + byteLabel(result.logical_bytes) + ' logical · ' +
            (rows.length ? 'Entries ' + (start + 1) + '–' + (start + rows.length) + ' of ' + result.total : 'Empty archive');
        const method = row => {
            if (row.kind === 'directory') return '—';
            if (result.container === 'tar') return result.compression || 'Uncompressed';
            return row.metadata.compression_method === 0 ? 'Store' : 'Deflate';
        };
        const choose = ordinaryActions(actions, request, result.container, selected);
        if (result.compression) actions.append(el('p', 'Compressed TAR · Checking needs one full decode. Review and data-only restoration together need three full decodes. The plain TAR time estimate does not apply.', 'review-note'));
        else if (Number.isSafeInteger(result.files)) actions.append(resourcePanel('Estimate for the entire archive', () => ({
            ordinary: true, files: result.files, directories: result.total - result.files, logical_bytes: result.logical_bytes
        })));
        if (rows.length) list.append(reportTable(['Select', 'Path', 'Type', 'Logical size', 'Compression', 'Recorded metadata'], rows.map(row =>
            [choose(row), row.path, row.kind, size(row.bytes), method(row), exactRecord({ original: row.raw_name, metadata: row.metadata }, 'Inspect')])));
        if (start) navigation.append(button('First page', () => { reset(); return load(); }));
        position = result.next_cursor;
        $('dialog-submit').textContent = position ? 'Next entries' : 'Read again';
        status.tabIndex = -1; status.focus();
    }
    taskPage('Open an archive', [location, format.label, el('p', 'Each page rechecks the listing. Compressed TAR files require a full decode per page. Choose Check contents to hash selected files.', 'muted'), status, navigation, actions, list], 'List entries', load);
    path.input.addEventListener('input', reset);
    format.input.addEventListener('change', reset);
    setDialogOperation('archive_open', args);
}
$('open-ordinary-archive').onclick = safe(openOrdinaryArchive);

function handoffTask() {
    const path = field('Portable handoff file'), panel = el('div'), bind = button('Inspect portable file', async () => {
        const workspace = workspaceVersion, context = activeFormContext, value = path.input.value.trim();
        if (!value) throw new Error('Choose a complete portable handoff file on the current host.');
        const report = await work('handoff_inspect', { input: value });
        if (workspace !== workspaceVersion || context !== activeFormContext || !dialogOpen() || value !== path.input.value.trim()) return;
        const header = report.header, mappings = header.sources.map(source => [source, field('Current mounted directory for ' + source.snapshot_id)]),
            protection = header.protection.map(source => [source, field('Current protected root for ' + source.root)]),
            differences = checkbox('Explicitly accept receiving-host ordinary timestamp/mode differences when recorded bytes match'),
            unhashed = checkbox('Accept historical files without recorded content hashes only under the documented matching evidence rule');
        clear(panel).append(el('h3', header.plan.label), el('p', 'Complete control digest: ' + report.sha256, 'path'), el('p', 'Produced on ' + header.producer_host + ' · ' + report.counts.packages + ' packages · ' + report.counts.selected_members + ' selected members. No payloads or authority included.'));
        for (const [source, control] of mappings) panel.append(el('p', source.root + ' · ' + source.namespace, 'path'), control.label);
        if (protection.length) {
            panel.append(el('p', 'All designations and mapped source volumes must already be protected in this control workspace. To prepare a previously absent workspace safely, use the CLI handoff bind procedure before opening it.', 'review-note'));
            for (const [source, control] of protection) panel.append(el('p', source.root, 'path'), control.label);
        }
        panel.append(differences.label, unhashed.label, exactRecord(report, 'Complete portable report'),
            button('Review local reconciliation', () => {
                if (workspace !== workspaceVersion || context !== activeFormContext || path.input.value.trim() !== value) throw new Error('Input changed; inspect the current file again.');
                const bindings = { format: 'ArchivistHandoffBindings/1', sources: mappings.map(([source, control]) => ({ snapshot_id: source.snapshot_id, root: control.input.value.trim() })), protection: protection.map(([source, control]) => ({ original_root: source.root, root: control.input.value.trim() })) };
                if ([...bindings.sources, ...bindings.protection].some(item => !item.root)) throw new Error('Choose every required current local root.');
                return reviewAndRun('handoff_bind', { input: value, bindings, expected_digest: report.sha256, accept_metadata_differences: differences.input.checked, accept_unhashed: unhashed.input.checked }, result => {
                    notice('Local plan reconciled: ' + result.plan_id + '. Choose staging and request a fresh build review. ' + result.differences.metadata + ' accepted metadata differences.');
                });
            }, 'primary'));
    });
    path.input.addEventListener('input', () => clear(panel));
    taskPage('Inspect and reconcile portable plan', [el('p', 'This is a control file, not a backup. Inspect it before selecting current local sources. No foreign path is executed.', 'muted'), path.label, bind, panel], '', null);
}
// Output review disallows writes inside the live workspace. Suggest a
// sibling on the service host, preserving its native path spelling.
function projectOutput(suffix = '.ap2') {
    const base = (S.status && S.status.workspace) || '';
    if (!base || base === '.' || /[\\/]$/.test(base) || /^\\\\[^\\]+\\[^\\]+$/.test(base)) return '';
    return base + '-' + new Date().toISOString().slice(0, 19).replace(/:/g, '') + suffix;
}

function quitPending() {
    return Boolean(pendingSubmissions || workspaceSwitching || waitingTasks.size);
}
function syncQuitButton() {
    if (onSubmit !== quitService || submitBusy) return;
    const busy = quitPending();
    $('dialog-submit').disabled = busy;
    $('dialog-status').textContent = busy ? 'Finishing current work. You can quit when the workspace is ready.' : '';
}
async function quitService() {
    if (quitPending()) throw new Error('Wait for the pending operation to finish before quitting.');
    beginSubmission();
    try {
        if (preferenceWrite || preferencePending) await finishPreferences();
        const result = await request('/api/stop', {});
        if (!result || !result.stopping) throw new Error('The service did not confirm shutdown. Check its status before trying again.');
        serviceStopped = true;
        clearTimeout(pollingTimer);
        setService('stopped', 'Service stopped');
        closeDialog(); $('app-shell').hidden = true; $('service-closed').hidden = false; $('service-title').focus();
    } finally {
        finishSubmission();
    }
}
async function fileAction(action, savedProject = '', held = null) { $('file-menu').open = false; if (dialogOpen() && surfaceKind === 'task') suspendTask(); if (dialogOpen()) throw new Error('Close the current decision before choosing another File command.'); if (action === 'recover-ram') return recoverRam(); if (action === 'handoff') { handoffTask(); return; } if (action === 'help') {
    taskPage('Recovery without this application', [el('p', 'Keep every package with its receipt and members.jsonl.gz manifest, plus the root ARCHIVE.json and RESTORE.py.'), el('pre', 'python RESTORE.py /path/to/archive-set --scratch /safe/existing-scratch\npython RESTORE.py /path/to/archive-set --scratch /safe/existing-scratch --to /safe/new-folder'), el('p', 'Use the Python version specified in the archive recovery instructions; Zstandard packages also require zstd. This preserves ordinary file contents and paths, not complete NTFS or POSIX filesystem semantics.', 'muted')], '', null);
    return;
} if (action === 'doctor') {
    const r = await read('doctor'); S.doctor = r; renderEnvironment();
    const body = el('div');
    if (r.resources) {
        const cpus = r.resources.available_cpus;
        const bytes = r.resources.headroom_bytes;
        const memory = bytes == null ? 'Memory estimate unavailable' : size(bytes) + ' of estimated memory available';
        body.append(el('h3', 'Available at this check'),
            el('p', cpus + ' logical CPU' + (cpus === 1 ? '' : 's') + ' · ' + memory),
            el('p', 'Automatic settings adjust as other programs use or release memory.', 'muted'));
    }
    for (const check of r.checks || []) {
        const item = el('section', undefined, 'diagnostic');
        item.append(el('h3', `${check.label} · ${check.state.replace(/_/g, ' ')}`), el('p', check.detail));
        if (check.action) item.append(el('p', check.action, 'muted'));
        body.append(item);
    }
    const details = el('details'); details.append(el('summary', 'Exact runtime details'), el('pre', JSON.stringify(r, null, 2))); body.append(details);
    taskPage('Runtime and tools', body, '', null); setDialogOperation('doctor', {});
    return;
} if ((action === 'quit' && ramStatus.state === 'unsaved') || (action === 'open' && ramStatus.project)) {
    const message = action === 'quit' ? 'Save or discard your RAM project before quitting. Closing this tab leaves the service running.' :
        'Close the RAM project before switching workspaces. Save any changes you want to keep first.';
    dialog('RAM project open', el('p', message), 'Open RAM project', async () => { closeDialog(); await openRam(); });
    return;
} if (action === 'quit') {
    const saved = ramStatus.state === 'saved' ? 'The RAM session will end. Your saved copy stays on disk. ' : '';
    dialog('Quit local service', el('p', saved + 'Closing this tab leaves the service running.'), 'Quit', quitService);
    syncQuitButton();
    setDialogOperation('service_stop', {});
    return;
} if (action === 'open') {
    const path = field('Existing workspace directory');
    taskPage('Open workspace', [path.label, el('p', 'Choose a workspace supported by this release. Use the V12/V13 import command for those older evidence formats.', 'muted')], 'Review workspace', async () => { await reviewWorkspace(path.input.value); });
    setDialogOperation('workspace', () => ({ path: path.input.value }));
    return;
} if (action === 'efu') {
    const input = field('Everything export path (.efu / .csv)'), root = field('Original Windows root', 'D:\\'), label = field('Source label', 'Imported drive');
    const args = () => ({ input: input.input.value, root: root.input.value, label: label.input.value });
    const detail = 'Read the export into temporary control storage. The listing can be incomplete or stale. Original files are not read.';
    taskPage('Import indexed observations', [input.label, root.label, label.label, el('p', detail, 'muted')],
        'Review import', () => reviewRecord('import_efu', args(), detail));
    setDialogOperation('import_efu', args);
    return;
} if (action === 'legacy') {
    const input = field('Old V12/V13 results directory');
    taskPage('Read-only legacy migration', [input.label, el('p', 'Imports scans and supported PAX plan membership. Old workspaces and approvals are not modified or executed; source paths must be rebound.', 'muted')], 'Migrate', async () => { const args = { input: input.input.value }; closeDialog(); await work('migrate', args, r => { taskPage('Migration results', el('pre', JSON.stringify(r, null, 2)), '', null); }); });
    setDialogOperation('migrate', () => ({ input: input.input.value }));
    return;
} if (action === 'import') {
    const workspace = workspaceVersion, output = field('New workspace directory'), receipt = el('section');
    const input = held ? null : field('Project file', savedProject, 'text', 'Choose an AP2 project (.ap2) or an earlier .ap20 copy.');
    const args = () => Object.assign({output: output.input.value.trim()}, held ? {project: held.project} : {input: input.input.value});
    const source = held ? el('p', 'Copy this scan and all ' + held.proposals + ' proposal(s) to a new workspace. Your project stays in memory until you close it.') : input.label;
    taskPage(held ? 'Continue on disk' : 'Open project copy', [source, output.label, el('p', 'Only records and decisions are copied. Review the new workspace and reconnect the source to build archives.', 'muted'), receipt], 'Review workspace copy', async () => {
        const saved = captureForm();
        await reviewAndRun('import', args(), r => {
            const review = () => {
                if (held && r.project === held.project && ramStatus.project === held.project) return discardTrial(held, r.workspace);
                if (ramStatus.state === 'saved') return discardTrial({ project: ramStatus.project, proposals: ramStatus.proposals, saved: true }, r.workspace);
                if (ramStatus.state !== 'empty') throw new Error('Finish and save or discard your RAM project before switching workspaces.');
                return reviewWorkspace(r.workspace);
            };
            const evidence = () => [el('p', r.workspace, 'path'), el('p', 'The imported workspace needs a separate review before you can open it.', 'review-note'), button('Review imported workspace', review), exactRecord(r, 'Import receipt')];
            openContextPanel('workspace-import-receipt', 'Workspace imported', evidence(), null, false);
            clear(receipt).append(el('h3', 'Workspace imported'), ...evidence());
            if (!dialogOpen() && activeRoute() === saved.view && workspace === workspaceVersion) {
                restoreForm(saved);
                if (typeof receipt.scrollIntoView === 'function') receipt.scrollIntoView({ block: 'nearest' });
            }
        });
    });
    setDialogOperation('import', args);
    return;
} if (action === 'export' || action === 'scan-export') {
    if (action === 'scan-export' && !S.scan)
        throw new Error('Select a recorded scan.');
    const project = action === 'export';
    const output = field('New output filename', projectOutput(project ? '.ap2' : '-' + S.scan + '.jsonl.gz'));
    const operation = project ? 'export' : 'export_inventory';
    const args = () => project ? { output: output.input.value } : { snapshot_id: S.scan, output: output.input.value };
    const description = project ?
        'Save scans, plans and job history from this disk workspace in a new .ap2 file. The workspace stays open. A separate RAM project has its own Save project action.' :
        'Save a report of this scan. The workspace keeps the editable records.';
    taskPage(project ? 'Save workspace copy' : 'Export full scan listing',
        [output.label, el('p', description, 'muted')], project ? 'Review save' : 'Export',
        () => reviewAndRun(operation, args(), r => notice((project ? 'Project copy saved · ' : 'Exported: ') + r.path)));
    setDialogOperation(operation, args);
} }
document.querySelectorAll('[data-file]').forEach(b => b.onclick = safe(() => fileAction(b.dataset.file)));
function renderEnvironment() {
    const r = S.doctor; syncOperationChoices();
    $('environment-summary').textContent = r ? 'TAR, ZIP and 7z Copy available. ' +
        (r.zstd && r.zstd.path ? 'Zstandard detected.' : 'Zstandard unavailable.') +
        (r.platform.startsWith('Windows') ? ' Check Everything before indexed scanning.' : '') :
        'Check tools before choosing an optional encoder or scanner.';
}
$('check-tools').onclick = safe(() => fileAction('doctor'));
async function activateWorkspace(path, approval, protectedSources = []) {
    if (typeof approval !== 'string' || !approval) throw new Error('Review and approve the control workspace before opening it.');
    if (serviceStopped) throw new Error('Reload to confirm the active workspace before switching.');
    if (workspaceSwitching) throw new Error('A workspace switch is already in progress.');
    if (pendingSubmissions) throw new Error('Finish or cancel current work before changing workspace.');
    // The server cannot see a foreground operation still awaiting settings.
    // Reserve the switch before any await and keep it reserved through refresh.
    workspaceSwitching = true;
    syncQuitButton();
    clearTimeout(pollingTimer);
    let switched = false;
    try {
        if (preferenceWrite || preferencePending) await finishPreferences();
        if (preferenceFailure && preferenceFailure.unconfirmed) {
            const message = 'The previous settings save could not be confirmed. Reload to confirm the active workspace before switching.';
            stopUncertainWorkspace(message);
            throw new Error(message);
        }
        try {
            const chosen = { path, approval }; if (protectedSources.length) chosen.protected_sources = protectedSources;
            const opened = await request('/api/workspace', chosen);
            if (!opened || typeof opened.workspace_generation !== 'string' || !opened.workspace_generation || opened.workspace_generation.length > 128) throw new Error('The service did not return a workspace binding.');
            workspaceGeneration = opened.workspace_generation;
        }
        catch (error) {
            // These server rejections occur before its workspace assignment.
            if (error.status && ['BUSY', 'RAM_ACTIVE', 'WORKSPACE', 'WORKSPACE_APPROVAL_REQUIRED', 'APPROVAL_REQUIRED', 'APPROVAL', 'WRITE_APPROVAL', 'WRITE_SCOPE_CHANGED'].includes(error.code)) throw error;
            const message = 'Workspace switch could not be confirmed. Reload before submitting more work; the server may have changed workspace. ' + error.message;
            stopUncertainWorkspace(message);
            throw new Error(message);
        }
        switched = true;
        preferencePending = false;
        preferenceFailure = null;
        workspaceVersion++; suspendedDrafts.clear(); clear($('task-drafts')).hidden = true;
        renderRam({state: 'empty'});
        mediaChanged();
        for (const id of ['snapshot-evidence', 'build-evidence', 'encoding-editor', 'sample-panel', 'calibration-panel', 'replica-history-panel', 'health-panel', 'media-health-panel', 'transport-inspector', 'media-transport-inspector', 'diagnostics-receipt', 'workspace-import-receipt']) closeContextPanel(id);
        for (const id of ['health-result', 'media-health-result', 'calibration-result', 'media-transport-result']) clear($(id));
        S.status = null;
        S.scans = []; S.plans = []; S.builds = []; S.replicas = []; useDestinations({rows: [], offset: 0, more: false});
        for (const id of ['archive-verification-result', 'recovery-result']) { $(id).hidden = true; clear($(id)); }
        disconnectedFocus = null;
        lastWorker = null;
        if ($('notice').dataset.stopJob) $('notice-dismiss').onclick();
        jobRows = []; jobOffset = 0; selectedJob = null; jobControls.clear(); unconfirmedResumes.clear(); renderPreferenceDiagnostic(); jobCards.clear(); replicaRowViews.clear(); buildRowViews.clear(); selectedReplicaHistory = selectedBuildEvidence = null; jobPageControls = null; beginRead('jobs'); beginRead('job-details'); beginRead('job-events');
        for (const id of ['jobs-list', 'jobs-pages', 'jobs-summary', 'history-maintenance-result', 'job-facts', 'job-attempts', 'job-events', 'job-event-pages']) clear($(id));
        $('job-details').hidden = true;
        batchOffset = catalogueOffset = 0; selectedBatch = selectedCatalogue = null;
        for (const key of ['batches', 'batch-details', 'batch-history', 'catalogues', 'catalogue-packages']) beginRead(key);
        for (const id of ['history-list', 'batch-list', 'batch-pages', 'batch-facts', 'batch-items', 'batch-actions', 'batch-history', 'batch-history-pages', 'catalogue-list', 'catalogue-pages', 'catalogue-result', 'catalogue-package-list', 'catalogue-package-pages']) clear($(id));
        $('batch-details').hidden = $('catalogue-details').hidden = true;
        stagingPoolOffset = 0; mixedMediaRows = []; beginRead('staging-pools'); beginRead('staging-reservations'); beginRead('volume-history');
        for (const id of ['staging-pool-list', 'staging-pool-pages', 'staging-result', 'artifact-registration-result', 'collection-result', 'mixed-media-rows', 'transport-result']) clear($(id));
        for (const id of ['collection-roots', 'collection-output', 'collection-session', 'collection-packages', 'collection-members', 'collection-catalogues']) $(id).value = '';
        $('collection-recovery').open = false; $('collection-mode').value = 'new'; $('collection-permissions').checked = $('collection-discard-xattrs').checked = false; collectionMode();
        $('media-entry').value = 'uniform'; $('mixed-media').hidden = true;
        for (const id of ['media-adapter', 'media-capacity', 'media-count', 'media-reserve']) $(id).disabled = false;
        scanSummaryCache.clear();
        for (const id of ['restore-native-metadata', 'collection-native-metadata', 'report-preservation']) delete $(id).dataset.userChoice;
        settingsRecord = settingsSchema = null; settingsDirty = settingsBusy = false; settingsInputs.clear(); beginRead('settings'); beginRead('settings-check');
        for (const id of ['settings-fields', 'settings-state', 'settings-workspace', 'settings-check-result', 'source-media-state']) clear($(id));
        clearObservation();
        for (const id of ['source-space','plan-space','stage-space','copy-space','recovery-space']) {
            clear($(id)); $(id).hidden = true; delete $(id).dataset.selectedKey;
        }
        selectPlan(null); setRecoverySource('');
        for (const kind of ['replicas', 'builds']) {
            beginRead('recover-' + kind); clear($('recover-' + kind)); clear($('recover-' + kind + '-pages'));
        }
        beginRead('snapshots'); beginRead('replica-history'); S.snapshotOffset = 0;
        for (const id of ['build-rows', 'replica-rows', 'snapshot-list', 'snapshot-pages']) clear($(id));
        await refresh({opening: true});
    } catch (error) {
        if (switched) stopUncertainWorkspace('The workspace changed, but its view could not be refreshed. Reload before submitting more work. ' + error.message);
        throw error;
    } finally {
        workspaceSwitching = false;
        syncQuitButton();
        schedulePreferences();
        schedulePolling(0);
    }
}
function stopUncertainWorkspace(message) {
    serviceStopped = true;
    clearTimeout(pollingTimer);
    clearTimeout(preferenceTimer);
    setService('lost', 'Confirm workspace · reload', message);
    notice(message, true);
    for (const [id, waiter] of waitingTasks) waiter.reject(new Error(message + ' Review operation history before retrying task ' + id + '.'));
    waitingTasks.clear();
}
// Native disabled buttons lose keyboard focus. Keep the user's position
// on the labelled row during an outage, without making stale actions usable.
let disconnectedFocus = null;
function suspendJobControl(control, owner, id, expected = {}) {
    if (control === document.activeElement && !control.disabled && id) {
        disconnectedFocus = { control, owner, id, expected, workspaceVersion };
        owner.tabIndex = -1;
        owner.focus({preventScroll: true});
    }
    control.disabled = true;
}
function restoreJobFocus(records) {
    const saved = disconnectedFocus;
    disconnectedFocus = null;
    if (!saved || saved.workspaceVersion !== workspaceVersion || saved.owner !== document.activeElement) return;
    const {owner, control, id, expected} = saved, record = records.get(id);
    if (!record || control.hidden || control.disabled) return;
    if (owner === $('activity-bar') && S.active !== id) return;
    if (expected.expected_generation !== record.control_generation ||
        (expected.expected_state && expected.expected_state !== record.state)) return;
    control.focus({preventScroll: true});
}
function setService(state, label, detail = '') {
    const indicator = $('connection-state');
    setText(indicator, label);
    indicator.dataset.state = state;
    indicator.title = detail;
    if (state === 'lost') {
        // Keep the tracked job ID for reconciliation. Do not let an old
        // counter, or a cached "Ready", stand in for a live observation.
        setText($('task-phase'), 'Activity unknown');
        $('activity-bar').classList.add('activity-offline');
        for (const control of [$('pause-task'), $('cancel-task')]) {
            suspendJobControl(control, $('activity-bar'), S.active, S.activeExpectation);
        }
        if (selectedJob && !$('job-details').hidden) {
            setText($('job-live'), 'Current activity unavailable. Last recorded details below.');
            setText($('job-title'), 'Job status unknown');
        }
        renderRam(Object.assign({}, ramStatus, {state: 'unavailable'}));
        if (S.view === 'jobs') {
            setText($('jobs-summary'), 'Last known records · Reconnect to check current job states.');
            for (const [id, nodes] of jobCards) {
                nodes.bar.hidden = true;
                for (const control of nodes.controls.values()) suspendJobControl(control, nodes.card, id, nodes.expected);
            }
        }
    }
}
function taskCaption(task) {
    const name = ({ram_plan: 'RAM plan', ram_discard: 'Close RAM project', export: 'Save to disk', export_inventory: 'Save inventory', replica_verify: 'Copy verification'})[task.action] ||
        (task.action || 'Operation').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
    if (task.state === 'QUEUED') return name + ' · Queued';
    if (task.state !== 'RUNNING') return name + ' · ' + jobState(task);
    const verb = ({copy: 'Copying', batch_copy: 'Copying batch', build: 'Staging', staging_build: 'Staging', scan: 'Scanning', ram_plan: 'Planning in RAM', plan: 'Planning', export: 'Saving to disk', export_inventory: 'Saving inventory', restore: 'Restoring', verify: 'Verifying', replica_verify: 'Verifying copy'})[task.action] || name + ' in progress';
    const phase = task.progress.phase;
    if (task.action === 'copy' && /^Copy /.test(phase)) return phase.replace(/^Copy /, 'Copying ');
    return phase && phase.toLowerCase() !== verb.toLowerCase() ? verb + ' · ' + phase : verb;
}
function progressText(t) {
    const p = t.progress, running = t.state === 'RUNNING';
    const amountFor = count => p.unit === 'bytes' ? byteLabel(count) : count.toLocaleString() + ' ' + p.unit;
    const inventory = running && p.inventory ? byteLabel(p.inventory.logical_bytes) + " observed · " : "";
    const amount = inventory + (Number.isFinite(p.done) ? amountFor(p.done) : 'Progress not measured') +
        (Number.isFinite(p.total) ? ' of ' + amountFor(p.total) : ' · total not yet measured');
    const rate = running && p.idle_seconds < 10 && Number.isFinite(p.rate) && p.rate > 0 ? ` · ${p.unit === 'bytes' ? byteLabel(p.rate) : p.rate.toLocaleString(undefined, { maximumFractionDigits: 1 }) + ' ' + p.unit}/s` : '';
    const idle = running && p.idle_seconds > 10 ? ' · no counter update ' + duration(p.idle_seconds) : '';
    const cancelled = running && p.cancel_requested ? ' · cancellation requested' : '';
    const paused = running && p.pause_requested && !p.cancel_requested ? ' · pause requested' : '';
    return `${amount} · elapsed ${duration(p.elapsed_seconds)}${rate}${running && Number.isFinite(p.eta_seconds) && p.eta_seconds >= 1 ? ' · ETA ' + duration(p.eta_seconds) : ''}${idle}${cancelled}${paused}`;
}
function renderScanTotals(t) {
    const active = t && t.action === 'scan' && t.state === 'RUNNING';
    const info = active && t.progress.inventory;
    $('scan-live').hidden = !info || !scanAttempt || scanAttempt.failed || scanAttempt.id !== t.id;
    if ($('scan-live').hidden) return;
    if ($('notice').textContent === 'Queued: scan') $('notice-dismiss').onclick();
    $('scan-summary').textContent = t.progress.phase === 'Scan' ? 'Reading directory entries' : t.progress.phase;
    $('scan-live-total').textContent = info.files.toLocaleString() + ' files observed · ' + byteLabel(info.logical_bytes);
    const labels = { text: 'Text', compressed: 'Usually compressed', unknown: 'Other' };
    const lines = [];
    for (const name of Object.keys(labels)) {
        const part = $('live-' + name);
        part.hidden = !info[name];
        part.style.flexGrow = info.logical_bytes ? String(info[name] / info.logical_bytes * 1000) : '0';
        lines.push(labels[name] + ' ' + byteLabel(info[name]));
    }
    $('scan-live-types').textContent = lines.join(' · ');
}
function renderProgress(t) {
    renderScanTotals(t);
    $('activity-bar').classList.remove('activity-offline');
    $('activity-bar').dataset.state = t ? t.state : 'idle';
    const compact = !t || !['RUNNING','QUEUED'].includes(t.state);
    $('task-progress').hidden = compact;
    $('pause-task').hidden = $('cancel-task').hidden = compact; document.body.classList.toggle('compact-activity', compact); $('activity-bar').classList.toggle('activity-idle', compact);
    if (!t) {
        S.active = null; setText($('task-phase'), 'Ready'); $('task-metrics').textContent = '';
        $('task-metrics').title = ''; $('task-path').textContent = '';
        $('pause-task').disabled = $('cancel-task').disabled = true;
        $('task-batch').hidden = $('task-overall-progress').hidden = true;
        $('task-package').textContent = ''; return;
    }
    S.active = compact ? null : t.id;
    S.activeExpectation = jobExpectation(t);
    const p = t.progress, bar = $('task-progress');
    const stale = t.durable_status_stale && t.progress_source !== 'WORKER_MEMORY';
    setText($('task-phase'), (stale ? 'Last report · ' : '') + taskCaption(t));
    setText($('task-metrics'), compact ? (t.state === 'COMPLETE' ? '' : 'Review in Jobs') : progressText(t));
    $('task-metrics').title = progressByteDetail(p);
    if (p.total > 0 && Number.isFinite(p.done)) {
        bar.max = p.total;
        bar.value = p.done;
    } else bar.removeAttribute('value');
    const overall = p.overall, totalBar = $('task-overall-progress');
    if (overall) {
        $('task-overall').textContent = `Overall: ${overall.done.toLocaleString()}${overall.total !== null ? ' of ' + overall.total.toLocaleString() : ''} ${overall.unit}${overall.total === null ? ' · total not yet measured' : ''}. Active step shown below.`;
        totalBar.hidden = compact || overall.total === null || overall.total <= 0;
        if (!totalBar.hidden) { totalBar.max = overall.total; totalBar.value = Math.min(overall.done, overall.total); }
    } else { totalBar.hidden = true; setText($('task-overall'), S.active && p.total > 0 ? 'Active step only · overall total unknown' : ''); }
    $('task-batch').hidden = !p.batch;
    $('task-batch').textContent = p.batch ? `Batch: ${p.batch.completed} of ${p.batch.total} targets recorded complete · target ${p.batch.target_index} · ${p.batch.destination_id}.` : '';
    $('task-package').textContent = p.package ? `Package ${p.package.index !== null && p.package.index !== undefined ? p.package.index + (p.package.total !== null && p.package.total !== undefined ? ' of ' + p.package.total : '') + ' · ' : ''}${p.package.id}` : '';
    setText($('task-path'), (t.error && t.error.message) || p.path || '');
    $('task-path').title = p.path || '';
    $('cancel-task').disabled = !S.active || p.cancel_requested;
    $('pause-task').disabled = !S.active || p.cancel_requested || p.pause_requested;
}
$('cancel-task').onclick = safe(async () => {
    if (!S.active) return;
    const id = S.active; $('cancel-task').disabled = true;
    try {
        const result = await request('/api/cancel', Object.assign({ id }, S.activeExpectation));
        stopNotice(id, 'cancel', result);
        schedulePolling(0);
    } catch (error) { $('cancel-task').disabled = false; throw error; }
});
$('show-activity').onclick = safe(async () => {
    const workspace = workspaceVersion, active = S.active;
    await navigateView('jobs');
    if (workspace === workspaceVersion && S.view === 'jobs' && active) await showJob(active);
    if (preferenceFailure) notice('Interface settings were not saved: ' + preferenceFailure.message, true);
});
function schedulePolling(delay) {
    clearTimeout(pollingTimer);
    if (!serviceStopped && !workspaceSwitching) pollingTimer = setTimeout(polling, delay);
}
function activityRecord(rows, byId) {
    const observed = Array.from(byId.values());
    const active = observed.find(t => t.state === 'RUNNING') || observed.find(t => t.state === 'QUEUED');
    // History is ordered by submission. A newer cancellation can precede
    // the worker whose pause just took effect. Keep that worker’s outcome on idle
    // polls, without treating it as active or fetching extra history.
    const newest = rows[0];
    if (active || !newest || (lastWorker && lastWorker.newest !== newest.id)) lastWorker = null;
    if (active) return active;
    const stopped = byId.get(S.active || (lastWorker && lastWorker.id));
    lastWorker = stopped && newest && stopped.id !== newest.id ? { id: stopped.id, newest: newest.id } : null;
    return stopped || newest || null;
}
async function polling() {
    if (pollingBusy || serviceStopped || workspaceSwitching) return;
    const generation = workspaceGeneration, ticket = beginRead('job-status');
    const current = () => !serviceStopped && !workspaceSwitching && generation === workspaceGeneration && currentRead('job-status', ticket);
    pollingBusy = true;
    try {
        const status = await request('/api/tasks'); if (!current()) return;
        const rows = Array.isArray(status) ? status : status.tasks;
        if (!Array.isArray(rows)) throw new Error('No job status received.');
        if (status.ram) renderRam(status.ram);
        else if (ramStatus.state === 'unavailable') renderRam({state: 'empty'});
        const byId = new Map(rows.map(record => [record.id, record]));
        let stale = rows.some(record => record.durable_status_stale);
        const details = new Map(), tracked = new Set(stale ? [] : waitingTasks.keys());
        if (!stale && S.active) tracked.add(S.active);
        // Refresh only the page still on screen and any open evidence panel.
        // Previously visited pages must not join the live window on each poll.
        if (S.view === 'jobs' && !stale) {
            if (selectedJob) tracked.add(selectedJob);
            if (jobOffset) for (const record of jobRows) {
                if (['RUNNING', 'QUEUED'].includes(record.state)) tracked.add(record.id);
            }
        }
        const missing = Array.from(tracked).filter(id => !byId.has(id));
        // A summary carries no arguments or result. Read one page at a time
        // so a long queue cannot fill all of the service's read slots.
        const singleDetail = missing.length === 1 && (waitingTasks.has(missing[0]) || S.active === missing[0]);
        if (!singleDetail) {
            for (let start = 0; start < missing.length; start += PAGE_SIZE) {
                const ids = missing.slice(start, start + PAGE_SIZE);
                const matches = await read('jobs', { job_ids: ids, compact: true, impatient: true });
                if (!current()) return;
                if (!Array.isArray(matches) || matches.some(row => !row || !ids.includes(row.id))) throw new Error('The service did not return matching job summaries.');
                for (const record of matches) byId.set(record.id, record);
            }
        }
        // Only an explicit lookup can settle a missing waiter. Never replay
        // a submission because a page or the busy service omitted its ID.
        for (const id of missing) {
            if (byId.has(id) || (id !== S.active && !waitingTasks.has(id))) continue;
            let record;
            try { record = await request('/api/task/' + encodeURIComponent(id)); }
            catch (error) {
                if (!current()) return;
                if (!['NOT_FOUND', 'JOB'].includes(error.code)) throw error;
                const waiter = waitingTasks.get(id);
                if (waiter) { waitingTasks.delete(id); waiter.reject(new Error('The service could not find durable job ' + id + '. Review the workspace and operation evidence before retrying. No operation was resubmitted.')); }
                if (S.active === id) S.active = null;
                continue;
            }
            if (!current()) return;
            if (!record || record.id !== id) throw new Error('The service could not confirm tracked job ' + id + '. Existing work remains pending.');
            if (record.durable_status_stale) stale = true;
            details.set(id, record); byId.set(id, record);
        }
        if (!current()) return;
        S.tasks = rows;
        if (S.view === 'jobs') {
            updateJobDetail(byId.get(selectedJob));
            if (jobOffset === 0 && !stale) jobRows = rows.slice(0, PAGE_SIZE);
            else jobRows = jobRows.map(record => byId.get(record.id) || record);
            renderJobs();
        }
        if (stale) setService('stale', 'Service running · records stale', 'The worker can report progress, but some job records could not be refreshed.');
        else setService('running', 'Service running');
        renderProgress(activityRecord(rows, byId));
        if (stale) return;
        const requested = byId.get($('notice').dataset.stopJob);
        if (requested && !$('notice-bar').hidden && !['QUEUED', 'RUNNING'].includes(requested.state)) {
            jobOutcome(requested.id, requested);
        }
        restoreJobFocus(byId);
        for (const [id, waiter] of waitingTasks) {
            const task = byId.get(id);
            if (!task) continue;
            if (!['COMPLETE', 'FAILED', 'CANCELLED', 'PAUSED', 'WAITING', 'INTERRUPTED'].includes(task.state)) continue;
            const detail = details.get(id) || await request('/api/task/' + encodeURIComponent(id));
            if (!current()) return;
            if (detail.details_incomplete || detail.durable_status_stale) { setService('stale', 'Service running · completion awaiting durable details'); continue; }
            if (!['COMPLETE', 'FAILED', 'CANCELLED', 'PAUSED', 'WAITING', 'INTERRUPTED'].includes(detail.state)) continue;
            waitingTasks.delete(id);
            if (detail.result_omitted && !detail.error && ['COMPLETE', 'WAITING'].includes(detail.state)) {
                const status = detail.state === 'COMPLETE' ? 'completed' : 'is waiting';
                const failure = requestProblem('JOB_RESULT_MEMORY', 'Job ' + id + ' ' + status + '. Its saved result needs more memory to display. Free memory and reopen it in Jobs. Do not resubmit the operation.');
                failure.job_id = id; waiter.reject(failure); continue;
            }
            if (detail.state === 'COMPLETE' || detail.state === 'WAITING' && !detail.error && detail.result && detail.result.execution_state === 'WAITING') waiter.resolve(detail);
            else {
                const failure = requestProblem((detail.error && detail.error.code) || detail.state, `${(detail.error && detail.error.code) || detail.state}: ${(detail.error && detail.error.message) || 'Operation stopped'}` + (['PAUSED', 'WAITING', 'INTERRUPTED'].includes(detail.state) ? '. Open Jobs to review recovery before retrying; no work was replayed.' : ''));
                failure.detail = detail.error || null; failure.job_id = id; waiter.reject(failure);
            }
        }
    } catch (error) {
        if (!current()) return;
        if (error.code === 'TOKEN' || error.code === 'HOST' || error.code === 'ORIGIN') {
            serviceStopped = true;
            setService('lost', 'Session changed · reload this page', error.message);
            for (const [id, waiter] of waitingTasks) waiter.reject(new Error('The local session changed. Reload this page and review operation history before retrying task ' + id + '.'));
            waitingTasks.clear();
            notice('This page no longer matches the local service session. Reload to reconnect. Operations were not resubmitted.', true);
        } else if (['READ_TIMEOUT', 'READ_PENDING', 'READ_BUSY', 'JOB_STATUS_BUSY'].includes(error.code)) setService('lost', 'Status stale · reconnecting', error.message);
        else setService('lost', 'Disconnected · reconnecting', error.message);
    } finally {
        pollingBusy = false;
        schedulePreferences();
        schedulePolling(S.active || waitingTasks.size ? 750 : 2500);
    }
}
function showWorkspaceApproval(session) {
    $('compatibility').hidden = true;
    $('app-shell').hidden = true;
    $('workspace-onboarding').hidden = false;
    const protectedRoots = $('workspace-protected-sources');
    const path = $('workspace-approval-path'), report = $('workspace-approval-report'), state = $('workspace-approval-state');
    const inspect = $('workspace-approval-review'), accept = $('workspace-approval-accept');
    path.value = session.workspace || ''; protectedRoots.value = (session.protected_sources || []).join('\n');
    $('workspace-source-protection').open = !!protectedRoots.value;
    protectedRoots.readOnly = Array.isArray(session.protected_sources);
    if (protectedRoots.readOnly) $('workspace-source-protection').append(el('p', 'These roots were selected with --protect-source. Relaunch Archivist to change them before opening the workspace.', 'review-note'));
    let reviewed = null, opening = false;
    function step(name, message, failed = false) {
        for (const key of ['location', 'review', 'approve']) {
            const node = $('workspace-step-' + key);
            if (name === key) node.setAttribute('aria-current', 'step'); else node.removeAttribute('aria-current');
        }
        state.textContent = message; state.classList.toggle('error', failed);
    }
    const handle = fn => async () => { try { await fn(); } catch (error) { if (!opening) step('location', error.message, true); } };
    const invalidate = () => {
        reviewed = null; accept.disabled = true; clear(report);
        inspect.classList.add('primary');
        step('location', 'No workspace has been opened. Choose its location, then select Review workspace permission.');
    };
    invalidate(); if (session.startup_notice) step("location", session.startup_notice, true); path.addEventListener('input', invalidate); protectedRoots.addEventListener('input', invalidate);
    $('workspace-approval-details').onclick = handle(() => showOperationDetails('workspace', () => ({ path: path.value.trim(), protected_sources: protectedSourceRoots(protectedRoots.value) })));
    inspect.onclick = handle(async () => {
        const selected = path.value.trim(), sources = protectedSourceRoots(protectedRoots.value), sourceKey = JSON.stringify(sources); if (!selected) throw new Error('Choose a control workspace directory.');
        step('review', 'Reviewing the selected location and protected source media…');
        // A disabled button drops keyboard focus. Move it before waiting for I/O.
        if (document.activeElement === inspect) state.focus();
        inspect.disabled = true; accept.disabled = true; reviewed = null; clear(report);
        try {
            const review = await readWorkspaceReview(selected, sources);
            if (path.value.trim() !== selected || sourceKey !== JSON.stringify(protectedSourceRoots(protectedRoots.value))) return;
            if (!Array.isArray(review.write_targets) || !review.approval) throw new Error('The service did not return a complete workspace permission review.');
            reviewed = { path: selected, approval: review.approval }; if (sources.length) reviewed.protected_sources = sources;
            clear(report).append(writeTargetsReview(review, true), exactRecord(review, 'Exact workspace review'));
            if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.disclosures(report);
            accept.disabled = false; inspect.classList.remove('primary');
            step('approve', 'Review the exact control workspace below, then choose Approve control workspace. No files have been created.');
            if (document.activeElement === state && typeof state.scrollIntoView === 'function') state.scrollIntoView({ block: 'nearest' });
        } finally { inspect.disabled = false; }
    });
    accept.onclick = handle(async () => {
        if (opening || !reviewed || reviewed.path !== path.value.trim() || JSON.stringify(reviewed.protected_sources || []) !== JSON.stringify(protectedSourceRoots(protectedRoots.value))) {
            if (!opening) throw new Error('Review the selected workspace before approving it.');
            return;
        }
        const chosen = reviewed; reviewed = null; opening = true;
        step('approve', 'Opening the approved control workspace…');
        if (document.activeElement === accept) state.focus();
        accept.disabled = inspect.disabled = true; path.disabled = protectedRoots.disabled = true;
        try {
            const opened = await request('/api/workspace', chosen);
            if (!opened || typeof opened.workspace_generation !== 'string' || !opened.workspace_generation) throw new Error('The service did not confirm the workspace binding.');
            workspaceGeneration = opened.workspace_generation;
            await start();
            $('workspace-onboarding').hidden = true;
            if (!$('app-shell').hidden) $('new-scan').focus();
        } catch (error) {
            // A lost response may have initialized the workspace. Only reload
            // discovers the current binding; do not automatically resubmit.
            step('approve', 'Workspace opening could not be confirmed. Reload before continuing; no request was repeated. ' + error.message, true);
        }
    });
    path.focus();
}
function protectedSourceRoots(value) {
    const roots = value.split(/\r?\n/).filter(root => root !== '');
    if (roots.some(root => root.includes('\0'))) throw new Error('A protected root contains a null character.');
    if (new Set(roots).size !== roots.length) throw new Error('List each protected source root once.');
    return roots;
}
async function sourceMediaDialog() {
    const workspace = workspaceVersion, version = dialogVersion, policy = await read('source_media');
    if (workspace !== workspaceVersion || version !== dialogVersion) return;
    if (!policy || policy.format !== 'ArchivistSourceMediaPolicy/1' || !Array.isArray(policy.assignments) || !Number.isInteger(policy.revision)) throw new Error('The service did not return the protected-source policy.');
    const roots = transportText('Protected source roots', policy.assignments.map(item => item.root).join('\n'));
    const args = () => ({ roots: protectedSourceRoots(roots.input.value), expected_revision: policy.revision });
    taskPage('Preserve source media', [el('p', 'Policy revision ' + policy.revision + ' · ' + policy.assignments.length + ' explicitly designated source roots.', 'muted'), roots.label, el('p', 'Every writable role, including control workspace, scratch, staging, exports, recovery and snapshot metadata changes, must be separate from the designated source volumes and backing media. Current identity or separation that cannot be established refuses the operation.', 'review-note'), el('p', 'Use one existing directory per line, up to 64. Removing a root from this list removes its additional whole-media designation after separate approval; ordinary recorded-source folder protection remains. This does not change operating-system flags or cartridge write protection.', 'muted'), exactRecord(policy, 'Current source-media identities')], 'Review policy change', () => reviewAndRun('source_media_update', args(), result => {
        const out = clear($('source-media-state')); out.append(el('p', 'Protected source policy revision ' + result.revision + ' · ' + result.assignments.length + ' designated roots.'), exactRecord(result, 'Recorded source-media policy'));
    }));
    setDialogOperation('source_media_update', args);
}
$('source-media-edit').onclick = safe(sourceMediaDialog);
function attachOperationDetails(id, action, args, options = {}) {
    const actionButton = $(id), detailsButton = operationDetailsButton(action, args, options);
    actionButton.parentElement.insertBefore(detailsButton, actionButton.nextSibling || null); return detailsButton;
}
function operationChoicesButton(label, choices) {
    const container = el('div', undefined, 'operation-chooser');
    const panel = el('div', undefined, 'context-panel'), choice = select('Operation to describe', choices.map((item, index) => [String(index), item.label || item.action.replace(/_/g, ' ')]), '0');
    panel.hidden = true;
    const control = button('Operation details', () => {
        panel.hidden = !panel.hidden; control.setAttribute('aria-expanded', String(!panel.hidden));
        if (!panel.hidden) choice.input.focus();
    });
    control.setAttribute('aria-label', 'Operation details · ' + label); control.setAttribute('aria-expanded', 'false');
    const inspect = button('Show operation details', () => {
        const selected = choices[Number(choice.input.value)];
        if (!selected) throw new Error('Choose a recorded operation.');
        return showOperationDetails(selected.action, selected.args, { draft: selected.draft, preserveForm: dialogOpen(), trigger: inspect });
    });
    panel.append(choice.label, el('p', 'Choose an operation to see its current inputs, procedure and effects. This view does not run it.', 'muted'), inspect);
    container.append(control, panel); return container;
}
function settingsDraftArguments() {
    if (!settingsRecord) throw new Error('Load workspace settings before describing this draft.');
    const changes = {};
    for (const [key, control] of settingsInputs) {
        let value = control.definition.kind === 'boolean' ? control.input.checked : control.input.value;
        if (control.definition.kind === 'integer' || control.definition.kind === 'number') {
            if (!String(value).trim() && settingsRecord.values[key] === null && !(control.input.validity && control.input.validity.badInput)) continue;
            if (!String(value).trim()) throw new Error(control.definition.label + ' requires a numeric value.');
            value = control.definition.unit === 'bytes' ? exactBytes(String(value).trim()) : Number(value);
            if (control.definition.unit !== 'bytes' && (!Number.isFinite(value) || control.definition.kind === 'integer' && !Number.isSafeInteger(value))) throw new Error(control.definition.label + ' requires a finite ' + (control.definition.kind === 'integer' ? 'whole number' : 'number') + '.');
        }
        if (value !== settingsRecord.values[key]) changes[key] = value;
    }
    return { changes, expected_revision: settingsRecord.revision };
}
attachOperationDetails('verify-set', 'verify', recoveryArgs);
attachOperationDetails('restore-set', 'restore', restoreArgs);
attachOperationDetails('find-recovery', 'recovery_find', recoverySearchArgs);
attachOperationDetails('collection-review', 'collection_restore', collectionRestoreArgs);
attachOperationDetails('settings-save', 'settings_update', settingsDraftArguments);
attachOperationDetails('settings-check', 'settings_check', () => ({ tool: 'everything', root: $('settings-check-root').value.trim() || null }));
$('review-plan').parentElement.append(operationChoicesButton('Plan reports', [
    { action: 'plan_review', args: () => reportArgs('plan_review') },
    { action: 'estimates', args: () => reportArgs('estimates') },
    { action: 'duplicates', args: () => reportArgs('duplicates') }
]));
attachOperationDetails('fit-media', 'freeze_allocation', () => { const collection = $('media-all-staged').checked, args = { plan_id: S.plan, media: mediaSettings(), collection }, bundle = $('report-bundle').value.trim(); if (!collection) { args.preservation = $('report-preservation').value || 'logical-files-v1'; if (bundle) args.bundle = bundle; } return args; }, { label: 'calculate media fit' });
$('refresh').parentElement.append(operationChoicesButton('Recorded views and background reads', [
    { action: 'service_activity', args: {} }, { action: 'status', args: {} }, { action: 'scans', args: { limit: PAGE_SIZE, offset: 0 } },
    { action: 'plans', args: { limit: PAGE_SIZE, offset: 0 } },
    { action: 'browse', args: () => ({ snapshot_id: S.scan, node_id: S.node, offset: S.treeOffset }) },
    { action: 'packages', args: () => ({ plan_id: S.plan, limit: PAGE_SIZE, offset: S.packageOffset }) },
    { action: 'jobs', args: () => ({ limit: PAGE_SIZE, offset: jobOffset }) },
    { action: 'destinations', args: {} }, { action: 'builds', args: { limit: PAGE_SIZE, offset: 0 } },
    { action: 'replicas', args: { limit: PAGE_SIZE, offset: 0 } },
    { action: 'filesystem_snapshots', args: () => ({ limit: PAGE_SIZE, offset: S.snapshotOffset }) },
    { action: 'staging_pools', args: () => ({ limit: PAGE_SIZE, offset: stagingPoolOffset }) },
    { action: 'catalogues', args: () => ({ limit: PAGE_SIZE, offset: catalogueOffset }) },
    { action: 'batches', args: () => ({ limit: PAGE_SIZE, offset: batchOffset }) },
    { action: 'settings', args: {} }, { action: 'history', args: { limit: 20 } }
]));

for (const [id, pathId, child] of [['workspace-picker', 'workspace-approval-path', ''], ['recover-picker', 'recover-source', ''], ['restore-picker', 'recover-output', 'Restored']]) {
    $(id).append(folderButton($(pathId), child));
}
async function start() {
    const session = await request('/api/session');
    if (!session.workspace_approved) { showWorkspaceApproval(session); return; }
    view(routeView() || 'sources', false);
    const [doctor] = await Promise.all([read('doctor'), refresh({opening: true})]);
    S.doctor = doctor;
    renderEnvironment();
    const pref = S.status.preferences;
    if (S.appearance === 'system' && pref.appearance) appearance(pref.appearance);
    $('workspace-onboarding').hidden = true;
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.ready();
    let uncertain = 0;
    for (const record of unconfirmedRequests()) uncertain++;
    if (uncertain) notice(uncertain + ' unconfirmed request receipt(s) remain in Jobs. Check acceptance before repeating earlier work.', true);
    schedulePolling(0);
}
if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.loaded();
loadSubmissionReceipts();
start().catch(e => {
    notice(e.message, true);
    if (typeof window !== 'undefined' && window.ArchivistBootstrap) window.ArchivistBootstrap.fail('The local interface could not finish opening: ' + e.message + '. Keep the service running and reload this page. Existing archives remain usable through their offline recovery files.');
});
