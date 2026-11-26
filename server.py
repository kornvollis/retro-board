"""Retro Room: a small collaborative board backed by SQLite."""
import argparse
import json
import re
import secrets
import sqlite3
import time
import traceback
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
CODE = '[A-HJ-NP-Z2-9]{8}'
ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
DEFAULT_COLUMNS = {
    'keep': {'label': 'What worked', 'hint': 'Keep doing this.'},
    'change': {'label': 'What got in the way', 'hint': 'Make the friction visible.'},
    'try': {'label': 'What to try', 'hint': 'Bring an experiment.'},
}
MAX_COLUMNS = 9
PHASES = ('write', 'vote', 'discuss')
BUDGET = 5
ASSETS = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/mark.svg': ('mark.svg', 'image/svg+xml')}


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def text(data, key, limit):
    value = data.get(key)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or '\x00' in value:
        raise Problem(400, f'{key.capitalize()} must be 1–{limit} characters.')
    return value.strip()


def flag(data, key, default=None):
    value = data.get(key, default)
    if type(value) is not bool:
        raise Problem(400, f'{key.capitalize()} must be true or false.')
    return value


def now():
    return int(time.time() * 1000)


def member(room, name, host=False):
    token = secrets.token_urlsafe(32)
    room['people'][token] = {'id': secrets.token_hex(8), 'name': name, 'host': host}
    return {'code': room['code'], 'token': token}


def ordered_tickets(room):
    notes = list(room['tickets'].values())
    if room['phase'] == 'discuss' and not room.get('discussion_ordered'):
        notes.sort(key=lambda note: len(note['voters']), reverse=True)
    return notes


def snapshot(room, person):
    own = person['id']
    notes = ordered_tickets(room)
    columns = room.get('columns', DEFAULT_COLUMNS)
    visible = []
    for note in notes:
        mine = note['by'] == own
        if room['phase'] == 'write' and not mine:
            continue
        visible.append({
            'id': note['id'], 'text': note['text'], 'lane': note['lane'],
            'mine': mine, 'author': None if note['anonymous'] else note['name'],
            'voted': own in note['voters'],
            'votes': len(note['voters']) if room['phase'] == 'discuss' else None,
        })
    return {**{key: room[key] for key in ('code', 'title', 'phase', 'endsAt', 'revision')},
            'you': person, 'people': list(room['people'].values()), 'tickets': visible,
            'columns': [{'id': key, **details} for key, details in columns.items()],
            'counts': {lane: sum(n['lane'] == lane for n in notes) for lane in columns},
            'budget': BUDGET, 'remaining': BUDGET - sum(own in n['voters'] for n in notes),
            'actions': list(room['actions'].values())}


