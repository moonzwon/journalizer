#!/usr/bin/env python
# -*- coding: utf-8 -*-
''' Journalizer window: press ON to watch the security logs and see every minute.

    Easiest start (trains the model on the first run):  ./journalizer
    Or train first (see journal_watch.py), then:         python journal_gui.py

    Phone push: turn the push switch on. The first time, a small window makes a topic
    and tells you how to subscribe to it in the ntfy app.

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
from datetime import datetime, timedelta
from tkinter import font as tkfont

from journal_watch import Watcher, load_topic, new_topic, topic_url, push, record, RECORD_FILE

JOURNALCTL = ['journalctl', '-f', '-n', '0', '-o', 'short-iso', 'SYSLOG_FACILITY=4', 'SYSLOG_FACILITY=10']
BG, PANEL, DIM, GREEN, TEXT, RED, MARK = '#050805', '#0c1a10', '#2f7a45', '#39ff6a', '#b8ffcc', '#ff4b4b', '#1f4a2c'
ORANGE = '#ffa733'  # our own actions (push settings): not security events
GRACE = 5         # seconds to wait for late lines after a minute ends
BEATS = 40         # beats shown on the pulse line at once (one per minute, plus push events)
HISTORY = 20000    # beats kept for scrolling back with the arrow keys (about two weeks)
MAX_LINES = 20000  # lines kept in the minute list; alerts are also saved in ~/.journalizer_alerts.log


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

    def __init__(self, master, text, command, size=14, bg=PANEL):
        super().__init__(master, text=text, bg=bg, fg=GREEN, font=mono_font(size, 'bold'), padx=18, pady=6,
                         highlightthickness=2, highlightbackground=GREEN, cursor='hand2')
        self.bind('<Button-1>', lambda event: command())
        self.bind('<Enter>', lambda event: self.config(bg=DIM))
        self.bind('<Leave>', lambda event: self.config(bg=bg))


class Switch(tk.Canvas):
    """ A small on/off switch. command(new_state) returns the state that was really set """

    def __init__(self, master, command):
        super().__init__(master, width=46, height=24, bg=BG, highlightthickness=0, cursor='hand2')
        self.command, self.on = command, False
        self.bind('<Button-1>', lambda event: self.set(self.command(not self.on)))
        self.set(False)

    def set(self, on):
        self.on = on
        self.delete('all')
        self.create_rectangle(2, 2, 44, 22, outline=GREEN if on else DIM, width=2, fill=MARK if on else BG)
        x = 26 if on else 6
        self.create_rectangle(x, 6, x + 14, 18, outline='', fill=GREEN if on else DIM)


class JournalizerApp(object):

    def __init__(self, root, args):
        self.root, self.args = root, args
        self.watcher, self.process, self.lines = None, None, queue.Queue()
        self.last_line, self.beats, self.selected, self.count = 0.0, [], None, 0
        self.tick_minute, self.last_judged = None, None  # for the flat beats of minutes without logs
        self.offset = 0  # how many beats the pulse line is scrolled back (0 = the newest)
        self.notify = shutil.which('notify-send') is not None
        self.push_on = load_topic() is not None
        self.dialog = None  # the open push window, so that a second click does not open another

        root.title('Journalizer')
        root.configure(bg=BG)
        root.geometry('860x600')
        root.minsize(620, 440)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.show_start()

    # ---------- screens ----------
    def show_start(self):
        """ First screen: the big logo and the ON button """
        self.start_frame = tk.Frame(self.root, bg=BG)
        self.start_frame.pack(expand=True)
        logo = tk.Canvas(self.start_frame, width=720, height=210, bg=BG, highlightthickness=0)
        logo.pack()
        right = draw_logo(logo, 0, 145, 64, GREEN)
        logo.move('all', (720 - right) / 2, 0)
        FlatButton(self.start_frame, 'ON', self.turn_on, size=24).pack(pady=24)
        self.start_message = tk.Label(self.start_frame, text='', bg=BG, fg=RED, font=mono_font(11))
        self.start_message.pack()

    def show_monitor(self):
        """ Second screen: header, pulse line, minute list and alert bar """
        self.start_frame.destroy()
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill='x', padx=14, pady=(10, 0))
        logo = tk.Canvas(header, width=230, height=50, bg=BG, highlightthickness=0)
        logo.pack(side='left')
        draw_logo(logo, 4, 38, 21, GREEN)
        self.button = FlatButton(header, 'OFF', self.toggle)
        self.button.pack(side='right')
        self.switch = Switch(header, self.set_push)
        self.switch.pack(side='right', padx=(4, 16))
        self.switch.set(self.push_on)
        push_label = tk.Label(header, text='push', bg=BG, fg=DIM, font=mono_font(11), cursor='hand2')
        push_label.pack(side='right')
        push_label.bind('<Button-1>', lambda event: self.push_setup())
        FlatButton(header, 'check now', self.check_now, size=10).pack(side='right', padx=(0, 16))
        self.status = tk.Label(header, text='', bg=BG, fg=DIM, font=mono_font(11), anchor='w', justify='left')
        self.status.pack(side='left', fill='x', expand=True, padx=12)

        self.pulse = tk.Canvas(self.root, height=96, bg=BG, highlightthickness=1, highlightbackground=PANEL)
        self.pulse.pack(fill='x', padx=14, pady=8)
        self.pulse.bind('<Configure>', lambda event: self.draw_pulse())
        # One click handler for the whole pulse line. Binding each beat would leak memory: tkinter keeps every
        # bound function even after its item is deleted, and the line is redrawn every minute
        self.pulse.bind('<Button-1>', self.click_pulse)
        self.slots = []  # (left x, right x, beat) of the clickable beats on the screen
        # Scroll the pulse line back in time: arrow keys (Shift = 10 beats), Home / End, or the mouse wheel on it
        self.root.bind('<Left>', lambda event: self.scroll(1))
        self.root.bind('<Right>', lambda event: self.scroll(-1))
        self.root.bind('<Shift-Left>', lambda event: self.scroll(10))
        self.root.bind('<Shift-Right>', lambda event: self.scroll(-10))
        self.root.bind('<Home>', lambda event: self.scroll(len(self.beats)))
        self.root.bind('<End>', lambda event: self.scroll(-len(self.beats)))
        self.pulse.bind('<MouseWheel>', lambda event: self.scroll(1 if event.delta > 0 else -1))
        self.pulse.bind('<Button-4>', lambda event: self.scroll(1))   # the wheel on Linux
        self.pulse.bind('<Button-5>', lambda event: self.scroll(-1))

        # Pack the alert bar before the list, otherwise the expanding list takes all the space
        self.alert_bar = tk.Label(self.root, text='no alerts', anchor='w', bg=PANEL, fg=DIM,
                                  font=mono_font(12, 'bold'), padx=12, pady=8)
        self.alert_bar.pack(fill='x', side='bottom')
        indent = tkfont.Font(font=mono_font(11)).measure(' ' * 12)
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill='both', expand=True, padx=(14, 4))
        scrollbar = tk.Scrollbar(body, bg=PANEL, troughcolor=BG, activebackground=DIM, bd=0, width=10,
                                 highlightthickness=0, relief='flat')
        scrollbar.pack(side='right', fill='y')
        self.listing = tk.Text(body, bg=BG, fg=TEXT, font=mono_font(11), bd=0, highlightthickness=0,
                               wrap='word', state='disabled', cursor='arrow', yscrollcommand=scrollbar.set)
        self.listing.pack(side='left', fill='both', expand=True)
        scrollbar.config(command=self.listing.yview)
        self.listing.tag_config('alert', foreground=RED, lmargin2=indent)
        self.listing.tag_config('detail', foreground=DIM, lmargin1=indent, lmargin2=indent * 2)
        self.listing.tag_config('info', foreground=DIM)
        self.listing.tag_config('event', foreground=ORANGE)
        self.listing.tag_config('selected', background=MARK)

    # ---------- ON / OFF ----------
    def turn_on(self):
        try:
            with open(self.args.model, 'rb') as f:
                saved = pickle.load(f)
        except OSError:
            self.start_message.config(text='model not found: {}\nrun ./journalizer (it trains on the first run)'
                                      .format(self.args.model))
            return
        topic = load_topic()
        try:
            self.watcher = Watcher(saved, notify=self.notify, on_result=self.on_result,
                                   push_url=topic_url(topic) if self.push_on and topic else None)
        except ValueError as error:  # a model file from an older version
            self.start_message.config(text=str(error))
            return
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
        self.write('-- ON  {} --\n'.format(time.strftime('%Y-%m-%d %H:%M:%S')), 'info')
        self.poll()

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process = None
        self.watcher.start, self.watcher.events = None, []  # the unfinished minute is not judged
        self.button.config(text='ON')
        self.status.config(text='stopped', fg=DIM)
        # Tell where the alerts are kept: this list is lost when the window closes, the record file is not
        self.write('-- OFF {} --  alerts are saved in {}\n'.format(
            time.strftime('%Y-%m-%d %H:%M:%S'), RECORD_FILE.replace(os.path.expanduser('~'), '~', 1)), 'info')
        self.draw_pulse()

    def close(self):
        if self.process:
            self.process.terminate()
        self.root.destroy()

    # ---------- phone push ----------
    def open_dialog(self, title):
        """ A small window over the main one, or None when one is already open (it is raised instead).
        No grab_set(): on Linux it fails while the window is not shown yet and leaves an empty window """
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return None
        self.dialog = tk.Toplevel(self.root, bg=BG, padx=24, pady=18)
        self.dialog.title(title)
        self.dialog.transient(self.root)
        return self.dialog

    def set_push(self, on):
        """ Called by the switch. Turning on first asks about the topic (or sets one up), so the switch stays
        off until a choice is made """
        if not on:
            return self.apply_push(False)
        if load_topic() is None:
            self.push_setup()
        else:
            self.ask_topic()
        return False

    def ask_topic(self):
        """ Keep the saved topic, or make a new one (e.g. when the phone lost it or others saw it) """
        window = self.open_dialog('Phone push')
        if window is None:
            return
        tk.Label(window, text='Keep receiving alerts on the current ntfy topic?', bg=BG, fg=TEXT,
                 font=mono_font(12)).pack(pady=(0, 14))
        buttons = tk.Frame(window, bg=BG)
        buttons.pack()

        def keep():
            window.destroy()
            self.switch.set(self.apply_push(True))

        def renew():
            window.destroy()
            new_topic()
            self.log_event('new topic saved')  # the topic itself is not written: it is a secret
            self.push_setup()
        FlatButton(buttons, 'Yes, keep', keep, size=11, bg=BG).pack(side='left', padx=6)
        FlatButton(buttons, 'No, new topic', renew, size=11, bg=BG).pack(side='left', padx=6)

    def apply_push(self, on):
        """ Really turn push on or off (the topic is already chosen) and log it in orange """
        if on != self.push_on:
            self.log_event('push on' if on else 'push off')
        self.push_on = on
        topic = load_topic()
        if self.watcher:
            self.watcher.push_url = topic_url(topic) if on and topic else None
        return on

    def push_setup(self):
        """ A small window that makes a topic and tells how to subscribe to it in the ntfy app """
        window = self.open_dialog('Phone push setup')
        if window is None:
            return
        topic = [load_topic() or new_topic()]  # a list so that the buttons below can replace it
        steps = ('1. Install the "ntfy" app on your phone (App Store / Google Play).\n'
                 '2. In the app, tap "+" and type this topic:')
        tk.Label(window, text=steps, bg=BG, fg=TEXT, font=mono_font(11), justify='left').pack(anchor='w')
        entry = tk.Entry(window, font=mono_font(15, 'bold'), fg=GREEN, bg=PANEL, readonlybackground=PANEL,
                         relief='flat', justify='center', width=len(topic[0]) + 2)
        entry.insert(0, topic[0])
        entry.config(state='readonly')
        entry.pack(pady=12, ipady=6)
        tk.Label(window, text='3. Press "Send test". A notification should come to your phone.\n'
                              'Keep the topic secret: anyone who knows it can read your alerts.',
                 bg=BG, fg=TEXT, font=mono_font(11), justify='left').pack(anchor='w')
        result = tk.Label(window, text='', bg=BG, fg=DIM, font=mono_font(11))
        result.pack(pady=(8, 0))
        buttons = tk.Frame(window, bg=BG)
        buttons.pack(pady=(10, 0))

        def send_test():
            push(topic_url(topic[0]), 'journalizer: test', 'Phone push works. Alerts will come here.')
            result.config(text='test sent at {}'.format(time.strftime('%H:%M:%S')), fg=GREEN)
            self.log_event('test notification sent')

        def renew():
            """ Replace a topic that others may have seen, e.g. in a screenshot """
            topic[0] = new_topic()
            entry.config(state='normal')
            entry.delete(0, 'end')
            entry.insert(0, topic[0])
            entry.config(state='readonly')
            if self.watcher and self.push_on:
                self.watcher.push_url = topic_url(topic[0])
            result.config(text='new topic saved: subscribe to it in the app', fg=GREEN)
            self.log_event('new topic saved')  # the topic itself is not written: it is a secret

        def done():
            self.switch.set(self.apply_push(True))
            window.destroy()
        FlatButton(buttons, 'Send test', send_test, size=11, bg=BG).pack(side='left', padx=6)
        FlatButton(buttons, 'New topic', renew, size=11, bg=BG).pack(side='left', padx=6)
        FlatButton(buttons, 'Done', done, size=11, bg=BG).pack(side='left', padx=6)

    # ---------- reading logs ----------
    def read_lines(self, process):
        """ Runs in a thread: pass each line of the child process to the window through a queue """
        for line in process.stdout:
            self.lines.put((process, line))
        self.lines.put((process, None))

    def poll(self):
        """ Runs every 0.2 s in the window thread: feed new lines, judge a finished minute, animate """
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
        self.tick()
        self.show_live()
        self.root.after(200, self.poll)

    def tick(self):
        """ Once a minute (after GRACE): a minute without any log gets a flat beat, so the pulse keeps moving """
        now = datetime.now()
        minute = now.replace(second=0, microsecond=0)
        if self.tick_minute is None:
            self.tick_minute = minute
        if minute > self.tick_minute and now.second >= GRACE:
            previous = minute - timedelta(minutes=1)
            if self.last_judged != previous and self.watcher.start != previous:
                self.add_beat({'kind': 'empty'}, [])
            self.tick_minute = minute

    def check_now(self):
        """ Judge the open minute right away (for tests and demos), instead of waiting for its end """
        if self.watcher is None or self.process is None:
            return
        if self.watcher.start is None:
            self.write('{}  check now: no logs yet in this minute\n'.format(time.strftime('%m-%d %H:%M')), 'info')
        else:
            self.watcher.judge()

    def show_live(self):
        """ Show that the watcher is alive: a blinking LIVE mark, a countdown to the next check and the number
        of logs collected in this minute so far (two lines, so a narrow window does not cut it), a beating dot """
        blink = int(time.monotonic() * 2) % 2 == 0
        now = datetime.now()
        check = now.replace(second=0, microsecond=0) + timedelta(seconds=GRACE)
        if check <= now:
            check += timedelta(minutes=1)
        logs = len(self.watcher.events) if self.watcher.start else 0
        state = 'next check {:>2}s | {} logs'.format(int((check - now).total_seconds()), logs)
        self.status.config(text='{} LIVE\n{}'.format('●' if blink else '○', state), fg=GREEN)
        self.pulse.delete('live')
        if self.process:
            x, base = self.pulse.winfo_width() - 10, self.pulse.winfo_height() * 0.62
            r = 3 + 2 * abs(math.sin(time.monotonic() * math.pi))  # beats about once a second
            self.pulse.create_oval(x - r, base - r, x + r, base + r, fill=GREEN, outline='', tags='live')

    # ---------- showing results ----------
    def on_result(self, result):
        """ A judged minute from the Watcher: list lines, alert bar, and one beat """
        self.last_judged = result['start']
        stamp = result['start'].strftime('%m-%d %H:%M')
        if result['alarm']:
            result['kind'] = 'alarm'
            lines = [('{}  {:>4} logs  ALERT ({})  {}\n'.format(stamp, result['num_logs'], result['reason'],
                                                                 result['headline']), 'alert')]
            lines += [('{:>4} x {}{}\n'.format(count, template, '  (new)' if is_new else ''), 'detail')
                      for count, template, is_new in result['top']]
            self.alert_bar.config(text='! {}  {}'.format(stamp, result['headline']), bg=RED, fg=BG)
            self.root.after(6000, lambda: self.alert_bar.config(bg=PANEL, fg=RED))
            self.root.bell()
        else:
            result['kind'] = 'ok'
            lines = [('{}  {:>4} logs  ok\n'.format(stamp, result['num_logs']), None)]
        self.add_beat(result, lines)

    def log_event(self, text):
        """ Push settings are our own actions, not security events: shown in orange """
        if self.watcher is not None:
            self.add_beat({'kind': 'event'}, [('{}  PUSH   {}\n'.format(time.strftime('%m-%d %H:%M'), text), 'event')])
            record('{} {}  PUSH   {}'.format(time.strftime('%Y-%m-%d %H:%M'), time.strftime('%Z'), text))

    def add_beat(self, beat, lines):
        """ Write the lines of one beat between two marks (to find them on click) and draw it on the pulse """
        if lines:
            self.count += 1
            beat['mark'], beat['end_mark'] = 'beat{}'.format(self.count), 'end{}'.format(self.count)
            self.listing.mark_set(beat['mark'], 'end-1c')
            self.listing.mark_gravity(beat['mark'], 'left')
            for text, tag in lines:
                self.write(text, tag)
            self.listing.mark_set(beat['end_mark'], 'end-1c')
            self.listing.mark_gravity(beat['end_mark'], 'left')
        self.beats.append(beat)
        if self.offset:  # looking at the past: keep the same beats on the screen
            self.offset += 1
        if len(self.beats) > HISTORY:  # the oldest beat is forgotten
            old = self.beats.pop(0)
            if 'mark' in old:
                self.listing.mark_unset(old['mark'], old['end_mark'])
        self.draw_pulse()

    def write(self, text, tag=None):
        """ Add text to the list. Follow the end only when it is already shown, so reading old lines is not
        interrupted by new ones """
        at_end = self.listing.yview()[1] >= 0.999
        self.listing.config(state='normal')
        self.listing.insert('end', text, tag)
        if int(self.listing.index('end-1c').split('.')[0]) > MAX_LINES:
            self.listing.delete('1.0', '2.0')
        if at_end:
            self.listing.see('end')
        self.listing.config(state='disabled')

    def scroll(self, beats):
        """ Move the pulse line back (positive) or forward (negative) in time """
        if self.watcher is None:
            return
        self.offset = max(0, min(self.offset + beats, len(self.beats) - 1))
        self.draw_pulse()

    def select(self, beat):
        """ Clicked beat: highlight its lines in the list. Clicking it again removes the highlight """
        self.listing.tag_remove('selected', '1.0', 'end')
        if beat is self.selected:
            self.selected = None
        else:
            self.selected = beat
            self.listing.tag_add('selected', beat['mark'], beat['end_mark'])
            self.listing.see(beat['mark'])
        self.draw_pulse()

    def draw_pulse(self):
        """ One beat per minute: the height grows with log(SPE / threshold), flat when there was no log,
        at least half height for an alarm (a new log can alarm with a small SPE), orange for push events. Click a beat to find its lines in the list """
        canvas = self.pulse
        canvas.delete('beat')
        width, height = canvas.winfo_width(), canvas.winfo_height()
        base = height * 0.62
        step = (width - 24) / float(BEATS)
        end = len(self.beats) - self.offset
        shown = self.beats[max(0, end - BEATS):end]
        left = width - 24 - step * len(shown)
        clickable = [(i, beat) for i, beat in enumerate(shown) if beat['kind'] != 'empty']
        if self.offset:
            canvas.create_text(8, 6, anchor='nw', fill=ORANGE, font=mono_font(10), tags='beat',
                               text='<- {} beats back   (Right / End: back to now)'.format(self.offset))
        elif len(self.beats) > BEATS:
            canvas.create_text(8, 6, anchor='nw', fill=DIM, font=mono_font(10), tags='beat',
                               text='<- Left key: older beats')
        self.slots = [(left + step * i, left + step * (i + 1), beat) for i, beat in clickable]
        if self.selected is not None:
            for x0, x1, beat in self.slots:
                if beat is self.selected:
                    canvas.create_rectangle(x0, 2, x1, height - 2, outline='', fill=MARK, tags='beat')
        canvas.create_line(0, base, width, base, fill=DIM, width=2, tags='beat')
        for i, beat in clickable:
            x = left + step * i
            if beat['kind'] == 'event':
                level, color = 0.3, ORANGE
            else:
                level = math.log10(1 + beat['spe'] / beat['threshold']) / 3.0  # 1000 x threshold = full height
                if beat['kind'] == 'alarm':
                    level, color = max(level, 0.5), RED
                else:
                    color = GREEN
            peak = base - max(0.08, min(level, 1.0)) * height * 0.55
            canvas.create_line(x, base, x + step * 0.35, base, x + step * 0.45, base + 6, x + step * 0.55,
                               peak, x + step * 0.65, base + 4, x + step * 0.75, base, x + step, base,
                               fill=color, width=2, joinstyle='miter', tags='beat')
        canvas.config(cursor='hand2' if clickable else '')
        canvas.tag_raise('live')

    def click_pulse(self, event):
        for x0, x1, beat in self.slots:
            if x0 <= event.x < x1:
                self.select(beat)
                return


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', default='journal_model.pkl')
    parser.add_argument('--command', help='shell command that prints log lines (default: journalctl -f ...)')
    args = parser.parse_args()
    root = tk.Tk()
    JournalizerApp(root, args)
    root.mainloop()
