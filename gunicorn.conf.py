"""Gunicorn settings for Render (or any host that sets $PORT).

One worker on purpose: the season caches, replay views and week-by-week trajectory jobs
live in process memory, and the client polls a job that must be in the same process.
Threads give concurrency; the long timeout covers a cold ESPN season load (~30 s).
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 8
timeout = 180
graceful_timeout = 30
accesslog = "-"


def post_worker_init(worker):
    from app import start_background
    start_background()
