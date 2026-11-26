"""Vercel entrypoint. Local use can still run server.py with SQLite."""
import json
import os
import re
from threading import Lock

import psycopg
from flask import Flask, Response, request

from server import ASSETS, CODE, ROOT, Problem, room_api


def create_app(database_url=None):
    app = Flask(__name__, static_folder=None)
    app.config['MAX_CONTENT_LENGTH'] = 8192
    initialized = False
    init_lock = Lock()

    def connect():
        nonlocal initialized
        url = database_url or os.getenv('DATABASE_URL') or os.getenv('POSTGRES_URL')
        if not url:
            raise Problem(503, 'The hosted database is not configured.')
        db = psycopg.connect(url, connect_timeout=5)
        if not initialized:
            try:
                with init_lock:
                    if not initialized:
                        with db.transaction():
                            db.execute('SELECT pg_advisory_xact_lock(486140322683914761)')
                            db.execute('CREATE TABLE IF NOT EXISTS rooms (code TEXT PRIMARY KEY, state TEXT NOT NULL)')
                        initialized = True
            except Exception:
                db.close()
                raise
        return db

    @app.after_request
    def headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        return response

    @app.errorhandler(Problem)
    def problem(exc):
        return {'error': exc.message}, exc.status

    @app.errorhandler(413)
    def too_large(_exc):
        return {'error': 'Invalid request size.'}, 413

    @app.errorhandler(500)
    def failed(_exc):
        return {'error': 'The board could not complete that request.'}, 500

    def body():
        if request.mimetype != 'application/json':
            raise Problem(415, 'Send JSON.')
        try:
            data = json.loads(request.get_data())
        except (ValueError, UnicodeError):
            raise Problem(400, 'Invalid JSON.')
        if not isinstance(data, dict):
            raise Problem(400, 'Expected a JSON object.')
        return data

    @app.route('/', defaults={'path': ''}, methods=['GET', 'POST'])
    @app.route('/<path:path>', methods=['GET', 'POST'])
    def dispatch(path):
        route = '/' + path
        post = request.method == 'POST'
        if not post and route == '/health':
            with connect() as db:
                db.execute('SELECT 1').fetchone()
            return {'ok': True, 'app': 'retro-room', 'store': 'postgres'}
        if not post and (route in ASSETS or re.fullmatch('/r/' + CODE, route)):
            file, kind = ASSETS.get(route, ASSETS['/'])
            return Response((ROOT / file).read_bytes(), content_type=kind + '; charset=utf-8')
        return room_api(connect, route, post, body, request.headers.get('Authorization', ''), postgres=True)

    return app


app = create_app()
