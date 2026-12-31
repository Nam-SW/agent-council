# Agent Council

[![CI](https://github.com/Nam-SW/agent-council/actions/workflows/ci.yml/badge.svg)](https://github.com/Nam-SW/agent-council/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MITNC--1.0-555)](LICENSE)

Codex에서 Claude Code와 Antigravity CLI를 불러 같은 코드를 따로 검토하거나, 셋이 한 주제를 놓고 차례로 이야기할 수 있습니다.

> `src/cache.py`를 클로드랑 제미니한테 따로 보여 줘. 캐시가 만료되는 순간 요청이 두 개 들어오면 어떻게 되는지 봐 달라고 해. 둘이 짚은 문제 중 재현되는 것만 알려 줘.

이렇게 요청하면 두 모델은 서로의 답을 보지 않고 같은 파일을 검토합니다. Codex가 답변을 코드와 대조한 뒤, 의견이 갈린 부분만 골라 [다시 물을 수 있습니다](plugins/agent-council/README.md#의견이-갈릴-때).

> 단톡방 열어 줘. 캐시를 갱신하는 동안 기존 값을 보여 줘도 될지 두 라운드만 이야기해 봐. 누가 뭐라고 했는지도 보여 줘.

[단톡방](plugins/agent-council/README.md#단톡방)에서는 Codex가 진행과 발언을 함께 맡습니다. Claude와 Gemini도 앞사람의 말을 읽고 답하거나, 차례를 넘기거나, 다음 사람을 지명합니다. 대화가 끝난 뒤에도 [발언 순서와 원문](plugins/agent-council/README.md#대화-기록-읽기)을 확인할 수 있습니다.

## 설치

Windows PowerShell과 Linux에서 같은 명령을 씁니다. Git, Python 3.11 이상, Codex CLI가 필요합니다. 함께 쓸 CLI(`claude`, `agy`)도 같은 컴퓨터에 설치하고 로그인해 두세요. Windows에서는 WSL 없이 실행할 수 있습니다.

```sh
codex plugin marketplace add Nam-SW/agent-council
codex plugin add agent-council@agent-council-local
```

새 Codex 세션에서 `$`를 입력하고 `agent-council`을 찾아보세요. 한쪽만 쓰려면 해당 스킬을 고르면 됩니다.

| 스킬 | 이렇게 요청해 보세요 |
| --- | --- |
| `agent-council:claude-code` | “클로드한테 이 diff에서 빠진 테스트가 있는지 물어봐.” |
| `agent-council:antigravity` | “제미니랑 아까 하던 캐시 얘기 이어서, 서버가 두 대일 때도 물어봐.” |
| `agent-council:council` | “클로드와 제미니가 서로 다르게 본 부분만 한 번 더 토론시켜 줘.” |

<details>
<summary>기존 설치 업데이트</summary>

GitHub에서 설치했다면 아래 명령을 실행한 뒤 Codex에서 새 대화를 여세요.

```sh
codex plugin marketplace upgrade agent-council-local
codex plugin add agent-council@agent-council-local
```

</details>

<details>
<summary>설치가 안 되거나 스킬이 보이지 않을 때</summary>

```sh
git ls-remote https://github.com/Nam-SW/agent-council.git HEAD
codex plugin list --marketplace agent-council-local --json
```

첫 명령은 저장소 접근을, 두 번째 명령은 플러그인 등록을 확인합니다. 이미 소스를 받았다면 [로컬 설치 방법](plugins/agent-council/README.md#로컬-설치)도 있습니다.

</details>

## 어떤 내용이 전달되나요?

기본값은 **요청할 때만 호출**입니다. 검토를 맡기면 질문과 지정한 파일의 내용이 각 서비스로 전송되고, 해당 계정의 사용량이 차감됩니다. 비밀 키나 개인정보는 자동으로 가려지지 않습니다. 일부 변경만 보여 주고 싶다면 파일 대신 필요한 diff만 골라 보내세요.

단톡방에서는 외부 참여자의 차례마다 그때까지 방에 올라온 메시지 전체를 해당 서비스에 보냅니다. [대화 기록](plugins/agent-council/README.md#로컬에-남는-데이터)은 사용자 홈에 평문으로 저장됩니다. 플러그인이 대화를 GitHub에 올리지는 않습니다.

코드 수정을 맡기면 각 모델의 제안을 별도 Git 작업 트리에 남깁니다. 원본에 합치기 전에 변경분과 테스트 결과를 확인할 수 있습니다.

“클로드와 제미니가 각자 SiYuan 노트북 수를 확인해 줘”처럼 [MCP 조회](plugins/agent-council/README.md#mcp-사용)를 요청할 수도 있습니다. 각 모델이 보낸 요청을 Agent Council이 검사하고, Codex의 연결로 따로 조회해 해당 모델에 결과를 전달합니다. 평소에는 두 모델 모두 도구를 쓸 수 없습니다.

[기본 모델 설정](plugins/agent-council/README.md#기본-모델) · [프로젝트별 자동 호출 설정](plugins/agent-council/README.md#프로젝트별-자동-호출) · [터미널 사용법](plugins/agent-council/README.md) · [설계와 검증 기록](plugins/agent-council/PLAN.md)

## 라이선스

[MIT + NO CLAUDE (MITNC-1.0)](LICENSE) · Copyright © 2026 Nam-SW

제2조는 Anthropic과 그 밖의 지정 대상에 권리를 부여하지 않습니다. 독립적인 사용자가 Anthropic과 무관한 목적으로 Claude Code 등 도구를 선택하는 경우는 [제2조 (c)](LICENSE#L61-L70)에서 다룹니다.
