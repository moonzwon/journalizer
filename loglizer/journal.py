"""
The interface to load raw Linux logs (journalctl / syslog text) into time windows.

Unlike dataloader.load_HDFS(), which needs pre-parsed CSV files and groups logs
by HDFS block IDs, this module reads raw log lines, extracts log templates
online with Drain3, and groups the events into fixed time windows. The output
x_data can be passed directly to preprocessing.FeatureExtractor.

Supported line formats:
    journalctl -o short-iso : 2026-11-25T10:05:01+0900 host sshd[1234]: message
    classic syslog          : Dec 10 06:55:46 host sshd[24200]: message

Authors:
    journalizer (based on LogPAI loglizer)

"""

import re
from collections import Counter
from datetime import datetime

import numpy as np
import pandas as pd
from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

_ISO_LINE = re.compile(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:[+-]\d{2}:?\d{2}|Z)?\s+(\S+)\s+(.*)$')
_SYSLOG_LINE = re.compile(r'^([A-Z][a-z]{2}\s+\d{1,2}\s\d{2}:\d{2}:\d{2})\s+(\S+)\s+(.*)$')
_COMPONENT = re.compile(r'^([^\s\[:]+)(?:\[\d+\])?:\s?(.*)$')
_IP_PATTERN = r'((?<=[^A-Za-z0-9])|^)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})((?=[^A-Za-z0-9])|$)'
_HEX_PATTERN = r'((?<=[^A-Za-z0-9])|^)(0x[a-fA-F0-9]+)((?=[^A-Za-z0-9])|$)'
_SUDO_COMMAND_PATTERN = r'(?<=COMMAND=).*$'


def parse_line(line, year=None):
    """ Split one raw log line into time, component and message

    Arguments
    ---------
        line: str, a raw log line in short-iso or classic syslog format
        year: int, the year for syslog lines, which do not contain one (default: this year)

    Returns
    -------
        (time, component, content) or None if the line has no supported timestamp.
        Lines without the usual 'name[pid]:' part (e.g. '-- root[2421]: ROOT LOGIN ON tty2')
        are kept with component '-' and the whole rest as content.
    """
    line = line.rstrip('\n')
    match = _ISO_LINE.match(line)
    if match:
        time = datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%S')
    else:
        match = _SYSLOG_LINE.match(line)
        if not match:
            return None
        year = year or datetime.now().year
        stamp = '{} {}'.format(year, ' '.join(match.group(1).split()))
        time = datetime.strptime(stamp, '%Y %b %d %H:%M:%S')
    rest = match.group(3)
    part = _COMPONENT.match(rest)
    if part:
        return time, part.group(1), part.group(2)
    return time, '-', rest.strip()


class TemplateParser(object):
    """ Online log template extraction with Drain3

    Reuse the same TemplateParser for training and testing logs so that the
    same kind of log always gets the same EventId.

    depth is 5 (Drain3 default 4) because each message is prefixed with its
    component (e.g. 'sshd:'), which takes one level of the prefix tree. With 4,
    'Accepted password ...' and 'Failed password ...' end up in one template.

    The sudo command line (after 'COMMAND=') is masked as one token. Drain3
    splits templates by token count, so without it every command length makes
    a new sudo template, and ordinary sudo use looks like an unseen event.
    """

    def __init__(self, sim_th=0.4, depth=5):
        config = TemplateMinerConfig()
        config.drain_sim_th = sim_th
        config.drain_depth = depth
        config.masking_instructions = [MaskingInstruction(_IP_PATTERN, 'IP'),
                                       MaskingInstruction(_HEX_PATTERN, 'HEX'),
                                       MaskingInstruction(_SUDO_COMMAND_PATTERN, 'CMD')]
        self.miner = TemplateMiner(config=config)

    def parse(self, component, content):
        """ Return the EventId (e.g. 'E3') of one log message """
        result = self.miner.add_log_message('{}: {}'.format(component, content))
        return 'E{}'.format(result['cluster_id'])

    def templates(self):
        """ Return {EventId: latest template} for all templates seen so far """
        return {'E{}'.format(c.cluster_id): c.get_template() for c in self.miner.drain.clusters}


