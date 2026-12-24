"""Operator-only, single-start candidate qualification under the shared barrier."""
from __future__ import annotations
import hashlib
import importlib
import json
import os
from pathlib import Path, PureWindowsPath
import sqlite3
import subprocess
import sys
import time

import qualification_full_cycle as full_cycle


def api():
    import polygon
    return polygon


def retained_vr_exit(state, ident, steps):
    """Verify a named VR lifetime ended before its numeric PID was reused."""
    records = [record for record in state.get('vrProcessCustody', {}).get('retired', ())
               if record.get('identity') == ident]
    if len(records) != 1 or records[0].get('reason') != 'exact-exit':
        return False
    retirement = records[0]
    proof = retirement.get('proof')
    confirmations = [retirement.get('initialExitObservation'), retirement.get('confirmationExitObservation')]
    if proof != confirmations[1] or not all(
            isinstance(sample, dict) and sample.get('schemaVersion') == 1
            and sample.get('status') == 'exited' and sample.get('handleRetained') is True
            and sample.get('identityVerified') is True and sample.get('identity') == ident
            and sample.get('expectedIdentity') == ident
            for sample in confirmations):
        return False
    matches = []
    with steps.open(encoding='utf-8') as stream:
        for line in stream:
            event = json.loads(line)
            if event.get('kind') == 'vr-exact-identity-retired' and event['retirement'].get('identity') == ident:
                matches.append(event)
    return (len(matches) == 1 and matches[0]['retirement'] == retirement
            and matches[0].get('replacementNotOwned') is True)


