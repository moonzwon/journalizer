#!/usr/bin/env python
# -*- coding: utf-8 -*-
''' Watch live Linux logs and warn about anomalous 1-minute windows.

    1. Train once on past logs and save the model (parser, features and PCA in one file):
        journalctl -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 > auth.log
        python journal_watch.py train auth.log --model journal_model.pkl

    2. Watch new logs from a pipe. Each minute is judged when it is over:
        journalctl -f -n 0 -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 \
            | python journal_watch.py watch --model journal_model.pkl

    The model file is a pickle: only load model files you made yourself.
'''

import sys
sys.path.append('../')
import argparse
import contextlib
import html
import io
import os
import pickle
import select
import subprocess
from collections import Counter
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
from loglizer.models import PCA
from loglizer import journal, preprocessing


def quiet(func, *args, **kwargs):
    """ Run a loglizer function without its summary prints """
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def train(args):
    parser = journal.TemplateParser()
    x_data, window_df, _ = journal.load_journal(args.log_file, window_size=args.window, parser=parser)
    if args.until:
        keep = (window_df['StartTime'] < pd.Timestamp(args.until)).values
        x_data, window_df = x_data[keep], window_df[keep]
        print('Training windows before {}: {}'.format(args.until, len(window_df)))

    extractor = preprocessing.FeatureExtractor()
    x_train = extractor.fit_transform(x_data, term_weighting='tf-idf', normalization='zero-mean', oov=True)
    model = PCA(c_alpha=args.c_alpha)
    model.fit(x_train)

    saved = {'parser': parser, 'extractor': extractor, 'model': model, 'window': args.window,
             'trained_on': '{} ({} windows, {} to {})'.format(
                 args.log_file, len(window_df), window_df['StartTime'].min(), window_df['StartTime'].max())}
    with open(args.model, 'wb') as f:
        pickle.dump(saved, f)
    print('Saved model to', args.model)


class Watcher(object):
    """ Collect parsed log lines into windows and judge each finished window """

    def __init__(self, saved, quiet_ok=False, notify=False, top=3):
        self.parser = saved['parser']
        self.extractor = saved['extractor']
        self.model = saved['model']
        self.window = timedelta(seconds=saved['window'])
        self.seen = set(self.extractor.events)
        self.quiet_ok = quiet_ok
        self.notify = notify
        self.top = top
        self.start, self.events = None, []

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
        """ Judge the open window and print one line (plus details for an alarm) """
        if self.start is None:
            return
        x_seq = np.empty(1, dtype=object)
        x_seq[0] = self.events
        x = quiet(self.extractor.transform, x_seq)[0]
        residual = np.dot(self.model.proj_C, x)
        spe = np.dot(residual, residual)
        alarm = spe > self.model.threshold
        if alarm or not self.quiet_ok:
            print('{}  {:>4} logs  SPE {:>10.1f}  {}'.format(self.start.strftime('%Y-%m-%d %H:%M'),
                  len(self.events), spe, 'ALERT' if alarm else 'ok'), flush=True)
        if alarm:
            templates = self.parser.templates()
            new = sorted(set(self.events) - self.seen)
            for event, count in Counter(self.events).most_common(self.top):
                print('    {:>4} x {}{}'.format(count, templates[event], '  (new)' if event in new else ''))
            for event in new[:self.top]:
                print('    new: {}'.format(templates[event]))
            sys.stdout.flush()
            if self.notify:
                # An unseen template says more than the most common one (e.g. 'FAILED SU' vs screen lock)
                event = new[0] if new else Counter(self.events).most_common(1)[0][0]
                self.send_notification(spe, templates[event])
        self.start, self.events = None, []

    def send_notification(self, spe, template):
        # The notification body is read as markup, so '<IP>' would vanish without escaping
        body = html.escape('{} (SPE {:.0f})'.format(template, spe))
        try:
            subprocess.run(['notify-send', '-u', 'critical', 'journalizer: anomaly at {}'.format(
                            self.start.strftime('%H:%M')), body])
        except FileNotFoundError:
            print('notify-send not found, desktop notification is off', file=sys.stderr)
            self.notify = False


def watch(args):
    with open(args.model, 'rb') as f:
        saved = pickle.load(f)
    print('Model:', saved['trained_on'])
    print('SPE threshold: {:.1f}\n'.format(saved['model'].threshold), flush=True)
    watcher = Watcher(saved, quiet_ok=args.quiet, notify=args.notify)

    # Read the pipe with select() so that a minute is judged even when no new line arrives
    fd = sys.stdin.fileno()
    buffer = b''
    while True:
        ready, _, _ = select.select([fd], [], [], 1.0)
        if not ready:
            if watcher.start and datetime.now() >= watcher.start + watcher.window + timedelta(seconds=args.grace):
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
    p = sub.add_parser('watch', help='read live logs from stdin and warn')
    p.add_argument('--model', default='journal_model.pkl')
    p.add_argument('--quiet', action='store_true', help='print alarms only')
    p.add_argument('--notify', action='store_true', help='also show a desktop notification (notify-send)')
    p.add_argument('--grace', type=int, default=5, help='seconds to wait for late lines after a minute ends')
    args = parser.parse_args()
    train(args) if args.command == 'train' else watch(args)
