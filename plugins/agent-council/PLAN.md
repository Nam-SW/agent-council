# Agent Council 설계 기록

설계안 v0.5를 바탕으로 구현한 Agent Council의 주요 결정과 검증 이력을 기록한다. 실행 예시와 진단 방법은 [사용 가이드](README.md)에 정리했다.

## 설계 목표

Codex에서 Claude Code와 Antigravity CLI를 호출하여 설계 검토, 코드 리뷰, 상호 반박, 개발 위임을 수행한다. 사용자는 Codex에 요청하고, Codex가 전달할 맥락을 선정하고 응답의 근거를 검증한 후 최종 판단을 내린다.

- 기본적으로 사용자가 지정한 에이전트만 호출한다. 프로젝트별 자율 호출은 별도 등록을 통해 허용한다.
- 플러그인 설치나 스킬 선택만으로 외부 모델에 자료를 전송하지 않는다.
- 두 에이전트가 독립적으로 검토하도록 입력을 분리하고, 한쪽이 실패해도 다른 쪽의 응답과 실패 원인을 보존한다.
- 각 CLI의 기존 로그인과 세션을 활용하고, 프로젝트를 넘어서 정책과 세션을 자동으로 공유하지 않는다.

## 호출 정책

[Codex 스킬 문서](https://learn.chatgpt.com/docs/build-skills)의 `allow_implicit_invocation: false`는 암시적 스킬 선택을 비활성화한다. 자연어 협업 요청과 프로젝트별 자율 검토를 지원하기 위해 암시적 선택은 허용하고, 실제 외부 호출은 스킬 지침과 공통 실행기에서 검사한다.

Codex는 현재 사용자 요청의 대상과 범위, 제외 조건을 판단한다. 실행기는 호출 사유, 에이전트, 프로젝트, 권한, 호출 예산, 세션을 검사한다. 문서 속 예시나 다른 모델의 응답은 호출 지시로 취급하지 않는다.

| 요청 | 예상 처리 |
|---|---|
| 일반적인 설계 검토 | 미등록 프로젝트에서는 Codex만 검토 |
| Claude에게 질문 | Claude만 호출 |
| Antigravity에도 독립적으로 질문 | 원래 질문을 새 세션에 전달하며 Claude 답변 제외 |
| 두 의견에 대한 상호 반박 | 연결된 두 세션에 쟁점을 전달하고 요청한 라운드만 실행 |
| 이번에는 Codex 혼자 검토 | 자율 호출이 등록되어 있어도 이번 요청에서는 호출 생략 |
| 어제 논의한 결제 설계 이어가기 | 현재 프로젝트의 협업 기록을 검색하고, 대상이 모호하면 후보 확인 |

### 프로젝트 식별 및 예산

자율 호출 정책은 사용자 홈의 `~/.agent-council/policy.toml`에 저장한다. 저장소 내부의 설정이나 Codex의 프로젝트 신뢰 여부만으로 자율 호출 권한을 얻을 수 없도록 분리했다. 실제 Git 작업 트리의 루트 절대 경로를 사용하고, 경로의 정규화와 동일 파일 여부를 확인한다. 하위 폴더는 같은 루트에 속하며 중첩 저장소와 별도 worktree는 다른 루트다.

`autonomous = true`인 등록 항목에서만 자율 호출을 허용한다. 에이전트와 모드는 명시적으로 지정하며, 모드는 `consult`와 `review`로 제한한다. 정책 파일이 없거나 잘못된 경우, Git 루트를 확인할 수 없는 경우에는 명시적 호출만 허용한다. 전역 허용이나 경로 와일드카드는 두지 않는다.

사용자 요청마다 같은 `task_id`를 사용하는 것이 호출 예산의 전제다. 병렬 호출 전에 SQLite 트랜잭션으로 횟수를 예약하고, 두 참여자가 필요한 반박 라운드는 2회분을 함께 예약한다. 재시도도 예산에 포함한다. 개별 호출 전에 정책을 다시 확인한다. 명시적 호출에는 자율 호출 예산이 적용되지 않지만 실행 권한과 시간 제한은 적용된다.

사용자가 자율 협업을 허용한 뒤 프로젝트의 `AGENTS.md`에 스킬 발견을 위한 안내를 추가할 수 있다. 이는 선택 사항이며 실제 등록은 사용자 홈의 정책 파일에서 관리한다. 설치 과정에서 프로젝트 파일을 자동으로 수정하지 않는다. [Codex 프로젝트 설정](https://learn.chatgpt.com/docs/config-file/config-basic), [AGENTS.md 탐색 규칙](https://learn.chatgpt.com/docs/agent-configuration/agents-md).

실행기는 Codex가 전달한 호출 사유를 사용자 발화와 독립적으로 대조할 수 없다. 이 검사는 플러그인 실행 경로에 적용되며, 직접 실행한 외부 CLI와 네트워크 전송을 통제하는 호스트 수준의 보안 경계는 별도로 필요하다.

## 구성

하나의 로컬 플러그인에 세 스킬과 Python 공통 실행기를 둔다. Python 3.11 이상의 표준 라이브러리를 사용하고 각 OS에서 네이티브 CLI를 호출한다. 별도 상주 서버가 필요 없으며 Windows에서는 WSL 없이 동작한다.

| 구성 | 역할 |
|---|---|
| `plugin.json` | 플러그인 이름, 버전, 라이선스와 설명 |
| `skills/claude-code`, `skills/antigravity` | 개별 에이전트 호출 및 세션 재개 지침 |
| `skills/council` | 참여자 선정, 독립 검토, 반박 라운드와 최종 검증 지침 |
| `scripts/main.py`, `policy.py` | 명령 처리, 입력과 정책 검사, 호출 예산 관리 |
| `scripts/agents.py`, `process.py` | CLI 탐색 및 인자 구성, 출력 파싱, 시간 제한과 취소 |
| `scripts/session.py`, `jobs.py` | 세션 연결, 잠금, 백그라운드 실행과 결과 보관 |
| `scripts/group_chat.py`, `chat_rules.py` | 단톡방의 공개 발언 저장, 차례 배정, 패스와 지명 검사 |
| `scripts/files.py` | 선택 파일 스냅샷, 개발 제안과 대상 Git 작업 트리 검증 |
| `scripts/mcp.py`, `mcp_transport.py` | 허용된 작업과 인자 검사, 임시 Codex 앱 서버를 통한 MCP 호출 |
| `scripts/main.ps1`, `runtime.ps1` | Windows에서 Python 탐색 및 실행 |
| `scripts/phase0.py`, `tests/` | CLI 진단과 오프라인 회귀 테스트 |
| `tools/package.py` | 로컬 플러그인 배포 ZIP 생성 |

CLI는 PATH에서 탐색하며 Windows에서는 네이티브 실행 파일을 우선한다. `.cmd`·`.bat` 래퍼는 인자 처리 검증이 필요하다. 프로젝트 및 사용자 홈 경로는 현재 OS에서 해석하며, 절대 경로와 네이티브 세션 ID, 로컬 상태는 다른 OS로 자동 이식하지 않는다.

프롬프트는 공통 실행기의 UTF-8 표준 입력으로 받고, 외부 프로세스는 인자 배열로 실행한다. stdout과 stderr를 구분하고 일반 JSON과 스트리밍 이벤트에 맞춰 파싱한다. 확인하지 못한 출력 형식이나 기능을 성공으로 처리하지 않는다.

관련 규격은 [Codex 플러그인 패키징](https://developers.openai.com/plugins/build/plugins), [Codex CLI](https://learn.chatgpt.com/docs/codex/cli), [Claude Code 설치](https://code.claude.com/docs/en/setup), [Antigravity CLI 설치](https://antigravity.google/docs/getting-started/?tab=cli), [Python subprocess](https://docs.python.org/3.11/library/subprocess.html)를 참고한다.

### CLI 차이

| 기능 | Claude Code | Antigravity |
|---|---|---|
| 비대화형 호출 | `-p`, `--output-format json` | `-p`, `--output-format json` |
| 세션 재개 | `--resume SESSION_ID` | `--conversation SESSION_ID` |
| 네이티브 최근 세션 | `--continue` | `--continue` |
| 모델 및 추론 강도 | `--model`, `--effort` | `--model`, `--effort` |
| 모델 목록 | 설치 버전에서 전체 목록 명령 미확인 | `agy models` |
| 세션 목록 | `claude agents --json --all`은 백그라운드 세션에 한정 | `agy conversations list` |
| 스트리밍 | `--output-format stream-json` | `--input-format stream-json --output-format stream-json` |

위 표는 기능 대응 관계이며 호출 시 버전별 필수 인자와 권한 검사가 추가된다. [Claude CLI](https://code.claude.com/docs/en/cli-reference), [Claude 비대화형 실행](https://code.claude.com/docs/en/headless), [Antigravity CLI](https://antigravity.google/docs/cli/reference/), [Antigravity 대화 관리](https://antigravity.google/docs/cli/conversations/)를 참고했다.

## 협업 및 세션

독립 검토는 같은 질문과 같은 코드 자료를 별도 새 세션에 전달한다. 다른 참여자의 초기 의견은 포함하지 않는다. 반박은 의견이 갈리는 쟁점을 상대 세션에 전달하는 방식으로 진행한다. 사용자 지정 횟수가 없으면 명시적 토론은 한 라운드로 끝낸다. 독립 검토와 반박 한 라운드를 합치면 총 4회의 호출이다. 실질적으로 새로운 근거가 없거나 참여자가 실패하면 추가 라운드를 생략한다. Codex는 양쪽 응답과 검증 결과를 종합한다.

원래 대화는 각 CLI가 관리한다. 실행기는 `~/.agent-council/state.sqlite3`에 프로젝트와 협업 제목, 참여자, 세션 ID, 모델, 실행 상태와 예산 등 메타데이터를 저장한다. 일반 호출의 프롬프트와 응답 전문은 별도로 복제하지 않는다.

0.1.0-rc.2의 [단톡방](README.md#단톡방)은 예외다. 공개 대화는 같은 DB의 `group_chats`에 프로젝트별로 저장한다. Codex가 진행과 발언을 맡고, 외부 참여자는 매번 독립된 세션에서 이 방의 공개 기록만 받는다. 모델이 제안한 지명은 실행기가 검사하며, 발언 한 번에 외부 호출은 최대 한 번이다. 방마다 파일 잠금을 잡고 최신 상태 번호를 검사해 중복 진행을 막는다.

| 식별자 | 용도 |
|---|---|
| `council_id` | 여러 요청에서 이어가는 협업 주제와 참여자 연결 |
| `task_id` | 사용자 요청 한 건의 호출 예산 및 실행 이력 |
| `session_id` | 참여자별 네이티브 대화 ID |
| `run_id` | 개별 CLI 실행 및 재시도 구분 |

일반 `continue`는 현재 프로젝트에 기록된 세션을 찾는다. 연결 기록이 없으면 새 대화나 네이티브 최근 세션을 자동 선택하지 않는다. 협업 ID가 지정된 경우 해당 주제의 연결을 우선한다. 사용자가 지정한 미등록 네이티브 ID는 현재 프로젝트에서 시도할 수 있으며, 다른 프로젝트에 연결되어 있다는 기록이 있으면 거부한다. 네이티브 최근 세션은 명시적 요청에 한정한다.

동시에 같은 세션을 재개하지 않도록 프로세스 간 잠금을 사용하고 충돌은 `session_busy`로 반환한다. 프로젝트가 불명확한 네이티브 목록은 제공하지 않는다. 외부 CLI에서 직접 열린 세션의 충돌까지 완전히 감지할 수는 없다. 비공개 세션 저장소를 직접 수정하지 않으며, 전체 기록 접근에 필요할 경우 [Claude Agent SDK의 세션 기능](https://platform.claude.com/docs/en/agent-sdk/sessions)을 후속 검토 대상으로 둔다.

## 권한과 개발 위임

초기 기획에는 지정 파일 읽기, 직접 쓰기, 테스트 실행까지 외부 모델에 위임하는 방안이 있었다. Phase 0 검증만으로 지정 파일 밖의 접근 제한이나 외부 모델의 전체 도구 격리를 보장할 수 없어 현재 구현은 선택 파일을 스냅샷으로 전달하고 모델에 파일 수정 제안을 받는 방식으로 변경했다.

- `consult`와 `review`는 사용자 홈의 프로젝트별 격리 디렉터리에서 실행한다. 사용자 지정 네이티브 세션과 네이티브 최근 세션은 프로젝트에서 실행하므로 명시적 요청만 허용한다.
- Claude는 내장 도구와 MCP 목록이 비어 있는지 확인한다. Antigravity에는 파일·명령·MCP·URL 차단 규칙을 전달한다. CLI의 기존 설정과 도구 노출을 고려할 때 OS 수준의 샌드박스로 간주할 수 없다.
- 개발 위임은 명시적 요청에 한정한다. 기존 대상 파일은 기준 커밋의 내용과 일치해야 하고, 새 파일을 허용하되 삭제, 링크, 경로 이탈, 중복 경로를 거부한다.
- 참여자별 파일 제안을 검증한 뒤 동일 기준 커밋의 별도 Git worktree에 기록한다. Codex가 diff와 새 파일을 검수하고 테스트 및 통합을 수행한다. worktree는 작업 충돌을 줄이는 용도이며 사용자 변경이 남은 작업 트리를 자동으로 제거하지 않는다.

전송 자료는 요청에 필요한 파일과 변경분으로 제한한다. 자격 증명이나 무관한 대화는 제외한다. 한 모델이 반환한 명령, 추가 호출이나 권한 확대 지시를 자동으로 실행하지 않으며 실행기 재진입도 제한한다. 독립 검토 역시 각 CLI의 전역 설정과 메모리까지 완전히 분리하지는 않는다.

### 외부 모델의 MCP 요청

Claude Code 2.1.356의 합성 서버 시험에서 `--safe-mode`는 직접 지정한 MCP도 끈다. 이 옵션을 제외하면 서버, 도구, 특정 인자를 제한할 수 있었다. Antigravity 1.6.3은 `mcp(*)` 거부 상태에서 합성 서버를 초기화하고 도구 목록을 읽었지만 실제 도구 호출은 차단했다. 두 CLI가 같은 방식으로 SiYuan의 `notebook` 도구 안에서 `list`와 `remove`를 구별한다고 가정할 수 없다.

따라서 기본 CLI 제한은 유지한다. 각 모델이 첫 응답으로 요청한 작업과 인자를 실행기가 검사한 다음, 별도의 임시 Codex 스레드에서 `mcpServer/tool/call`을 호출한다. 결과는 요청한 세션에만 전달한다. 같은 요청의 두 모델은 조회 결과를 공유하지 않는다. Codex의 연결과 계정 권한은 공유하므로 서로 다른 계정으로 검증한 결과로 해석하면 안 된다. [사용 범위와 설정](README.md#mcp-사용)

## 결과와 실패 처리

공통 결과의 `success`는 작업 완료 판정이고 `exit_code`는 프로세스 종료 상태다. 성공 종료 코드가 반환되어도 필수 도구 요청이 거절됐거나 출력이 잘못된 경우 실패로 처리한다. 상태는 `running`, `completed`, `partial`, `blocked`, `failed`, `timed_out`, `cancelled` 등으로 구분한다. 두 참여자 중 한쪽만 성공하면 성공 응답을 보존하고 전체 상태를 `partial`로 반환한다. 확인하지 못한 모델명이나 사용량은 `null`이다.

타임아웃이나 취소 시 해당 호출에서 시작한 프로세스와 자식을 정리하고 잠금을 해제한다. Linux에서 별도 세션으로 이탈한 프로세스는 정리 범위 밖일 수 있다. 기존 공유 프로세스는 유지하며 이미 발생한 모델 사용량이나 파일 변경은 따로 확인해야 한다. 자동 재시도는 하지 않는다.

백그라운드 결과는 `jobs/JOB_ID`에 저장되며 종료 24시간 후 다음 작업 조회나 제출 시 만료 파일이 정리된다. 스트리밍에서는 도구 사용과 세션 검사가 끝난 마지막 `result`를 최종 판정으로 사용한다.

## 구현 및 검증 이력

| 단계 | 구현 기록 |
|---|---|
| 0 | CLI 버전·권한 탐색, 실제 질문과 ID 재개, 응답 표본 수집 |
| 1 | 공통 실행기, 명시·자동 호출 검사, 세션 재개와 모델 지정 |
| 2 | 세 스킬, 동시 검토와 부분 실패 처리, 프로젝트별 TOML 및 호출 예약 |
| 3 | 프로젝트별 세션 검색, 협업 재개, 실행 기록과 프로세스 간 잠금 |
| 4 | 반박 라운드, 파일 제안 검증과 별도 Git 작업 트리 |
| 5 | 스트리밍, 백그라운드 실행·취소·결과 만료, 양쪽 OS 테스트와 로컬 ZIP |

### Phase 0 초기 실증

Windows에서 Codex CLI 0.180.0, Claude Code 2.1.356, Antigravity 1.6.3, Codex 번들 Python 3.12.14를 사용했다. WSL2 Ubuntu 24.04.4에서는 ext4 시험 저장소와 Python 3.12.3을 사용했다.

| 시험 | Windows | Ubuntu 24.04.4 (WSL2) |
|---|---|---|
| 프로젝트 정책 14개 경우 | 통과 | 통과 |
| 다른 OS 절대 경로 차단 | 통과 | 통과 |
| 한글·공백·특수문자 경로, 132,000바이트 UTF-8 입력, 출력 분리 | 모의 CLI 통과 | 모의 CLI 통과 |
| 한글 SQLite 경로 저장·조회 | 통과 | 통과 |
| 단일 프로세스 타임아웃 | 통과 | 통과 |
| 대소문자만 다른 루트 구분, 심볼릭 링크의 루트 인식 | 미시험 | 통과 |
| Phase 0 오프라인 회귀 테스트 | 17개 통과 | 17개 통과 |
| 실제 질문·ID 재개·시험 파일 접근 제한 | 6개 시나리오 통과 | CLI 미탐지로 미시험 |

정책 시험에서는 미등록 루트, 명시 요청, 등록 루트와 하위 폴더, 다른 저장소와 중첩 저장소, 별도 worktree, Git 외부, 이번 요청 금지, 개발 제한, 예산 소진, 미허용 에이전트, 잘못된 TOML과 중복 등록을 검사했다. 호출 사유는 시험 입력으로 직접 주었다.

Claude는 인증 만료 감지 및 재로그인 후 새 질문과 재개에 성공했다. 자문에서는 도구와 MCP 목록이 비어 있었으며 당시 읽기 검토 시험에서는 Read 하나만 확인했다. Antigravity는 `--no-server`로 질문과 재개에 성공했고, 자문 읽기와 검토 쓰기의 거절 이벤트를 확인했다. Antigravity의 종료 코드 0 및 최종 성공 상태만으로 도구 사용 여부를 판정할 수 없어 스트리밍 이벤트의 오류 필드도 검사하도록 구현했다.

이 초기 실증에서는 플러그인 설치, 전체 도구 격리, 모든 자식 프로세스 종료를 시험하지 않았다. [축약 응답 표본](tests/fixtures/phase0.json)은 실제 관측한 판정 필드를 기반으로 식별자, 본문, 경로와 수치를 대체했으며 [회귀 테스트](tests/test_phase0.py)에 사용한다.

### 배포 후보 검증 및 남은 범위

이후 Windows와 WSL2 Ubuntu에서 전체 오프라인 시험을 각각 80개 통과했다. Windows에서는 양쪽 CLI의 개별·병렬 호출, ID 재개, 스트리밍, 두 Git 작업 트리에 대한 개발 제안을 실증했다. 임시 Codex 홈을 사용한 플러그인 설치와 세 스킬 활성화도 확인했다.

이후 별도 Linux 서버에서 설치와 인사 응답을 확인했다. 이 확인은 세션 재개나 개발 위임까지 포함하지 않는다. Codex Desktop의 자연어 스킬 선택과 프로젝트별 자동 호출은 별도 검증이 필요하다.

실행기는 Claude 전체 모델 목록과 프로젝트별 네이티브 대화 전체를 제공하지 않는다. 외부 모델에 직접 쓰기 권한을 주거나 실행 중 승인을 중계하는 기능도 없다.

### 단톡방 검증과 후속 아이디어

0.1.0-rc.2에서는 Windows에서 Claude와 Gemini가 앞선 발언을 읽고 다음 사람을 지명하는지 확인했다. 별도 시험에서는 세 참여자가 차례로 패스하자 방이 종료됐다. 오프라인 시험 142개 중 WSL Ubuntu에서 142개, Windows에서 POSIX 파일 권한 검사를 제외한 141개가 통과했다.

현재는 [단톡방 기록 조회](README.md#대화-기록-읽기)로 게시된 발언을 확인한다. 다음 항목은 아직 구현하지 않았으며 배포 일정도 정하지 않았다.

| 하고 싶은 일 | 검토할 방식 |
| --- | --- |
| 편집기에서 대화 읽기 | 사용자가 선택한 방의 발언을 Markdown으로 저장하고 새 발언이 올라오면 갱신한다. |
| 터미널에서 실시간으로 관전하기 | 읽기 전용 관전 명령으로 새 발언과 패스만 이어서 표시한다. 관전 자체는 모델을 호출하거나 차례를 바꾸지 않는다. |
| 끝난 대화를 브라우저에서 읽기 | 메시지 내용을 안전하게 이스케이프한 단일 HTML 파일로 내보낸다. |
| 결론을 SiYuan에 보관하기 | 사용자가 저장할 내용과 대상 문서를 확인한 뒤에만 전송한다. |

저장한 파일과 외부 문서는 로컬 대화 기록과 별개의 사본이다. 내보내기를 도입할 때는 저장 위치와 삭제 범위를 함께 안내한다.

### 재현 방법

플러그인 디렉터리에서 실행한다.

| 확인 | Windows PowerShell | Ubuntu Bash |
|---|---|---|
| 버전·지원 옵션 | `.\scripts\phase0.ps1` | `python3 scripts/phase0.py` |
| 오프라인 테스트 | `.\scripts\phase0.ps1 --test` | `python3 -m unittest discover -s tests` |
| 실제 양쪽 CLI 호출 | `.\scripts\phase0.ps1 --live both` | `python3 scripts/phase0.py --live both` |

기본 진단과 오프라인 테스트는 모델에 질문하지 않는다. `--live`는 기존 로그인을 사용하므로 서비스 사용량이 발생하고 시험 세션이 남을 수 있다. [진단 결과 해석](README.md#설치-확인과-테스트)을 참고한다.

### 후속 비교 대상

초기 기획의 비교 대상으로 [codex-plugin-cc](https://github.com/openai/codex-plugin-cc), [cc-plugin-codex](https://github.com/lzhgus/cc-plugin-codex), [claude-code-for-codex](https://github.com/khankaholic/claude-code-for-codex), [antigravity-mcp-bridge](https://github.com/Daniiislo/antigravity-mcp-bridge), [pal-mcp-server](https://github.com/serpro69/pal-mcp-server)를 기록해 둔다. 기본 설치 의존성에는 포함하지 않았다.
