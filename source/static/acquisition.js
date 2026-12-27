'use strict';

// Resource advice lives outside the scan request. Editing a count, speed or
// estimate must never change membership, submit a job or confer approval.
function resourceSummary(report) {
    const panel = el('div', undefined, 'forecast-result');
    const range = (pair, format) => pair ? Array.from(new Set(pair.map(format))).join(' – ') : 'Unknown';
    const time = seconds => seconds < 1 ? '<1s' : duration(seconds);
    const count = (value, unit) => value.toLocaleString() + ' ' + unit + (value === 1 ? '' : 's');
    panel.append(el('p', count(report.inputs.files, 'file') + ' · ' +
        count(report.inputs.directories, 'folder') + ' · ' +
        (report.inputs.logical_bytes === undefined ? 'Data size unknown' : byteLabel(report.inputs.logical_bytes) + ' logical'), 'muted'));
    if (report.settled_control_bytes !== undefined) {
        const totals = el('div', undefined, 'forecast-totals');
        for (const [title, amount] of [
            ['Scan per file', byteLabel(report.file_row_budget_bytes)],
            ['Local after planning', byteLabel(report.settled_control_bytes)],
            ['Working allowance', byteLabel(report.working_allowance_bytes)]
        ]) {
            const metric = el('div');
            metric.append(el('span', title), el('strong', amount));
            totals.append(metric);
        }
        panel.append(totals);
        if (report.index_breakdown) {
            const detail = el('details'), rows = [];
            for (const phase of ['scan', 'plan']) {
                for (const row of report.index_breakdown[phase]) {
                    const amount = row.bytes.toLocaleString() + ' B';
                    const hint = row.option && !report.inputs[row.option] ? ' (off, ' + byteLabel(row.enabled_bytes) + ' if enabled)' : '';
                    rows.push([phase === 'scan' ? 'Scan' : 'Plan', row.label + hint, amount]);
                }
            }
            detail.append(el('summary', 'Where the space goes'), reportTable(['Step', 'Estimated cost', 'Bytes'], rows),
                el('p', 'Includes the file records, folders and one plan. Working allowance adds temporary headroom.', 'field-help'));
            if (report.membership_scenarios) {
                detail.append(el('h4', 'How grouping changes the estimate'),
                    el('p', 'Consecutive assignments share ranges. Interleaved assignments can share bitmaps. Space checks allow one row per file. These scenarios keep every other cost fixed.', 'field-help'),
                    reportTable(['Files per row', 'File rows', 'After planning', 'Working space'], report.membership_scenarios.map(r => [
                        r.assumed_files_per_row.toLocaleString(), r.ownership_rows.toLocaleString(), byteLabel(r.settled_control_bytes), byteLabel(r.working_allowance_bytes)
                    ])));
            }
            if (report.alternating_scenarios) {
                detail.append(el('p', 'Alternating assignments assume 70% occupancy for full 512-position pages. Leftover files are costed individually.', 'field-help'),
                    reportTable(['Alternating owners', 'Bitmap rows', 'After planning', 'Working space'], report.alternating_scenarios.map(r => [
                        r.alternating_owners.toLocaleString(), r.bitmap_rows.toLocaleString(), byteLabel(r.settled_control_bytes), byteLabel(r.working_allowance_bytes)
                    ])));
            }
            panel.append(detail);
        }
        const space = report.free_bytes === undefined ? 'Available space unknown' :
            byteLabel(report.free_bytes) + ' free · ' + byteLabel(report.reserve_bytes) + ' reserve';
        panel.append(el('p', space + ' · Source contents read during scan ' +
            byteLabel(report.source_content_bytes), 'field-help'));
        const reads = report.source_reads;
        if (reads) {
            const volume = reads.bytes_through_build === null ? 'Unknown size' : byteLabel(reads.bytes_through_build);
            panel.append(el('p', 'Source payload passes through staging · ' + reads.payload_passes_through_build +
                ' · ' + volume + ' · Archive verification needs 0 source bytes', 'field-help'),
                el('p', 'Extra pass for scan hashing (' + (reads.baseline === 'scan' ? 'included' : 'off') +
                ') · ' + range(reads.extra_pass_seconds, time) + '. A later source comparison would reread current files.', 'field-help'));
        }
    }
    if (report.allowance_exceeds_free) panel.append(el('p', report.notes[0], 'error'));
    if (report.compression) {
        const c = report.compression, e = c.evidence;
        panel.append(el('p', 'Projected archives · ' + byteLabel(c.archive_projection_bytes) + ' · Archive budget · ' + byteLabel(c.archive_budget_bytes)),
            el('p', 'Staging allowance · ' + byteLabel(c.staging_allowance_bytes) + ' before optional metadata, parity and reserves. Review the build to check space.', 'review-note'),
            el('p', e.verified + ' verified · ' + e.sampled + ' sampled · ' + e.history + ' from history · ' + e.assumed + ' assumed · ' + e.metadata + ' metadata', 'field-help'));
        const drive = c.drive_scenarios;
        if (drive) {
            const text = drive.stored_payload_bytes.text;
            const detail = el('details');
            detail.append(el('summary', 'Tape · native capacity, no drive savings assumed'));
            if (text) detail.append(
                el('p', 'If the drive compresses only the ' + byteLabel(text) + ' of text identified by filename in uncompressed packages, projected archive bytes change as follows.', 'field-help'),
                reportTable(['Drive ratio on text', 'Archive data'], [['Off', byteLabel(drive.native_archive_bytes)],
                    ...drive.text_only.map(item => [item.ratio + '×', byteLabel(item.archive_bytes)])]));
            detail.append(el('p', 'Software-compressed archives, compressed file types, unknown formats and framing get no further savings. These examples exclude tape overhead. No drive was measured.', 'field-help'));
            panel.append(detail);
        }
    }
    const phases = el('div', undefined, 'forecast-phases');
    for (const row of report.steps) {
        const phase = el('div', undefined, 'forecast-phase');
        const what = el('div');
        what.append(el('strong', row.title), el('small', row.reads));
        const disk = row.control_bytes !== null ? byteLabel(row.control_bytes) + ' local'
            : row.output_bytes === 0 && !['restore', 'archive_restore'].includes(row.operation)
                ? 'No new output' : byteLabel(row.output_bytes) + ' output data';
        const ram = row.reference_rss_bytes ? range(row.reference_rss_bytes, byteLabel) : 'Unknown';
        const cost = el('div');
        cost.append(el('span', disk), el('small', 'Reference RAM · ' + ram));
        phase.append(what, el('span', range(row.seconds, time), 'forecast-time'), cost);
        phases.append(phase);
    }
    panel.append(phases);
    const assumptions = el('details');
    assumptions.append(el('summary', 'Assumptions and limits'));
    for (const text of report.notes) assumptions.append(el('p', text, 'field-help'));
    for (const key of Object.keys(report.effective_bytes_per_second)) {
        const rates = report.effective_bytes_per_second[key];
        assumptions.append(el('p', key + ' · ' + range(rates, byteLabel) + ' per second', 'field-help'));
    }
    panel.append(assumptions);
    return panel;
}

