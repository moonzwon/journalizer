# journalizer

English | [한국어](README.ko.md)

**Watch the security logs of your Linux machine, judge every minute with machine learning, and get a phone alert when something looks wrong.**

journalizer is a fork of [logpai/loglizer](https://github.com/logpai/loglizer) (MIT), a research toolkit for log anomaly detection. The original works on pre-parsed HDFS datasets. journalizer turns it into a tool that **watches the real logs of a running Ubuntu machine (`journalctl`) in real time**.

<!-- Screenshots: docs/img/gui_alert.png (window with an alert), docs/img/phone_push.png (phone notification, hide the topic name) -->

## Why

You leave a server running at home and work somewhere else. If something strange happens on it, you want to know right away.

- Linux records logins, sudo, ssh and more in its logs, but there are too many lines to read by hand.
- Rules such as "alert after 10 failures" only catch the problems you thought of in advance.
- loglizer learns what normal looks like and finds the moments that differ, but it only reads research datasets, not a live Linux system.

## Features

- **Live watching:** reads the security logs (auth, authpriv) from `journalctl -f` and judges every minute
- **Automatic grouping:** [Drain3](https://github.com/logpai/Drain3) groups log lines into templates (IP addresses, numbers and sudo commands are masked)
- **Anomaly detection, two checks:** a template never seen in training raises an alert (new log), and the PCA model of loglizer raises one when the counts of known templates differ from normal (unusual counts). Each alert shows its reason
- **Alerts:** window and terminal, desktop notification (`notify-send`), phone push ([ntfy](https://ntfy.sh))
- **Window (GUI):** ON/OFF, a pulse line that beats every minute, click a beat to highlight its logs, ←/→ to look back, check now
- **Record:** every alert is appended to `~/.journalizer_alerts.log`, so you can see what happened while you were away
- **One command:** `./journalizer` (the first run learns from the security logs saved so far)

## Install

Linux with systemd journal only. Tested on Ubuntu 26.04.

```bash
git clone https://github.com/moonzwon/journalizer.git
cd journalizer
conda create -n journalizer python=3.11      # Miniforge or Anaconda
conda activate journalizer
pip install -r requirements.txt
```

- Desktop notifications need `notify-send` (included in the Ubuntu desktop).
- Phone push needs the ntfy app (App Store, Google Play).
- To read the security logs, your user must be in the `adm` or `systemd-journal` group (check with `groups`).

## Usage

```bash
conda activate journalizer
./journalizer            # open the window
./journalizer watch      # watch in the terminal (with desktop and phone alerts)
./journalizer retrain    # learn the normal logs again (e.g. after a system update causes false alarms)
./journalizer retrain all  # learn again, including the minutes that were alerts
```

`retrain` leaves out the minutes that were alerts (`~/.journalizer_alerts.log`). If an attack is learned as normal, the same attack looks normal next time. When the alerts were your own actions, use `retrain all`.

**In the window**

| Control | What it does |
|---|---|
| ON / OFF | Start and stop watching. When stopped, the list shows where the alerts are saved |
| check now | Judge the logs of the current minute right away, without waiting for the minute to end (for tests and demos) |
| push switch | Turn phone push on. The first time, a window makes a topic and shows how to subscribe to it |
| Click a beat | Highlight the logs of that minute in the list (click again to clear) |
| ← → / Shift / Home End | Scroll the pulse line back in time |

Colors: red = security alert, green = normal, orange = your own actions (push on/off, test notification).

**The phone push topic** is saved in `~/.journalizer_ntfy` (mode 600). Anyone who knows the topic name can read your alerts, so treat it like a password. If it leaks, press New topic in the push setup window.

## How it works

```
[Train, once]  past security logs -> steps 1-5 -> normal pattern (PCA) and threshold -> demo/journal_model.pkl

[Watch, all the time]
1 journalctl -f --pipe--> 2 split time, program, message --> 3 Drain3 template ID
--> 4 count each template per minute
--> 5a alert if a template never seen in training appears (new log)
--> 5b vector of the known templates (smoothed tf-idf, minus the mean)
    --> 6 PCA: size of the part the normal pattern cannot explain (SPE) --> 7 alert if above the threshold (unusual counts)
--> 8 window and terminal / notify-send / ntfy / record file
```

Example: three wrong `su` passwords produce `su: FAILED SU (to root) seed on <*>`, a template never seen in training (new log), and more of the known `pam_unix(su-l:auth): authentication failure` lines. The SPE of that minute is 194, 12 times the threshold of 16.1, so both reasons are shown (model trained on the logs before November 1).

**Why two checks:** at first, unseen templates went into PCA through the oov option of the original. But the oov column is always 0 in training, so its idf becomes `ln(N / 1e-8)`, about 25, and a single unseen template added about 600 to the SPE (the same for 50 of them). The SPE did not tell how unusual a minute was. Now unseen templates are checked by a rule and count changes by PCA. Also, a template found in every minute gets a plain idf of 0 and stays invisible even when it grows 100 times, so the idf is smoothed to `ln((N+1)/(df+1)) + 1`.

From the original loglizer, journalizer uses steps 6 and 7 (PCA and its threshold). The other steps were built here.

## Changes from loglizer

| File | Type | Description |
|---|---|---|
| `requirements.txt` | changed | Deprecated package name `sklearn` → `scikit-learn`, added `scipy` and `drain3` |
| `demo/PCA_demo.py` and 2 more | changed | Fixed demos that failed in the original ([run record](docs/baseline.md)) |
| `loglizer/journal.py` | new | Read raw Linux logs, group them with Drain3, count them per minute, make PCA vectors and find unseen templates (`TemplateCounter`) |
| `demo/journal_demo.py` | new | Judge one log file with PCA and Isolation Forest |
| `demo/journal_evaluate.py` | new | Score the 1-minute judgments against a labels CSV |
| `demo/journal_watch.py` | new | Train and save a model, watch live logs, alerts, alert record |
| `demo/journal_gui.py` | new | Window (GUI) |
| `journalizer` | new | One-command launcher |
| `tests/test_journal.py` | new | Unit tests: line parsing, minute boundaries, new-log alerts, nan threshold guard (`python -m unittest discover tests`) |
| `scripts/inject_anomalies.sh` | new | Create anomalies on your own test VM and write their times to a labels CSV |
| `scripts/download_loghub_sample.sh` | new | Download public Linux and OpenSSH log samples |

The detection models of loglizer (`loglizer/models/`) are unchanged. Of the 10 original demos, 6 ran as they were, 3 run after fixes, and DeepLog was left as it is because its model file was removed in the original.

## Results

Tested on the security logs of a personal Ubuntu VM (September to December, 3,150 lines; not included in this repository).
Trained on the logs before November 1 and scored the 157 minutes after it. The labels have 7 events (9 minutes): ssh brute force, wrong passwords, a login after failures, account creation and su failures.

| Setting | Events caught | False alarms | F1 |
|---|---|---|---|
| Original style (trained on the scored period, oov off) | 3 / 7 | 3 | 0.40 |
| Trained on the past, oov off | 5 / 7 | 8 | 0.45 |
| Trained on the past, PCA + oov (previous version) | 7 / 7 | 9 | 0.62 |
| Isolation Forest (all settings) | 0 / 7 | 1-5 | 0 |
| journalizer: new-log rule only | 7 / 7 | 2 | 0.84 |
| journalizer: count PCA only | 5 / 7 | 10 | 0.42 |
| **journalizer: rule or PCA (current)** | **7 / 7** | **11** | **0.57** |

**When the same attack comes again:** trained including experiment 1 of Dec 3 (brute force, wrong passwords, account creation), then judged the 4 events of experiment 2, which repeated the same attacks.

| Setting | Events caught | False alarms |
|---|---|---|
| PCA + oov (previous version) | 3 / 4 (missed the brute force) | 0 |
| journalizer: new-log rule only | 1 / 4 | 0 |
| journalizer: count PCA only | 4 / 4 | 0 |
| **journalizer: rule or PCA (current)** | **4 / 4** | 0 |
| current, trained without the alert minutes (`retrain` default) | 4 / 4 | 0 |

- **The original default drops unseen templates.** With oov off, a template never seen in training (e.g. the account creation log) is silently ignored.
- **Why both checks:** in the first test alone, the new-log rule is the best (F1 0.84). But once an attack is in the training data, its logs are no longer new: the rule catches only 1 event and the count-based PCA catches all 4. The cost is more false alarms in the first test, from 2 to 11.
- **The idf smoothing was not chosen by test score.** It fixes a structural problem: logs found in every minute were invisible. Its effect: 2 more false alarms in the first test, and the repeated brute force caught in the second.
- **Fewer false alarms:** Drain3 puts lines with a different number of words into different templates, so normal sudo use became a new template for every command length. Masking the command reduced the false alarms from 22 to 9 (previous version). This was decided after seeing the test period, so the numbers above may be better than in real use.
- **Why Isolation Forest catches nothing:** two reasons. Its trees only split up to the largest value seen in training, so the score stayed the same (0.148) when the log count was multiplied by 10 or 100. And the oov column is always 0 in training, so no tree can split on it.

**Live test (Dec 4, VM, previous version):** with journalizer watching, 4 kinds of anomalies were created (brute force, login after failures, account creation, su failures). Each was reported about 5 seconds after its minute ended, and the phone push arrived. The minutes with logs in between were all judged ok (a minute without logs is not judged).

**Long live test (Dec 5, VM, current version):** with every setting already fixed, journalizer watched with phone push on for about 5 hours while nobody was at home. A script made 7 anomalies of different strengths, 30 minutes apart. The model was not retrained.

| Attack | Alert | Reason |
|---|---|---|
| 3 ssh logins as unknown users | O | unusual counts |
| 30 of them | O | new log, unusual counts |
| 10 wrong passwords, then a login | O | new log, unusual counts |
| 1 unknown-user login per minute for 10 minutes | **X** | each minute looked normal |
| Account created and deleted | O | new log |
| 10 ssh logins as unknown users | O | unusual counts |
| 3 wrong passwords | O | new log, unusual counts |

- 6 of 7 were caught, with a phone alert from the judgment of the minute after the attack. The miss is the slow attack listed in the limitations.
- Account creation was caught only by the new-log rule, and 3 or 10 attempts only by the count PCA: both checks were needed.
- No false alarms, but the VM was mostly idle, so only 6 normal minutes had logs to judge.
- Memory was about 175 MB at the start and about 160 MB after 5 hours; average CPU 0.6%.

To score your own logs, prepare a log file and a labels CSV (`start,end,type,source,note`):

```bash
journalctl -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 > my_auth.log
cd demo && python journal_evaluate.py ../my_auth.log labels.csv --split 2026-11-01   # --exclude-labeled: leave labeled minutes out of training
```

## Limitations

- Tested with one VM, one user and 11 labeled events. Only 9 of the 157 scored minutes are anomalies, so one false alarm changes the F1 a lot. The logs and labels are personal records and are not in this repository.
- A server open to the internet (with constant ssh attempts from bots) was not tested. There, failed logins are always frequent and the learned "normal" is different, so it needs its own test.
- A single login with a stolen password looks like normal use and can be missed.
- A slow attack with one try per minute is missed (confirmed in the Dec 5 test).
- An alert tells only that something unusual happened, with one representative log line. What exactly happened and how to respond must be checked on the server itself.
- New log messages after a system update can cause false alarms (`./journalizer retrain`).
- Linux only. macOS and Windows use different log systems.

## Acknowledgements

- Built together with Claude Code.
- Based on [logpai/loglizer](https://github.com/logpai/loglizer). Its original README is kept in [docs/loglizer_README.md](docs/loglizer_README.md). If you use it for research, please cite: Shilin He, Jieming Zhu, Pinjia He, Michael R. Lyu. *Experience Report: System Log Analysis for Anomaly Detection*, ISSRE 2016.
- Log grouping: [logpai/Drain3](https://github.com/logpai/Drain3) (MIT). Phone push: [ntfy](https://ntfy.sh).

## License

MIT License. The original copyright (Copyright (c) 2018 LogPAI) is kept in [LICENSE](LICENSE).