def change(room, person, data):
    op, phase = data.get('op'), room['phase']
    own = person['id']
    columns = room.get('columns', DEFAULT_COLUMNS)
    if op in ('phase', 'timer', 'action', 'done', 'rename-column', 'add-column') and not person['host']:
        raise Problem(403, 'Only the facilitator can do that.')
    if op == 'phase':
        target = data.get('phase')
        step = PHASES.index(phase) + 1
        if step == len(PHASES) or target != PHASES[step]:
            raise Problem(409, 'That phase is no longer available.')
        room['phase'], room['endsAt'] = target, None
    elif op == 'timer':
        seconds = data.get('seconds')
        if type(seconds) is not int or not 0 <= seconds <= 3600:
            raise Problem(400, 'Timer must be between 0 and 3,600 seconds.')
        room['endsAt'] = now() + seconds * 1000 if seconds else None
    elif op in ('rename-column', 'add-column'):
        label = text(data, 'label', 48)
        columns = room.setdefault('columns', {key: dict(value) for key, value in DEFAULT_COLUMNS.items()})
        if op == 'rename-column':
            lane = text(data, 'lane', 32)
            if lane not in columns:
                raise Problem(400, 'Choose a valid column.')
            # The stock hint may not make sense under a different heading.
            if columns[lane]['label'] != label:
                columns[lane] = {'label': label, 'hint': ''}
        else:
            if len(columns) >= MAX_COLUMNS:
                raise Problem(409, 'This board already has nine columns.')
            lane = 'c' + secrets.token_hex(8)
            columns[lane] = {'label': label, 'hint': ''}
    elif op == 'ticket':
        if phase != 'write':
            raise Problem(409, 'Writing has ended.')
        lane = text(data, 'lane', 32)
        if lane not in columns:
            raise Problem(400, 'Choose a valid column.')
        if len(room['tickets']) >= 500:
            raise Problem(409, 'This board has reached its ticket limit.')
        note_id = secrets.token_hex(8)
        room['tickets'][note_id] = {'id': note_id, 'lane': lane, 'text': text(data, 'text', 600),
                                    'name': person['name'], 'by': own, 'voters': [],
                                    'anonymous': flag(data, 'anonymous', False)}
    elif op in ('edit', 'discard', 'vote', 'action', 'move'):
        note = room['tickets'].get(text(data, 'id', 32))
        if not note:
            raise Problem(404, 'Ticket not found.')
        if op == 'move':
            if note['by'] != own and not (person['host'] and phase != 'write'):
                raise Problem(403, 'Only the author or facilitator can move a visible ticket.')
            lane = text(data, 'lane', 32)
            if lane not in columns:
                raise Problem(400, 'Choose a valid column.')
            anchor = data.get('anchor')
            side = data.get('side', 'before')
            if anchor is not None:
                reference = room['tickets'].get(text(data, 'anchor', 32))
                if (not reference or reference is note or reference['lane'] != lane
                        or (phase == 'write' and reference['by'] != own)):
                    raise Problem(409, 'The drop position changed. Try again.')
                if side not in ('before', 'after'):
                    raise Problem(400, 'Choose a valid drop position.')
            ordered = [n['id'] for n in ordered_tickets(room) if n is not note]
            index = len(ordered) if anchor is None else ordered.index(reference['id']) + (side == 'after')
            ordered.insert(index, note['id'])
            note['lane'] = lane
            room['tickets'] = {key: room['tickets'][key] for key in ordered}
            if phase == 'discuss':
                room['discussion_ordered'] = True
        elif op in ('edit', 'discard'):
            if note['by'] != own:
                raise Problem(403, 'Only the author can change this ticket.')
            if phase != 'write':
                raise Problem(409, 'Writing has ended.')
            if op == 'edit':
                note['text'] = text(data, 'text', 600)
            else:
                del room['tickets'][note['id']]
        elif op == 'vote':
            if phase != 'vote':
                raise Problem(409, 'Voting is not open.')
            on = flag(data, 'on')
            if on and own not in note['voters']:
                if sum(own in n['voters'] for n in room['tickets'].values()) >= BUDGET:
                    raise Problem(409, 'No dots left. Remove a vote to free one.')
                note['voters'].append(own)
            elif not on and own in note['voters']:
                note['voters'].remove(own)
        else:
            if phase != 'discuss' or note['id'] in room['actions']:
                raise Problem(409, 'This ticket cannot be turned into an action right now.')
            room['actions'][note['id']] = {'id': note['id'], 'text': note['text'],
                                           'owner': text(data, 'owner', 40), 'done': False}
    elif op == 'done':
        action = room['actions'].get(text(data, 'id', 32))
        if not action:
            raise Problem(404, 'Action not found.')
        action['done'] = flag(data, 'done')
    else:
        raise Problem(400, 'Unknown board action.')


