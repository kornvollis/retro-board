import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

try:
    from server import make_server
except ModuleNotFoundError as exc:
    if exc.name != 'server':
        raise
    make_server = None


class RetroTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(make_server, 'Retro HTTP service is not implemented yet')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'retro.sqlite3'
        self.start()
        self.addCleanup(self.stop)
        self.host = self.request('/api/rooms', {'title': 'Sprint 32', 'name': 'Ada'})
        self.room = '/api/rooms/' + self.host['code']
        self.guest = self.request(self.room + '/join', {'name': 'Lin'})

    def start(self):
        self.server = make_server('127.0.0.1', 0, self.db)
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, data=None, member=None, status=200):
        headers = {}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        if member:
            headers['Authorization'] = 'Bearer ' + member['token']
        req = Request(self.base + path, data=None if data is None else json.dumps(data).encode(), headers=headers)
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            payload = json.load(response)
            self.assertEqual(response.status, status, payload)
            return payload

    def act(self, op, member=None, status=200, **data):
        return self.request(self.room + '/change', {'op': op, **data}, member or self.host, status)

    def snapshot(self, member=None):
        return self.request(self.room, member=member or self.guest)

    def add(self, text='Automate flaky checks', lane='change', anonymous=False):
        result = self.act('ticket', text=text, lane=lane, anonymous=anonymous)
        return result['tickets'][-1]['id']

    def test_room_join_and_board_state(self):
        guest = self.snapshot()
        self.assertEqual(guest['title'], 'Sprint 32')
        self.assertEqual({p['name'] for p in guest['people']}, {'Ada', 'Lin'})
        self.assertFalse(guest['you']['host'])
        self.assertTrue(self.snapshot(self.host)['you']['host'])

    def test_ticket_visibility_and_author_controls(self):
        ticket = self.add(anonymous=True)
        self.act('phase', self.guest, 403, phase='vote')
        self.assertEqual(self.snapshot()['tickets'], [])
        self.assertEqual(self.snapshot()['counts']['change'], 1)
        self.act('phase', phase='vote')
        note, = self.snapshot()['tickets']
        self.assertEqual(note['text'], 'Automate flaky checks')
        self.assertIsNone(note['author'])
        self.assertFalse(note['mine'])
        self.act('edit', self.guest, 403, id=ticket, text='Not mine')

    def test_dot_voting_budget_and_blind_tally(self):
        notes = [self.add(text=f'Idea {i}') for i in range(6)]
        self.act('vote', self.guest, 409, id=notes[0], on=True)
        self.act('phase', phase='vote')
        for note in notes[:5]:
            self.act('vote', self.guest, id=note, on=True)
        self.act('vote', self.guest, id=notes[0], on=True)
        self.act('vote', self.guest, 409, id=notes[5], on=True)
        self.assertEqual(self.snapshot()['remaining'], 0)
        self.assertIsNone(self.snapshot(self.host)['tickets'][0]['votes'])
        self.act('vote', self.guest, id=notes[0], on=False)
        self.assertEqual(self.snapshot()['remaining'], 1)
        self.act('phase', phase='discuss')
        tally = {n['id']: n['votes'] for n in self.snapshot()['tickets']}
        self.assertEqual([tally[note] for note in notes], [0, 1, 1, 1, 1, 0])
        self.act('vote', self.guest, 409, id=notes[0], on=True)

    def test_actions_timer_and_restart(self):
        ticket = self.add()
        self.act('timer', seconds=120)
        self.assertIsInstance(self.snapshot()['endsAt'], int)
        self.act('phase', phase='vote')
        self.assertIsNone(self.snapshot()['endsAt'])
        self.act('phase', phase='discuss')
        result = self.act('action', id=ticket, owner='Lin')
        action, = result['actions']
        self.act('done', self.guest, 403, id=action['id'], done=True)
        self.act('done', id=action['id'], done=True)
        self.stop()
        self.start()
        action, = self.snapshot()['actions']
        self.assertTrue(action['done'])
        self.assertEqual(action['owner'], 'Lin')

    def test_facilitator_can_add_and_rename_columns_without_moving_notes(self):
        note = self.add()
        self.act('rename-column', self.guest, 403, lane='change', label='Friction')
        self.act('add-column', self.guest, 403, label='Wins')
        self.act('rename-column', status=400, lane='change', label=' ')
        self.act('rename-column', lane='change', label='Friction')
        result = self.act('add-column', label='Wins')
        self.assertEqual(result['tickets'][0]['id'], note)
        self.assertEqual(result['tickets'][0]['lane'], 'change')
        columns = self.snapshot()['columns']
        self.assertEqual([c['label'] for c in columns], ['What worked', 'Friction', 'What to try', 'Wins'])
        self.assertEqual(self.snapshot()['counts'][columns[-1]['id']], 0)
        self.stop()
        self.start()
        self.assertEqual(self.snapshot()['columns'], columns)

    def test_move_ticket_respects_visibility_and_preserves_votes(self):
        note = self.add(anonymous=True)
        guest_note = self.act('ticket', self.guest, lane='keep', text='Guest note')['tickets'][0]['id']
        self.act('move', id=guest_note, lane='try', status=403)
        self.act('move', self.guest, id=guest_note, lane='try')
        self.act('move', self.guest, 403, id=note, lane='keep')
        self.act('move', status=400, id=note, lane='missing')
        custom = self.act('add-column', label='Experiments')['columns'][-1]['id']
        self.act('move', id=note, lane=custom)
        self.assertEqual([ticket['id'] for ticket in self.snapshot()['tickets']], [guest_note])
        self.assertEqual(self.snapshot()['counts'][custom], 1)
        self.assertEqual(self.snapshot()['counts']['change'], 0)
        self.act('phase', phase='vote')
        self.act('vote', self.guest, id=note, on=True)
        self.act('phase', phase='discuss')
        self.act('move', id=note, lane='keep')
        moved = next(ticket for ticket in self.snapshot()['tickets'] if ticket['id'] == note)
        self.assertEqual((moved['id'], moved['lane'], moved['votes'], moved['author']), (note, 'keep', 1, None))

    def test_reorder_tickets_within_and_between_columns(self):
        first, second, third = [self.add(text=label, lane='keep') for label in ('First', 'Second', 'Third')]
        self.act('move', id=third, lane='keep', anchor=first, side='before')
        self.act('move', id=second, lane='keep', anchor=third, side='after')
        self.assertEqual([n['id'] for n in self.snapshot(self.host)['tickets']], [third, second, first])
        self.act('move', id=first, lane='try', anchor=third, side='before', status=409)
        self.act('move', id=first, lane='try')
        self.act('move', id=second, lane='try', anchor=first, side='before')
        self.stop()
        self.start()
        self.act('phase', phase='vote')
        self.assertEqual([n['id'] for n in self.snapshot()['tickets'] if n['lane'] == 'try'], [second, first])

    def test_discussion_starts_ranked_then_keeps_manual_order(self):
        first = self.add(text='First')
        second = self.add(text='Second')
        self.act('phase', phase='vote')
        self.act('vote', self.guest, id=second, on=True)
        self.act('phase', phase='discuss')
        self.assertEqual([n['id'] for n in self.snapshot()['tickets']], [second, first])
        self.act('move', id=first, lane='change', anchor=second, side='before')
        result = self.snapshot()['tickets']
        self.assertEqual([(n['id'], n['votes']) for n in result], [(first, 0), (second, 1)])

    def test_validation_and_room_boundaries(self):
        self.act('ticket', status=400, text='  ', lane='change')
        self.act('ticket', status=400, text='Hello', lane='invalid')
        self.request(self.room, status=401)
        other = self.request('/api/rooms', {'title': 'Other', 'name': 'Lin'})
        self.request(self.room, member=other, status=401)
        self.request('/api/rooms/ZZZZZZZZ/join', {'name': 'Lin'}, status=404)
