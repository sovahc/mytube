import glob
import json
import os
import sqlite3
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(ROOT, 'mytube.db')
VIDEOS = os.path.join(ROOT, 'videos')

with open(os.path.join(ROOT, 'config.json'), encoding='utf-8') as f:
    CONFIG = json.load(f)

MODEL = CONFIG['critic']['model']

SCHEMA = """
create table if not exists video (
    id text primary key, title text, duration integer, first_seen text, source text);
create table if not exists history (video_id text primary key, watched_at text);
create table if not exists fetch (video_id text primary key, status text, lang text, tried_at text);
create table if not exists score (
    video_id text, model text, category text, strengths text, weaknesses text,
    summary text, chars integer, scored_at text, primary key (video_id, model));
create table if not exists hit (
    query text, video_id text, origin_id text, found_at text, primary key (query, video_id));
create table if not exists vote (
    video_id text primary key, vote integer, note text, enabled integer default 1,
    voted_at text, asked_at text);
create table if not exists later (video_id text primary key, marked_at text);
create table if not exists weights (version text primary key, created_at text, json text);
create table if not exists subscription (channel_id text primary key, name text);
create table if not exists slop (
    query text, model text, members integer, farm integer, similarity integer, score integer,
    reason text, winner text, pick_reason text, cut_reason text, judged_at text,
    primary key (query, model));
create table if not exists slopmember (
    query text, model text, video_id text, source text, cluster integer default 0,
    primary key (query, model, video_id));
create table if not exists slopmark (
    video_id text primary key, slop integer, by_hand integer default 0, marked_at text);
"""


def connect():
    conn = sqlite3.connect(DB)
    conn.execute('pragma busy_timeout = 30000')
    conn.executescript(SCHEMA)
    return conn


def now():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def key(key_file):
    return open(os.path.join(ROOT, key_file)).read().strip() if key_file else ''


def subtitles(video_id):
    """Tracks present on disk: language -> path."""
    return {os.path.basename(path)[len(video_id) + 1:-4]: path
            for path in glob.glob(os.path.join(VIDEOS, video_id + '.*.vtt'))}


def add_videos(conn, rows, source):
    """rows: (id, title, duration). The first source sticks — the feed keeps resurfacing old videos."""
    conn.executemany(
        'insert or ignore into video (id, title, duration, first_seen, source) values (?,?,?,?,?)',
        [(i, t, d, now(), source) for i, t, d in rows])
    conn.commit()