function resourcePanel(title, options, fields = [], changes = []) {
    const panel = el('details', undefined, 'forecast-panel');
    const status = el('p', '', 'field-help'), result = el('div'), workspace = workspaceVersion;
    status.setAttribute('role', 'status');
    panel.append(el('summary', title), ...fields, status, result);
    let version = 0, timer;
    function update() {
        clearTimeout(timer);
        const request = ++version;
        clear(result);
        if (!panel.open) return;
        const args = options();
        if (!args) {
            status.textContent = 'Enter an approximate file count. This is optional and never starts a scan.';
            return;
        }
        status.textContent = 'Estimating…';
        const current = () => version === request && panel.open && workspace === workspaceVersion && document.documentElement.contains(panel);
        timer = setTimeout(async () => {
            if (!current()) return;
            try {
                const report = await read('forecast', args);
                if (!current()) return;
                result.append(resourceSummary(report));
                status.textContent = 'Estimates from Linux test runs. Allow extra space for scratch and logs.';
            } catch (error) {
                if (current()) status.textContent = 'Estimate unavailable. ' + error.message;
            }
        }, 220);
    }
    panel.addEventListener('toggle', update);
    for (const input of changes) {
        input.addEventListener('input', update);
        input.addEventListener('change', update);
    }
    return panel;
}

function scanForecast(source, choices, changes) {
    const previous = source && source.counts && source.counts.files !== undefined ? source : null;
    const grid = el('div', undefined, 'forecast-fields');
    const counts = [
        ['files', 'Estimated files', '100000'],
        ['logical_bytes', 'Total file data', 'Optional, e.g. 2TB'],
        ['directories', 'Folders including root', 'Optional'],
        ['name_bytes', 'Average filename bytes', '42'],
        ['directory_name_bytes', 'Average folder name bytes', '24'],
        ['extension_bytes', 'Average suffix bytes per file', '3 · count missing as 0'],
        ['rate', 'Effective rate per second', 'Optional, e.g. 100MB']
    ].map(([key, title, placeholder]) => {
        const item = field(title);
        item.input.placeholder = placeholder;
        item.input.autocomplete = 'off';
        if (key !== 'logical_bytes' && key !== 'rate') item.input.inputMode = 'numeric';
        grid.append(item.label);
        return [key, item.input];
    });
    const info = el('p', previous ? 'Using the previous observation. Enter a count for a different scenario.' :
        'No source access. Leave these blank to scan without estimating.', 'field-help');
    return resourcePanel('Estimate space, memory and time', () => {
        const args = choices();
        for (const [key, input] of counts) if (input.value.trim()) args[key] = input.value.trim();
        if (args.files === undefined) {
            if (!previous || args.logical_bytes || args.name_bytes || args.directory_name_bytes || args.extension_bytes || args.directories) return null;
            args.snapshot_id = previous.id;
        }
        return args;
    }, [info, grid], changes.concat(counts.map(row => row[1])));
}

