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
- **Anomaly detection:** the PCA model of loglizer, with unseen templates counted (oov)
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
```

**In the window**

| Control | What it does |
|---|---|
| ON / OFF | Start and stop watching |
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
--> 4 count each template per minute --> 5 vector (tf-idf, minus the mean, oov for unseen templates)
--> 6 PCA: size of the part the normal pattern cannot explain (SPE) --> 7 alert if above the threshold
--> 8 window and terminal / notify-send / ntfy / record file
```

Example: a wrong `su` password produces a template that never appeared before, `su: FAILED SU (to root) seed on <*>`. The SPE of that minute is 2,449, far above the threshold of 10.3, so it is reported as an alert.

From the original loglizer, journalizer uses part of step 5 and steps 6 and 7. Steps 1-4, step 8 and the use of oov were built or changed here.

## Changes from loglizer

| File | Type | Description |
|---|---|---|
| `requirements.txt` | changed | Deprecated package name `sklearn` → `scikit-learn`, added `scipy` and `drain3` |
| `demo/PCA_demo.py` and 2 more | changed | Fixed demos that failed in the original ([run record](docs/baseline.md)) |
| `loglizer/journal.py` | new | Read raw Linux logs, group them with Drain3, count them per minute |
| `demo/journal_demo.py` | new | Judge one log file with PCA and Isolation Forest |
| `demo/journal_evaluate.py` | new | Score the 1-minute judgments against a labels CSV |
| `demo/journal_watch.py` | new | Train and save a model, watch live logs, alerts, alert record |
| `demo/journal_gui.py` | new | Window (GUI) |
| `journalizer` | new | One-command launcher |
| `scripts/inject_anomalies.sh` | new | Create anomalies on your own test VM and write their times to a labels CSV |
| `scripts/download_loghub_sample.sh` | new | Download public Linux and OpenSSH log samples |

The detection models of loglizer (`loglizer/models/`) are unchanged. Of the 10 original demos, 6 ran as they were, 3 run after fixes, and DeepLog was left as it is because its model file was removed in the original.

## Results

Tested on the security logs of a personal Ubuntu VM (September to December, 3,150 lines; not included in this repository).
Trained on the logs before November 1 and scored the 157 minutes after it. The labels have 7 events (9 minutes): ssh brute force, wrong passwords, a login after failures, account creation and su failures.

| Setting | Events caught | False alarms | F1 |
|---|---|---|---|
| Original style (trained on the scored period, oov off) | 3 / 7 | 2 | 0.43 |
| Trained on the past + oov | 7 / 7 | 22 | 0.45 |
| + masking sudo commands (final) | **7 / 7** | **9** | **0.62** |
| Isolation Forest (all settings) | 0 / 7 | 0-5 | 0 |
| Reference: simple rule "alert on any unseen template" | 7 / 7 | 2 | 0.84 |

- **The original default drops unseen templates.** With oov off, a template never seen in training (e.g. the account creation log) is silently ignored. With oov on, all 7 events are caught.
- **Why the false alarms happened:** Drain3 puts lines with a different number of words into different templates. Normal sudo use became a new template for every command length and looked like an unseen log. Masking the command reduced the false alarms from 22 to 9.
- **Why Isolation Forest catches nothing:** its trees only split up to the largest value seen in training. The score stayed the same (0.148) when the log count was multiplied by 10 or 100. PCA, which measures squared distance, fits anomalies where some logs suddenly increase.
- **An honest comparison:** in this test every anomaly produced a template never seen before, so the simple rule did better. When the same attack happens again its logs are no longer new, and then the count-based PCA is needed.

**Live test (Dec 4, VM):** with journalizer watching, 4 kinds of anomalies were created (brute force, login after failures, account creation, su failures). Each was reported about 5 seconds after its minute ended, and the phone push arrived. The normal minutes in between were all judged ok.

To score your own logs, prepare a log file and a labels CSV (`start,end,type,source,note`):

```bash
journalctl -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 > my_auth.log
cd demo && python journal_evaluate.py ../my_auth.log labels.csv --split 2026-11-01
```

## Limitations

- Tested with one VM, one user and 11 labeled events. A server open to the internet (with constant ssh attempts from bots) was not tested.
- A single login with a stolen password, or a slow attack with one try per minute, looks like normal use and can be missed.
- New log messages after a system update can cause false alarms (`./journalizer retrain`).
- Linux only. macOS and Windows use different log systems.

## Acknowledgements

- Built together with Claude Code.
- Based on [logpai/loglizer](https://github.com/logpai/loglizer). Its original README is kept in [docs/loglizer_README.md](docs/loglizer_README.md). If you use it for research, please cite: Shilin He, Jieming Zhu, Pinjia He, Michael R. Lyu. *Experience Report: System Log Analysis for Anomaly Detection*, ISSRE 2016.
- Log grouping: [logpai/Drain3](https://github.com/logpai/Drain3) (MIT). Phone push: [ntfy](https://ntfy.sh).

## License

MIT License. The original copyright (Copyright (c) 2018 LogPAI) is kept in [LICENSE](LICENSE).
