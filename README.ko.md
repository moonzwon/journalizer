# journalizer

[English](README.md) | 한국어

**리눅스 컴퓨터의 보안 로그를 1분마다 기계학습으로 판정하고, 이상하면 휴대폰으로 알려 주는 도구**

journalizer는 로그 이상 탐지 연구용 툴킷 [logpai/loglizer](https://github.com/logpai/loglizer)(MIT)를 fork한 프로젝트입니다. 원본은 미리 정리된 HDFS 데이터만 처리합니다. journalizer는 이를 **실제로 돌아가는 우분투의 로그(`journalctl`)를 실시간으로 감시하는 도구**로 바꿨습니다.

<!-- 캡처: docs/img/gui_alert.png (경고가 뜬 창), docs/img/phone_push.png (휴대폰 알림, 주제 이름은 가리기) -->

## 만든 이유

서버를 집에 켜 두고 밖에서 작업할 때, 서버에 이상한 일이 생기면 바로 알고 싶었습니다.

- 리눅스는 로그인, sudo, ssh 같은 기록을 로그로 남기지만 양이 많아 사람이 다 읽기 어렵습니다.
- "실패 10번이면 알림" 같은 규칙은 미리 생각한 문제만 잡습니다.
- loglizer는 평소 모습을 배워 다른 순간을 찾지만, 연구용 데이터만 읽을 수 있고 실제 리눅스에는 바로 쓸 수 없습니다.

## 주요 기능

- **실시간 감시:** `journalctl -f`로 보안 로그(auth, authpriv)를 받아 1분마다 판정
- **자동 분류:** [Drain3](https://github.com/logpai/Drain3)로 로그를 종류(템플릿)별로 묶음(IP, 번호, sudo 명령은 가림)
- **이상 판정, 두 가지:** 학습 때 없던 종류의 로그가 나오면 경고(새 로그), 아는 로그의 개수가 평소와 다르면 loglizer의 PCA가 경고(개수 이상). 경고에 이유가 함께 표시됨
- **알림:** 창·터미널, 데스크톱 알림(`notify-send`), 휴대폰 알림([ntfy](https://ntfy.sh))
- **창(GUI):** ON/OFF, 1분마다 뛰는 펄스, 펄스를 누르면 해당 로그 강조, ←/→로 과거 보기, check now
- **기록:** 경고는 `~/.journalizer_alerts.log`에 남아, 외출 중 무슨 일이 있었는지 나중에 확인 가능
- **한 줄 실행:** `./journalizer` (처음 실행할 때 지금까지의 보안 로그로 자동 학습)

## 설치

systemd journal이 있는 리눅스 전용입니다. Ubuntu 26.04에서 확인했습니다.

```bash
git clone https://github.com/moonzwon/journalizer.git
cd journalizer
conda create -n journalizer python=3.11      # Miniforge나 Anaconda
conda activate journalizer
pip install -r requirements.txt
```

- 데스크톱 알림에는 `notify-send`가 필요합니다(Ubuntu 데스크톱에 기본 포함).
- 휴대폰 알림에는 ntfy 앱이 필요합니다(App Store, Google Play).
- 보안 로그를 읽으려면 사용자가 `adm` 또는 `systemd-journal` 그룹에 있어야 합니다(`groups`로 확인).

## 사용법

```bash
conda activate journalizer
./journalizer            # 창 열기
./journalizer watch      # 터미널에서 감시 (데스크톱·휴대폰 알림 포함)
./journalizer retrain    # 평소 모습을 다시 학습 (시스템 업데이트 뒤 잘못 울림이 늘었을 때)
./journalizer retrain all  # 경고 났던 1분까지 포함해 다시 학습
```

`retrain`은 경고가 났던 1분(`~/.journalizer_alerts.log`)을 빼고 학습합니다. 공격이 섞인 채 학습하면 같은 공격이 다시 와도 평소처럼 보이기 때문입니다. 경고가 내가 한 일 때문이었다면 `retrain all`을 쓰세요.

**창에서**

| 조작 | 하는 일 |
|---|---|
| ON / OFF | 감시 시작과 정지 |
| check now | 1분이 끝나길 기다리지 않고 지금까지 모인 로그를 바로 판정 (시험·시연용) |
| push 스위치 | 휴대폰 알림 켜기. 처음에는 주제를 만들고 구독 방법을 안내하는 창이 뜸 |
| 펄스 클릭 | 그 1분의 로그를 목록에서 강조 (다시 누르면 해제) |
| ← → / Shift / Home End | 펄스를 과거로 넘겨 보기 |

색: 빨강 = 보안 경고, 초록 = 평소, 주황 = 내가 한 설정(push 켜기·끄기, 시험 알림).

**휴대폰 알림 주제**는 `~/.journalizer_ntfy`(권한 600)에 저장됩니다. 주제 이름을 아는 사람은 누구나 알림을 볼 수 있으니 비밀번호처럼 다루세요. 노출됐다면 push 설정 창에서 New topic을 누르세요.

## 동작 원리

```
[학습, 한 번]  과거 보안 로그 -> 1~5단계 -> 평소 모습(PCA)과 기준선 계산 -> demo/journal_model.pkl

[감시, 계속]
1 journalctl -f --파이프--> 2 시각·프로그램·내용 나누기 --> 3 Drain3로 종류 번호 붙이기
--> 4 1분 동안 종류별 개수 세기
--> 5a 학습 때 없던 종류가 있으면 경고 (새 로그)
--> 5b 아는 종류의 개수를 숫자로 바꾸기(보정한 tf-idf, 평균 빼기)
    --> 6 PCA: 평소 모습으로 설명되지 않는 나머지의 크기(SPE) --> 7 기준선보다 크면 경고 (개수 이상)
--> 8 창·터미널 / notify-send / ntfy / 기록 파일
```

예: `su` 비밀번호를 세 번 틀리면 학습 때 없던 `su: FAILED SU (to root) seed on <*>`가 생기고(새 로그), 아는 종류인 `pam_unix(su-l:auth): authentication failure`도 늘어납니다. 그 1분의 SPE는 194로 기준선 16.1의 12배라 두 이유가 함께 표시됩니다(11월 1일 이전 로그로 학습한 모델 기준).

**왜 둘로 나눴나:** 처음에는 원본의 oov 옵션으로 새 종류도 PCA에 넣었습니다. 그런데 학습 때 oov 열은 항상 0이라 idf가 `ln(N / 1e-8)` ≈ 25가 되고, 새 종류가 하나만 나와도 SPE가 약 600 늘었습니다(새 종류가 50번 나와도 같음). 그래서 SPE 숫자가 "얼마나 이상한지"를 말해 주지 못했습니다. 지금은 새 종류는 규칙으로, 개수 변화는 PCA로 따로 봅니다. 또 모든 1분에 나오는 로그는 보통의 idf가 0이라 100배로 늘어도 보이지 않으므로, idf를 `ln((N+1)/(df+1)) + 1`로 보정했습니다.

원본 loglizer에서 가져온 것은 6, 7단계(PCA와 기준선)입니다. 나머지 단계는 이 프로젝트에서 만들었습니다.

## loglizer 대비 변경점

| 파일 | 구분 | 내용 |
|---|---|---|
| `requirements.txt` | 수정 | 폐기된 패키지명 `sklearn` → `scikit-learn`, `scipy`와 `drain3` 추가 |
| `demo/PCA_demo.py` 외 2개 | 수정 | 원본에서 실행 오류가 나던 예제 복구 ([실행 기록](docs/baseline.md)) |
| `loglizer/journal.py` | 새로 | 리눅스 원본 로그 읽기, Drain3로 묶기, 1분 단위로 세기, PCA용 숫자 만들기와 새 종류 찾기(`TemplateCounter`) |
| `demo/journal_demo.py` | 새로 | 로그 파일 하나를 PCA와 Isolation Forest로 판정 |
| `demo/journal_evaluate.py` | 새로 | 정답 표(CSV)로 1분 판정을 채점 |
| `demo/journal_watch.py` | 새로 | 학습과 모델 저장, 실시간 감시, 알림, 경고 기록 |
| `demo/journal_gui.py` | 새로 | 창(GUI) |
| `journalizer` | 새로 | 한 줄 실행 파일 |
| `tests/test_journal.py` | 새로 | 단위 테스트: 로그 한 줄 나누기, 1분 경계, 새 로그 판정, 기준선 nan 방어 (`python -m unittest discover tests`) |
| `scripts/inject_anomalies.sh` | 새로 | 내 시험용 VM에서 이상 상황을 만들고 그 시각을 정답 표에 기록 |
| `scripts/download_loghub_sample.sh` | 새로 | 공개 리눅스·OpenSSH 로그 샘플 내려받기 |

loglizer의 탐지 모델(`loglizer/models/`)은 고치지 않았습니다. 원본 예제 10개 중 6개는 그대로 동작했고, 3개는 고쳐서 동작하며, DeepLog는 원본에서 모델 파일이 삭제되어 그대로 두었습니다.

## 실험 결과

개인 우분투 VM의 보안 로그(9월~12월, 3,150줄, 저장소에는 넣지 않음)로 시험했습니다.
11월 1일 이전 로그로 학습하고, 그 뒤의 1분 157개를 채점했습니다. 정답은 사건 7건(1분 9개)으로, ssh 무차별 대입, 비밀번호 실패, 실패 후 로그인 성공, 계정 생성, su 실패입니다.

| 설정 | 잡은 사건 | 잘못 울림 | F1 |
|---|---|---|---|
| 원본 방식 (채점 기간으로 학습, oov 끔) | 3 / 7 | 3 | 0.40 |
| 과거로 학습, oov 끔 | 5 / 7 | 8 | 0.45 |
| 과거로 학습, PCA + oov (이전 버전) | 7 / 7 | 9 | 0.62 |
| Isolation Forest (모든 설정) | 0 / 7 | 1~5 | 0 |
| journalizer: 새 로그 규칙만 | 7 / 7 | 2 | 0.84 |
| journalizer: 개수 PCA만 | 5 / 7 | 10 | 0.42 |
| **journalizer: 규칙 또는 PCA (현재)** | **7 / 7** | **11** | **0.57** |

**같은 공격이 다시 올 때:** 12월 3일 실험1(무차별 대입, 비밀번호 실패, 계정 생성)까지 학습에 넣고, 같은 공격을 반복한 실험2의 4건을 판정했습니다.

| 설정 | 잡은 사건 | 잘못 울림 |
|---|---|---|
| PCA + oov (이전 버전) | 3 / 4 (무차별 대입 놓침) | 0 |
| journalizer: 새 로그 규칙만 | 1 / 4 | 0 |
| journalizer: 개수 PCA만 | 4 / 4 | 0 |
| **journalizer: 규칙 또는 PCA (현재)** | **4 / 4** | 0 |
| 현재 + 경고 났던 1분을 빼고 학습 (`retrain` 기본) | 4 / 4 | 0 |

- **원본 기본값은 처음 보는 종류를 버립니다.** oov가 꺼져 있으면 학습 때 없던 종류(예: 계정 생성 로그)가 조용히 무시됩니다.
- **둘을 함께 쓰는 이유:** 첫 번째 시험만 보면 새 로그 규칙이 가장 좋습니다(F1 0.84). 그런데 공격이 한 번 학습에 섞이면 그 로그는 더 이상 새롭지 않아 규칙은 1건만 잡고, 개수 변화를 보는 PCA가 4건을 모두 잡습니다. 대가로 첫 번째 시험의 잘못 울림이 2개에서 11개로 늘었습니다.
- **idf 보정은 시험 점수로 고르지 않았습니다.** "모든 1분에 나오는 로그는 보이지 않는다"는 구조 문제 때문에 바꿨습니다. 결과는 첫 번째 시험에서 잘못 울림 +2, 반복 공격에서 무차별 대입을 추가로 잡음입니다.
- **잘못 울림 줄이기:** Drain3는 단어 수가 다르면 다른 종류로 나눕니다. 평소 sudo가 명령 길이마다 새 종류가 되어, 명령 부분을 가려 잘못 울림을 22개에서 9개로 줄였습니다(이전 버전 기준). 다만 이 결정은 시험 기간의 결과를 보고 내렸으므로 위 숫자는 실제보다 좋게 나왔을 수 있습니다.
- **Isolation Forest가 못 잡는 이유:** 두 가지입니다. 나무는 학습 때 본 가장 큰 값까지만 나누어, 로그 수를 10배, 100배로 늘려도 점수가 같았습니다(0.148). 그리고 oov 열은 학습 때 늘 0이라 나무가 그 열로 나눌 수 없습니다.

**실시간 시험 (12월 4일, VM, 이전 버전):** journalizer를 켜 둔 채 이상 상황 4종(무차별 대입, 실패 후 로그인, 계정 생성, su 실패)을 만들었습니다. 모두 해당 1분이 끝나고 약 5초 뒤에 경고했고, 휴대폰 알림도 도착했습니다. 사이에 로그가 있던 1분은 모두 ok였습니다(로그가 없는 1분은 판정하지 않습니다).

**장시간 실시간 시험 (12월 5일, VM, 현재 버전):** 설정을 모두 정한 뒤, 약 5시간 동안 휴대폰 알림을 켜 둔 채 집을 비웠습니다. 스크립트가 강도가 다른 이상 7건을 30분 간격으로 만들었고, 모델은 다시 학습하지 않았습니다.

| 공격 | 경고 | 이유 |
|---|---|---|
| 없는 사용자로 ssh 3번 | O | 개수 이상 |
| 없는 사용자로 ssh 30번 | O | 새 로그, 개수 이상 |
| 틀린 비밀번호 10번 후 로그인 | O | 새 로그, 개수 이상 |
| 1분에 1번씩 10분 | **X** | 매분 평소와 구분되지 않음 |
| 계정 생성과 삭제 | O | 새 로그 |
| 없는 사용자로 ssh 10번 | O | 개수 이상 |
| 틀린 비밀번호 3번 | O | 새 로그, 개수 이상 |

- 7건 중 6건에서, 공격 다음 1분 판정으로 휴대폰 알림이 왔습니다. 놓친 것은 한계에 적은 "천천히 하는 공격"입니다.
- 계정 생성은 새 로그 규칙만, 3번·10번 시도는 개수 PCA만 잡았습니다. 두 기준이 각각 필요했습니다.
- 오탐은 없었지만 VM이 거의 쉬고 있어 판정한 평소 1분이 6개뿐이었습니다.
- 메모리는 시작 약 175MB, 5시간 뒤 약 160MB로 늘지 않았고, 평균 CPU는 0.6%였습니다.

내 로그로 채점해 보려면 로그 파일과 정답 표(`start,end,type,source,note`)를 준비합니다.

```bash
journalctl -o short-iso SYSLOG_FACILITY=4 SYSLOG_FACILITY=10 > my_auth.log
cd demo && python journal_evaluate.py ../my_auth.log labels.csv --split 2026-11-01   # --exclude-labeled: 학습에서 정답 구간 빼기
```

## 한계

- VM 1대, 사용자 1명, 정답 사건 11건으로 시험했습니다. 채점한 1분 157개 중 정답은 9개뿐이라 잘못 울림 하나에도 F1이 크게 흔들립니다. 로그와 정답 표는 개인 기록이라 저장소에 넣지 않았습니다.
- 인터넷에 열린 서버(봇의 ssh 시도가 계속 들어오는 환경)는 시험하지 않았습니다. 그런 곳에서는 실패 로그가 늘 많아 학습된 "평소"가 달라지므로, 다시 시험해 봐야 합니다.
- 훔친 비밀번호로 한 번에 로그인하면 평소와 비슷해 보여 놓칠 수 있습니다.
- 1분에 한 번씩 천천히 시도하는 공격은 놓칩니다(12월 5일 시험에서 확인).
- 시스템 업데이트로 새 문구의 로그가 생기면 잘못 울릴 수 있습니다(`./journalizer retrain`).
- 리눅스 전용입니다. macOS와 Windows는 로그 체계가 달라 감시할 수 없습니다.

## 감사의 말

- Claude Code와 함께 만들었습니다.
- [logpai/loglizer](https://github.com/logpai/loglizer)를 바탕으로 했습니다. 원본 README는 [docs/loglizer_README.md](docs/loglizer_README.md)에 보존했습니다. 연구에 쓰신다면 원본 논문을 인용해 주세요: Shilin He, Jieming Zhu, Pinjia He, Michael R. Lyu. *Experience Report: System Log Analysis for Anomaly Detection*, ISSRE 2016.
- 로그 분류: [logpai/Drain3](https://github.com/logpai/Drain3) (MIT). 휴대폰 알림: [ntfy](https://ntfy.sh).

## 라이선스

MIT License. 원본 저작권(Copyright (c) 2018 LogPAI)은 [LICENSE](LICENSE)에 그대로 있습니다.
