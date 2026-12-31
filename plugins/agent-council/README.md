# Agent Council 사용 가이드

Codex에서 쓸 때는 새 대화에서 `$agent-council:council`을 선택하고 검토할 파일과 질문을 함께 적으세요. 터미널에서 같은 요청을 보내거나 지난 대화를 찾을 때는 아래 실행기를 씁니다.

[로컬 설치](#로컬-설치) · [파일 검토](#파일-검토) · [단톡방](#단톡방) · [대화 이어가기](#대화-이어가기) · [수정 맡기기](#수정-맡기기) · [자동 호출](#프로젝트별-자동-호출) · [진단](#설치-확인과-테스트)

## 로컬 설치

GitHub에서 [바로 설치](https://github.com/Nam-SW/agent-council#설치)했다면 이 단계는 건너뜁니다. 저장소를 복제했거나 배포 ZIP을 풀었다면 `.agents`와 `plugins`가 함께 있는 최상위 폴더에서 실행하세요. 숨김 폴더인 `.agents`도 필요합니다.

```sh
codex plugin marketplace add .
codex plugin add agent-council@agent-council-local
codex plugin list --marketplace agent-council-local --json
```

설치한 뒤에는 Codex를 새로 여세요. 세 스킬의 이름은 `agent-council:claude-code`, `agent-council:antigravity`, `agent-council:council`입니다.

## 파일 검토

실행기는 플러그인을 등록하지 않아도 쓸 수 있습니다. Python 3.11 이상과 검토에 참여할 CLI가 필요합니다. 별도 Python 패키지는 설치하지 않습니다.

아래 예시는 **검토할 프로젝트**에서 실행합니다. `council` 변수에는 내려받은 실행기의 실제 경로를 넣고, `src/cache.py`는 검토할 파일로 바꾸세요. `policy show`까지는 로컬 설정만 읽습니다. `review`는 지정한 파일 전체와 질문을 두 서비스에 전송합니다.

**PowerShell**

```powershell
$council = 'C:\src\agent-council\plugins\agent-council\scripts\main.ps1'
& $council policy show
'캐시 만료 직후 두 요청이 동시에 들어오면 DB를 몇 번 조회해?' |
    & $council review --agent both --file src/cache.py --trigger explicit --title '캐시 만료'
```

**Bash**

```bash
council="$HOME/src/agent-council/plugins/agent-council/scripts/main.py"
python3 "$council" policy show
printf '%s\n' '캐시 만료 직후 두 요청이 동시에 들어오면 DB를 몇 번 조회해?' |
    python3 "$council" review --agent both --file src/cache.py --trigger explicit --title '캐시 만료'
```

파일 경로는 `policy show`가 출력한 `workspace`를 기준으로 씁니다. Git 저장소에서는 하위 폴더에서 실행해도 저장소 루트가 기준입니다. 여러 파일을 보내려면 `--file`을 반복하세요. 파일 합계는 256 KiB, 표준 입력은 UTF-8 기준 1 MiB까지 받습니다. **비밀 정보는 자동으로 지워지지 않습니다.** 일부 변경만 검토할 때는 `--file`을 빼고 필요한 diff를 질문과 함께 표준 입력으로 보내세요.

### 답변 읽기

결과는 JSON입니다. `results.claude`와 `results.antigravity`에서 각자의 `response`, `session_id`, `warnings`, `error`를 확인하세요. 예를 들어 Claude가 답하고 Gemini가 시간 제한을 넘기면 전체 `status`는 `partial`입니다. 종료 코드는 1이지만 Claude의 답변은 남습니다. 실행기는 실패한 요청을 자동으로 재전송하지 않습니다.

### 기본 모델

새 대화는 **Gemini Carbon Medium**과 **Claude Opus 5.6 Medium**을 사용합니다. Gemini는 모델 ID에 단계가 들어 있고 Claude는 추론 수준을 별도로 받습니다.

아래는 플러그인 기본값입니다. 바꿀 항목만 `~/.agent-council/config.toml`에 추가하세요. Windows 경로는 `$HOME\.agent-council\config.toml`입니다.

```toml
[models]
antigravity = "gemini-4-carbon-medium"
claude = "claude-opus-5-6"

[effort]
claude = "medium"
```

한 번만 바꾸려면 한 명을 부를 때 `--model ID`, 두 명을 부를 때 `--claude-model ID`나 `--antigravity-model ID`를 씁니다. Claude의 추론 수준은 `--claude-effort high`처럼 지정합니다. 이 옵션은 공통 `--effort`보다 우선합니다. 지원 값은 `low`, `medium`, `high`, `xhigh`, `max`입니다.

새 대화는 명령행 옵션, 사용자 설정, 플러그인 기본값 순으로 선택합니다. `resume`, `continue`, `debate`는 명령행에서 따로 지정하지 않으면 기존 대화의 모델과 추론 수준을 CLI에 맡깁니다.

`models --agent antigravity --trigger explicit --local`은 외부 호출 없이 다음 대화의 기본값(`default_model`, `default_effort`)과 사용자 설정(`configured_model`)을 보여 줍니다. `cli_saved_model`은 [Antigravity의 `/model`로 저장한 이름](https://antigravity.google/docs/cli/reference/)입니다. `--local`을 빼면 사용 가능한 모델 목록도 조회합니다. Claude 설정은 `models --agent claude --trigger explicit --local`로 확인하세요.

응답과 `history`, `sessions`의 `requested_model`은 실행기에 전달한 ID나 별칭입니다. `model_source`는 선택 경로(`explicit`, `config`, `builtin`, `cli_default`)이고 `model`은 CLI가 보고한 값입니다. 응답의 `requested_effort`는 CLI에 별도로 요청한 추론 수준입니다. Gemini Carbon Medium처럼 ID만 전달하면 이 필드는 `null`입니다.

## 단톡방

> 클로드랑 제미니 불러서 단톡방 열어 줘. 오프라인에서 메모를 동시에 수정하면 어떻게 합칠지 두 라운드만 이야기해 봐. 각자 한 말도 보여 줘.

Codex가 진행자이자 첫 발언자입니다. 기본 순서는 **Codex → Claude → Gemini**입니다. 앞서 나온 얘기와 같으면 패스할 수 있고, 발언하거나 패스하면서 다른 한 사람을 지명할 수도 있습니다. 두 번 연속 지명하면 다음 차례는 가장 오래 기다린 사람에게 돌아갑니다. 자기 지명은 허용하지 않습니다.

한 라운드는 패스를 포함한 세 차례입니다. 1~5라운드로 정할 수 있으며 기본은 5라운드입니다. 새 발언 없이 세 사람 모두 패스하거나 정해 둔 횟수를 채우면 끝납니다. 사용자가 질문을 받으면 진행을 멈추고, 답변을 올릴 때 다음 사람을 정할 수 있습니다. 사용자의 추가 발언은 차례를 소모하거나 한도를 초기화하지 않습니다.

**이 방에서 공개할 내용만 보내세요.** 각 외부 차례마다 새 CLI 세션에 지금까지의 공개 발언을 전달합니다. 패스도 모델 사용량이 발생합니다. 다른 세션의 내용이나 파일을 자동으로 덧붙이지 않습니다. 실행기에는 이 모드의 자동 호출, 백그라운드, MCP 옵션이 없습니다. 발언당 최대 8 KiB, 주제를 포함한 사용자 메시지는 방당 16개까지입니다.

### 대화 기록 읽기

Codex에 “아까 연 단톡방에서 클로드랑 제미니가 한 말을 순서대로 보여 줘”라고 요청하세요. 직접 확인하려면 방을 연 프로젝트에서 아래 명령을 실행합니다. [실행기 경로](#파일-검토)를 설정한 뒤 목록의 `council_id`를 복사하세요. 목록은 최근에 바뀐 방부터 나옵니다.

**PowerShell**

```powershell
(& $council group-chat list | ConvertFrom-Json).items | Format-Table
$id = Read-Host 'council_id'
$room = & $council group-chat show $id | ConvertFrom-Json
$room.messages | Format-Table speaker, action, message, next -Wrap
```

**Bash**

```bash
python3 "$council" group-chat list | python3 -m json.tool --no-ensure-ascii
read -r -p 'council_id: ' id
python3 "$council" group-chat show "$id" | python3 -m json.tool --no-ensure-ascii
```

`list`와 `show`는 외부 모델을 호출하지 않고 방의 차례도 바꾸지 않습니다. `show`에는 조회 시점까지 게시된 발언과 패스가 담깁니다. 새 발언을 확인하려면 다시 조회하세요. 현재 버전에는 실시간 관전 화면이 없습니다.

### 터미널에서 한 차례씩 진행하기

아래는 PowerShell에서 Codex가 패스하며 Gemini를 지명하는 예입니다. `$council`은 앞에서 지정한 실행기 경로입니다. Bash에서도 같은 인자를 쓰고 본문은 UTF-8 표준 입력으로 전달합니다.

```powershell
$room = '회의실 이름을 하나씩 추천해 줘.' |
    & $council group-chat start --trigger explicit --max-rounds 1 | ConvertFrom-Json
$id = $room.council_id
$room = '{"action":"pass","next":"gemini"}' |
    & $council group-chat say $id --revision $room.revision --trigger explicit | ConvertFrom-Json
$room = & $council group-chat next $id --revision $room.revision --trigger explicit | ConvertFrom-Json
$room.messages | Format-Table speaker, action, message, next -Wrap
```

아래 명령 앞에 `group-chat`을 붙입니다. 변경 명령에는 `--trigger explicit`과 가장 최근 응답의 `--revision N`이 필요합니다. 최상위 `next`가 실제 다음 사람입니다. 각 메시지의 `next`는 그 사람이 요청한 지명입니다.

| 명령 | 동작 |
| --- | --- |
| `list`, `show ID` | 현재 프로젝트의 방 목록 또는 한 방의 공개 기록을 읽습니다. |
| `say ID` | Codex 차례에 `{"action":"speak","message":"제안"}`, `{"action":"pass"}`, `{"action":"ask_user","message":"질문"}` 중 하나를 보냅니다. 발언과 패스에는 `next`를 붙일 수 있습니다. |
| `next ID` | Claude나 Gemini 차례에 해당 모델만 한 번 호출합니다. `--timeout 초`로 이번 대기 시간을 지정할 수 있습니다. |
| `post ID [--to codex\|claude\|gemini]` | 차례 사이에 사용자 메시지를 추가합니다. 기본 수신자는 Codex입니다. |
| `close ID` | 방을 닫고 기록을 유지합니다. |
| `forget ID` | 로컬 DB에서 이 방의 공개 대화를 삭제합니다. 실행 이력과 각 CLI의 기록은 별도로 남습니다. |

`active`일 때만 다음 차례를 진행하세요. 실행이 겹치거나 상태 번호가 맞지 않으면 `show ID`로 확인하세요. 단톡방은 일반 대화의 `continue`와 별개입니다. `gemini`는 Antigravity 자리의 이름입니다. 모델 설정을 바꿨다면 메시지의 `model`에서 CLI가 보고한 ID를 확인하세요.

| 상태 | 진행 방법 |
| --- | --- |
| `waiting_user` | 사용자 답을 `post`로 전달합니다. 마지막 차례의 질문이면 답을 기록한 뒤 종료합니다. |
| `paused` | 호출 실패나 잘못된 응답으로 멈췄습니다. 해당 차례는 소모되며 응답은 게시되지 않습니다. 사용자가 계속하겠다고 하면 새 메시지를 `post`로 전달합니다. |
| `running` | 호출이 끝날 때까지 기다립니다. 실행기를 강제로 종료한 경우 중복 호출을 막기 위해 `close`나 `forget`만 허용합니다. |
| `completed` | 종료된 방입니다. 한도에 도달한 경우 실패해도 종료합니다. |

## 대화 이어가기

방금 검토한 건을 찾으려면 실행기 뒤에 `sessions --query "캐시 만료"`를 붙입니다. 한 모델의 대화에는 `session_id`, 두 모델이 함께 검토한 건에는 `council_id`를 씁니다. 아래 `UUID`와 `ID`를 조회한 값으로 바꾸세요. 질문이 필요한 명령은 앞의 예시처럼 표준 입력을 받습니다.

| 할 일 | 실행기 뒤에 붙일 인자 |
| --- | --- |
| Claude에게 새로 질문 | `ask --agent claude --trigger explicit` |
| 두 모델에 같은 질문을 따로 전달 | `independent --trigger explicit` |
| 한 대화의 실행 기록 확인 | `history --session-id UUID` |
| 지정한 Claude 대화 재개 | `resume UUID --agent claude --trigger explicit` |
| 이 프로젝트에서 마지막으로 성공한 Antigravity 대화 재개 | `continue --agent antigravity --trigger explicit` |
| 검토에 참여한 두 대화 재개 | `continue --agent both --council-id ID --trigger explicit` |

`continue --native`는 외부 CLI가 최근 대화를 직접 고릅니다. Antigravity는 다른 프로젝트의 대화를 고를 수도 있습니다. 플러그인에 기록되지 않은 ID를 `resume`에 주면 현재 프로젝트에서 재개를 시도합니다.

### 의견이 갈릴 때

`debate --council-id ID --round-number 1 --trigger explicit`에 두 질문을 하나의 JSON으로 보냅니다. 서로의 답변에서 확인할 주장만 골라 상대에게 전달하세요.

```json
{
  "claude": "제미니는 락을 얻은 뒤 캐시를 다시 읽는다고 봤어. 그 줄이 어디야?",
  "antigravity": "클로드는 두 요청이 각각 DB를 조회한다고 봤어. 두 번째 요청이 락을 얻은 뒤의 흐름을 따라가 줘."
}
```

한 번 실행하면 양쪽에 한 번씩 묻고 끝납니다. 둘 중 한쪽의 세션을 찾을 수 없으면 새 대화를 임의로 만들지 않습니다.

## 수정 맡기기

Git 저장소에서 `delegate --agent claude --file src/cache.py --trigger explicit`에 수정 요청을 보냅니다. 기존 파일은 `HEAD`와 일치해야 합니다. 새 파일은 추가할 수 있습니다.

두 모델에 일을 나눌 때는 `delegate --agent both --trigger explicit`에 다음처럼 입력합니다. 두 작업 트리는 같은 커밋에서 시작하므로 함수 이름과 기대 동작을 양쪽에 명시하세요.

```json
{
  "claude": {
    "files": ["src/cache.py"],
    "prompt": "get_or_load(key, load)에서 같은 키로 동시에 요청해도 load를 한 번만 호출하도록 고쳐 줘."
  },
  "antigravity": {
    "files": ["tests/test_cache.py"],
    "prompt": "src.cache.get_or_load(key, load)에 같은 키로 동시 요청하면 load가 한 번만 호출되는지 테스트해 줘."
  }
}
```

각 모델은 파일 전체를 제안합니다. 실행기는 대상이 겹치거나 허용한 경로를 벗어난 변경, 링크, 삭제를 거부합니다. 검사를 통과한 제안은 각 결과의 `proposal.worktree` 경로에 미커밋 상태로 남습니다.

```sh
git -C PATH status --short
git -C PATH diff
```

`PATH`에는 해당 작업 트리의 경로를 넣습니다. 새 파일은 `git diff`에 나오지 않으니 따로 읽으세요. 필요한 변경을 한곳에 모아 테스트한 뒤 반영합니다. 자동 커밋이나 병합은 없습니다. 보존할 변경이 없는 작업 트리는 `git worktree remove PATH`로 정리할 수 있습니다.

## 프로젝트별 자동 호출

기본적으로 Codex는 사용자가 요청한 경우에만 외부 모델을 부릅니다. 특정 저장소에서 Codex가 스스로 검토를 맡겨도 된다면 사용자 홈의 `~/.agent-council/policy.toml`에 아래 항목을 추가하세요. `root`에는 `policy show`로 확인한 Git 루트 절대 경로를 씁니다. Windows에서는 `'C:\src\my-app'`처럼 작은따옴표로 감싸면 됩니다.

```toml
[[projects]]
root = "/home/me/my-app"
autonomous = true
agents = ["claude", "antigravity"]
modes = ["consult", "review"]
max_calls_per_task = 4
max_debate_rounds = 1
```

이 설정에서는 요청 하나에 두 모델의 첫 검토로 2회, 반박 한 라운드로 2회를 씁니다. 재시도도 횟수에 포함됩니다. 자동 호출은 `--trigger auto --task-id ID`를 쓰고 한 요청 동안 같은 ID를 유지합니다. 자동 토론은 같은 요청에서 성공한 두 세션만 순서대로 이어 갑니다.

저장소를 복제해도 설정은 따라가지 않습니다. 항목을 지우거나 `autonomous = false`로 바꾼 뒤 `policy show`로 확인하세요. 설정을 읽을 수 없거나 Git 루트를 확인하지 못하면 자동 호출은 꺼집니다. 개발 위임, 개별 대화 재개, 백그라운드 작업은 계속 명시적인 요청이 필요합니다.

## MCP 사용

Git 프로젝트에서 새 질문이나 리뷰에 필요한 작업 한 가지를 지정합니다. 설치만 해 둔 상태에서는 MCP를 호출하지 않습니다. 예를 들어 아래 명령은 Claude와 Gemini에게 **각각 한 번씩** 노트북 목록 조회를 허용합니다.

```powershell
'SiYuan 노트북은 모두 몇 개고 몇 개가 열려 있어?' |
    & $council independent --trigger explicit --mcp-once siyuan.notebook.list
```

```bash
printf '%s\n' 'SiYuan 노트북은 모두 몇 개고 몇 개가 열려 있어?' |
    python3 "$council" independent --trigger explicit --mcp-once siyuan.notebook.list
```

각 모델이 먼저 요청을 만듭니다. 실행기는 선택한 작업과 인자를 확인하고 Codex의 [앱 서버](https://developers.openai.com/codex/app-server)를 통해 실제 MCP 도구를 호출합니다. 그 결과를 요청한 대화에만 돌려주고 모델이 답합니다. Claude와 Antigravity의 자체 도구는 계속 차단됩니다.

- **연결** — 기본값은 Codex의 `codex_apps`입니다. Codex에 `siyuan`이라는 독립 MCP 서버를 등록했다면 조회에 `--mcp-server siyuan`을 붙일 수 있습니다. 해당 서버가 같은 도구와 `action`을 지원해야 합니다. 실패해도 다른 계정이나 연결로 바꾸지 않습니다.
- **범위** — `ask`, `independent`, `review`의 명시적 호출만 지원합니다. 모델이 사용할 수 있는 범위는 작업 단위입니다. 검색어나 블록 ID는 모델이 정하므로 연결된 계정이 읽을 수 있는 자료가 검색될 수 있습니다. 특정 노트북에만 접근해야 한다면 원본 서비스에서 권한을 제한하세요.
- **사용량** — 모델마다 요청과 답변 두 번의 모델 호출, 최대 한 번의 MCP 호출이 같은 시간 제한을 나눠 씁니다. 도구가 반환한 텍스트(최대 64 KiB)는 해당 모델 서비스로 전송되며 대화 기록에 남을 수 있습니다. `continue`나 `resume`으로 이어가도 새 호출 권한은 주어지지 않습니다.
- **확인** — 참여자별 `mcp.operation`, `mcp.via`, `mcp.status`를 확인하세요. `completed`는 도구 응답을 받았다는 뜻입니다. 모델의 최종 답변 성공 여부는 별도입니다. `unconfirmed`이면 실행 여부를 확인하기 전까지 변경 요청을 반복하지 마세요.

| 작업 | 허용 범위 |
| --- | --- |
| `siyuan.notebook.list` | 노트북 목록 |
| `siyuan.document.list` | 지정한 노트북의 최상위 문서 목록 |
| `siyuan.document.search_docs` | 제목 검색 |
| `siyuan.search.fulltext` | 일반 키워드로 본문 검색, 최대 10건 |
| `siyuan.block.get` | 블록 ID 하나로 조회 |
| `github.get_repo` | `owner/repo` 형식의 저장소 정보 조회 |
| `siyuan.document.create` | 호출자가 확정한 내용으로 새 문서 한 건 생성 |

### 프로젝트 권한

별도 설정이 없으면 Git 저장소 밖에서도 `--mcp-once`로 한 번의 조회를 요청할 수 있습니다. 프로젝트별 허용 목록은 `~/.agent-council/policy.toml`에 둡니다. 등록한 프로젝트가 있으면 Git 루트를 확인할 수 있는 곳에서 실행하세요. 이미 해당 프로젝트가 있다면 그 항목에 `[projects.mcp]` 부분만 추가하세요.

```toml
[[projects]]
root = "/home/me/my-app"

[projects.mcp]
siyuan = "read-only"
github = "isolated"
```

이제 `--mcp siyuan.notebook.list`로 조회할 수 있습니다. 목록에서 빠진 앱이나 `isolated`로 설정한 앱은 `--mcp-once`로도 호출할 수 없습니다. 자동 협업 설정은 그대로 유지됩니다. `policy show`의 `mcp`가 `null`이면 별도의 허용 목록이 없고, `{}`이면 모든 앱이 차단된 상태입니다.

### 문서 생성

SiYuan에 문서 한 건을 만들려면 `siyuan = "read-write"` 설정과 호출별 `--confirm-write`가 모두 필요합니다. `ask --agent claude --trigger explicit --mcp siyuan.document.create --confirm-write`처럼 한 모델을 지정하고, 승인한 입력을 표준 입력으로 보냅니다. `parentID`가 빈 문자열이면 노트북 최상위에 만듭니다.

```json
{
  "prompt": "승인한 회의록을 한 건 생성하고 결과를 알려 줘.",
  "arguments": {
    "notebook": "20260101000000-abcdefg",
    "parentID": "",
    "title": "회의록",
    "markdown": "확정한 본문"
  }
}
```

모델은 대상과 내용을 바꿀 수 없습니다. 문서 생성은 `codex_apps`에서만 지원합니다. 수정, 삭제, 백그라운드 쓰기, 임의 SQL과 셸 실행은 허용하지 않습니다.

## 오래 걸리는 작업

기본 시간 제한은 **Claude Code 180초, Antigravity(Gemini) 300초**입니다. 두 모델을 함께 부르면 각자 시간을 잽니다. 한쪽이 먼저 시간 제한에 걸려도 다른 쪽은 자기 답변을 마칠 수 있습니다.

| 실행기에 추가할 옵션 | Claude Code | Antigravity |
| --- | ---: | ---: |
| 지정하지 않음 | 180초 | 300초 |
| `--gemini-timeout 600` | 180초 | 600초 |
| `--claude-timeout 120 --antigravity-timeout 420` | 120초 | 420초 |
| `--timeout 240 --gemini-timeout 480` | 240초 | 480초 |

`--timeout`은 공통값이고 개별 옵션이 우선합니다. `--gemini-timeout`과 `--antigravity-timeout`은 같은 옵션입니다. 기본값은 호출하는 CLI를 기준으로 정하며 변경한 값은 해당 요청에만 적용됩니다. 1~3600초 사이의 정수를 입력하세요.

시간 제한에는 CLI 시작부터 응답 생성과 프로세스 종료까지 모두 포함됩니다. `--stream`을 켜도 제한 시간이 늘어나지는 않습니다.

- `--stream`은 진행 상황과 답변 조각을 한 줄에 JSON 하나씩 출력합니다. 권한과 세션 검사를 마친 마지막 `result` 이벤트로 성공 여부를 판단하세요.
- `--background`는 작업 ID를 바로 돌려줍니다. 같은 프로젝트에서 `status JOB_ID`, `result JOB_ID`, `cancel JOB_ID`를 씁니다. 취소한 뒤에는 종료 상태를 확인하세요. 이미 발생한 사용량과 파일 변경은 되돌아가지 않습니다.

두 옵션은 함께 쓸 수 없습니다.

## 문제가 생겼을 때

- **수정 제안이 거부된 경우** — 실행기가 제안을 적용하지 못해도 CLI에서 검증을 마친 대화는 남습니다. 반환된 ID를 `resume UUID --agent claude --trigger explicit`처럼 지정해 같은 대화에 다시 질문하세요. `continue`는 마지막으로 성공한 대화를 선택하므로 이전 주제로 돌아갈 수 있습니다.
- **CLI 경고가 있는 경우** — 정상 응답에 버전 업데이트 알림만 붙었다면 답변과 함께 `warnings`에 표시합니다. 권한 오류나 무시된 옵션, 식별하지 못한 진단 메시지는 계속 실패로 처리합니다.
- **시간이 초과된 경우** — `timed_out`은 CLI가 제한 시간 안에 실행을 마치지 못했다는 뜻입니다. `--stream`에서 `initialized` 뒤에 답변이 오지 않는 경우와 `result_received` 뒤에 종료가 늦는 경우를 구분하세요. 두 모델 중 하나가 성공했다면 그 답변은 `results`에 남습니다. 다시 시도할 때는 실패한 모델만 지정할 수 있습니다.

## 로컬에 남는 데이터

`~/.agent-council/state.sqlite3`에는 프로젝트 경로, 제목, 모델, 식별자, 실행 상태와 호출 횟수가 남습니다. **단톡방의 공개 대화 전문은 `forget`으로 지울 때까지 같은 DB에 평문으로 남습니다.** 각 CLI의 대화 보관 설정은 별도로 적용됩니다. 백그라운드 작업은 `~/.agent-council/jobs/JOB_ID`에 응답 본문도 저장합니다. 종료 후 24시간이 지나면 다음 작업 제출이나 조회 시 정리합니다.

일반 호출은 프로젝트별로 분리한 폴더에서 실행합니다. Claude Code는 도구와 MCP 서버 목록이 비었는지 검사합니다. Antigravity에는 파일·명령·MCP·URL 접근을 거부하는 규칙을 전달하지만 완전한 격리를 보장하지 않습니다. 두 CLI 모두 운영체제의 샌드박스를 대신할 수 없습니다.

## 설치 확인과 테스트

아래 명령은 `plugins/agent-council` 폴더에서 실행하세요. 기본 진단과 오프라인 테스트는 외부 모델을 호출하지 않습니다.

| 작업 | PowerShell | Bash |
| --- | --- | --- |
| 실행 파일과 필수 옵션 확인 | `.\scripts\phase0.ps1` | `python3 scripts/phase0.py` |
| 오프라인 테스트 | `.\scripts\phase0.ps1 --test` | `python3 -B -m unittest discover -s tests` |
| 실제 양쪽 계정으로 시험 | `.\scripts\phase0.ps1 --live both` | `python3 scripts/phase0.py --live both` |

기본 진단은 Codex, Claude Code, Antigravity 세 CLI를 모두 검사합니다. `detected`는 버전과 옵션을 확인했다는 뜻입니다. `not_found`면 PATH를, `unsupported`면 CLI 버전과 지원 옵션을 확인하세요. 하나라도 빠지면 종료 코드는 1입니다.

`--live`는 임시 폴더에서 질문, 세션 재개, 파일 접근 제한을 시험합니다. `both` 대신 `claude` 또는 `antigravity`를 지정할 수 있습니다. 계정당 최대 세 번의 사용량이 발생하며 시험 대화가 최근 세션이 될 수 있습니다. `verified`는 세 시험을 모두 통과한 경우입니다. 실패했다면 `reason`과 마지막 `step`을 확인하세요. 인증이 만료됐다면 같은 환경에서 `claude auth login` 또는 `agy`로 다시 로그인합니다.

배포 ZIP은 `python3 tools/package.py`로 만듭니다. 결과는 `dist/`에 저장됩니다. GitHub Actions에서 Windows와 Ubuntu 검사가 끝나면 해당 실행의 `agent-council-package` 아티팩트에서도 받을 수 있습니다.

[설계와 검증 기록](PLAN.md) · [MIT + NO CLAUDE (MITNC-1.0)](LICENSE)
