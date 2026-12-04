#!/usr/bin/env python
# -*- coding: utf-8 -*-
''' Journalizer window: press ON to watch the security logs and see every minute.

    Train the model first (see journal_watch.py), then on the Ubuntu desktop:
        python journal_gui.py
    Phone push is on when $JOURNALIZER_NTFY is set (see journal_watch.py).

    --command replaces journalctl, e.g. to replay a saved log slowly:
        python journal_gui.py --command 'while read l; do echo "$l"; sleep 0.05; done < my.log'
'''

import sys
sys.path.append('../')
import argparse
import math
import os
import pickle
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import font as tkfont

from journal_watch import Watcher

JOURNALCTL = ['journalctl', '-f', '-n', '0', '-o', 'short-iso', 'SYSLOG_FACILITY=4', 'SYSLOG_FACILITY=10']
BG, PANEL, DIM, GREEN, TEXT, RED = '#050805', '#0c1a10', '#2f7a45', '#39ff6a', '#b8ffcc', '#ff4b4b'
GRACE = 5         # seconds to wait for late lines after a minute ends
BEATS = 40        # minutes shown on the pulse line
MAX_LINES = 1000  # lines kept in the minute list


def mono_font(size, weight='normal'):
    families = set(tkfont.families())
    family = next((f for f in ['DejaVu Sans Mono', 'Menlo', 'Courier New'] if f in families), 'Courier')
    return (family, size, weight)


def draw_logo(canvas, x, y, size, color):
    """ Draw 'Journalizer' with J as a pulse (a root sign) and z as a spike. (x, y) is the baseline start """
    s = size / 24.0
    w = max(2, int(3 * s))
    top = y - 26 * s
    canvas.create_line(x, y, x + 8 * s, y, x + 14 * s, y + 10 * s, x + 24 * s, top, x + 34 * s, top,
                       fill=color, width=w, joinstyle='miter')
    text = canvas.create_text(x + 26 * s, y, text='ournali', anchor='sw', fill=color,
                              font=mono_font(int(size), 'bold'))
    x1 = canvas.bbox(text)[2] + 2 * s
    canvas.create_line(x1, y - 4 * s, x1 + 6 * s, y - 34 * s, x1 + 12 * s, y + 8 * s, x1 + 18 * s, y - 14 * s,
                       fill=color, width=w, joinstyle='miter')
    text = canvas.create_text(x1 + 20 * s, y, text='er', anchor='sw', fill=color, font=mono_font(int(size), 'bold'))
    return canvas.bbox(text)[2]


class FlatButton(tk.Label):
    """ A label used as a button, because tk.Button ignores colors on some systems """

    def __init__(self, master, text, command, size=14):
        super().__init__(master, text=text, bg=PANEL, fg=GREEN, font=mono_font(size, 'bold'), padx=18, pady=6,
                         highlightthickness=2, highlightbackground=GREEN, cursor='hand2')
        self.bind('<Button-1>', lambda event: command())
        self.bind('<Enter>', lambda event: self.config(bg=DIM))
        self.bind('<Leave>', lambda event: self.config(bg=PANEL))


