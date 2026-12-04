''' Unit tests for journalizer. Run from the repository root:
        python -m unittest discover tests
'''

import os
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'demo')]

import numpy as np
from loglizer import journal
import journal_watch


class ParseLineTest(unittest.TestCase):

    def test_short_iso(self):
        line = '2026-12-03T16:56:32+0900 vm sshd[1234]: Invalid user admin from 10.0.0.5 port 22'
        self.assertEqual(journal.parse_line(line),
                         (datetime(2026, 12, 3, 16, 56, 32), 'sshd', 'Invalid user admin from 10.0.0.5 port 22'))

    def test_classic_syslog(self):
        time, component, _ = journal.parse_line('Dec 10 06:55:46 host sshd[24200]: message', year=2026)
        self.assertEqual((time, component), (datetime(2026, 12, 10, 6, 55, 46), 'sshd'))

    def test_line_without_component(self):
        self.assertEqual(journal.parse_line('2026-12-03T10:00:00+0900 vm -- root[2421]: ROOT LOGIN ON tty2')[1:],
                         ('-', '-- root[2421]: ROOT LOGIN ON tty2'))

    def test_unsupported_line(self):
        self.assertIsNone(journal.parse_line('-- No entries --'))


class TemplateCounterTest(unittest.TestCase):

    def setUp(self):
        self.counter = journal.TemplateCounter()
        self.counter.fit_transform([['E1', 'E2'], ['E1'], ['E1', 'E1']])

    def test_new_templates_are_found_but_not_in_the_vector(self):
        self.assertEqual(self.counter.new_templates(['E1', 'E9', 'E9', 'E8']), ['E8', 'E9'])
        np.testing.assert_allclose(self.counter.transform([['E1', 'E9']]), self.counter.transform([['E1']]))

    def test_template_in_every_window_still_counts(self):
        # E1 is in all windows: the plain idf ln(N / df) would be 0 and hide any jump in E1
        self.assertGreater(self.counter.idf_vec[self.counter.events.index('E1')], 0)
        once, often = self.counter.transform([['E1'], ['E1'] * 50])
        self.assertGreater(np.abs(often - once).sum(), 0)


def write_log(lines):
    f = tempfile.NamedTemporaryFile('w', suffix='.log', delete=False)
    f.write('\n'.join(lines) + '\n')
    f.close()
    return f.name


def train_model(log_file):
    model_file = log_file + '.pkl'
    journal_watch.train(Namespace(log_file=log_file, model=model_file, until=None, window=60,
                                  c_alpha=3.2905, skip_alerts=None))
    with open(model_file, 'rb') as f:
        return journal_watch.pickle.load(f)


class WatcherTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        journal_watch.RECORD_FILE = os.path.join(tempfile.mkdtemp(), 'alerts.log')  # keep ~ clean
        lines = ['2026-11-01T{:02d}:{:02d}:10+0900 vm CRON[1]: pam_unix(cron:session): session opened for user root'
                 .format(i // 60, i % 60) for i in range(120)]
        cls.saved = train_model(write_log(lines))

    def judged(self, lines):
        results = []
        watcher = journal_watch.Watcher(self.saved, on_result=results.append)
        for line in lines:
            watcher.add(line)
        watcher.judge()
        return results

    def test_too_few_templates_turns_the_count_check_off(self):
        # One template: no variance is left for the Q-statistic, which used to give a nan threshold
        self.assertEqual(self.saved['model'].threshold, float('inf'))

    def test_a_new_window_starts_when_the_minute_changes(self):
        cron = 'vm CRON[1]: pam_unix(cron:session): session opened for user root'
        results = self.judged(['2026-12-01T10:00:59+0900 ' + cron, '2026-12-01T10:01:00+0900 ' + cron,
                               '2026-12-01T10:00:30+0900 ' + cron])  # the clock can also go back
        self.assertEqual([r['start'].strftime('%H:%M') for r in results], ['10:00', '10:01', '10:00'])
        self.assertFalse(any(r['alarm'] for r in results))

    def test_new_log_alarms_even_without_the_count_check(self):
        result, = self.judged(['2026-12-01T10:00:01+0900 vm su[3]: FAILED SU (to root) seed on pts/0'])
        self.assertTrue(result['alarm'])
        self.assertEqual(result['reason'], 'new log')
        self.assertTrue(os.path.exists(journal_watch.RECORD_FILE))

    def test_old_model_file_asks_for_retrain(self):
        old = dict(self.saved)
        old['extractor'] = old.pop('counter')
        with self.assertRaises(ValueError):
            journal_watch.Watcher(old)


class AlertMinutesTest(unittest.TestCase):

    def test_only_alert_lines_are_read(self):
        record = write_log(['2026-12-03 16:56 KST  ALERT    44 logs  SPE    2598.4  new log: sshd: Invalid user',
                            '2026-12-03 16:58 KST  PUSH   push on'])
        self.assertEqual([t.strftime('%H:%M') for t in journal_watch.alert_minutes(record)], ['16:56'])


if __name__ == '__main__':
    unittest.main()
