#!/usr/bin/env python
# -*- coding: utf-8 -*-
''' Watch live Linux logs and warn about anomalous 1-minute windows.

    A minute is reported for one of two reasons:
        new log        : a log template never seen in training (e.g. the first 'FAILED SU')
        unusual counts : PCA on the counts of known templates (e.g. 30 failed logins instead of 1)

    1. Train once on past logs and save the model (parser, features and PCA in one file):
        journalctl -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 > auth.log
        python journal_watch.py train auth.log --model journal_model.pkl

    2. Watch new logs from a pipe. Each minute is judged when it is over:
        journalctl -f -n 0 -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 \
            | python journal_watch.py watch --model journal_model.pkl

    Every alert is also added to ~/.journalizer_alerts.log, so you can check what happened while away.
    Retraining with --skip-alerts leaves those minutes out, so an attack is not learned as normal.

    3. Phone push (optional): install the ntfy app and subscribe to a hard-to-guess topic.
       The topic works like a password. It is read from ~/.journalizer_ntfy, which the window
       (journal_gui.py) makes when you turn push on.
        ... | python journal_watch.py watch --push

    The model file is a pickle: only load model files you made yourself.
'''

import sys
sys.path.append('../')
import argparse
import html
import os
import pickle
import secrets
import select
import subprocess
import threading
import urllib.request
from collections import Counter
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from loglizer.models import PCA
from loglizer import journal


TOPIC_FILE = os.path.expanduser('~/.journalizer_ntfy')
RECORD_FILE = os.path.expanduser('~/.journalizer_alerts.log')  # alerts kept across restarts


def load_topic():
    """ The ntfy topic saved in ~/.journalizer_ntfy, or None. One place only, so deleting it turns push off """
    if not os.path.exists(TOPIC_FILE):
        return None
    with open(TOPIC_FILE) as f:
        return f.read().strip() or None