def init_db(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS rooms (code TEXT PRIMARY KEY, state TEXT NOT NULL)')


def room_api(connect, route, post, read_body, authorization, postgres=False):
    found = re.fullmatch(r'/api/rooms/(' + CODE + r')(?:/(join|change))?', route)
    create = post and route == '/api/rooms'
    if not create and (not found or bool(found[2]) != post):
        raise Problem(404, 'Page not found.')
    data = read_body() if post else None
    param = "%s" if postgres else "?"
    with closing(connect()) as db, db:
        if post and not postgres:
            db.execute('BEGIN IMMEDIATE')
        if create:
            title, name = text(data, 'title', 80), text(data, 'name', 40)
            while True:
                code = ''.join(secrets.choice(ALPHABET) for _ in range(8))
                room = {'code': code, 'title': title, 'phase': 'write', 'endsAt': None, 'revision': 1,
                    'people': {}, 'tickets': {}, 'actions': {}}
                result = member(room, name, host=True)
                inserted = db.execute(f'INSERT INTO rooms VALUES ({param}, {param}) ON CONFLICT DO NOTHING',
                                      (code, json.dumps(room)))
                if inserted.rowcount == 1:
                    return result
        code, op = found.groups()
        lock = ' FOR UPDATE' if post and postgres else ''
        row = db.execute(f'SELECT state FROM rooms WHERE code={param}{lock}', (code,)).fetchone()
        if row is None:
            raise Problem(404, 'Room not found. Check the invite code.')
        room = json.loads(row[0])
        token = authorization.removeprefix('Bearer ')
        person = room['people'].get(token)
        if op == 'join':
            if len(room['people']) >= 100:
                raise Problem(409, 'This room is full.')
            result = member(room, text(data, 'name', 40))
        elif person is None:
            raise Problem(401, 'Join the room to view the board.')
        elif not post:
            return snapshot(room, person)
        else:
            change(room, person, data)
        room['revision'] += 1
        db.execute(f'UPDATE rooms SET state={param} WHERE code={param}', (json.dumps(room), code))
        return result if op == 'join' else snapshot(room, person)


def make_server(host, port, path, verbose=False):
    init_db(path)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *args):
            if verbose:
                super().log_message(*args)

        def send(self, status, body, kind='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', kind + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(body)

        def body(self):
            if self.headers.get_content_type() != 'application/json':
                raise Problem(415, 'Send JSON.')
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 8192:
                    raise Problem(400, 'Invalid request size.')
                data = json.loads(self.rfile.read(size))
            except (ValueError, UnicodeError):
                raise Problem(400, 'Invalid JSON.')
            if not isinstance(data, dict):
                raise Problem(400, 'Expected a JSON object.')
            return data

        def api(self, route, post):
            return room_api(lambda: sqlite3.connect(path, timeout=5), route, post, self.body,
                            self.headers.get('Authorization', ''))

        def json(self, status, value):
            self.send(status, json.dumps(value).encode())

        def dispatch(self, post):
            try:
                route = urlsplit(self.path).path
                if not post and route == '/health':
                    self.json(200, {'ok': True, 'app': 'retro-room'})
                elif not post and (route in ASSETS or re.fullmatch('/r/' + CODE, route)):
                    file, kind = ASSETS.get(route, ASSETS['/'])
                    self.send(200, (ROOT / file).read_bytes(), kind)
                else:
                    self.json(200, self.api(route, post))
            except Problem as exc:
                self.json(exc.status, {'error': exc.message})
            except (ConnectionError, TimeoutError):
                pass
            except Exception:
                traceback.print_exc()
                self.json(500, {'error': 'The board could not complete that request.'})

        def do_GET(self):
            self.dispatch(False)

        def do_POST(self):
            self.dispatch(True)

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', default=8846, type=int)
    parser.add_argument('--db', default=ROOT / 'data' / 'retro.sqlite3', type=Path)
    parser.add_argument('--verbose', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if args.dry_run:
        for file, _ in ASSETS.values():
            (ROOT / file).read_bytes()
        print('Retro Room assets ready')
    else:
        try:
            with make_server(args.host, args.port, args.db, args.verbose) as server:
                print(f'Retro Room listening on http://{args.host}:{server.server_port}', flush=True)
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        except OSError as exc:
            parser.exit(1, f'Retro Room could not start on {args.host}:{args.port}: {exc}\n')
