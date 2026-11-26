import os
import unittest
from concurrent.futures import ThreadPoolExecutor


@unittest.skipUnless(os.getenv('RETRO_TEST_DATABASE_URL'), 'requires a disposable Postgres database')
class HostedTest(unittest.TestCase):
    def test_shared_room_across_instances(self):
        try:
            from app import create_app
        except ModuleNotFoundError as exc:
            if exc.name != 'app':
                raise
            self.fail('Hosted entrypoint not implemented')
        url = os.environ['RETRO_TEST_DATABASE_URL']
        first = create_app(url)
        second = create_app(url)
        host = first.test_client()
        guest = second.test_client()
        self.assertEqual(host.get('/health').status_code, 200)
        home = host.get('/')
        self.assertIn(b'Retro Room', home.data)
        self.assertIn('frame-ancestors', home.headers['Content-Security-Policy'])
        for asset in ('/app.js', '/style.css', '/mark.svg'):
            self.assertEqual(host.get(asset).status_code, 200)
        created = host.post('/api/rooms', json={'name': 'Host', 'title': 'Hosted test'})
        self.assertEqual(created.status_code, 200, created.json)
        code = created.json['code']
        route = '/api/rooms/' + code
        self.assertEqual(guest.get('/r/' + code).status_code, 200)
        joined = guest.post(route + '/join', json={'name': 'Guest'})
        self.assertEqual(joined.status_code, 200, joined.json)
        h = {'Authorization': 'Bearer ' + created.json['token']}
        g = {'Authorization': 'Bearer ' + joined.json['token']}

        def add(n):
            app = first if n % 2 else second
            with app.test_client() as client:
                return client.post(route + '/change', headers=h,
                                   json={'op': 'ticket', 'lane': 'keep', 'text': f'Note {n}'}).status_code

        with ThreadPoolExecutor(max_workers=5) as workers:
            self.assertEqual(list(workers.map(add, range(10))), [200] * 10)
        current = guest.get(route, headers=g).json
        self.assertEqual(current['counts']['keep'], 10)
        self.assertEqual(current['tickets'], [])
        host.post(route + '/change', headers=h, json={'op': 'phase', 'phase': 'vote'})
        notes = guest.get(route, headers=g).json['tickets']
        self.assertEqual(len(notes), 10)
        voted = guest.post(route + '/change', headers=g, json={'op': 'vote', 'id': notes[0]['id'], 'on': True})
        self.assertEqual(voted.json['remaining'], 4)
        host.post(route + '/change', headers=h, json={'op': 'phase', 'phase': 'discuss'})
        restarted = create_app(url).test_client()
        self.assertEqual(restarted.get(route, headers=h).json['tickets'][0]['votes'], 1)
