import glob
import json
import os
import sqlite3
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(ROOT, 'mytube.db')
VIDEOS = os.path.join(ROOT, 'videos')
DOWNLOADS = os.path.join(ROOT, 'downloads')

with open(os.path.join(ROOT, 'config.json'), encoding='utf-8') as f:
    CONFIG = json.load(f)

MODEL = CONFIG['critic']['model']

SCHEMA = """
create table if not exists video (
    id text primary key, title text, duration integer, channel_id text,
    first_seen text, source text);
create table if not exists history (video_id text primary key, watched_at text);
create table if not exists channel (
    channel_id text primary key, name text, subscribed integer default 0, seen_at text);
create table if not exists fetch (video_id text primary key, status text, lang text, tried_at text);
create table if not exists score (
    video_id text, model text, category text, strengths text, weaknesses text,
    summary text, chars integer, scored_at text, primary key (video_id, model));
create table if not exists query (query text primary key, asked_at text, found integer, new integer);
create table if not exists hit (query text, video_id text, primary key (query, video_id));
create table if not exists vote (
    video_id text primary key, vote integer, note text, enabled integer default 1, voted_at text);
create table if not exists pick (
    video_id text primary key, session text, reason text, picked_at text);
create table if not exists journal (session text, written_at text, text text);
create table if not exists later (video_id text primary key, marked_at text);
"""


def connect():
    conn = sqlite3.connect(DB)
    conn.execute('pragma busy_timeout = 30000')
    conn.executescript(SCHEMA)
    return conn


def now():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def session():
    """A day of work is a session. Two runs in one day are one day's work and share a journal
    entry; nothing else in the loop needs a finer boundary, and a finer one needs state."""
    return time.strftime('%Y-%m-%d')


def key(key_file):
    return open(os.path.join(ROOT, key_file)).read().strip() if key_file else ''


def subtitles(video_id):
    """Tracks present on disk: language -> path."""
    return {os.path.basename(path)[len(video_id) + 1:-4]: path
            for path in glob.glob(os.path.join(VIDEOS, video_id + '.*.vtt'))}


def add_videos(conn, rows, source):
    """rows: (id, title, duration, channel_id, channel_name). The first source sticks — the feed
    keeps resurfacing old videos."""
    conn.executemany(
        'insert or ignore into video (id, title, duration, channel_id, first_seen, source)'
        ' values (?,?,?,?,?,?)',
        [(row[0], row[1], row[2], row[3], now(), source) for row in rows])
    conn.executemany(
        'update video set channel_id = ? where id = ? and channel_id is null',
        [(row[3], row[0]) for row in rows if row[3]])
    conn.executemany(
        'insert into channel (channel_id, name, seen_at) values (?,?,?)'
        ' on conflict(channel_id) do update set name=excluded.name, seen_at=excluded.seen_at',
        [(row[3], row[4], now()) for row in rows if row[3]])
    conn.commit()