def new_topic():
    """ Make a random topic and save it so that only you can read it (mode 600) """
    topic = 'jz-' + secrets.token_urlsafe(16)
    fd = os.open(TOPIC_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(topic + '\n')
    os.chmod(TOPIC_FILE, 0o600)  # also when the file was already there
    return topic


def record(line):
    """ Append one line to ~/.journalizer_alerts.log (mode 600: it holds parts of your security logs) """
    fd = os.open(RECORD_FILE, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'a') as f:
        f.write(line + '\n')


def topic_url(topic):
    return topic if '://' in topic else 'https://ntfy.sh/' + topic  # a full URL for your own server


def push(url, title, body):
    """ Publish to an ntfy topic with one HTTP POST (the server sends it to the phone).
    It runs in a thread so that a slow network does not stop the watching. """
    request = urllib.request.Request(url, data=body.encode('utf-8'),
                                     headers={'Title': title, 'Priority': 'high', 'Tags': 'warning'})

    def post():
        try:
            urllib.request.urlopen(request, timeout=5).close()
        except OSError as error:  # no network etc.: keep watching
            print('push failed: {}'.format(error), file=sys.stderr)
    threading.Thread(target=post).start()


def alert_minutes(path):
    """ Start times of the minutes reported in an alert record (~/.journalizer_alerts.log) """
    minutes = set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if '  ALERT  ' in line:
                    minutes.add(pd.Timestamp(line[:16]))
    return minutes


def train(args):
    parser = journal.TemplateParser()
    x_data, window_df, _ = journal.load_journal(args.log_file, window_size=args.window, parser=parser)
    if args.until:
        keep = (window_df['StartTime'] < pd.Timestamp(args.until)).values
        x_data, window_df = x_data[keep], window_df[keep]
        print('Training windows before {}: {}'.format(args.until, len(window_df)))
    if args.skip_alerts:
        # Leave out the minutes that were alerts, or a past attack would become 'normal'
        alerts = alert_minutes(args.skip_alerts)
        keep = np.array([not any(start <= t < end for t in alerts)
                         for start, end in zip(window_df['StartTime'], window_df['EndTime'])], dtype=bool)
        x_data, window_df = x_data[keep], window_df[keep]
        print('Left out {} alert windows recorded in {}'.format(int((~keep).sum()), args.skip_alerts))

    counter = journal.TemplateCounter()
    x_train = counter.fit_transform(x_data)
    model = PCA(c_alpha=args.c_alpha)
    with np.errstate(divide='ignore', invalid='ignore'):  # few kinds of logs: 0 / 0, handled below
        model.fit(x_train)
    if not np.isfinite(model.threshold):
        # The Q-statistic needs variance left outside the principal components. With only a few
        # kinds of logs there is none, the threshold is nan and 'SPE > nan' would never alarm.
        print('Too few kinds of logs ({}) to learn normal counts: only new logs will be reported.\n'
              'Retrain after the machine has been used for a while.'.format(len(counter.events)))
        model.threshold = float('inf')

    saved = {'parser': parser, 'counter': counter, 'model': model, 'window': args.window,
             'trained_on': '{} ({} windows, {} to {})'.format(
                 args.log_file, len(window_df), window_df['StartTime'].min(), window_df['StartTime'].max())}
    with open(args.model, 'wb') as f:
        pickle.dump(saved, f)
    print('Saved model to', args.model)


class Watcher(object):
    """ Collect parsed log lines into windows and judge each finished window

    Each judged window is passed to on_result as a dict (default: print it), so the
    terminal and the GUI (journal_gui.py) share the same detection code.
    """

    def __init__(self, saved, quiet_ok=False, notify=False, push_url=None, top=3, on_result=None):
        if 'counter' not in saved:
            raise ValueError('The model file is from an older version. Run: ./journalizer retrain')
        self.parser = saved['parser']
        self.counter = saved['counter']
        self.model = saved['model']
        self.window = timedelta(seconds=saved['window'])
        self.quiet_ok = quiet_ok
        self.notify = notify
        self.push_url = push_url
        self.top = top
        self.on_result = on_result or self.print_result
        self.start, self.events = None, []

    def is_due(self, grace):
        """ True when the open window ended more than grace seconds ago (no new line came) """
        return self.start is not None and datetime.now() >= self.start + self.window + timedelta(seconds=grace)

    def add(self, line):
        parsed = journal.parse_line(line)
        if parsed is None:
            return
        time, component, content = parsed
        event = self.parser.parse(component, content)
        start = datetime.min + (time - datetime.min) // self.window * self.window
        # A new window starts whenever the minute changes, also backwards (the clock can jump)
        if self.start is not None and start != self.start:
            self.judge()
        if self.start is None:
            self.start = start
        self.events.append(event)

    def judge(self):
        """ Judge the open window, report it and send the alerts """
        if self.start is None:
            return
        x = self.counter.transform([self.events])[0]
        residual = np.dot(self.model.proj_C, x)
        spe = np.dot(residual, residual)
        templates = self.parser.templates()
        new = self.counter.new_templates(self.events)
        common = Counter(self.events).most_common(self.top)
        reasons = (['new log'] if new else []) + (['unusual counts'] if spe > self.model.threshold else [])
        result = {
            'start': self.start, 'num_logs': len(self.events), 'spe': spe,
            'threshold': self.model.threshold, 'alarm': bool(reasons), 'reason': ', '.join(reasons),
            'top': [(count, templates[event], event in new) for event, count in common],
            'new': [templates[event] for event in new],
            # An unseen template says more than the most common one (e.g. 'FAILED SU' vs screen lock)
            'headline': templates[new[0] if new else common[0][0]],
        }
        self.start, self.events = None, []
        self.on_result(result)
        if result['alarm']:
            # Log times are in the server's time zone, which can differ from the phone's
            zone = datetime.now().astimezone().tzname()
            title = 'journalizer: {} at {} {}'.format(result['reason'], result['start'].strftime('%H:%M'), zone)
            body = '{} ({} logs)'.format(result['headline'], result['num_logs'])
            record('{} {}  ALERT  {:>4} logs  SPE {:>9.1f}  {}: {}'.format(result['start'].strftime('%Y-%m-%d %H:%M'),
                   zone, result['num_logs'], spe, result['reason'], result['headline']))
            if self.notify:
                self.send_notification(title, body)
            if self.push_url:
                push(self.push_url, title, body)

    def print_result(self, result):
        """ Print one line per window (plus details for an alarm) """
        if not result['alarm'] and self.quiet_ok:
            return
        print('{}  {:>4} logs  SPE {:>10.1f}  {}'.format(result['start'].strftime('%Y-%m-%d %H:%M'),
              result['num_logs'], result['spe'], 'ALERT ({})'.format(result['reason']) if result['alarm'] else 'ok'))
        if result['alarm']:
            for count, template, is_new in result['top']:
                print('    {:>4} x {}{}'.format(count, template, '  (new)' if is_new else ''))
            for template in result['new'][:self.top]:
                print('    new: {}'.format(template))
        sys.stdout.flush()

    def send_notification(self, title, body):
        # The notification body is read as markup, so '<IP>' would vanish without escaping
        try:
            subprocess.run(['notify-send', '-u', 'critical', title, html.escape(body)])
        except FileNotFoundError:
            print('notify-send not found, desktop notification is off', file=sys.stderr)
            self.notify = False


def watch(args):
    with open(args.model, 'rb') as f:
        saved = pickle.load(f)
    print('Model:', saved['trained_on'])
    try:
        watcher = Watcher(saved, quiet_ok=args.quiet, notify=args.notify)
    except ValueError as error:
        sys.exit(error)
    threshold = saved['model'].threshold
    print('SPE threshold: {}'.format('{:.1f}'.format(threshold) if np.isfinite(threshold) else 'off (new logs only)'))
    push_url = None
    if args.push:
        topic = load_topic()
        assert topic, 'No ntfy topic: turn push on in the window once, or save a topic in ~/.journalizer_ntfy'
        push_url = topic_url(topic)
        print('Phone push: on')
    print(flush=True)
    watcher.push_url = push_url

    # Read the pipe with select() so that a minute is judged even when no new line arrives
    fd = sys.stdin.fileno()
    buffer = b''
    while True:
        ready, _, _ = select.select([fd], [], [], 1.0)
        if not ready:
            if watcher.is_due(args.grace):
                watcher.judge()
            continue
        chunk = os.read(fd, 65536)
        if not chunk:  # end of input
            break
        buffer += chunk
        *lines, buffer = buffer.split(b'\n')
        for line in lines:
            watcher.add(line.decode('utf-8', errors='replace'))
    if buffer:
        watcher.add(buffer.decode('utf-8', errors='replace'))
    watcher.judge()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('train', help='train on a saved log file and save the model')
    p.add_argument('log_file')
    p.add_argument('--model', default='journal_model.pkl')
    p.add_argument('--until', help='use only windows before this time, e.g. 2026-12-03T16:50')
    p.add_argument('--window', type=int, default=60)
    p.add_argument('--c-alpha', type=float, default=3.2905, help='PCA threshold level (higher = fewer alarms)')
    p.add_argument('--skip-alerts', metavar='RECORD', help='leave out the alert minutes in this record, '
                   'e.g. ~/.journalizer_alerts.log')
    p = sub.add_parser('watch', help='read live logs from stdin and warn')
    p.add_argument('--model', default='journal_model.pkl')
    p.add_argument('--quiet', action='store_true', help='print alarms only')
    p.add_argument('--notify', action='store_true', help='also show a desktop notification (notify-send)')
    p.add_argument('--push', action='store_true', help='also push to the phone via ntfy (topic in ~/.journalizer_ntfy)')
    p.add_argument('--grace', type=int, default=5, help='seconds to wait for late lines after a minute ends')
    args = parser.parse_args()
    try:
        train(args) if args.command == 'train' else watch(args)
    except KeyboardInterrupt:  # Ctrl+C stops the whole pipe; the unfinished minute is not judged
        print('\nStopped.')