def load_journal(log_file, window_size=60, step_size=None, parser=None, year=None, drop_empty=True):
    """ Load a raw Linux log file into time windows of events

    Arguments
    ---------
        log_file: str, path of a log file saved from journalctl -o short-iso or syslog
        window_size: int, the window length in seconds (default: 60)
        step_size: int, the window step in seconds; smaller than window_size makes
            overlapping (sliding) windows (default: same as window_size)
        parser: TemplateParser, pass the one used for training when loading test logs
        year: int, the year for syslog lines (default: this year)
        drop_empty: bool, remove windows without any log. Sparse logs (e.g. a VM that
            is often idle) are mostly empty windows, which would dominate the training data.

    Returns
    -------
        x_data: ndarray of event lists, one list per window (input of FeatureExtractor)
        window_df: DataFrame of StartTime, EndTime and NumLogs for each window
        struct_log: DataFrame of Time, Component, Content, EventId and EventTemplate
    """
    step_size = step_size or window_size
    parser = parser or TemplateParser()

    print('====== Input data summary ======')
    print('Loading', log_file)
    rows, skipped = [], 0
    with open(log_file, encoding='utf-8', errors='replace') as f:
        for line in f:
            parsed = parse_line(line, year=year)
            if parsed is None:
                skipped += 1
                continue
            time, component, content = parsed
            rows.append((time, component, content, parser.parse(component, content)))
    assert rows, 'No supported log line was found in {}'.format(log_file)

    struct_log = pd.DataFrame(rows, columns=['Time', 'Component', 'Content', 'EventId'])
    struct_log = struct_log.sort_values('Time', kind='stable').reset_index(drop=True)
    struct_log['EventTemplate'] = struct_log['EventId'].map(parser.templates())

    times = struct_log['Time'].values
    events = struct_log['EventId'].values
    first = struct_log['Time'].iloc[0].floor('{}s'.format(step_size))
    last = struct_log['Time'].iloc[-1]
    starts = pd.date_range(first, last, freq='{}s'.format(step_size))
    ends = starts + pd.Timedelta(seconds=window_size)

    lo = np.searchsorted(times, starts.values, side='left')
    hi = np.searchsorted(times, ends.values, side='left')
    x_data = np.empty(len(starts), dtype=object)
    for i in range(len(starts)):
        x_data[i] = list(events[lo[i]:hi[i]])
    window_df = pd.DataFrame({'StartTime': starts, 'EndTime': ends, 'NumLogs': hi - lo})
    num_empty = int((window_df['NumLogs'] == 0).sum())
    if drop_empty:
        keep = (window_df['NumLogs'] > 0).values
        x_data, window_df = x_data[keep], window_df[keep].reset_index(drop=True)

    print('Total: {} log lines ({} skipped), {} templates'.format(
          len(struct_log), skipped, struct_log['EventId'].nunique()))
    print('Windows: {} windows of {}s (step {}s), {} empty {}\n'.format(
          len(window_df), window_size, step_size, num_empty, 'dropped' if drop_empty else 'kept'))
    return x_data, window_df, struct_log


class TemplateCounter(object):
    """ Turn windows into vectors for PCA, and find templates never seen in training

    journalizer judges a window in two parts:
        new templates  : any template not seen in training is reported (new_templates)
        known templates: PCA on their counts (fit_transform / transform)

    Differences from preprocessing.FeatureExtractor(term_weighting='tf-idf', oov=True):
        - Unseen templates are not mixed into the vector. Its oov column is all zero in
          training, so its idf becomes ln(N / 1e-8), about 25, and one unseen template adds
          about 600 to the SPE whatever its count.
        - Smoothed idf ln((N + 1) / (df + 1)) + 1. The plain idf is 0 for a template found
          in every window, so a jump in such a common log (e.g. bots trying ssh every minute)
          would not change the vector at all.
    """

    def __init__(self):
        self.events = None
        self.idf_vec = None
        self.mean_vec = None

    def counts(self, x_seq):
        """ Count matrix of the training templates, one row per window """
        index = {event: i for i, event in enumerate(self.events)}
        X = np.zeros((len(x_seq), len(self.events)))
        for row, seq in enumerate(x_seq):
            for event, count in Counter(seq).items():
                if event in index:
                    X[row, index[event]] = count
        return X

    def fit_transform(self, x_seq):
        self.events = sorted({event for seq in x_seq for event in seq})
        X = self.counts(x_seq)
        df_vec = np.sum(X > 0, axis=0)
        self.idf_vec = np.log((len(X) + 1) / (df_vec + 1)) + 1
        X = X * self.idf_vec
        self.mean_vec = X.mean(axis=0)
        return X - self.mean_vec

    def transform(self, x_seq):
        return self.counts(x_seq) * self.idf_vec - self.mean_vec

    def new_templates(self, seq):
        """ Sorted EventIds in seq that were not seen in training """
        return sorted(set(seq) - set(self.events))