function newScan(snapshot = null, source = null) {
    if (!snapshot || typeof snapshot.id !== 'string') snapshot = null;
    const workspace = workspaceVersion;
    const root = directoryField('Source directory', snapshot ? snapshot.path : source ? source.root : '', 'text', 'Choose a mounted folder outside this workspace.'), label = field('Label (optional)', source ? source.label || '' : ''),
        backend = select('Acquisition', [['filesystem', 'Filesystem · enumerate directly'], ['everything', 'Everything · required, no fallback'], ['auto', 'Auto · explicitly permit fallback']], snapshot ? 'filesystem' : defaultOption('defaults.scan.backend')),
        frozen = field('Managed filesystem snapshot ID (optional)', snapshot ? snapshot.id : ''),
        es = field('es.exe path (Windows Everything only)', defaultOption('tools.everything.executable')),
        instance = field('Everything instance', defaultOption('tools.everything.instance')),
        policy = select('Index coverage policy', [['report', 'Report unknown coverage'], ['require-complete', 'Require complete coverage · fail when unproven'], ['reconcile', 'Reconcile by filesystem traversal']], defaultOption('defaults.scan.index_policy')),
        timeout = field('Indexed export timeout · seconds', defaultOption('defaults.scan.timeout'), 'number'),
        hash = checkbox('Read every file now and record SHA-256 (slower)', defaultOption('defaults.scan.hash_files')),
        fingerprints = checkbox('Cache metadata fingerprints for repeat planning', defaultOption('defaults.scan.cache_fingerprints')),
        extensions = checkbox('Cache extensions for file type reports', defaultOption('defaults.scan.cache_extensions')),
        mounts = checkbox('Traverse mounted filesystems below this root', defaultOption('defaults.scan.cross_mounts'));
    if (source) { root.input.disabled = true; label.input.disabled = true; frozen.input.disabled = true; }
    let savedTraversal;
    function capabilities() {
        const owned = !!frozen.input.value.trim();
        if (owned) backend.input.value = 'filesystem';
        backend.input.disabled = owned; root.drives.hidden = root.choose.hidden = root.input.disabled = owned || !!source;
        const indexed = backend.input.value !== 'filesystem';
        const traversing = !indexed || policy.input.value === 'reconcile';
        hash.input.disabled = mounts.input.disabled = !traversing;
        if (!traversing && !savedTraversal) {
            savedTraversal = [hash.input.checked, mounts.input.checked];
            hash.input.checked = mounts.input.checked = false;
        } else if (traversing && savedTraversal) {
            [hash.input.checked, mounts.input.checked] = savedTraversal;
            savedTraversal = null;
        }
        es.input.disabled = instance.input.disabled = timeout.input.disabled = !indexed;
        policy.input.disabled = !indexed;
    }
    backend.input.addEventListener('change', capabilities); policy.input.addEventListener('change', capabilities); frozen.input.addEventListener('input', capabilities); capabilities();
    const indexedOptions = el('section', undefined, 'indexed-options');
    indexedOptions.append(policy.label, es.label, instance.label, timeout.label);
    const updateIndexedOptions = () => { indexedOptions.hidden = backend.input.value === 'filesystem'; };
    backend.input.addEventListener('change', updateIndexedOptions); frozen.input.addEventListener('input', updateIndexedOptions); updateIndexedOptions();
    const mode = el('p', '', 'scan-mode');
    mode.setAttribute('role','status');
    function explainMode() {
        mode.textContent = hash.input.checked ? 'SHA-256 reads each included file now. Staging checks the bytes against this scan. Archive verification can run with the source offline.'
            : backend.input.value === 'filesystem' || policy.input.value === 'reconcile'
                ? 'Metadata only. Staging hashes files as it copies them. Enable SHA-256 now if you need to check against today’s contents.'
                : 'Index coverage can be stale. Hashing and mount traversal require a direct or reconciled scan.';
    }
    hash.input.addEventListener('change', explainMode);
    backend.input.addEventListener('change', explainMode); policy.input.addEventListener('change', explainMode); frozen.input.addEventListener('input', explainMode); explainMode();
    const advancedScan = el('details'); advancedScan.append(el('summary', 'Advanced source and acquisition options'), backend.label, indexedOptions, frozen.label, mounts.label, inspectStorage(root.input, 'source'));
    advancedScan.open = !!snapshot || mounts.input.checked || backend.input.value !== 'filesystem';
    const choices = () => ({
        hash_files: hash.input.checked,
        cache_fingerprints: fingerprints.input.checked,
        cache_extensions: extensions.input.checked
    });
    const extras = el('fieldset', undefined, 'scan-options');
    extras.append(el('legend', 'Optional index caches'), fingerprints.label, extensions.label);
    hash.input.title = 'Check later source reads against a recorded content hash. Adds a full read now.';
    fingerprints.input.title = 'About 34 extra bytes per file in the mixed Linux trial. Otherwise calculated offline from saved metadata.';
    extensions.input.title = 'Saves a second copy of each suffix. Automatic grouping works either way.';
    extras.append(el('p', 'These speed up repeat lookups and use extra space. Both can be rebuilt from the recorded metadata.', 'field-help'));
    advancedScan.append(extras);
    const forecast = scanForecast(source, choices, [hash.input, fingerprints.input, extensions.input, backend.input, policy.input]);
    // A live index has different setup and export costs. Do not present the
    // direct-walk estimate as the cost of an Everything query.
    const showEstimate = () => {
        forecast.hidden = backend.input.value !== 'filesystem' && policy.input.value !== 'reconcile';
        if (forecast.hidden) forecast.open = false;
    };
    backend.input.addEventListener('change', showEstimate);
    policy.input.addEventListener('change', showEstimate);
    frozen.input.addEventListener('input', showEstimate);
    showEstimate();
    function scanArguments() {
        const snapshotId = frozen.input.value.trim();
        const args = Object.assign(choices(), {
            label: label.input.value || null, backend: snapshotId ? 'filesystem' : backend.input.value,
            index_policy: policy.input.value, es: es.input.value, instance: instance.input.value,
            timeout: Number(timeout.input.value), cross_mounts: mounts.input.checked
        });
        if (source) args.source_id = source.source_id;
        if (snapshotId) args.filesystem_snapshot_id = snapshotId;
        else args.root = source ? source.root : root.input.value;
        return args;
    }
    const storage = select('Keep scan in', [['disk', 'This workspace · saved on disk'], ['memory', 'Memory · temporary']], 'disk');
    const location = el('div', undefined, 'scan-location');
    const temporary = () => storage.input.value === 'memory';
    const memory = el('section');
    let trial;
    const fixed = source || snapshot;
    const sizes = button('Folder sizes only…', () => {
        // A summary has no buildable membership. Keep the scan draft intact.
        suspendTask();
        newSurvey({root: root.input.value, cross_mounts: mounts.input.checked});
    });
    function updateStorage() {
        const useMemory = temporary();
        location.classList.toggle('temporary', useMemory);
        storage.input.disabled = !!frozen.input.value.trim() || backend.input.value !== 'filesystem';
        for (const item of [label.label, mode, hash.label, advancedScan]) item.hidden = useMemory;
        sizes.hidden = useMemory || storage.input.disabled;
        memory.hidden = !useMemory;
        if (useMemory) {
            forecast.hidden = true;
            forecast.open = false;
            if (!trial) trial = trialControls(memory, root, mounts);
            trial.update();
        } else {
            if (trial && mounts.label.parentElement !== advancedScan) advancedScan.insertBefore(mounts.label, extras);
            showEstimate();
            setText($('dialog-submit'), 'Scan');
            setDialogOperation('scan', scanArguments);
        }
    }
    location.append(root.label, label.label);
    const fields = [location, mode, hash.label, forecast, advancedScan];
    if (!fixed) {
        const storageRow = el('div', undefined, 'scan-storage');
        storageRow.append(storage.label, sizes);
        fields.splice(1, 0, storageRow);
        fields.push(memory);
    }
    if (source) fields.unshift(el('p', 'Source ' + source.source_id + '. This creates another observation. The selected scan and its plans remain unchanged. Bind a moved source before rescanning.', 'review-note'));
    taskPage(source ? 'Rescan source' : 'Scan source', fields, 'Scan', async () => {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed. Reopen this scan in the current workspace.');
        if (temporary()) {
            if (ramStatus.state !== 'empty') throw new Error('Check the current project in the top bar before starting another temporary scan.');
            return startTrial(trial.args());
        }
        const args = scanArguments();
        if (!args.filesystem_snapshot_id && !args.root.trim()) throw new Error('Enter a source directory or a managed snapshot ID.');
        if (!Number.isInteger(args.timeout) || args.timeout < 1 || args.timeout > 86400) throw new Error('Export timeout must be a whole number from 1 to 86400 seconds.');
        await reviewRecord('scan', args, mode.textContent + ' This saves an inventory and job history. No source files will be written.', async result => {
            scanAttempt = null; $('scan-live').hidden = true; S.scan = result.snapshot_id; S.node = null; S.treeOffset = 0; view('sources'); renderScans(); await tree();
            if (result.counts.errors) $('source-issues').open = true;
            notice(result.counts.errors ? 'Scan recorded with ' + result.counts.errors + ' errors. Review the issues below before building.' :
                'Scan complete · actual backend: ' + result.backend + ' · ' + result.counts.excluded + ' excluded', !!result.counts.errors);
        });
    });
    if (fixed) setDialogOperation('scan', scanArguments);
    else {
        storage.input.addEventListener('change', updateStorage);
        backend.input.addEventListener('change', updateStorage);
        frozen.input.addEventListener('input', updateStorage);
        updateStorage();
    }
}

