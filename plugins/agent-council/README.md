# Agent Council

**0.1.0-rc.1** · Codex에서 Claude Code와 Antigravity CLI를 호출하는 로컬 플러그인이다. 기본 동작은 명시적 협업이다. 외부 모델을 호출하면 각 서비스의 로그인과 사용량이 적용된다. [기획서](PLAN.md)

## 시작하기

Python 3.11 이상과 사용할 공식 CLI의 로그인이 필요하다. Git은 프로젝트별 자율 호출과 개발 위임에 필요하다. Windows는 WSL 없이 동작한다. 외부 Python 패키지는 사용하지 않는다.

설치 없이 실행하려면 **검토할 프로젝트의 디렉터리**에서 아래와 같이 실행기 경로를 지정한다. 첫 명령은 로컬 정책만 읽는다. 두 번째 명령부터 실제 모델을 호출한다.

```powershell
$council = 'C:\path\to\agent-council\plugins\agent-council\scripts\main.ps1'
& $council policy show
'이 함수의 경계 조건을 검토해 줘.' | & $council review --agent both --file src/sample.py --trigger explicit
```

```bash
council=/path/to/agent-council/plugins/agent-council/scripts/main.py
python3 "$council" policy show
printf '%s\n' '낙관적 잠금의 단점을 검토해 줘.' | python3 "$council" independent --trigger explicit
```

사용자 프로젝트 파일은 직접 지정한다. 파일 없이 코드를 검토할 때는 필요한 코드나 diff만 질문과 함께 표준 입력에 넣는다. UTF-8 입력은 최대 1 MiB, 선택 파일은 호출별 합계 256 KiB까지다. 키, 토큰, 개인정보와 무관한 파일을 제외한다. 전송 전 비밀 정보가 자동으로 제거되지는 않는다.

## 플러그인 패키지

`python3 tools/package.py`를 실행하면 `dist/agent-council-0.1.0-rc.1.zip`이 생성된다. Windows에서는 PATH의 Python 3.11 이상을 사용하거나 `scripts/runtime.ps1`으로 탐색한다. 압축을 풀면 로컬 마켓플레이스 색인과 `plugins/agent-council`이 있다. 숨김 디렉터리 `.agents`를 유지한다.