class JournalizerApp(object):

    def __init__(self, root, args):
        self.root, self.args = root, args
        self.watcher, self.process, self.lines = None, None, queue.Queue()
        self.last_line, self.beats = 0.0, []
        self.notify = shutil.which('notify-send') is not None
        topic = os.environ.get('JOURNALIZER_NTFY')
        self.push_url = (topic if '://' in topic else 'https://ntfy.sh/' + topic) if topic else None

        root.title('Journalizer')
        root.configure(bg=BG)
        root.geometry('760x540')
        root.minsize(560, 400)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.show_start()

    # ---------- screens ----------
    def show_start(self):
        """ First screen: the big logo and the ON button """
        self.start_frame = tk.Frame(self.root, bg=BG)
        self.start_frame.pack(expand=True)
        logo = tk.Canvas(self.start_frame, width=520, height=150, bg=BG, highlightthickness=0)
        logo.pack()
        right = draw_logo(logo, 0, 105, 44, GREEN)
        logo.move('all', (520 - right) / 2, 0)
        FlatButton(self.start_frame, 'ON', self.turn_on, size=22).pack(pady=24)
        self.start_message = tk.Label(self.start_frame, text='', bg=BG, fg=RED, font=mono_font(11))
        self.start_message.pack()

    def show_monitor(self):
        """ Second screen: small logo and OFF button, pulse line, minute list, alert bar """
        self.start_frame.destroy()
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill='x', padx=14, pady=(10, 0))
        logo = tk.Canvas(header, width=220, height=48, bg=BG, highlightthickness=0)
        logo.pack(side='left')
        draw_logo(logo, 4, 36, 20, GREEN)
        self.button = FlatButton(header, 'OFF', self.toggle)
        self.button.pack(side='right')
        self.status = tk.Label(header, text='', bg=BG, fg=DIM, font=mono_font(11))
        self.status.pack(side='right', padx=12)

        self.pulse = tk.Canvas(self.root, height=90, bg=BG, highlightthickness=1, highlightbackground=PANEL)
        self.pulse.pack(fill='x', padx=14, pady=8)
        self.pulse.bind('<Configure>', lambda event: self.draw_pulse())

        self.listing = tk.Text(self.root, bg=BG, fg=TEXT, font=mono_font(11), bd=0, highlightthickness=0,
                               wrap='none', state='disabled', cursor='arrow')
        self.listing.pack(fill='both', expand=True, padx=14)
        self.listing.tag_config('alert', foreground=RED)
        self.listing.tag_config('detail', foreground=DIM)

        self.alert_bar = tk.Label(self.root, text='no alerts', anchor='w', bg=PANEL, fg=DIM,
                                  font=mono_font(12, 'bold'), padx=12, pady=8)
        self.alert_bar.pack(fill='x', side='bottom')

    # ---------- ON / OFF ----------
    def turn_on(self):
        try:
            with open(self.args.model, 'rb') as f:
                saved = pickle.load(f)
        except OSError:
            self.start_message.config(text='model not found: {}\nrun "python journal_watch.py train <log>" first'
                                      .format(self.args.model))
            return
        self.watcher = Watcher(saved, notify=self.notify, push_url=self.push_url, on_result=self.on_result)
        self.show_monitor()
        self.start()

    def toggle(self):
        self.stop() if self.process else self.start()

    def start(self):
        command = self.args.command or JOURNALCTL
        try:
            self.process = subprocess.Popen(command, shell=isinstance(command, str), stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, text=True, bufsize=1)
        except OSError as error:
            self.write('cannot start the log source: {}\n'.format(error), 'alert')
            return
        threading.Thread(target=self.read_lines, args=(self.process,), daemon=True).start()
        self.last_line = time.monotonic()
        self.button.config(text='OFF')
        self.status.config(text='watching security logs  |  push {}'.format('on' if self.push_url else 'off'),
                           fg=GREEN)
        self.write('-- ON  {} --\n'.format(time.strftime('%Y-%m-%d %H:%M:%S')), 'detail')
        self.poll()

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process = None
        self.watcher.start, self.watcher.events = None, []  # the unfinished minute is not judged
        self.button.config(text='ON')
        self.status.config(text='stopped', fg=DIM)
        self.write('-- OFF {} --\n'.format(time.strftime('%Y-%m-%d %H:%M:%S')), 'detail')

    def close(self):
        if self.process:
            self.process.terminate()
        self.root.destroy()

    # ---------- reading logs ----------
    def read_lines(self, process):
        """ Runs in a thread: pass each line of the child process to the window through a queue """
        for line in process.stdout:
            self.lines.put((process, line))
        self.lines.put((process, None))

    def poll(self):
        """ Runs every 0.2 s in the window thread: feed new lines, judge a finished minute """
        if not self.process:
            return
        while not self.lines.empty():
            process, line = self.lines.get()
            if process is not self.process:  # left over from an earlier ON
                continue
            if line is None:
                self.watcher.judge()
                self.stop()
                self.write('the log source ended\n', 'alert')
                return
            self.watcher.add(line)
            self.last_line = time.monotonic()
        # Judge the open minute when it is over and no line came for a second (like select() in the terminal)
        if time.monotonic() - self.last_line > 1 and self.watcher.is_due(GRACE):
            self.watcher.judge()
        self.root.after(200, self.poll)

    # ---------- showing results ----------
    def on_result(self, result):
        stamp = result['start'].strftime('%m-%d %H:%M')
        if result['alarm']:
            self.write('{}  {:>4} logs  ALERT  {}\n'.format(stamp, result['num_logs'], result['headline']), 'alert')
            for count, template, is_new in result['top']:
                self.write('            {:>4} x {}{}\n'.format(count, template, '  (new)' if is_new else ''),
                           'detail')
            self.alert_bar.config(text='! {}  {}'.format(stamp, result['headline']), bg=RED, fg=BG)
            self.root.after(6000, lambda: self.alert_bar.config(bg=PANEL, fg=RED))
            self.root.bell()
        else:
            self.write('{}  {:>4} logs  ok\n'.format(stamp, result['num_logs']))
        self.beats = (self.beats + [result])[-BEATS:]
        self.draw_pulse()

    def write(self, text, tag=None):
        self.listing.config(state='normal')
        self.listing.insert('end', text, tag)
        if int(self.listing.index('end-1c').split('.')[0]) > MAX_LINES:
            self.listing.delete('1.0', '2.0')
        self.listing.see('end')
        self.listing.config(state='disabled')

    def draw_pulse(self):
        """ One heartbeat per judged minute: the height grows with log(SPE / threshold) """
        canvas = self.pulse
        canvas.delete('all')
        width, height = canvas.winfo_width(), canvas.winfo_height()
        base = height * 0.62
        step = width / float(BEATS)
        x = width - step * len(self.beats)
        canvas.create_line(0, base, x, base, fill=DIM, width=2)
        for result in self.beats:
            level = math.log10(1 + result['spe'] / result['threshold']) / 3.0  # 1000 x threshold = full height
            peak = base - max(0.08, min(level, 1.0)) * height * 0.55
            color = RED if result['alarm'] else GREEN
            canvas.create_line(x, base, x + step * 0.35, base, x + step * 0.45, base + 6, x + step * 0.55, peak,
                               x + step * 0.65, base + 4, x + step * 0.75, base, x + step, base,
                               fill=color, width=2, joinstyle='miter')
            x += step


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', default='journal_model.pkl')
    parser.add_argument('--command', help='shell command that prints log lines (default: journalctl -f ...)')
    args = parser.parse_args()
    root = tk.Tk()
    JournalizerApp(root, args)
    root.mainloop()