function newSurvey(source, held = null) {
    const workspace = workspaceVersion;
    const live = 'root' in source;
    const root = directoryField('Folder to summarise', source.root || '', 'text', 'Use a mounted folder outside this workspace.');
    const depth = field('Keep listings through depth', 1, 'number');
    depth.input.min = '0'; depth.input.max = '524288'; depth.input.step = '1';
    const box = depthSlider(depth, 'Survey depth slider', 'Totals only');
    const all = checkbox('Keep every listing');
    const mix = checkbox('Count bytes by file family and size', true);
    const mounts = checkbox('Include nested mounts', !!source.cross_mounts);
    const output = field('New summary file (optional)', '', 'text', 'Enter a new .jsonl.gz path for a checked compressed report. Leave blank for a preview.');
    const note = el('p', undefined, 'muted');
    function argumentsForSurvey() {
        const args = live ? {root: root.input.value.trim(), cross_mounts: mounts.input.checked} : Object.assign({}, source);
        args.depth = all.input.checked ? 'all' : Number(depth.input.value);
        if (args.depth !== 'all' && (!depth.input.value || !Number.isInteger(args.depth) || args.depth < 0 || args.depth > 524288)) throw new Error('Enter a whole depth from 0 to 524288 or keep every listing.');
        args.mix = mix.input.checked;
        if (output.input.value.trim()) args.output = output.input.value.trim();
        return args;
    }
    function refresh() {
        root.label.hidden = mounts.label.hidden = !live;
        box.hidden = all.input.checked;
        setText(note, (live ? 'Visit every reachable folder. ' : 'Use recorded entries offline. ') +
            'Depth 1 shows root files and one total per child folder. Zero omits all names. The project keeps job inputs and preview history. A summary cannot be built or restored.');
        setDialogOperation(output.input.value.trim() ? 'export_inventory' : 'survey', argumentsForSurvey);
    }
    function show(result, args) {
        const t = result.totals;
        const nodes = [el('p', result.state + ' · ' + t.files.toLocaleString() + ' files · ' + t.directories.toLocaleString() + ' folders · ' + byteLabel(t.logical_bytes)),
            el('p', result.scope + ' ' + result.summarised_files.toLocaleString() + ' files grouped below the boundary.', 'muted')];
        if (Object.keys(result.issues).length) nodes.push(exactRecord(result.issues, 'Review exclusions and errors'));
        if (result.path) nodes.push(el('p', 'Checked ' + result.path + ' · ' + byteLabel(result.bytes)));
        if (result.preview && result.preview.length) nodes.push(reportTable(['Path', 'Record', 'Files', 'Logical size'], result.preview.map(r => [
            r.path, r.record, r.files, r.record === 'directory' ? null : byteLabel(r.record === 'file' ? r.size : r.logical_bytes)])));
        if (result.truncated) nodes.push(el('p', 'Preview limited. Choose an output file for every record.'));
        if (held && Number.isInteger(args.depth) && args.depth > 0)
            nodes.push(button('Replan from RAM at this depth…', () => newPlan(args.depth, held)));
        if (args.snapshot_id && args.snapshot_id === S.scan && Number.isInteger(args.depth) && args.depth > 0)
            nodes.push(button('Plan from the exact scan at this depth…', () => newPlan(args.depth)));
        nodes.push(exactRecord(result, 'Inspect totals and file mix'));
        taskPage('Folder summary', nodes);
        $('dialog').classList.add('report-page');
    }
    const fields = [note, all.label, box, mix.label, output.label];
    if (live) fields.unshift(root.label, mounts.label);
    else fields.unshift(el('p', held ? 'Current scan in memory' : 'Recorded scan · ' + source.snapshot_id));
    taskPage('Folder summary', fields, 'Continue', async () => {
        if (workspace !== workspaceVersion) throw new Error('Reopen the survey in the current workspace.');
        const args = argumentsForSurvey();
        if (args.root === '') throw new Error('Choose a folder to survey.');
        const done = result => show(result, args);
        if (args.output) await reviewAndRun('export_inventory', args, done);
        else await work('survey', args, done);
    });
    for (const input of [all.input, output.input]) input.addEventListener('input', refresh);
    refresh();
}