def inventory(root):
    m = api()
    root = Path(root).resolve()
    files = []
    for p in sorted(root.rglob('*')):
        if '__pycache__' in p.parts or p.suffix == '.pyc':
            continue
        if p.is_symlink() or bool(getattr(p.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('Candidate inventory cannot contain links')
        if p.is_file():
            files.append({'path': str(p), 'sha256': m.digest(p)})
    if not files or not (root / 'skyrim_autotest/runner.py').is_file():
        raise ValueError('Candidate executor package required')
    return files


def check_full_cycle_inputs(plan, config_path, scenario_path, timeout=30):
    edition = plan['configuration']['game_edition']
    timed = full_cycle.scenario_variant(edition, plan.get('scenario')) == full_cycle.TIMED_VARIANT
    if timed and (api().digest(config_path) != plan.get('configBytesSha256')
                  or api().digest(scenario_path) != plan.get('scenarioSha256')):
        raise ValueError('Timed qualification configuration or scenario bytes differ from the frozen plan')
    executor = Path(plan['executor'])
    child = subprocess.run(
        [sys.executable, '-E', '-s', '-B', '-X', 'utf8', str(executor / 'run.py'),
         '--config', str(config_path), 'config-check', '--qualification',
         '--profile', plan['orderData']['profile'], '--scenario', str(scenario_path)],
        cwd=executor, capture_output=True, encoding='utf-8', timeout=timeout,
    )
    if child.returncode:
        raise ValueError('Full-cycle input/profile validation refused: ' + child.stdout + child.stderr)
    proof = json.loads(child.stdout)
    file_proof = proof.get('qualificationInputs') if isinstance(proof, dict) else None
    profile_proof = proof.get('qualificationProfile') if isinstance(proof, dict) else None
    if (not isinstance(file_proof, dict) or not isinstance(profile_proof, dict)
            or file_proof.get('edition') != edition or profile_proof.get('edition') != edition
            or profile_proof.get('profile') != plan['orderData']['profile']
            or proof.get('configurationValid') is not True or proof.get('scenarioValid') is not True
            or type(proof.get('reservedRestarts')) is not int or proof['reservedRestarts'] != 0):
        raise ValueError('Full-cycle validation requires proofs for the selected edition and profile and zero restarts')
    if timed:
        full_cycle.timed_input_receipt(plan, proof)
    return proof


class Qualifications:
    def init_qualifications(self):
        with self.connect() as con:
            con.execute('''CREATE TABLE IF NOT EXISTS qualifications (
                id TEXT PRIMARY KEY, request TEXT NOT NULL, status TEXT NOT NULL,
                expires REAL, packet TEXT)''')
            con.execute('''CREATE TABLE IF NOT EXISTS qualification_releases (
                id TEXT PRIMARY KEY, review TEXT NOT NULL)''')

    def qualification_show(self, identity):
        with self.connect() as con:
            row = con.execute('SELECT * FROM qualifications WHERE id=?', (identity,)).fetchone()
        if not row:
            raise ValueError('Unknown qualification')
        return dict(row)

    @staticmethod
    def qualification_busy(con):
        return (con.execute("SELECT id FROM jobs WHERE status='running'").fetchone() or
                con.execute("SELECT id FROM game_sessions WHERE status IN ('preparing','running','finalizing')").fetchone() or
                con.execute("SELECT id FROM retry_attempts WHERE status IN ('running','collecting')").fetchone() or
                con.execute("SELECT id FROM cycle_slots WHERE status IN ('reserved','blocked')").fetchone())

    def qualification_verify(self, row, authority=True):
        m = api()
        plan = json.loads(row['request'])
        if inventory(plan['executor']) != plan['executorPins']:
            raise ValueError('Candidate executor inventory changed')
        if not authority and (self.local / 'qualifications' / plan['id'] / 'collection-repair.json').exists():
            from qualification_collection_repair import verify
            verify(self, row, plan)
            return plan
        for pin in plan['pins']:
            if m.digest(pin['path']) != pin['sha256']:
                raise ValueError('Qualification pin changed: ' + pin['path'])
        if authority:
            m.owner_evidence(plan, Path(plan['requestPath']))
        return plan

    def register_qualification(self, path, *, series=False):
        m = api()
        path = Path(path).resolve()
        request = m.read(path)
        if (request.get('schemaVersion') != 1 or request.get('kind') != 'tool-qualification'
                or not m.SAFE_ID.fullmatch(request.get('id', ''))
                or request.get('maximumActualGameStarts') != 1
                or type(request.get('maximumActualGameStarts')) is not int
                or request.get('maximumWallSeconds') != 900):
            raise ValueError('Operator tool qualification requires one start and 900 seconds')
        m.owner_evidence(request, path)
        scoped = request.get('scenarioContract') == full_cycle.CONTRACT
        if 'scenarioContract' in request and not scoped:
            raise ValueError('Unsupported qualification scenario contract')
        baseline = request.get('cumulativeActualGameStartsBefore')
        if ('cumulativeActualGameStartsBefore' not in request or
                (baseline is not None and (type(baseline) is not int or baseline < 0))):
            raise ValueError('Reviewed cumulative actual start baseline required')
        for key in ('verifiedBy', 'reason'):
            m.required_string(request, key)
        for key in ('order', 'executor'):
            request[key] = str((path.parent / m.required_string(request, key)).resolve())
        order_path = Path(request['order'])
        order_bytes = order_path.read_bytes()
        order = json.loads(order_bytes.decode('utf-8-sig'))
        selection = order.get('profileSelection', {'mode': 'active'})
        allowed_selection = ('active', 'exclusive') if scoped else ('active',)
        if (order.get('schemaVersion') != 1 or order.get('mode') != 'automatic'
                or order.get('cycle') or not isinstance(selection, dict)
                or selection.get('mode', 'active') not in allowed_selection):
            raise ValueError('Dedicated schema1 automatic tool order and supported profile selection required')
        if selection.get('mode') == 'exclusive':
            if (selection.get('authority') != 'owner'
                    or selection.get('ownerAuthorization') != request['ownerAuthorization']):
                raise ValueError('Exclusive qualification profile requires the same direct owner evidence')
            self.validate_profile_selection(order)
        for key in ('id', 'sourceThreadId', 'sourceChat', 'subject', 'purpose', 'profile'):
            m.required_string(order, key)
        if not m.SAFE_ID.fullmatch(order['id']) or not order.get('testing') or not order.get('collect'):
            raise ValueError('Tool order identity/testing/collection required')
        self.validate_testing(order['testing'])
        config_path = (Path(request['order']).parent / order['config']).resolve()
        scenario_path = (Path(request['order']).parent / order['scenario']).resolve()
        config_bytes, scenario_bytes = config_path.read_bytes(), scenario_path.read_bytes()
        config, scenario = (json.loads(raw.decode('utf-8-sig')) for raw in (config_bytes, scenario_bytes))
        timed = False
        if scoped:
            full_cycle.validate(order, config, scenario, request['order'])
            request['scenarioSha256'] = hashlib.sha256(scenario_bytes).hexdigest()
            timed = full_cycle.scenario_variant(config['game_edition'], scenario) == full_cycle.TIMED_VARIANT
            if timed:
                request['configBytesSha256'] = hashlib.sha256(config_bytes).hexdigest()
        else:
            if scenario.get('kind') or scenario.get('postSteps') or not scenario.get('steps'):
                raise ValueError('Qualification requires generic steps without probes/postSteps')
            for step in scenario['steps']:
                args = step.get('args', {})
                if (step.get('tool') in ('console', 'game') or
                        'restart' in json.dumps(args).lower()):
                    raise ValueError('Qualification forbids restarts and arbitrary game/console commands')
        pins = []
        def pin(file, expected=None):
            file = Path(file).resolve()
            sha = m.digest(file)
            if expected is not None and sha != expected:
                raise ValueError('Qualification input changed or differs from its pin: ' + str(file))
            pins.append({'path': str(file), 'sha256': sha})
        pin(order_path, hashlib.sha256(order_bytes).hexdigest())
        for file in (path, config_path, scenario_path,
                     self.local / 'config.json', request['ownerAuthorization']['path']):
            pin(file)
        if scoped and next(p['sha256'] for p in pins if p['path'] == str(scenario_path)) != request['scenarioSha256']:
            raise ValueError('Qualification scenario changed during registration')
        if timed:
            if next(p['sha256'] for p in pins if p['path'] == str(config_path)) != request['configBytesSha256']:
                raise ValueError('Timed qualification configuration changed during registration')
            extensions = config.get('test_extensions', ())
            if not isinstance(extensions, list) or not extensions:
                raise ValueError('Timed qualification requires pinned extension manifests')
            for item in extensions:
                if (not isinstance(item, dict) or not isinstance(item.get('path'), str)
                        or not Path(item['path']).is_absolute() or not isinstance(item.get('sha256'), str)
                        or not m.SHA.fullmatch(item['sha256'])):
                    raise ValueError('Timed qualification requires absolute, pinned extension manifests')
                pin(item['path'], item['sha256'])
        accounting = request.get('launchAccounting')
        if not isinstance(accounting, dict):
            raise ValueError('Pinned independently reviewed launch accounting required')
        accounting_path = (path.parent / m.required_string(accounting, 'path')).resolve()
        if m.digest(accounting_path) != accounting.get('sha256'):
            raise ValueError('Launch accounting pin mismatch')
        review = m.read(accounting_path)
        if ('cumulativeActualGameStarts' not in review or
                review['cumulativeActualGameStarts'] != baseline or
                not review.get('verifiedBy') or not review.get('reason')):
            raise ValueError('Accounting review and baseline differ')
        pin(accounting_path)
        request.pop('accountingPins', None)  # derived evidence; never caller-selected packet files
        if baseline is None:
            # An ended uncertain history never becomes zero merely because a
            # newly authorized, independently bounded qualification is starting.
            history = review.get('historyPins')
            if (review.get('accountingStatus') != 'historical_unknown' or
                    not isinstance(history, list) or not 1 <= len(history) <= 32):
                raise ValueError('Unknown cumulative accounting requires reviewed historical packet pins')
            m.required_string(review, 'verifiedBy')
            m.required_string(review, 'reason')
            with self.connect() as con:
                registered = {r['id']: json.loads(r['packet']) for r in
                              con.execute('SELECT id,packet FROM qualifications WHERE packet IS NOT NULL')}
            history_pins, seen = [], set()
            for item in history:
                if not isinstance(item, dict):
                    raise ValueError('Historical accounting packet pin required')
                file = (accounting_path.parent / m.required_string(item, 'path')).resolve()
                expected = item.get('sha256')
                if (not isinstance(expected, str) or not m.SHA.fullmatch(expected) or
                        m.digest(file) != expected or file in seen):
                    raise ValueError('Historical accounting packet pin mismatch or duplicate')
                prior = m.read(file)
                reference = registered.get(prior.get('id'))
                if (prior.get('schemaVersion') != 1 or prior.get('kind') not in
                        ('qualification-held-diagnostic', 'tool-qualification-result',
                         'qualification-pre-native-result') or
                        'cumulativeActualGameStartsAfter' not in prior or
                        prior['cumulativeActualGameStartsAfter'] is not None or
                        not reference or Path(reference['path']).resolve() != file or
                        reference.get('sha256') != expected):
                    raise ValueError('Historical accounting must retain a registered unknown cumulative packet')
                seen.add(file)
                pin(file)
                history_pins.append({'path': str(file), 'sha256': expected})
            request['accountingPins'] = [{'path': str(accounting_path),
                                          'sha256': m.digest(accounting_path)}, *history_pins]
        for item in order.get('inputs', []):
            file = (Path(request['order']).parent / item['path']).resolve()
            pin(file, item.get('sha256') or '')
        for item in config.get('staged_plugins', []):
            file = Path(item['source']).resolve()
            pin(file, item.get('sha256') or '')
        fixture = scenario.get('fixture')
        if fixture:
            directory = Path(config.get('fixture_dir') or Path(config['profiles']) / order['profile'] / 'saves')
            for ext in ('ess', 'skse'):
                file = directory / (fixture['saveStem'] + '.' + ext)
                if m.digest(file) != fixture[ext + 'Sha256']:
                    raise ValueError('Qualification fixture mismatch')
                pin(file)
        for file in m.HERE.glob('*.py'):
            pin(file)
        request.update(requestPath=str(path), orderData=order, configuration=config,
                       scenario=scenario, configPath=str(config_path), scenarioPath=str(scenario_path),
                       executorPins=inventory(request['executor']), pins=pins)
        request.pop('operatorSeries', None)
        if series:
            request['operatorSeries'] = True
        canonical = json.dumps(request, sort_keys=True)
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            old = con.execute('SELECT * FROM qualifications WHERE id=?', (request['id'],)).fetchone()
            if old:
                if old['request'] != canonical:
                    raise ValueError('Qualification identity is immutable')
                return {'id': request['id'], 'duplicate': True}
            if (self.qualification_busy(con) or self.qualification_unsettled(con)
                    or con.execute('SELECT id FROM jobs WHERE id=?', (order['id'],)).fetchone()):
                raise ValueError('Recover existing owner or qualification first; do not reuse mod orders')
            if series:
                from standing_launch import other_work_has_priority
                if (con.execute('SELECT 1 FROM pipeline_holds').fetchone()
                        or other_work_has_priority(self, con) or list(self.queue_candidates(con))):
                    raise ValueError('Competing work precedes this launch series')
                for candidate in self.queue_candidates(con, standing_only=True):
                    try:
                        self.preview_standing_platform(json.loads(candidate['request']))
                    except (ValueError, OSError, TypeError, KeyError):
                        continue
                    raise ValueError('A ready standing order precedes this launch series')
            con.execute("INSERT INTO qualifications VALUES(?,?,'prepared',NULL,NULL)", (request['id'], canonical))
            con.execute('INSERT INTO pipeline_holds VALUES(?,?)',
                        ('qualification-' + request['id'], 'Exclusive qualification lease; retain after completion until owner-reviewed clearance'))
            self.event(con, request['id'], 'qualification_prepared')
        return {'id': request['id'], 'status': 'prepared', 'holdId': 'qualification-' + request['id']}

    def cancel_unused_series(self, identity, review_path):
        """Only an undispatched, prepared series member can finish this way."""
        from qualification_terminal import settled_abandonment
        m = api()
        review_path = Path(review_path).resolve()
        review = m.read(review_path)
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT * FROM qualifications WHERE id=?', (identity,)).fetchone()
            if not row or row['status'] != 'prepared' or row['packet'] or row['expires'] is not None:
                raise ValueError('Only an unused prepared reservation can be cancelled')
            plan = json.loads(row['request'])
            if plan.get('operatorSeries') is not True or review.get('ownerAuthorization') != plan['ownerAuthorization']:
                raise ValueError('Not the authorized operator series')
            hold = 'qualification-' + identity
            baseline = plan['cumulativeActualGameStartsBefore']
            event = dict(id=identity, status='abandoned', actualGameStarts=0,
                         cumulativeActualGameStartsBefore=baseline, cumulativeActualGameStartsAfter=baseline,
                         review=dict(path=str(review_path), sha256=m.digest(review_path)), reviewed=review,
                         globalProviderQualified=False, launchAuthorityGranted=False)
            if con.execute('DELETE FROM pipeline_holds WHERE id=?', (hold,)).rowcount != 1:
                raise ValueError('Missing own reservation')
            con.execute("UPDATE qualifications SET status='abandoned' WHERE id=?", (identity,))
            self.event(con, identity, 'qualification_prepared_abandoned', json.dumps(event, sort_keys=True))
            final = con.execute('SELECT * FROM qualifications WHERE id=?', (identity,)).fetchone()
            if not settled_abandonment(self, con, final):
                raise ValueError('Prepared abandonment not established')
        return event

    def qualification_unsettled(self, con, ignore=None):
        from qualification_terminal import settled_abandonment
        for row in con.execute("SELECT * FROM qualifications WHERE status NOT IN ('recorded','released')").fetchall():
            if (ignore is None or row['id'] != ignore) and not settled_abandonment(self, con, row):
                return True
        return False

    def qualification_guard(self, con, identity):
        if self.qualification_busy(con):
            raise ValueError('Another shared owner or installation blocks qualification')
        if self.qualification_unsettled(con, ignore=identity):
            raise ValueError('Another unsettled qualification blocks qualification')
        holds = [r['id'] for r in con.execute('SELECT id FROM pipeline_holds')]
        if holds != ['qualification-' + identity]:
            raise ValueError('Qualification requires its own exclusive lease and no other holds')

    def qualification_run(self, identity):
        m = api()
        row = self.qualification_show(identity)
        plan = self.qualification_verify(row)
        config_bytes = scenario_bytes = None
        if plan.get('scenarioContract') == full_cycle.CONTRACT:
            scenario_bytes = Path(plan['scenarioPath']).read_bytes()
            if hashlib.sha256(scenario_bytes).hexdigest() != plan['scenarioSha256']:
                raise ValueError('Qualification scenario bytes changed before dispatch')
            if full_cycle.scenario_variant(plan['configuration']['game_edition'], plan['scenario']) == full_cycle.TIMED_VARIANT:
                config_bytes = Path(plan['configPath']).read_bytes()
                if hashlib.sha256(config_bytes).hexdigest() != plan['configBytesSha256']:
                    raise ValueError('Timed qualification configuration bytes changed before dispatch')
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            if con.execute('SELECT status FROM qualifications WHERE id=?', (identity,)).fetchone()[0] != 'prepared':
                raise ValueError('Qualification may be dispatched only once')
            self.qualification_guard(con, identity)
            expires = min(time.time() + 900, plan['deadlineUtc'])
            con.execute("UPDATE qualifications SET status='running',expires=? WHERE id=?", (expires, identity))
        folder = self.local / 'qualifications' / identity
        m.write(folder / 'plan.json', plan)
        if config_bytes is None:
            m.write(folder / 'config.json', plan['configuration'])
        else:
            (folder / 'config.json').write_bytes(config_bytes)
        if scenario_bytes is None:
            m.write(folder / 'scenario.json', plan['scenario'])
        else:
            (folder / 'scenario.json').write_bytes(scenario_bytes)
        # Durable dispatch intent precedes process creation; a crash cannot imply zero starts.
        m.write(folder / 'dispatch-intent.json', {'id': identity, 'at': time.time(), 'expires': expires})
        with (folder / 'executor.log').open('w', encoding='utf-8') as log:
            try:
                child = subprocess.run([sys.executable, str(m.HERE / 'polygon.py'), '--root', str(self.root),
                                        '_execute-qualification', identity], stdout=log, stderr=subprocess.STDOUT,
                                       timeout=max(.01, expires - time.time()),
                                       env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
                result = {'returncode': child.returncode}
            except subprocess.TimeoutExpired:
                # subprocess.run kills/waits only for this exact child. Native guardian restores.
                result = {'timeout': True, 'reason': '900-second authority exhausted; guardian/native recovery required'}
        m.write(folder / 'child-exit.json', result)
        return self.qualification_collect(identity)

    def qualification_check(self, identity):
        m = api()
        plan = self.qualification_verify(self.qualification_show(identity))
        timeout = 45 if plan.get('scenarioContract') == full_cycle.CONTRACT else 30
        child = subprocess.run([sys.executable, str(m.HERE / 'polygon.py'), '--root', str(self.root),
                                '_check-qualification', identity], capture_output=True, text=True, timeout=timeout,
                               env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if child.returncode:
            raise ValueError('Candidate offline validation refused: ' + child.stdout + child.stderr)
        return {'id': identity, 'validated': True, 'launched': False}

    def child_qualification_check(self, identity):
        plan = self.qualification_verify(self.qualification_show(identity))
        if plan.get('scenarioContract') == full_cycle.CONTRACT:
            check_full_cycle_inputs(plan, plan['configPath'], plan['scenarioPath'])
            return 0
        sys.path.insert(0, plan['executor'])
        from skyrim_autotest.config import load
        from skyrim_autotest.scenarios import validate
        from skyrim_autotest.restart_budget import plan as restart_plan
        load(plan['configPath'])
        validate(plan['scenario'])
        if restart_plan(plan['scenario'])['maximum'] != 0:
            raise ValueError('Qualification cannot reserve a restart')
        return 0

    def child_qualification(self, identity):
        m = api()
        row = self.qualification_show(identity)
        plan = self.qualification_verify(row)
        folder = self.local / 'qualifications' / identity
        if (row['status'] != 'running' or time.time() >= row['expires'] or
                m.read(folder / 'plan.json') != plan or m.read(folder / 'config.json') != plan['configuration'] or
                m.read(folder / 'scenario.json') != plan['scenario']):
            raise ValueError('Qualification ownership, deadline or frozen plan changed')
        run_options = {}
        if plan.get('scenarioContract') == full_cycle.CONTRACT:
            if m.digest(folder / 'scenario.json') != plan['scenarioSha256']:
                raise ValueError('Frozen full-cycle qualification scenario bytes changed')
            proof = check_full_cycle_inputs(plan, folder / 'config.json', folder / 'scenario.json',
                                            min(30, max(.01, row['expires'] - time.time())))
            if full_cycle.scenario_variant(plan['configuration']['game_edition'], plan['scenario']) == full_cycle.TIMED_VARIANT:
                original = check_full_cycle_inputs(plan, plan['configPath'], plan['scenarioPath'],
                                                   min(30, max(.01, row['expires'] - time.time())))
                if original['runInputPins'] != proof['runInputPins']:
                    raise ValueError('Timed qualification effective inputs changed when frozen')
                run_options['input_pins'] = proof['runInputPins']
            m.write(folder / 'qualification-inputs.json', proof)
        sys.path.insert(0, plan['executor'])
        from skyrim_autotest import runner
        from skyrim_autotest.config import load
        from skyrim_autotest.scenarios import validate
        if Path(runner.__file__).resolve() != Path(plan['executor']) / 'skyrim_autotest/runner.py':
            raise ValueError('Wrong candidate module imported')
        try:
            launch_receipts = importlib.import_module('skyrim_autotest.launch_receipts')
        except ModuleNotFoundError as error:
            if error.name != 'skyrim_autotest.launch_receipts':
                raise
            dispatch_not_sent = ValueError
        else:
            dispatch_not_sent = getattr(launch_receipts, 'DispatchNotSent', ValueError)
        validate(plan['scenario'])
        runner.configure(load(folder / 'config.json'))
        m.write(folder / 'worker.json', {'identity': runner.native.identity(os.getpid())})
        # Never let runner.run's automatic recover() take over an older native session.
        for state_file in (Path(plan['configuration']['runtime']) / 'runs').glob('*/state.json'):
            if m.read(state_file).get('done') is not True:
                raise ValueError('Unfinished native session requires separate recovery')
        profile = self.source_profile(plan['orderData'], runner, output_dir=folder)
        original_request = runner.request
        starts = 0
        def guarded_request(port, route, *args, **kwargs):
            nonlocal starts
            if route == 'run':
                try:
                    if starts or time.time() >= row['expires']:
                        raise ValueError('Qualification launch budget exhausted')
                    with self.connect() as con:
                        con.execute('BEGIN IMMEDIATE')
                        self.qualification_guard(con, identity)
                        claim = con.execute('SELECT status,expires FROM qualifications WHERE id=?', (identity,)).fetchone()
                        if (claim is None or claim['status'] != 'running' or claim['expires'] != row['expires']
                                or time.time() >= row['expires']):
                            raise ValueError('Qualification claim changed or deadline elapsed before the SKSE request')
                        m.write(folder / 'launch-intent.json', {'at': time.time(), 'maximumActualGameStarts': 1})
                except (ValueError, OSError, sqlite3.Error) as error:
                    if dispatch_not_sent is ValueError:
                        raise
                    raise dispatch_not_sent(str(error)) from error
                starts += 1
            return original_request(port, route, *args, **kwargs)
        runner.request = guarded_request
        with self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            self.qualification_guard(con, identity)
            self.qualification_verify(row)
            if (con.execute('SELECT status FROM qualifications WHERE id=?', (identity,)).fetchone()[0] != 'running'
                    or time.time() >= row['expires']):
                raise ValueError('Qualification claim changed or deadline elapsed before native admission')
            con.execute('INSERT INTO attempts VALUES(?,?)', ('qualification-' + identity, time.time()))
        return runner.run(profile, folder / 'scenario.json', restart_idle_mo2=True,
                          order={'id': 'qualification-' + identity, 'owner': plan['orderData']['sourceChat']},
                          **run_options)

    def qualification_recover(self, identity):
        """Restore only this candidate runtime; never launch or refresh its allowance."""
        m = api()
        row = self.qualification_show(identity)
        self.qualification_verify(row, authority=False)
        if row['status'] != 'running':
            raise ValueError('Only an active qualification can need recovery')
        child = subprocess.run([sys.executable, str(m.HERE / 'polygon.py'), '--root', str(self.root),
                                '_recover-qualification', identity], capture_output=True, text=True,
                               env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if child.returncode:
            return {'id': identity, 'status': 'running', 'reason': child.stdout + child.stderr}
        return self.qualification_collect(identity)

    def child_qualification_recover(self, identity):
        m = api()
        row = self.qualification_show(identity)
        plan = self.qualification_verify(row, authority=False)
        folder = self.local / 'qualifications' / identity
        if row['status'] != 'running':
            raise ValueError('No running qualification')
        sys.path.insert(0, plan['executor'])
        from skyrim_autotest import runner
        from skyrim_autotest.config import load
        worker = folder / 'worker.json'
        if not (folder / 'child-exit.json').exists():
            if not worker.exists() or not m.read(worker).get('identity'):
                raise ValueError('Unproven worker completion; no recovery takeover')
            if runner.native.alive(m.read(worker)['identity']):
                raise ValueError('Qualification worker is alive; no recovery takeover')
            m.write(folder / 'child-exit.json', {'verifiedDeadWorker': m.read(worker)})
        runner.configure(load(folder / 'config.json'))
        runs = Path(plan['configuration']['runtime']) / 'runs'
        for state in runs.glob('*/state.json'):
            data = m.read(state)
            if data.get('done') is not True and data.get('order', {}).get('id') != 'qualification-' + identity:
                raise ValueError('Foreign unfinished native session; separate review required')
        runner.recover()
        return 0

    def qualification_collect(self, identity):
        m = api()
        row = self.qualification_show(identity)
        plan = json.loads(row['request'])
        if row['packet']:
            retained = json.loads(row['packet'])
            if m.digest(retained['path']) != retained['sha256']:
                raise ValueError('Qualification result changed')
            packet = m.read(retained['path'])
            for pin in packet['files']:
                if m.digest(pin['path']) != pin['sha256']:
                    raise ValueError('Qualification evidence changed')
            if packet.get('kind') == 'qualification-held-diagnostic':
                from qualification_diagnostic import verify_archive
                verify_archive(packet)
            if packet.get('collectionRepair'):
                from qualification_collection_repair import verify_packet_archive
                verify_packet_archive(packet)
            return packet
        folder = self.local / 'qualifications' / identity
        if row['status'] != 'running' or not (folder / 'child-exit.json').is_file():
            return {'id': identity, 'status': row['status'], 'reason': 'Child completion unproven; retain lease'}
        runs = [(p, m.read(p)) for p in (Path(plan['configuration']['runtime']) / 'runs').glob('*/state.json')
                if m.read(p).get('order', {}).get('id') == 'qualification-' + identity]
        with self.connect() as con:
            admitted = con.execute('SELECT id FROM attempts WHERE id=?', ('qualification-' + identity,)).fetchone()
        if not runs and not admitted:
            packet = {'schemaVersion': 1, 'kind': 'tool-qualification-result', 'id': identity,
                      'orderId': plan['orderData']['id'], 'testingStarted': False, 'actualGameStarts': 0,
                      'runDirectory': None, 'restored': None, 'reason': 'Child ended before native admission',
                      'collectionFinished': True, 'globalProviderQualified': False,
                      'cumulativeActualGameStartsBefore': plan['cumulativeActualGameStartsBefore'],
                      'cumulativeActualGameStartsAfter': plan['cumulativeActualGameStartsBefore'],
                      'files': [{'path': str(folder / name), 'sha256': m.digest(folder / name)}
                                for name in ('plan.json', 'dispatch-intent.json', 'child-exit.json', 'executor.log')]}
            packet['files'].extend(plan.get('accountingPins', []))
            m.write(folder / 'packet.json', packet)
            with self.connect() as con:
                con.execute("UPDATE qualifications SET status='recorded',packet=? WHERE id=?", (json.dumps({'path': str(folder / 'packet.json'), 'sha256': m.digest(folder / 'packet.json')}), identity))
            return packet
        if len(runs) != 1:
            return {'id': identity, 'status': 'running', 'reason': 'Native run/accounting unproven; retain lease and recover separately'}
        state_path, state = runs[0]
        if state.get('done') is not True or state.get('restored') is not True or state.get('restoreErrors'):
            return {'id': identity, 'status': 'running', 'reason': 'Native restoration unproven; retain lease'}
        result = m.read(state_path.parent / 'result.json')
        if result.get('restored') is not True or result.get('restoreErrors'):
            raise ValueError('Native result restoration differs')
        starts = (0 if not state.get('game') and not any(p.get('role') == 'game' for p in state.get('owned', []))
                  and not (folder / 'launch-intent.json').exists() else self.native_game_starts(state))
        if starts > 1:
            raise ValueError('Qualification exceeded one physical game start; retain lease')
        archive = state_path.parent / 'test-profile'
        if (Path(state.get('profileArchive', '')).resolve() != archive.resolve() or not archive.is_dir()
                or not any(p.is_file() for p in archive.rglob('*'))
                or not state.get('testProfile') or Path(state['testProfile']).exists()):
            raise ValueError('Native profile archive/removal unproven; retain lease')
        packet = {'schemaVersion': 1, 'kind': 'tool-qualification-result', 'id': identity,
                  'orderId': plan['orderData']['id'], 'sourceThreadId': plan['orderData']['sourceThreadId'],
                  'runDirectory': str(state_path.parent), 'restored': True, 'collectionFinished': True,
                  'executionOutcome': result.get('result'), 'actualGameStarts': starts,
                  'attemptId': 'qualification-' + identity, 'reason': result.get('reason', ''),
                  'cumulativeActualGameStartsBefore': plan['cumulativeActualGameStartsBefore'],
                  'cumulativeActualGameStartsAfter': (None if plan['cumulativeActualGameStartsBefore'] is None
                                                       else plan['cumulativeActualGameStartsBefore'] + starts),
                  'files': [], 'globalProviderQualified': False}
        scoped = plan.get('scenarioContract') == full_cycle.CONTRACT
        if scoped:
            from qualification_diagnostic import archive_inventory
            from qualification_full_cycle_result import review_archive
            self.qualification_verify(row, authority=False)
            all_pins, directories = archive_inventory(state_path.parent)
            review = review_archive(plan, state_path.parent, state.get('id'))
            if review.get('qualification') == 'verified' and (state.get('id') != state_path.parent.name
                    or review.get('scenarioSha256') != plan['scenarioSha256']):
                review = {**review, 'qualification': 'not-qualified',
                          'reason': 'Archive run identity or executed scenario bytes differ from the frozen plan'}
            if full_cycle.scenario_variant(plan['configuration']['game_edition'], plan['scenario']) == full_cycle.TIMED_VARIANT:
                dispatch_path = folder / 'qualification-inputs.json'
                if dispatch_path.is_file():
                    packet['fullCycleInputs'] = {'path': str(dispatch_path), 'sha256': m.digest(dispatch_path)}
                if review.get('qualification') == 'verified':
                    try:
                        pins = full_cycle.timed_dispatch_pins(plan, m.read(dispatch_path))
                        if not full_cycle.dispatch_matches(review, pins):
                            raise ValueError('Archive dispatch inputs differ from the planned pins')
                    except (KeyError, OSError, TypeError, ValueError) as error:
                        review = {**review, 'qualification': 'not-qualified',
                                  'reason': 'Timed qualification input receipt could not be joined: ' + str(error)}
            if archive_inventory(state_path.parent) != (all_pins, directories):
                raise ValueError('Native evidence archive changed during full-cycle verification')
            review_path = folder / 'full-cycle-verification.json'
            m.write(review_path, review)
            packet['fullCycleVerification'] = {'path': str(review_path), 'sha256': m.digest(review_path)}
            packet['files'].extend(all_pins)
            packet['profileArchivePins'] = [pin for pin in all_pins if Path(pin['path']).is_relative_to(archive)]
        else:
            packet['files'].extend(m.raw_evidence_pins(state_path.parent))
            packet['profileArchivePins'] = [{'path': str(p), 'sha256': m.digest(p)}
                                            for p in sorted(archive.rglob('*')) if p.is_file()]
            packet['files'].extend(packet['profileArchivePins'])
        for directory in (folder,) if scoped else (folder, state_path.parent):
            for file in sorted(directory.iterdir()):
                if file.is_file() and file.suffix in ('.json', '.jsonl', '.log') and file.name != 'packet.json':
                    packet['files'].append({'path': str(file), 'sha256': m.digest(file)})
        packet['files'].extend(plan.get('accountingPins', []))
        packet['testResult'] = self.test_projection(plan['orderData'], packet)
        packet['collectionFindings'] = self.collection_findings(state_path.parent)
        # This is evidence for operator/tool-chat review, never automatic platform acceptance.
        self.qualification_verify(row, authority=False)
        if (folder / 'collection-repair.json').exists():
            from qualification_collection_repair import evidence_pins
            packet['collectionRepair'] = m.read(folder / 'collection-repair.json')
            packet['files'].extend(evidence_pins(self, identity))
        m.write(folder / 'packet.json', packet)
        with self.connect() as con:
            con.execute("UPDATE qualifications SET status='recorded',packet=? WHERE id=?", (json.dumps({'path': str(folder / 'packet.json'), 'sha256': m.digest(folder / 'packet.json')}), identity))
            self.event(con, identity, 'qualification_recorded', 'Lease remains held; no old queue dispatch')
        return packet

    def qualification_release(self, identity, review_path):
        """Explicitly finish a fully evidenced planned reservation."""
        m = api()
        review_path = Path(review_path).resolve()
        child = subprocess.run([sys.executable, str(m.HERE / 'polygon.py'), '--root', str(self.root),
                                '_release-qualification', identity, str(review_path)],
                               capture_output=True, text=True, timeout=30,
                               env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if child.returncode:
            raise ValueError('Qualification reservation retained: ' + child.stdout + child.stderr)
        return json.loads(child.stdout)

    @staticmethod
    def qualification_successful_result(plan, packet):
        """Allow declared tool observations, without converting them into passed assertions."""
        m = api()
        if packet.get('kind') == 'qualification-held-diagnostic':
            return False
        projection = packet.get('testResult', {})
        if plan.get('scenarioContract') == full_cycle.CONTRACT:
            from qualification_full_cycle_result import verified
            pin = packet.get('fullCycleVerification')
            if (not isinstance(pin, dict) or pin not in packet.get('files', ())
                    or not packet.get('runDirectory') or packet.get('collectionFindings')
                    or projection.get('testingStarted') is not True or packet.get('executionOutcome') != 'passed'
                    or projection.get('subjectMismatchObserved') or projection.get('interruptionObserved')
                    or packet.get('actualGameStarts') != 1 or packet.get('restored') is not True):
                return False
            if m.digest(pin['path']) != pin['sha256']:
                return False
            edition = plan['configuration']['game_edition']
            variant = full_cycle.scenario_variant(edition, plan.get('scenario'))
            review = m.read(pin['path'])
            if not verified(review, edition, Path(packet['runDirectory']).name, plan['scenarioSha256'],
                            variant=variant, prelaunch_vfs=bool(plan['configuration'].get('vfs_pins'))):
                return False
            if variant != full_cycle.TIMED_VARIANT:
                return True
            inputs = packet.get('fullCycleInputs')
            if not isinstance(inputs, dict) or inputs not in packet.get('files', ()):
                return False
            try:
                if m.digest(inputs['path']) != inputs['sha256']:
                    return False
                return full_cycle.dispatch_matches(review, full_cycle.timed_dispatch_pins(plan, m.read(inputs['path'])))
            except (KeyError, OSError, TypeError, ValueError):
                return False
        if (projection.get('testingStarted') is not True or projection.get('interruptionObserved')
                or projection.get('subjectMismatchObserved') or packet.get('executionOutcome') != 'passed'
                or any(c['status'] != 'passed' for c in projection.get('auxiliaryCoverage', {}).get('checks', []))):
            return False
        declared = {c['name']: c['role'] for c in plan['orderData']['testing']['checks']}
        checks = projection.get('coverage', {}).get('checks', [])
        if len(checks) != len(declared) or {c['name'] for c in checks} != set(declared):
            return False
        observations = {s['name'] for s in plan['scenario']['steps']
                        if s.get('observe') is True and not s.get('assert')}
        actual = m.read(Path(packet['runDirectory']) / 'result.json').get('checks', [])
        for check in checks:
            if check['status'] == 'passed':
                continue
            matches = [c for c in actual if c.get('name') == check['name']]
            if (check['status'] != 'unavailable' or declared[check['name']] != 'tooling'
                    or check['name'] not in observations or len(matches) != 1
                    or matches[0].get('result') != 'observed' or matches[0].get('provenance')):
                return False
        return True

    def child_qualification_release(self, identity, review_path):
        m = api()
        review_path = Path(review_path).resolve()
        review = m.read(review_path)
        legacy_success_review = 'reviewedExecutionOutcome' not in review
        reviewed_outcome = 'passed' if legacy_success_review else review['reviewedExecutionOutcome']
        if (review.get('schemaVersion') != 1 or review.get('kind') != 'tool-qualification-release'
                or review.get('qualificationId') != identity or
                reviewed_outcome not in ('passed', 'failed', 'blocked') or
                (legacy_success_review and review.get('successfulResultReviewed') is not True) or
                (not legacy_success_review and 'successfulResultReviewed' in review) or
                any(review.get(key) is not True for key in ('collectionReviewed', 'nativeCompletionReviewed',
                                                            'restorationReviewed', 'archiveReviewed'))):
            raise ValueError('Exact qualification and explicit technical completion review required')
        for key in ('verifiedBy', 'summary'):
            m.required_string(review, key)
        canonical = json.dumps({'review': review, 'path': str(review_path), 'sha256': m.digest(review_path)}, sort_keys=True)
        row = self.qualification_show(identity)
        packet = self.qualification_collect(identity)  # recheck final packet AND every retained evidence hash
        if not row['packet'] or review.get('packetSha256') != json.loads(row['packet'])['sha256']:
            raise ValueError('Review must bind the exact registered final packet hash')
        with self.connect() as con:
            prior = con.execute('SELECT review FROM qualification_releases WHERE id=?', (identity,)).fetchone()
        if row['status'] == 'released':
            if not prior or prior['review'] != canonical:
                raise ValueError('Completed reservation review is immutable')
            return {'id': identity, 'status': 'released', 'duplicate': True}
        plan = self.qualification_verify(row, authority=False)  # completion need not extend expired launch authority
        if (row['status'] != 'recorded' or packet.get('kind') != 'tool-qualification-result'
                or packet.get('id') != identity or type(packet.get('actualGameStarts')) is not int
                or packet['actualGameStarts'] not in (0, 1) or packet.get('restored') is not True
                or packet.get('collectionFinished') is not True or packet.get('collectionFindings')):
            raise ValueError('Only a recorded, fully collected/restored zero- or single-start qualification can finish')
        if legacy_success_review and not self.qualification_successful_result(plan, packet):
            raise ValueError('Legacy successful-result review requires factually successful qualification')
        if packet.get('executionOutcome') != reviewed_outcome:
            raise ValueError('Technical review does not match the recorded execution outcome')
        folder = self.local / 'qualifications' / identity
        exit_file, worker_file = folder / 'child-exit.json', folder / 'worker.json'
        run = Path(packet['runDirectory'])
        state_file, result_file = run / 'state.json', run / 'result.json'
        pinned_paths = {Path(pin['path']).resolve() for pin in packet['files']}
        if not {path.resolve() for path in (exit_file, worker_file, state_file, result_file)} <= pinned_paths:
            raise ValueError('Final packet lacks pinned child, worker or native run evidence')
        exit_record = m.read(exit_file)
        expected_exit = 0 if reviewed_outcome == 'passed' else 1  # runner.run terminal return codes
        if (type(exit_record.get('returncode')) is not int or exit_record['returncode'] != expected_exit
                or exit_record.get('timeout')):
            raise ValueError('Exact child exit must match the recorded outcome; timeout/recovery remains held')
        worker = m.read(worker_file).get('identity')
        def checked_identity(value):
            if (not isinstance(value, dict) or type(value.get('pid')) is not int or value['pid'] <= 0
                    or type(value.get('birth')) is not int or value['birth'] <= 0 or not value.get('path')):
                raise ValueError('Exact native identity required')
            return value
        checked_identity(worker)
        state, result = m.read(state_file), m.read(result_file)
        if (state.get('runner') != worker or state.get('order', {}).get('id') != 'qualification-' + identity
                or state.get('done') is not True or state.get('restored') is not True or state.get('restoreErrors')
                or result.get('restored') is not True or result.get('restoreErrors') or result.get('result') != reviewed_outcome
                or self.collection_findings(run, pinned_paths)
                or (packet['actualGameStarts'] == 1 and self.native_game_starts(state) != 1)):
            raise ValueError('Native worker/run/result ownership or restoration differs')
        def verify_zero():
            if packet['actualGameStarts'] != 0:
                return
            intents = state.get('launchIntents')
            if (reviewed_outcome not in ('failed', 'blocked') or legacy_success_review
                    or review.get('reviewedActualGameStarts') != 0
                    or type(review.get('reviewedActualGameStarts')) is not int
                    or not isinstance(intents, dict) or set(intents) - {'mo2', 'vr'}
                    or 'vrSkseDispatch' in state or state.get('game') is not None
                    or state.get('ownedGameRestartCount', 0) != 0
                    or not isinstance(state.get('owned'), list)
                    or any(p.get('role') not in ('mo2', 'vr') for p in state['owned'])
                    or (folder / 'launch-intent.json').exists()
                    or (folder / 'launch-intent.json').resolve() in pinned_paths
                    or (folder / 'dispatch-intent.json').resolve() not in pinned_paths
                    or state.get('id') != run.name or result.get('id') != run.name
                    or state.get('checks') or result.get('checks') or state.get('scenarioResult')):
                raise ValueError('Contradictory or unreviewed zero-start qualification')
        verify_zero()
        archive = (run / 'test-profile').resolve()
        current_archive = [{'path': str(p), 'sha256': m.digest(p)}
                           for p in sorted(archive.rglob('*')) if p.is_file()]
        if (not packet.get('profileArchivePins') or current_archive != packet['profileArchivePins']
                or Path(state.get('profileArchive', '')).resolve() != archive
                or not state.get('testProfile') or Path(state['testProfile']).exists()):
            raise ValueError('Collected profile archive/removal differs')
        sys.path.insert(0, plan['executor'])
        from skyrim_autotest import runner
        if Path(runner.__file__).resolve() != Path(plan['executor']) / 'skyrim_autotest/runner.py':
            raise ValueError('Wrong candidate native observer')
        # Hold the same native mutex AND SQLite write transaction while observing
        # and removing only this reservation. No launch, recovery or next call.
        with runner.native.SessionMutex(), self.connect() as con:
            con.execute('BEGIN IMMEDIATE')
            current = con.execute('SELECT status,request,packet FROM qualifications WHERE id=?', (identity,)).fetchone()
            if current is None or tuple(current) != ('recorded', row['request'], row['packet']):
                raise ValueError('Qualification ownership changed')
            self.qualification_guard(con, identity)
            if con.execute("SELECT id FROM qualifications WHERE id != ? AND status IN ('prepared','running')", (identity,)).fetchone():
                raise ValueError('Another qualification reservation exists')
            if con.execute("""SELECT j.id FROM jobs j
                              JOIN operator_platform_bindings b ON b.order_id=j.id
                              WHERE j.status='queued' AND json_extract(b.request,'$.qualificationId')=?""",
                           (identity,)).fetchone():
                raise ValueError('An exact operator-bound order still requires this reservation for atomic admission')
            owned = [('worker', worker)] + [(p['role'], checked_identity(p['identity'])) for p in state.get('owned', [])]
            if any(runner.native.alive(ident) for _, ident in owned):
                raise ValueError('Exact worker/owned native process is still alive')
            processes = runner.native.processes()
            if not isinstance(processes, list) or not processes:
                raise ValueError('Native process inventory is unavailable')
            if any(p['name'].lower() in runner.GAME_NAMES for p in processes):
                raise ValueError('Current game/loader blocks reservation completion')
            steps_file = (run / 'steps.jsonl').resolve()
            protected_names = runner.GAME_NAMES | getattr(runner, 'VR_ACTIVE_NAMES', set()) | {'modorganizer.exe'}
            for role, ident in owned:
                listed = [p['name'].casefold() for p in processes if p.get('pid') == ident['pid']]
                if not listed:
                    continue
                current_identity = runner.native.identity(ident['pid'])
                if current_identity == ident:
                    raise ValueError('Exact worker/owned native process is still alive')
                if current_identity is not None:
                    continue
                if (role == 'vr' and len(listed) == 1 and listed[0]
                        and listed[0] not in protected_names | {PureWindowsPath(ident['path']).name.casefold()}
                        and steps_file in pinned_paths and retained_vr_exit(state, ident, steps_file)):
                    continue
                raise ValueError('Listed worker/owned PID identity is unknown; retain reservation')
            runtimes = {Path(plan['configuration']['runtime'])}
            if self.host().get('runnerConfig'):
                runtimes.add(Path(m.read(self.host()['runnerConfig'])['runtime']))
            for runtime in runtimes:
                for state_file in (runtime / 'runs').glob('*/state.json'):
                    if m.read(state_file).get('done') is not True:
                        raise ValueError('Unfinished native session retains reservation')
            self.qualification_collect(identity)
            verify_zero()
            if m.digest(review_path) != json.loads(canonical)['sha256']:
                raise ValueError('Technical review changed')
            con.execute('DELETE FROM pipeline_holds WHERE id=?', ('qualification-' + identity,))
            con.execute("UPDATE qualifications SET status='released' WHERE id=?", (identity,))
            con.execute('INSERT INTO qualification_releases VALUES(?,?)', (identity, canonical))
            self.event(con, identity, 'qualification_released', canonical)
        return {'id': identity, 'status': 'released', 'globalProviderQualified': False}
