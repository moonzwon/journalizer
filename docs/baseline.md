# 원본 loglizer 실행 기록 (기준 성능)

journalizer 작업을 시작하기 전, fork한 원본(`upstream-baseline` 태그, 커밋 `ac67f97`)을 그대로 실행한 결과입니다.

- 실행일: 2026-11-27
- 환경: macOS, conda 가상환경 `journalizer`, Python 3.11.18, scikit-learn 1.9.1, pandas 3.1.1, numpy 2.4.6, scipy 1.17.1
- 데이터: 저장소에 포함된 `data/HDFS/HDFS_100k.log_structured.csv` (블록 7,940개 중 이상 313개)
- 실행 방법: `demo/` 폴더 안에서 `python <예제>.py`

## 1. 설치

원본 `requirements.txt`에는 `sklearn`이 적혀 있어 설치가 실패합니다.

```
The 'sklearn' PyPI package is deprecated, use 'scikit-learn'
```

`fix/compat` 브랜치에서 `scikit-learn`으로 바꾸고, `preprocessing.py`가 직접 import하는 `scipy`를 추가했습니다.

## 2. 예제 실행 결과

| 예제 | 원본 그대로 | 수정 후 | 테스트 Precision / Recall / F1 |
|---|---|---|---|
| PCA_demo | NameError: `struct_log` 정의 안 됨 (데이터 경로 두 줄이 주석 처리됨) | 동작 | 0.966 / 0.363 / 0.528 |
| PCA_demo_without_labels | ValueError: 반환값 개수 불일치 | 동작 | 라벨 없는 예제라 채점 없음 |
| InvariantsMiner_demo | 동작 | 동작 | 0.973 / 0.559 / 0.710 |
| InvariantsMiner_demo_without_labels | ValueError: 반환값 개수 불일치 | 동작 | 라벨 없는 예제라 채점 없음 |
| LogClustering_demo | 동작 | 동작 | 0.967 / 0.561 / 0.710 |
| IsolationForest_demo | 동작 | 동작 | 0.985 / 0.427 / 0.596 |
| LR_demo | 동작 | 동작 | 1.000 / 0.236 / 0.381 |
| SVM_demo | 동작 | 동작 | 0.986 / 0.433 / 0.602 |
| DecisionTree_demo | 동작 | 동작 | 0.985 / 0.427 / 0.596 |
| DeepLog_demo | ImportError: `DeepLog` 모델 파일이 원본에서 삭제됨 | 그대로 둠 | - |

라벨이 없으면 `dataloader.load_HDFS()`가 값을 3개 돌려주는데(`(x_train, None), (x_test, None), data_df`), 예제는 2개만 받도록 되어 있어 실패했습니다.

## 3. 원본에 없는 것 (journalizer에서 만들 부분)

- 실시간 리눅스 로그 입력 (원본은 미리 정리된 HDFS 파일만 읽음)
- 시간 창 로더 (`load_BGL()`은 TODO로 비어 있음)
- 이상 구간 알림과 결과 저장 (원본은 전체 점수만 출력)
- 학습한 모델 저장