function memoryLimitControl() {
    const control = field('RAM per database · MiB', '', 'number', 'Leave blank for automatic sizing on this computer. Queues, copies and sorting need additional memory.');
    control.input.placeholder = 'Automatic';
    control.input.min = '0'; control.input.step = 'any';
    control.options = () => {
        const text = String(control.input.value).trim();
        if (!text) return {};
        const bytes = Number(text) * 1048576;
        if (!Number.isSafeInteger(bytes) || bytes < 512) throw new Error('Enter an exact positive byte allowance in MiB, or leave the field blank.');
        return {ram_budget: bytes};
    };
    return control;
}

function trialControls(panel, root, mounts) {
    const plan = planControls(null, null, true);
    const grouping = el('details');
    grouping.append(el('summary', 'Archive settings'), ...plan.fields);
    const allowance = memoryLimitControl();
    const output = field('New project file', projectOutput(), 'text', 'Enter a new AP2 project filename (.ap2) outside the source and workspace.');
    const finish = select('After planning', [['keep', 'Keep in RAM'], ['checkpoint', 'Save to disk and keep in RAM'], ['save', 'Save to disk and close'], ['preview', 'Preview once and discard']], 'keep');
    const memoryOnly = checkbox('Use extra RAM to avoid an uncompressed scratch database');
    const saving = () => ['save', 'checkpoint'].includes(finish.input.value);
    const note = el('p', '', 'field-help'), options = el('details');
    note.setAttribute('role', 'status');
    options.append(el('summary', 'Memory and save options'), allowance.label, finish.label, output.label, memoryOnly.label);
    panel.append(el('p', 'One folder tree, metadata only. The first plan is automatic. Labels, scan hashes and optional index caches require a saved scan.', 'scan-mode'), note, grouping, options);
    function args() {
        const value = Object.assign({root: root.input.value.trim(), cross_mounts: mounts.input.checked}, allowance.options(), plan.read());
        if (!value.root) throw new Error('Choose a folder to plan.');
        if (['keep', 'checkpoint'].includes(finish.input.value)) value.retain = true;
        if (saving()) {
            if (memoryOnly.input.checked) value.no_disk_scratch = true;
            value.output = output.input.value.trim();
            if (!value.output) throw new Error('Choose a new file to save the project.');
        }
        return value;
    }
    function update() {
        const save = saving(), preview = finish.input.value === 'preview';
        if (mounts.label.parentElement !== options) options.append(mounts.label);
        output.label.hidden = output.input.disabled = !save;
        memoryOnly.label.hidden = memoryOnly.input.disabled = !save;
        setText(note, (finish.input.value === 'checkpoint' ? 'Check a compressed copy and keep working in memory.'
            : save ? 'Save a compressed scan and plan after review. This can use temporary disk space.'
            : preview ? 'Only the preview remains. You cannot replan or save it afterwards.'
            : 'Continue on disk or save before quitting the service.') + ' Job history stays on disk.');
        setText($('dialog-submit'), save ? 'Review save' : preview ? 'Preview once' : 'Scan and plan');
        setDialogOperation(save ? 'export' : 'ram_plan', args);
    }
    finish.input.addEventListener('change', update);
    return {args, update};
}