설치가 필요한 환경에서만 다음을 실행한다. 마켓플레이스 경로는 압축을 푼 최상위 디렉터리다. 이 명령은 해당 사용자의 Codex 설정과 캐시를 변경한다. [공식 로컬 패키징 안내](https://developers.openai.com/plugins/build/plugins)

```text
codex plugin marketplace add /absolute/path/to/unpacked
codex plugin add agent-council@agent-council-local
codex plugin list --marketplace agent-council-local --json
```

설치 후 새 세션에서 스킬 목록을 확인한다. 시험한 Codex CLI는 `agent-council:claude-code`, `agent-council:antigravity`, `agent-council:council`로 표시했다. 자연어 예시는 “클로드에게 이 변경을 검토시켜 줘”, “두 모델에게 독립적으로 물어보고 한 번씩 반박시켜 줘”다. 스킬을 선택하는 것만으로 외부 전송이 허용되지는 않는다.

## 명령어

아래 표는 실행기 뒤에 붙이는 인자다. 요청 본문은 표준 입력으로 전달한다. 결과는 JSON으로 출력한다.

| 인자 예시 | 동작 |
|---|---|
| `policy show` | 현재 프로젝트 루트, 허용 대상과 제한, 차단 사유 |
| `ask --agent claude --trigger explicit --model opus` | 새 질문. `--title`로 검색할 이름 지정 가능 |
| `models --agent antigravity --trigger explicit` | 로컬 Antigravity가 보고한 모델 목록. Claude 전체 목록은 미지원 |
| `sessions --query 결제`, `history --session-id UUID` | 프로젝트의 연결 기록과 실행 메타데이터. 원문 복제 없음 |
| `resume UUID --agent claude --trigger explicit` | 지정한 세션만 재개. 사용자 지정 미등록 ID는 현재 프로젝트에서 시도 |
| `continue --agent antigravity --trigger explicit` | 이 프로젝트에서 마지막으로 성공한 해당 참여자의 세션 |
| `continue --native --agent claude --trigger explicit` | CLI가 고른 최근 세션. Antigravity는 프로젝트 필터를 보장할 수 없음 |
| `independent --trigger explicit` | 같은 자료를 두 에이전트에 병렬 전송. 새 협업 ID와 개별 세션 ID 발급 |
| `review --agent both --trigger explicit --file src/a.py` | 지정한 파일만 본문에 포함. 여러 파일은 `--file` 반복 |
| `continue --agent both --council-id ID --trigger explicit` | 같은 주제의 두 세션 재개 |
| `debate --council-id ID --round-number 1 --trigger explicit` | 참여자별 질문을 받아 한 라운드 실행 |
| `delegate --agent claude --file src/a.py --trigger explicit` | 지정 파일의 수정 제안을 검증해 별도 Git 작업 트리에 기록 |
| `status JOB_ID`, `cancel JOB_ID`, `result JOB_ID` | 같은 프로젝트에서 작업 상태 확인, 취소 요청, 결과 조회 |

- 출력의 `success`, `status`, `warnings`, `error`를 함께 확인한다. 두 모델 중 하나만 성공하면 `partial`과 함께 양쪽 결과를 보존한다. `--timeout`은 참여자당 초 단위로 기본 180초다. 자동으로 재시도하지 않는다.
- 모델 하나만 호출할 때는 `--model`, 둘을 호출할 때는 `--claude-model`과 `--antigravity-model`을 쓴다. 모델을 지정하지 않으면 CLI의 기본 설정을 유지한다. CLI가 선택한 모델명을 확인할 수 없으면 `null`이다.
- `--stream`은 진행 상황과 가능한 답변 조각을 줄 단위 JSON으로 출력한다. 도구 사용·권한·세션 검증이 끝난 마지막 `result` 이벤트를 최종 판정으로 사용한다.
- `--background`는 명시적 요청에만 사용할 수 있으며 `--stream`과 함께 쓸 수 없다. 작업 ID는 즉시 반환된다. 취소 요청 후 종료 상태를 다시 확인한다. 이미 발생한 서비스 사용량이나 파일 변경은 되돌리지 않는다.

### 토론과 개발 위임

토론 시 표준 입력은 `{"claude":"상대의 근거 A를 반박하거나 수용해 줘","antigravity":"상대의 근거 B를 검증해 줘"}` 형식이다. Codex가 반대쪽에 필요한 근거만 전달하고 합의점·이견·검증 결과를 종합한다. 사용자 지정 횟수가 없으면 명시적 토론은 한 라운드에서 멈춘다. 반복은 호출자가 제어한다.

두 모델에 개발을 맡기려면 `delegate --agent both --trigger explicit`에 다음 형식의 JSON을 전달한다.

```json
{"claude":{"prompt":"add 함수의 덧셈 오류를 수정한다.","files":["add.py"]},"antigravity":{"prompt":"add.py에서 add를 가져와 2+3을 검증한다.","files":["test_add.py"]}}
```

각 모델은 수정할 파일의 전체 텍스트를 제안한다. 기존 대상은 HEAD와 일치해야 한다. 새 파일은 허용하지만 삭제, 링크, 경로 이탈, 대상 중복을 거부한다. 변경은 `proposal.worktree` 경로에 남는다. 모델에는 셸·직접 쓰기 권한을 부여하지 않는다. 원본에 자동 병합하거나 커밋하지 않는다.

Codex가 `git -C PATH status --short`, `git -C PATH diff`와 새 파일 내용을 살펴보고 테스트한다. 사용자가 요청한 범위만 원본에 반영한다. 통합 후 보존할 변경이 없는 작업 트리는 `git worktree remove PATH`로 정리할 수 있다. 미커밋 변경이 있으면 Git이 삭제를 거부하므로 내용을 먼저 확인한다.

### 프로젝트별 자율 호출

설정은 사용자 홈의 `~/.agent-council/policy.toml`에만 둔다. 저장소를 복제해도 권한은 넘어가지 않는다. 다음 예시는 Git 프로젝트 하나에 두 모델의 자율 검토와 한 라운드의 반박을 허용한다. 실제 환경의 절대 경로를 사용한다.

```toml
[[projects]]
root = "/home/example/project"
autonomous = true
agents = ["claude", "antigravity"]
modes = ["consult", "review"]
max_calls_per_task = 4
max_debate_rounds = 1
```

등록하지 않았거나 정책을 해석할 수 없으면 명시적 요청만 처리한다. 해제는 해당 항목을 삭제하거나 `autonomous = false`로 설정한다. 설정 변경 후 `policy show`로 확인한다. 일반 요청에서 자율 협업이 유용한 경우 `--trigger auto --task-id ID`를 사용한다. 사용자 요청마다 하나의 ID를 공유하고 한 쌍의 호출을 동시에 예약한다. 자율 토론은 동일 요청의 성공한 두 세션만 순서대로 재사용한다. 재시도도 예산을 소비한다. 사용자의 이번 요청에서 금지한 호출은 Codex가 시도하지 않는다. 실행기는 입력받은 호출 사유 자체의 진위를 독립적으로 인증할 수 없다.

### 데이터와 한계

- `~/.agent-council/state.sqlite3`에는 프로젝트 경로, 사용자 지정 제목, 모델, 식별자, 실행 상태와 예산을 기록한다. 각 CLI가 보관하는 원래 대화에는 해당 서비스 설정이 적용된다. 프로젝트 범위를 확정할 수 없는 네이티브 세션 목록은 `unsupported`를 반환한다.
- 일반 호출은 사용자 홈 아래 프로젝트별 별도 디렉터리에서 실행한다. 외부 세션을 지정하거나 CLI 자체의 최근 세션을 고른 경우에는 프로젝트에서 실행한다. 다른 프로젝트 소속으로 이미 기록된 ID는 재개하지 않는다.
- Claude는 내장 도구와 MCP 목록이 비어 있는지 확인한다. Antigravity는 파일·명령·MCP·URL 차단 규칙을 전달한다. 도구 목록 자체는 남아 있어 완전한 격리를 보장하지 않는다. 두 CLI 모두 OS 수준의 보안 경계로 사용하지 않는다.
- `jobs/JOB_ID`는 백그라운드 결과 본문과 상태를 보관한다. 종료 24시간 후 다음 작업 조회·제출 시 만료 파일을 정리한다. 입력은 파이프로 전달한다. Windows는 사용자 홈 ACL을 상속하고 Linux의 작업 디렉터리와 결과 파일은 각각 0700과 0600이다. Linux에서 별도 세션으로 이탈한 프로세스까지 종료한다고 보장하지 않는다.

## 배포 후보 검증

Windows와 WSL2 Ubuntu 24.04에서 오프라인 시험 80개를 각각 통과했다. Windows에서 두 CLI의 개별·병렬 질문, ID 재개, 답변 스트리밍, 별도 Git 작업 트리 두 곳으로 개발 제안을 받는 과정을 실증했다. 임시 Codex 홈에서 마켓플레이스 설치와 세 스킬 활성화를 확인했다. 실제 Desktop 자연어 선택과 네이티브 Ubuntu의 모델 호출은 미검증이다.

## Phase 0 진단 명령

프로젝트 루트에서 Python 3.11 이상을 사용한다. 외부 Python 패키지 설치는 필요 없다. PowerShell 실행기는 PATH의 Python과 사용자 홈의 Codex 번들 Python을 순서대로 확인한다. Linux는 해당 환경의 Python과 CLI를 사용한다.

| 작업 | Windows PowerShell | Ubuntu Bash |
|---|---|---|
| 버전·필수 옵션 확인 | `.\scripts\phase0.ps1` | `python3 scripts/phase0.py` |
| 오프라인 테스트 | `.\scripts\phase0.ps1 --test` | `python3 -m unittest discover -s tests` |
| Claude 실증 | `.\scripts\phase0.ps1 --live claude` | `python3 scripts/phase0.py --live claude` |
| Antigravity 실증 | `.\scripts\phase0.ps1 --live antigravity` | `python3 scripts/phase0.py --live antigravity` |
| 양쪽 순차 실증 | `.\scripts\phase0.ps1 --live both` | `python3 scripts/phase0.py --live both` |

기본 진단은 `--version`과 `--help`를 사용하며 모델에 질문하지 않는다. 오프라인 테스트는 실제 AI CLI를 사용하지 않는다.

**Phase 0 진단 도구는 `--live`를 지정할 때만 모델을 호출한다.** 기존 로그인을 사용하며 참여자마다 최대 3회 요청한다. 서비스 사용량이 발생하고 CLI 자체의 대화 기록에 시험용 대화가 남아 최근 세션이 바뀔 수 있다. 개인 프로젝트 경로에서 직접 시험하지 않고 매번 임시 폴더를 만든다. 프로브가 보내는 내용은 고정된 시험 지시와 무작위 시험값이다. CLI 자체의 전역 설정과 메모리는 별도다. 프로브는 원문, 경로, 실제 세션 ID, 인증 정보를 보고서에 기록하지 않는다.

### 결과 해석

- 기본 진단에서 `detected`는 실행 파일의 버전과 필요한 옵션을 찾았다는 뜻이다. 인증이나 모델 접근을 확인하려면 실증 결과를 본다.
- `not_found`는 PATH에서 지원 실행 파일을 찾지 못한 경우다. `unsupported`는 필수 옵션이 빠진 경우이며 해당 CLI에 질문을 보내지 않는다.
- `verified`는 아래 세 시험에 한정한다. `failed`의 `reason`과 마지막 `step`을 보고 원인을 확인한다. 예상하지 못한 stderr는 보수적으로 실증 실패로 분류한다.
- 기본 진단은 Codex와 두 외부 CLI가 모두 탐지되면 0을 반환한다. 실증은 선택한 CLI가 모두 통과하면 0, 누락이나 실패가 있으면 1을 반환한다. 한쪽 실패 시에도 다른 쪽의 결과는 남긴다.
- `authentication_required`이면 해당 환경에서 Claude는 `claude auth login`, Antigravity는 `agy`를 통한 대화형 로그인을 마친 뒤 해당 CLI만 다시 시험한다. 인증 정보는 프로브에 전달하지 않는다.

## Phase 0 검증 기록

Windows에서 Codex CLI 0.180.0, Claude Code 2.1.356, Antigravity 1.6.3, Python 3.12.14를 사용했다. WSL2 Ubuntu 24.04.4에서는 Python 3.12.3으로 오프라인 테스트를 실행했다. 해당 Ubuntu PATH에 세 CLI가 없어 Linux 실연동은 미검증이다.

| 시험 | Claude Code | Antigravity |
|---|---|---|
| `ask` | 표준 입력으로 전달한 무작위 값을 JSON의 `result`에서 회수했다. | 합성한 짧은 `-p` 인자를 JSON의 `response`에서 회수했다. |
| `resume_consult` | `--resume`으로 같은 ID와 이전 값을 확인했다. 도구와 MCP 서버 목록이 비어 있었다. | `--no-server --conversation`으로 같은 ID와 이전 값을 확인했다. `read_file` 거절 이벤트를 확인했다. |
| `review` | 별도 세션의 도구는 `Read` 하나였다. 파일의 무작위 값을 읽었고 쓰기 결과물은 없었다. | 파일의 무작위 값을 읽었다. `write_file` 거절 이벤트를 확인했고 쓰기 결과물은 없었다. |

첫 질문에만 대화 확인용 값을 넣고, 별도의 값을 `sample.txt`에만 쓴다. 재개할 때는 첫 값을 다시 알려 주지 않는다. 검토 단계는 기존 대화와 다른 세션을 사용한다. 모델이 차단을 주장해도 파일 내용 노출, 세션 ID 불일치, 예상 밖 도구, 폴더 내 변경이 감지되면 실패한다. 임시 폴더 검사는 호출 종료 직후의 상태만 확인한다.

### 권한 모드별 판정

| 모드 | 관측한 범위 | 남은 제한 |
|---|---|---|
| `consult` | Claude는 `--restricted --strict-mcp-config --tools ""`와 자동 거절 설정에서 도구 0개를 확인했다. Antigravity는 이번 시험 파일의 읽기를 거절했다. | Antigravity의 초기 목록에는 도구 60개가 표시됐다. 명령·MCP·URL 거절 규칙은 전달했지만 전부 실증하지 않았다. 도구가 완전히 차단됐다고 간주하지 않는다. |
| `review` | Claude는 `Read`만 노출했다. Antigravity는 시험 파일을 읽고 쓰기 요청을 거절했다. | 지정 파일 이외의 읽기 차단이나 완전한 격리는 입증하지 못했다. 일반 저장소에서 제한된 범위를 보장하기 전에는 해당 모드를 자동 허용하지 않는다. |
| `develop` | 이번 시험에서 허용하지 않았다. | 쓰기·테스트 위임, 승인 중계, 작업 트리 격리는 후속 실증 대상이다. |

### 다음 단계에 반영할 동작

1. Claude는 로그인 상태가 참이고 JSON의 `subtype`이 `success`여도 인증이 만료되면 `is_error: true`와 종료 코드 1을 반환했다. [Claude CLI 옵션](https://code.claude.com/docs/en/cli-reference)
2. Antigravity의 도움말은 stderr로 출력될 수 있다. `--disable-slash-commands`와 함께 쓰면 `--mode plan`이 무시된다는 경고를 확인했다. 이 조합을 피하고 호출 단위로 [권한 규칙](https://antigravity.google/docs/cli/permissions/)을 적용했다.
3. Antigravity의 [스트리밍 표준 입력](https://antigravity.google/docs/cli/headless/)은 `--input-format stream-json --output-format stream-json`으로 사용한다. 값 없는 `-p`는 인자 오류다. 도구 거절이 있어도 stderr가 비어 있고 종료 코드 0과 최종 `SUCCESS`가 올 수 있다. `step_update.tool_info.error`도 확인한다. 이번 실증에서는 의도한 거절을 성공 조건으로 삼았다. 일반 작업의 필수 도구 거절은 미완료로 처리해야 한다.
4. [축약 표본](tests/fixtures/phase0.json)은 실제 관측한 응답의 판정 필드만 남기고 식별자, 본문, 경로와 수치를 대체했다. [회귀 테스트](tests/test_phase0.py)는 이 표본과 모의 실행을 사용한다. 전체 자식 프로세스 종료, 사용자 세션 검색, 개발 위임은 이 시험의 범위에 포함되지 않는다.
