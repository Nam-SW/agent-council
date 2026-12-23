# Agent Council

[![Agent Council CI](https://github.com/Nam-SW/agent-council/actions/workflows/ci.yml/badge.svg)](https://github.com/Nam-SW/agent-council/actions/workflows/ci.yml)

Codex에서 Claude Code와 Antigravity CLI를 호출해 독립 검토, 대화 재개, 토론, 개발 위임을 수행하는 플러그인이다. 기본값은 명시적 협업이다. 프로젝트별 자율 호출은 사용자 홈에서 별도로 허용한다.

- [사용법과 권한 범위](plugins/agent-council/README.md)
- [기획서와 검증 기록](plugins/agent-council/PLAN.md)
- [GitHub Actions](https://github.com/Nam-SW/agent-council/actions)

## Linux 서버에서 확인하기

Python 3.11 이상과 Git이 필요하다. 서버 자체에서 이 비공개 저장소에 접근할 수 있어야 한다. Windows나 WSL의 로그인은 서버로 자동 이전되지 않는다.

### 1. 코드와 테스트

GitHub CLI를 사용한다면 서버에서 `gh auth status`로 로그인 상태를 확인한다. 인증이 필요하면 `gh auth login --hostname github.com --git-protocol https`를 실행한다. HTTPS Git과 인증을 연결한 뒤 다음을 실행한다.

```bash
gh auth setup-git --hostname github.com
gh repo clone Nam-SW/agent-council
cd agent-council/plugins/agent-council
python3 --version
python3 -B -m unittest discover -s tests
python3 scripts/main.py policy show
```

SSH 인증이 설정된 서버에서는 첫 두 명령을 `git clone git@github.com:Nam-SW/agent-council.git`으로 대체할 수 있다. 오프라인 테스트는 AI 계정이나 API 키가 없어도 실행된다. `policy show`에서 미등록 저장소의 `autonomous`는 `false`다.

### 2. Codex에 설치

앞 단계에서 이동한 `plugins/agent-council` 디렉터리 기준이다. Codex CLI와 사용할 외부 CLI를 서버에 설치한다.

```bash
python3 scripts/phase0.py
codex plugin marketplace add "$(git rev-parse --show-toplevel)"
codex plugin add agent-council@agent-council-local
codex plugin list --marketplace agent-council-local --json
```

`phase0.py`는 Codex, Claude Code, Antigravity CLI 중 하나라도 누락되면 해당 항목을 표시하고 종료 코드 1을 반환한다. GitHub에서 직접 설치하려면 위의 마켓플레이스 추가 명령 대신 `codex plugin marketplace add Nam-SW/agent-council`을 사용할 수 있다. 두 등록 방법 중 하나만 사용한다.

### 3. 선택 사항인 실제 연동 시험

각 서비스에서 서버용 로그인을 마친 뒤 실행한다. 아래 명령은 실제 모델을 호출하므로 사용량이 발생하고 각 CLI에 시험 대화가 남을 수 있다. 한쪽만 확인하려면 `both` 대신 `claude` 또는 `antigravity`를 지정한다.

```bash
python3 scripts/phase0.py --live both
```

프로젝트에서 사용할 때는 새 Codex 세션에서 `agent-council:claude-code`, `agent-council:antigravity`, `agent-council:council` 세 스킬이 표시되는지 확인한다.

## Windows에서 확인하기

PowerShell에서 저장소 루트를 기준으로 실행한다. WSL은 필요하지 않다.

```powershell
Set-Location .\plugins\agent-council
.\scripts\phase0.ps1 --test
.\scripts\main.ps1 policy show
```

## CI와 패키지

`main` 푸시, `main` 대상 PR, 수동 실행 시 Ubuntu 24.04/Python 3.12와 Windows Server 2025/Python 3.11에서 오프라인 테스트, ZIP 생성, 마켓플레이스 경로 검증을 수행한다. AI 인증 정보를 CI에 넣지 않는다. 푸시 및 수동 실행 시 Linux 작업의 `agent-council-package` 아티팩트에 설치용 ZIP을 14일간 보관한다. 설치 전에는 두 작업의 성공을 모두 확인한다.

소스에서 직접 빌드하려면 `plugins/agent-council`에서 `python3 tools/package.py`를 실행한다. 생성된 `dist/`는 Git에서 제외된다.