function startTrial(input) {
    const origin = activeFormContext;
    if (input.output) return reviewAndRun('export', input, result => finishTrial(result));
    return work('ram_plan', input, result => finishTrial(result, origin));
}

function finishTrial(result, origin = null) {
    // A completed submission must not replace a different draft or offer
    // the already accepted form for submission again after navigation.
    if (origin) releaseDraft(origin);
    if (origin ? activeFormContext !== origin : dialogOpen()) {
        notice(result.retained ? 'RAM project updated. Open it from the top bar.' :
            result.saved ? 'Project saved to ' + result.export.path : 'Preview complete. See the result in Jobs.');
        return;
    }
    showTrial(result);
}

function recoveryWarning(result) {
    if (result.recovery_gap) return 'Local recovery is unconfirmed. Save another copy to restart recovery history.';
    if (result.recovery_limit) return 'Recovery covers the first ' + result.recovery_limit + ' changes since the last save. Save another copy to include this change.';
    return '';
}
function showTrial(result) {
    const counts = result.plan.counts;
    const copy = result.saved && result.export;
    const summary = el('section', undefined, 'ram-summary');
    summary.append(el('h3', result.retained ? (copy ? 'In RAM · Copy saved to disk' : 'In RAM · Unsaved') :
        copy ? 'Saved to disk · RAM session closed' : 'Preview only · RAM session closed'));
    if (result.retained) summary.append(el('p', result.proposals + (result.proposals === 1 ? ' proposal' : ' proposals') +
        (copy ? ' · Changes need a new save.' : ' · Save before quitting the service.')));
    if (result.recovered) {
        const n = result.checkpoint.changes;
        summary.append(el('p', 'Recovered in RAM · ' + (n ? n + (n === 1 ? ' change replayed' : ' changes replayed') : 'Checked saved proposal') + '. No source files were opened.'));
    }
    const warning = recoveryWarning(result);
    if (warning) summary.append(el('p', warning, 'review-note'));
    else if (result.checkpoint) summary.append(el('p', 'File → Recover RAM project uses the checked copy and local job history. Only saved changes travel with the file.', 'muted'));
    if (copy) {
        summary.append(el('p', 'Checked ' + copy.path + ' · ' + byteLabel(copy.bytes), 'path'),
            el('p', 'To build archives, open the copy in a new workspace and reconnect the source.'));
    } else if (!result.retained) summary.append(el('p', 'The scan and plan were discarded after this preview.'));
    const nodes = [el('p', result.state + ' · ' + counts.files.toLocaleString() + ' files · ' + counts.packages + ' packages · ' + byteLabel(result.planning_bytes) + ' grouping size'),
        el('p', 'Catalogue ' + byteLabel(result.database_bytes) + ' · ' + counts.source_errors + ' errors · ' + counts.excluded_observations + ' exclusions · ' + counts.blocked_packages + ' blocked packages'),
        summary,
        reportTable(['Folder', 'Kind', 'Files', 'Grouping size', 'Above maximum'], result.packages.map(r => [
            r.anchor || 'Root', r.kind, r.file_count, byteLabel(r.estimated_bytes), r.size_advice && r.size_advice.over_limit_bytes ? byteLabel(r.size_advice.over_limit_bytes) : '—']))];
    const actions = el('div', undefined, 'ram-actions');
    if (copy && !result.retained) actions.append(button('Open project copy…', () => fileAction('import', copy.path), 'primary'));
    if (result.retained) {
        const adjust = button('Adjust grouping…', () => newPlan(null, result));
        if (result.plan.policy && result.plan.policy.locked_packages && result.plan.policy.locked_packages.length) {
            adjust.disabled = true;
            summary.append(el('p', 'Unlock protected groups on Plan before replacing the grouping.', 'review-note'));
        }
        if (result.plan_ref) actions.append(button('Edit on Plan', () => openTemporaryPlan(result), 'primary'));
        actions.append(button('Continue on disk…', () => fileAction('import', '', result)),
            adjust,
            button('Folder summary…', () => newSurvey({project: result.project}, result)),
            button(copy ? 'Save another copy…' : 'Save project…', () => saveTrial(result)));
        actions.append(button(copy ? 'Close RAM project…' : 'Discard RAM project…', () => discardTrial(result), 'secondary'));
    }
    if (result.retained) {
        const changed = el('p', '', 'review-note');
        changed.id = 'ram-changed';
        changed.hidden = true;
        changed.dataset.project = result.project;
        changed.dataset.state = copy ? 'saved' : 'unsaved';
        summary.id = 'ram-summary';
        actions.id = 'ram-actions';
        summary.append(resourcePanel('Size, time and tape estimates', () => ({project: result.project})));
        nodes.splice(3, 0, changed);
    }
    if (result.retained || copy) nodes.splice(3, 0, actions);
    if (result.truncated) nodes.push(el('p', 'Only the largest groups that fit in the preview are shown.'));
    nodes.push(exactRecord(result, 'Inspect plan, settings and coverage'));
    taskPage('RAM plan results', nodes);
    $('dialog').classList.add('report-page');
}

