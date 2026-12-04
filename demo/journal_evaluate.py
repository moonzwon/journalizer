#!/usr/bin/env python
# -*- coding: utf-8 -*-
''' Score journalizer on raw Linux logs with a labels CSV.

    labels CSV columns: start,end,type,source,note  (times in the same time zone as the log)
    A time window is a true anomaly if it overlaps a labeled time range.

    Training modes, all scored on the same test windows (StartTime >= --split):
        same : fit and predict on the test windows (like the original demos)
        past : fit on the windows before --split, predict the test windows

    'events' counts labeled events with at least one alarmed window.

    The last rows score journalizer itself (journal_watch.py), trained on the past:
        new-template rule : alarm when a template never seen in training appears
        PCA               : PCA on the counts of known templates (journal.TemplateCounter)
        rule OR PCA       : what journalizer reports

    Usage: python journal_evaluate.py my_vm_auth.log labels.csv [--split 2026-11-01] [--c-alpha 3.2905]
                                      [--exclude-labeled]
'''

import sys
sys.path.append('../')
import argparse
import contextlib
import io

import numpy as np
import pandas as pd
from loglizer.models import PCA, IsolationForest
from loglizer import journal, preprocessing

FEATURES = {
    'tf-idf':     dict(term_weighting='tf-idf', normalization='zero-mean'),
    'tf-idf+oov': dict(term_weighting='tf-idf', normalization='zero-mean', oov=True),
    'count+oov':  dict(oov=True),
}
MODELS = {
    'PCA': lambda args: PCA(c_alpha=args.c_alpha),
    'IsolationForest': lambda args: IsolationForest(contamination=0.03, random_state=0),
}


def label_windows(window_df, labels):
    """ Return y (1 = overlaps a labeled range) and the label index hit by each window """
    y = np.zeros(len(window_df), dtype=int)
    hit = np.full(len(window_df), -1)
    for k, row in labels.iterrows():
        overlap = ((window_df['StartTime'] <= row['end']) & (window_df['EndTime'] > row['start'])).values
        y[overlap] = 1
        hit[overlap] = k
    return y, hit


def score(y_true, y_pred):
    tp = int(((y_pred == 1) & (y_true == 1)).sum())
    fp = int(((y_pred == 1) & (y_true == 0)).sum())
    fn = int(((y_pred == 0) & (y_true == 1)).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return tp, fp, fn, precision, recall, f1


def quiet(func, *args, **kwargs):
    """ Run a loglizer function without its summary prints """
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('log_file')
    parser.add_argument('label_file')
    parser.add_argument('--split', default='2026-11-01')
    parser.add_argument('--window', type=int, default=60)
    parser.add_argument('--c-alpha', type=float, default=3.2905, help='PCA threshold level (higher = fewer alarms)')
    parser.add_argument('--exclude-labeled', action='store_true',
                        help='leave labeled windows out of the past training data (like retrain --skip-alerts)')
    args = parser.parse_args()

    x_data, window_df, _ = journal.load_journal(args.log_file, window_size=args.window)
    labels = pd.read_csv(args.label_file, parse_dates=['start', 'end'])
    y_all, hit_all = label_windows(window_df, labels)

    test = (window_df['StartTime'] >= pd.Timestamp(args.split)).values
    train = ~test & ((y_all == 0) if args.exclude_labeled else True)
    y_test, hit_test = y_all[test], hit_all[test]
    print('Train (before {}): {} windows, {} labeled{}'.format(args.split, train.sum(), y_all[train].sum(),
          ' (labeled windows left out)' if args.exclude_labeled else ''))
    print('Test  (from   {}): {} windows, {} labeled\n'.format(args.split, test.sum(), y_test.sum()))

    num_events = len(set(hit_test[hit_test >= 0]))
    rows, caught = [], {}

    def add_row(mode, feat_name, model_name, y_pred):
        tp, fp, fn, p, r, f1 = score(y_test, y_pred)
        hits = set(hit_test[(y_pred == 1) & (hit_test >= 0)])
        rows.append([mode, feat_name, model_name, int(y_pred.sum()), tp, fp, fn, p, r, f1,
                     '{}/{}'.format(len(hits), num_events)])
        caught[(mode, feat_name, model_name)] = hits

    for mode in ['same', 'past']:
        fit_idx = test if mode == 'same' else train
        for feat_name, feat_args in FEATURES.items():
            extractor = preprocessing.FeatureExtractor()
            x_fit = quiet(extractor.fit_transform, x_data[fit_idx], **feat_args)
            x_test = quiet(extractor.transform, x_data[test])
            for model_name, make_model in MODELS.items():
                model = make_model(args)
                quiet(model.fit, x_fit)
                add_row(mode, feat_name, model_name, np.asarray(quiet(model.predict, x_test)).astype(int))

    # journalizer: a new-template rule plus PCA on the counts of known templates
    counter = journal.TemplateCounter()
    model = PCA(c_alpha=args.c_alpha)
    quiet(model.fit, counter.fit_transform(x_data[train]))
    residual = np.dot(counter.transform(x_data[test]), model.proj_C)  # proj_C is symmetric
    by_count = np.sum(residual ** 2, axis=1) > model.threshold
    by_new = np.array([bool(counter.new_templates(seq)) for seq in x_data[test]])
    for model_name, y_pred in [('new-template rule', by_new), ('PCA', by_count), ('rule OR PCA', by_new | by_count)]:
        add_row('past', 'journalizer', model_name, y_pred.astype(int))

    result = pd.DataFrame(rows, columns=['train', 'features', 'model', 'alarms', 'TP', 'FP', 'FN',
                                         'precision', 'recall', 'F1', 'events'])
    print(result.to_string(index=False, float_format='{:.3f}'.format))

    print('\n====== Which labeled events were caught (O) in the test period ======')
    test_labels = sorted(set(hit_test[hit_test >= 0]))
    table = pd.DataFrame(index=['{} {}'.format(labels.loc[k, 'start'].strftime('%m-%d %H:%M'),
                                               labels.loc[k, 'type']) for k in test_labels])
    for key, hits in caught.items():
        table['/'.join(key)] = ['O' if k in hits else '.' for k in test_labels]
    print(table.T.to_string())
