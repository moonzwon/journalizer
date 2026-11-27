#!/usr/bin/env python
# -*- coding: utf-8 -*-
''' This is a demo file for raw Linux logs with time windows.
    API usage:
        journal.load_journal(): parse raw log lines with Drain3 and group them into time windows
        feature_extractor.fit_transform(): fit and transform features
        model.fit(): fit an unsupervised model
        model.predict(): predict anomalous windows

    Get the sample logs first:  bash ../scripts/download_loghub_sample.sh
    On Linux, your own logs:     journalctl -o short-iso --since "1 day ago" > my.log
'''

import sys
sys.path.append('../')
from collections import Counter
from loglizer.models import PCA, IsolationForest
from loglizer import journal, preprocessing

log_file = sys.argv[1] if len(sys.argv) > 1 else '../data/loghub/OpenSSH_2k.log'
window_size = 60  # seconds


def report(name, y_pred, x_data, window_df, templates, top=3):
    print('====== {}: {} anomalous windows of {} ======'.format(name, int(y_pred.sum()), len(y_pred)))
    for i in y_pred.nonzero()[0]:
        row = window_df.iloc[i]
        print('[{}] {} logs'.format(row['StartTime'], row['NumLogs']))
        for event, count in Counter(x_data[i]).most_common(top):
            print('    {:>4} x {}'.format(count, templates[event]))
    print()


if __name__ == '__main__':
    ## 1. Parse raw logs and group them into 1-minute windows
    x_data, window_df, struct_log = journal.load_journal(log_file, window_size=window_size)
    templates = struct_log.drop_duplicates('EventId').set_index('EventId')['EventTemplate']

    ## 2. Event count matrix
    feature_extractor = preprocessing.FeatureExtractor()
    x_feat = feature_extractor.fit_transform(x_data, term_weighting='tf-idf',
                                             normalization='zero-mean')

    ## 3. Unsupervised models (trained and applied on the same file for demo only)
    model = PCA()
    model.fit(x_feat)
    report('PCA', model.predict(x_feat), x_data, window_df, templates)

    model = IsolationForest(contamination=0.03)
    model.fit(x_feat)
    report('IsolationForest', model.predict(x_feat), x_data, window_df, templates)