function saveTrial(result) {
    const output = field('New RAM project file', projectOutput(), 'text', 'Enter a new AP2 project filename (.ap2) outside the source and workspace.');
    const memoryOnly = checkbox('Use extra RAM to avoid an uncompressed scratch database');
    const args = () => Object.assign({project: result.project, output: output.input.value.trim()}, memoryOnly.input.checked ? {no_disk_scratch: true} : {});
    taskPage('Save RAM project', [output.label, memoryOnly.label, el('p', 'Save the ' + size(result.database_bytes) + ' inventory and ' + result.proposals + (result.proposals === 1 ? ' proposal' : ' proposals') + ' as a compressed AP2 project. The review shows temporary space needs.')], 'Review save', () =>
        reviewAndRun('export', args(), receipt => finishTrial(Object.assign({}, result, {saved: true, export: receipt, checkpoint: receipt.checkpoint, recovered: false, recovery_limit: null, recovery_gap: false}))));
    setDialogOperation('export', args);
}

function refreshTrialClose(status) {
    const closing = activeFormContext && activeFormContext.ramClose;
    if (!closing || submitBusy) return;
    const waiting = status.state === 'busy' || status.state === 'unavailable';
    if (!waiting && (status.project !== closing.project || status.state !== closing.state)) {
        dialog('RAM project changed', el('p', status.state === 'empty'
            ? 'The project is already closed.'
            : 'Open the current RAM project to review its latest changes before closing it.'));
        $('dialog-cancel').focus();
        return;
    }
    $('dialog-submit').disabled = waiting;
    $('dialog-status').textContent = waiting ? 'Waiting for the current RAM project status.' : '';
}

function discardTrial(result, reviewPath = '') {
    const args = {project: result.project};
    const saved = result.saved;
    const copied = reviewPath && !saved;
    dialog(saved || copied ? 'Close RAM project?' : 'Discard RAM project?', el('p',
        'Close the scan and all ' + result.proposals + ' proposal(s) in memory. ' +
        (copied ? 'The new workspace keeps this scan and its plans.' : saved ? 'Your saved copy stays on disk.' : 'Unsaved changes will be lost. Earlier saves and job records remain.') +
        (reviewPath ? ' Then review opening ' + reviewPath + '.' : '')),
        reviewPath ? 'Close project and review' : saved ? 'Close project' : 'Discard project', () => work('ram_discard', args, () => {
            if (activeFormContext !== page) return;
            closeDialog(); notice(copied ? 'Workspace copy kept. RAM project closed.' : saved ? 'RAM project closed. Your saved copy stays on disk.' : 'RAM project discarded.');
            if (reviewPath) return reviewWorkspace(reviewPath);
            if (S.view === 'sources') $('new-scan').focus(); else $('main').focus();
        }));
    const page = activeFormContext;
    page.ramClose = { project: result.project, state: saved ? 'saved' : 'unsaved' };
    $('dialog-cancel').focus();
    setDialogOperation('ram_discard', args);
}

async function recoverRam(cursors = []) {
    const ticket = beginRead('ram-history'), page = dialogVersion, screen = S.view, workspace = workspaceVersion;
    const query = {recoveries: true};
    if (cursors.length) query.before = cursors[cursors.length - 1];
    const history = await read('ram_current', query);
    if (!currentRead('ram-history', ticket) || workspace !== workspaceVersion ||
        page !== dialogVersion || screen !== S.view || serviceStopped) return;
    const title = 'Recover RAM project';
    if (ramStatus.state !== 'empty') {
        taskPage(title, [el('p', 'Close the current RAM project before recovering another one. Save any changes you need first.'),
            button('Open current project…', () => { closeDialog(); return openRam(); })]);
        return;
    }
    const rows = history.recoveries, navigation = el('div', undefined, 'ram-actions');
    if (cursors.length) navigation.append(button('Newer entries', () => recoverRam(cursors.slice(0, -1))));
    if (history.before) navigation.append(button('Older entries', () => recoverRam(cursors.concat(history.before))));
    const deferred = history.deferred || [];
    if (deferred.length) {
        navigation.append(el('p', 'Some recovery records need more working memory. Free memory and retry.'),
            button('Retry this page', () => recoverRam(cursors)));
    }
    if (!rows.length) {
        if (deferred.length) { taskPage(title, [navigation]); return; }
        taskPage(title, [el('p', history.before || cursors.length ? 'No recovery records on this page.' :
            'No local saves found. Choose “Save to disk and keep in RAM” when planning, or save an open RAM project. For a portable copy, use File → Open project copy.'), navigation]);
        return;
    }
    const choice = select('Saved project or later change', rows.map(row => [row.job,
        (row.changes ? 'Change ' + row.changes : 'Saved copy') + ' · ' + operationVisible(row.label) + ' · ' + localDate(row.completed)]), rows[0].job);
    const detail = el('section', undefined, 'ram-summary');
    detail.setAttribute('role', 'status');
    const selected = () => rows.find(row => row.job === choice.input.value);
    const memory = memoryLimitControl();
    function update() {
        const row = selected();
        memory.input.value = '';
        clear(detail).append(el('strong', operationVisible(row.label), 'path'), el('p', localDate(row.completed), 'muted'), el('p', operationVisible(row.path), 'path'),
            el('p', byteLabel(row.database_bytes) + ' database · ' + row.proposals + (row.proposals === 1 ? ' proposal' : ' proposals') +
                (row.samples ? ' · ' + row.samples + (row.samples === 1 ? ' later measurement' : ' later measurements') : '')),
            el('p', row.changes ? 'Check the file, then reproduce ' + row.changes + (row.changes === 1 ? ' change' : ' changes') + ' from Jobs. Save a new copy to take the changes with you.' : 'Check the file and open the saved proposal in RAM.'));
    }
    choice.input.addEventListener('change', update);
    update();
    if (!history.available) {
        taskPage(title, [choice.label, detail, navigation, el('p', 'This runtime cannot reopen a database in RAM. Import the saved copy on disk. Later changes need a runtime with SQLite deserialization.'),
            button('Import saved copy…', () => fileAction('import', selected().path))]);
        return;
    }
    function args() {
        if (workspace !== workspaceVersion) throw new Error('Workspace changed. Reopen the recovery list.');
        return Object.assign({recover_job: selected().job, retain: true}, memory.options());
    }
    taskPage(title, [choice.label, detail, navigation, memory.label,
        el('p', 'Keep the original save at the path shown. Source files can stay offline. No archive will be written.', 'muted')],
        'Recover in RAM', () => {
            const origin = activeFormContext;
            return work('ram_plan', args(), result => finishTrial(result, origin));
        });
    setDialogOperation('ram_plan', args);
}
