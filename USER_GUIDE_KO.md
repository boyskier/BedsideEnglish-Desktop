# MedVoiceTrainer 사용 설명서

**대상:** OSCE, OET, 미국 레지던시(US Residency) 매치를 준비하는 한국 의대생 / 전공의 / IMG (International Medical Graduates)

---

## 📌 목차

1. [시작하기 전에 — API 키 발급 및 설정](#1-시작하기-전에--api-키-발급-및-설정)
2. [설치 및 실행 (다운로드 또는 build.bat/run.bat)](#2-설치-및-실행-다운로드-또는-buildbatrunbat)
3. [첫 실행 온보딩 흐름 (First-Run Onboarding Flow)](#3-첫-실행-온보딩-흐름-first-run-onboarding-flow)
4. [화면 구성 한눈에 보기 (왼쪽 사이드바)](#4-화면-구성-한눈에-보기-왼쪽-사이드바)
5. [대시보드 (Dashboard) 활용하기](#5-대시보드-dashboard-활용하기)
6. [평가 및 진단 모드 (Exam & Diagnostic Mode)](#6-평가-및-진단-모드-exam--diagnostic-mode)
7. [환자 진료 연습 (Patient Encounter)](#7-환자-진료-연습-patient-encounter)
8. [강의 티치백 (Lecture Teach-back) — 파인만 학습법](#8-강의-티치백-lecture-teach-back--파인만-학습법)
9. [레지던시 인터뷰 연습 (Residency Interview)](#9-레지던시-인터뷰-연습-residency-interview)
10. [프리 잉글리시 라운지 (Free English Lounge)](#10-프리-잉글리시-라운지-free-english-lounge)
10A. [서바이벌 잉글리시 — 실전 듣기와 말하기](#10a-서바이벌-잉글리시--실전-듣기와-말하기)
11. [자유 시나리오 연습 (Custom Scenario)](#11-자유-시나리오-연습-custom-scenario)
12. [피드백 창 완벽 분석 (Scores / Fluency / Checklist / SOAP / Corrections / Shadowing / Share Cards)](#12-피드백-창-완벽-분석)
13. [AI 튜터와 디버깅 (Debrief with AI Tutor)](#13-ai-튜터와-디버깅-debrief-with-ai-tutor)
14. [에러 트래커와 약점 복습 (Error SRS Tracker & Fuzzy Identity)](#14-에러-트래커와-약점-복습-error-srs-tracker--fuzzy-identity)
15. [주치의 케이스 발표 연쇄 (Attending Case Presentation Chaining)](#15-주치의-케이스-발표-연쇄-attending-case-presentation-chaining)
16. [Anki 카드 & Word 보고서 내보내기](#16-anki-카드--word-보고서-내보내기)
17. [API 비용 보고서 및 환경설정](#17-api-비용-보고서-및-환경설정)
18. [자주 묻는 질문 (FAQ) 및 점수 기준표](#18-자주-묻는-질문-faq-및-점수-기준표)

---

## 1. 시작하기 전에 — API 키 발급 및 설정

MedVoiceTrainer는 구글 제미나이(Google Gemini), 앤트로픽 클로드(Anthropic Claude), 오픈AI(OpenAI)를 지원합니다.

### 💡 권장 설정 (제미나이 단일 키로 모든 기능 사용)
이제 **Google Gemini API 키 하나만 있으면 실시간 음성 대화와 피드백 분석(AI 튜터 및 강의 요약 포함)까지 모두 사용**할 수 있습니다. 가장 빠르고 비용 효율적이며 설정이 간단합니다.

| 서비스 | 용도 | 권장/필수 | 발급 링크 |
| :--- | :--- | :--- | :--- |
| **Google (Gemini)** | 실시간 음성 대화 + 피드백 분석 | **필수 (단일 키로 작동 가능)** | [aistudio.google.com](https://aistudio.google.com) |
| **Anthropic (Claude)** | 피드백 분석 (선택 변경 가능) | 선택 사항 (Gemini로 대체 가능) | [console.anthropic.com](https://console.anthropic.com) |
| **OpenAI** | 실시간 음성 대화 + 피드백 분석 + 고품질 TTS | 선택 사항 | [platform.openai.com](https://platform.openai.com) |

### API 키 입력 방법
프로그램 폴더 안의 `.env` 파일을 메모장으로 열고 키를 입력하거나, 프로그램 실행 후 **Preferences** 메뉴에서 편리하게 입력할 수 있습니다:
```env
GEMINI_API_KEY=AIza...여기에_발급받은_키_붙여넣기...
ANTHROPIC_API_KEY=sk-ant-... (선택)
OPENAI_API_KEY=sk-... (선택)
```

---

## 2. 설치 및 실행 (다운로드 또는 build.bat/run.bat)

### 방법 A: 미리 빌드된 실행 파일 다운로드 (권장)
1. [Releases 페이지](https://github.com/boyskier/BedsideEnglish-Desktop/releases/latest)에서 `MedVoiceTrainer-windows.zip`을 다운로드합니다.
2. 원하는 위치에 압축을 풀고 `MedVoiceTrainer.exe`를 실행합니다. 파이썬 설치가 필요 없습니다.
3. Windows SmartScreen이 "알 수 없는 게시자" 경고를 띄울 수 있습니다 (코드 서명이 없기 때문). **추가 정보 → 실행** 을 클릭하면 됩니다.

### 방법 B: `build.bat`로 원클릭 설치 및 실행파일 생성 (소스 빌드)
1. `MedVoiceTrainer` 폴더 내의 **`build.bat`**를 더블클릭합니다.
2. 자동으로 가상환경(`.venv`)이 설정되고 필요한 패키지들이 설치됩니다.
3. 단위 테스트(`pytest`)가 실행되어 안전한 빌드를 검증한 후, `PyInstaller`를 사용해 독립 실행형 버전을 생성합니다.
4. 빌드가 완료되면 `dist/MedVoiceTrainer/MedVoiceTrainer.exe`가 생성되며 자동으로 실행됩니다.

### 방법 C: `run.bat`로 가상환경 소스코드 실행 (개발용)
* **`run.bat`**를 더블클릭하면, 빌드 과정을 생략하고 가상환경의 파이썬 인터프리터를 사용하여 소스코드를 바로 실행할 수 있어 개발 및 테스트 시 매우 유용합니다.

### 개발/테스트 모드 (API 키와 마이크 없이 실행)
```bat
python main.py --dev
```
* `--dev` 플래그로 실행하면 실제 API를 사용하지 않고 미리 로드된 모의 대화와 피드백을 통해 프로그램의 작동 방식을 무료로 둘러볼 수 있습니다. (화면 하단에 **[DEV MODE]** 배지 표시)

---

## 3. 첫 실행 온보딩 흐름 (First-Run Onboarding Flow)

MedVoiceTrainer를 처음 실행할 때, 학습 준비를 돕기 위한 3단계 온보딩 마법사가 실행됩니다:
1. **환영 화면 (Welcome)**: 앱의 핵심 기능을 안내하며, API 키와 마이크가 없이 작동하는 로컬 스크립트 기반의 **Try Demo Mode**를 즉시 시작할 수 있는 버튼을 제공합니다.
2. **API 키 설정 (API Keys)**: 구글 제미나이, 클로드, OpenAI API 키를 입력할 수 있는 마스킹 지원 입력 폼이 제공됩니다 (Show keys 체크박스 지원).
3. **모국어 설정 (Native Language)**: 한국어(Korean)를 비롯해 중국어, 스페인어, 아랍어, 힌디어, 타갈로그어, 포르투갈어 중 자신의 모국어를 선택해 L1(모국어) 간섭에 특화된 문법 및 발화 진단을 가능하게 합니다.

---

## 4. 화면 구성 한눈에 보기 (왼쪽 사이드바)

첫 실행에서는 왼쪽 사이드바에 **Dashboard · Patient Encounter · Survival English · Session History** 핵심 화면만 보입니다. 나머지 연습 모드는 첫 세션을 마치면 자동으로 열리며, 사이드바 아래쪽의 **＋ Show all modes**를 누르면 바로 모두 열 수 있습니다.

```
┌───────────────────────┬────────────────────────────────────────────────────────────┐
│ ⚕ MedVoiceTrainer     │  [케이스 검색 · Practice focus · Case · Difficulty]          │
│                       │  ▸ Options & practice aids                                 │
│ ⌂ Dashboard           │  ▶ Pre-session Checklist / Phrase Helper                   │
│ PRACTICE              │                                                            │
│   Patient Encounter   │  [대화 텍스트 출력 영역]                                      │
│   Exam & Diagnostic   │  상대방/환자 (파란색)  vs  나 (초록색)                          │
│   Lecture Teach-back  │                                                            │
│   Residency Interview │                                                            │
│   Free English Lounge │  ● Start   ■ End & Analyze   Send turn [Space]   …         │
│   Survival English    │  ⏱ 00:00   대화 차례   🎤 마이크 상태            AI speed ──  │
│   Custom Scenario     │                                                            │
│   Team Communication  │                                                            │
│   Import a Conversation│                                                           │
│   Follow-up Visit     │                                                            │
│ PROGRESS              │                                                            │
│   Session History     │                                                            │
│ ───────────────────── │                                                            │
│ ★ My Mistakes         │                                                            │
│ Pronunciation Lab     │                                                            │
│ Say It                │                                                            │
│ ⚙ Preferences         │                                                            │
│ ? Help                │                                                            │
└───────────────────────┴────────────────────────────────────────────────────────────┘
```

세션이 진행되는 동안에는 케이스 선택 영역이 **연습 중:** 한 줄로 접혀서 대화 창이 넓어집니다.

### 사이드바 하단 메뉴 (예전 메뉴 바를 대체)
- **My Mistakes**: 간격 반복(SRS) 에러 트래커 (연습 드릴 + 전체 실수 목록)
- **Pronunciation Lab**, **Say It**: 집중 말하기 드릴
- **Preferences**: API 키, 음성, 언어, 글자 크기, 고대비, 다크 모드
- **Help**: 사용 방법 / 빠른 둘러보기, **User Guide & Wiki**(이 설명서), 업데이트 확인, 정보

### Session History 단축 조작
세션을 더블클릭(또는 Enter)하면 피드백이 다시 열립니다. 세션을 오른쪽 클릭하면 분석 다시 실행, 케이스 발표, 내보내기, 휴지통 이동 등 모든 작업을 고를 수 있습니다. 파일 내보내기는 **내보내기 ▾**, 에러 트래커·API 비용·휴지통은 **더 보기 ▾**에도 있습니다.

---

## 5. 대시보드 (Dashboard) 활용하기

학습을 시작하면 가장 먼저 보이는 **Dashboard** 탭은 학습자의 다차원 성장 지표를 한눈에 보여줍니다.

* **연속 학습 일수 (Streak)**: 매일 꾸준한 연습을 유도하기 위해 연속 학습 일수를 불꽃 기호(`🔥`)로 표시합니다.
* **학습 및 에러 통계**:
  * **Sessions done**: 완료 후 분석까지 끝마친 세션의 총 횟수.
  * **Errors tracked**: 에러 트래커에 등록된 누적 문법/표현 오류의 개수.
  * **Mastered**: 복습을 통해 완벽히 고친 실수(Mastered)의 개수.
  * **Due now**: 에러 복습 주기(SRS)에 따라 오늘 복습해야 하는 단어 및 문장 개수.
  * **Stubborn**: 3회 이상 연속으로 틀려 고착화 위험이 있는 '고질적인 실수(Leech)'.
* **OET Layman Vocabulary Coverage**:
  * 의사가 환자에게 지나친 전문 의학 용어(Jargon, 예: *syncope*) 대신 쉬운 설명용 일상 표현(Layman terms, 예: *fainting*)을 잘 구사하는지 추적합니다.
  * 내 발화 히스토리에서 감지된 단어들은 **Recently Unlocked(해금)**로 분류되고, 아직 쓰지 못한 표현들은 **Next Goals(Locked)**로 나열되어 암기 및 발화를 자극합니다.
* **Longitudinal Progress**: 
  * 최근 20개 세션 동안의 Grammar, Accuracy, Reasoning, Professionalism, Fluency 점수 변화를 꺾은선 그래프로 시각화합니다.
  * **L1 Interference Chart**: 한국인 IMG가 가장 자주 범하는 문법/어휘 오류 카테고리(관사, 복수형, 동사 시제, 전치사, 어순, 어휘 선택, 콩글리시, 레지스터, 발음 취약 표현 등)를 바 차트로 보여주어 내 언어 습관의 취약점을 정밀 진단합니다.
* **US Clinical English Roadmap**:
  * 학습 기록과 약점 분야(가장 낮은 평균 점수 영역) 및 당일 복습 예정 에러 개수를 종합하여 맞춤형 우선 학습 카드 4종(Foundations, Plain-Language, Register Switching, Clinical Mediation, Survival English 등)을 정밀하게 우선순위 매겨 제시합니다.

---

## 6. 평가 및 진단 모드 (Exam & Diagnostic Mode)

**Exam & Diagnostic** 탭은 실전 시험과 동일한 조건에서 나의 실력을 측정해 볼 수 있는 모드입니다:

* **10분 임상 영어 진단 테스트 (Baseline Diagnostic)**:
  - 진단관(Examiner)의 지시에 따라 4가지 짧은 태스크(환자용 설명, 환자 질문 대처, 45초 SBAR 인계 보고, 레지던시 피드백 질문 답변)를 연속 수행합니다.
  - 진단 결과를 기반으로 학습자의 전체 평균 점수를 CEFR 국제 표준 커뮤니케이션 등급과 대조 매핑합니다:
    - **평균 8.5 이상**: C1 clinical communicator (전문 의사 수준 소통 능력)
    - **평균 7.2 이상**: B2+ clinical communicator (임상 수행 통과 가능 수준)
    - **평균 6.0 이상**: B1-B2 developing communicator (보완 학습 필요 수준)
    - **평균 6.0 미만**: A2-B1 supported communicator (기초 영어 지원 필요 수준)
* **실전 모의고사 유형**:
  - **OSCE**: Mr. Hayes 흉통 환자 병력 청취 (ICE, Red flag 확인 중심).
  - **OET Speaking**: 신규 고혈압 진단 환자 설명 및 상담 시뮬레이션.
  - **Residency**: 미국 내과 프로그램 디렉터와의 피드백 극복 관련 행동 면접.
  - **Ward Round**: 67세 폐렴 환자 차트를 바탕으로 아침 회진 요약 구두 발표(Case presentation) 수행 및 Attending 질문 대처.
* **시험 엄격 규칙**:
  - AI는 중간 피드백이나 점수 힌트를 절대 주지 않고 오직 역할에 충실하게 꼬리 질문을 던집니다.
  - 제한 시간이 존재하며, 학습자가 대화를 마칠 때 "끝마치겠다(would like to end)"고 구두 선언해야 세션이 종료됩니다.
* **점수 신뢰도 배지 (Score Reliability Badge)**:
  - AI가 측정한 평가 점수의 신뢰 등급(**High**, **Medium**, **Low**)과 근거 데이터 비율을 제공합니다:
    - **High**: 누적 단어 수 180단어 이상 및 핵심 체크리스트 검증 증거 비율 75% 이상 확보 시.
    - **Medium**: 단어 수 80단어 이상 및 증거 비율 50% 이상 확보 시.
    - **Low**: 단어 수 80단어 미만(Short transcript 플래그) 또는 증거 자료 50% 미만(Limited checklist evidence 플래그) 시.

---

## 7. 환자 진료 연습 (Patient Encounter)

의료 커뮤니케이션의 핵심인 병력 청취 및 환자 상담을 시뮬레이션합니다.

### 7-1. 케이스 및 모드 설정
* **System**: 진료 과목을 선택합니다 (Cardiology, GI, Pulm, Neuro).
* **Foundations Mode**: 실습 경험이 부족한 저학년이나 초보 IMG를 위한 모드입니다. 임상 추론 대신 오직 **의학 영어 어휘, 라포 형성, 발음, 문장 구사력**만을 평가합니다.
* **Drills**: 소통 스킬 집중 드릴입니다 (공감 반응, 쉬운 용어 설명, 숫자/약어 발음, 돌발 상황 대처, 환자 Redirection 외에 **한국어→영어 메디컬 통역 드릴** 등이 추가 제공됩니다).
* **Practice My Mistakes**: 내가 틀렸던 교정 이력들을 바탕으로 맞춤형 오디오 퀴즈를 생성합니다.
* **Daily Mission (일일 미션)**:
  - 매일 5분간 수행할 가장 효율적인 복습이나 학습을 자동 추천합니다. 신규 유저는 Baseline 진단 모드로, 미해결 에러가 존재할 때는 SRS 복습으로, 취약 지표가 발생했을 때는 해당 지표 맞춤 드릴(예: Accuracy 취약 시 plain-language)로 직접 이동하는 스마트 라우팅을 지원합니다.

### 7-2. 문맥 기반 진행 도움 (`💡 다음 말 도와주세요`)
실시간 대화 중 다음 질문이 떠오르지 않을 때 우측 하단의 **💡 다음 말 도와주세요** 버튼을 클릭하십시오.
* 먼저 환자의 가장 최근 답변에서 자연스럽게 이어지는 질문을 찾고, 없으면 현재 면담 단계에서 아직 확인하지 않은 핵심 항목을 추천합니다. 이전 단계의 한 표현이 음성 인식에서 누락되어도 그 항목에 계속 갇히지 않습니다.
* 화면에는 질문의 목적과 바로 사용할 수 있는 영어 예문이 함께 표시됩니다. 이 기능은 LLM을 추가 호출하지 않는 규칙 기반 도구입니다.
* 환자가 “I take metformin”처럼 명확한 정보를 답하면, 직전 의사 질문의 음성 인식 결과가 불완전해도 해당 영역을 진행한 것으로 보강 판단합니다.
* 상단 **Interview Phase Tracker**의 `✓`는 충분한 증거가 잡힌 단계, `•`는 일부만 확인된 단계, `?`는 후속 단계로 이동했지만 음성 인식상 증거가 잡히지 않은 단계를 뜻합니다.

---

## 8. 강의 티치백 (Lecture Teach-back) — 파인만 학습법

의학 지식을 내 머릿속에 완전히 각인시키기 위해 누군가에게 설명하듯 공부하는 Feynman 테크닉 기반의 탭입니다.

1. **강의 자료 입력**: 요약 노트 텍스트를 입력하거나, 유튜브 의학 강의의 링크를 입력한 후 **`🎬 Fetch YT transcript`** 버튼을 클릭하여 자막을 추출합니다.
2. **AI 요약 (Condense)**: 
  * 자료가 너무 길면 실시간 AI의 콘텍스트 예산을 초과할 수 있습니다. **`✨ Condense (my API key)`**를 눌러 요약본을 생성하거나, **`📋 Copy prompt for my AI`**를 통해 요약 전용 프롬프트를 내 개인 외부 AI 창에 붙여넣어 생성된 요약을 다시 입력창에 붙여넣습니다.
3. **청중 페르소나 선택**:
  * **Oral Exam Professor (viva)**: 깐깐하지만 공정한 구술 시험 교수님입니다. 질문을 하나씩 던지며 꼬리 질문을 통해 지식을 깊이 파고듭니다.
  * **Confused Classmate**: 수업 내용을 잘 따라가지 못하는 동기입니다. 질문에 대해 쉬운 용어로 풀어 설명해 주어야 합니다.
  * **Friendly Tutor**: 실수가 잦은 학생을 친절하게 잡아주는 조교 선생님입니다.
4. **연습 시작**: 마이크로 영어 강의 티칭을 진행합니다. 내 설명 도중에 AI가 자연스러운 질문과 딴지를 던집니다.

---

## 9. 레지던시 인터뷰 연습 (Residency Interview)

미국 내과 레지던시 매치나 해외 취업 인터뷰를 위한 실전 모의 면접입니다.

* **Behavioral**: STAR 기법(Situation, Task, Action, Result)을 준수하여 나의 경험을 조리 있게 서술해야 하는 행동 면접입니다.
* **Clinical**: 임상 증례(Case)를 구두 발표하거나, 위급 상황 대처 방식을 설명하는 논리 면접입니다.
* **IMG-Specific**: 비자 스폰서십, 외국인 의사로서의 강점, Gap year 극복 방안 등 민감하고 중요한 단골 질문을 연습합니다.
* AI Program Director(면접관)가 먼저 질문을 시작하며, 답변의 세부 사항이 부족할 경우 추가 꼬리 질문을 던집니다.

---

## 10. 프리 잉글리시 라운지 (Free English Lounge)

임상 시험의 압박에서 벗어나 일상적인 영어 소통 능력을 기르는 탭입니다.

* **시나리오**: 찬반 토론(debate), 아티클 분석(article), 가벼운 친목 대화(casual), 까다로운 직장 내 갈등 상황(conflict) 등의 테마를 지원합니다.
* **자유 주제 연동**: 유튜브 링크를 붙여넣어 자막을 추출한 뒤, 해당 아티클의 내용을 기반으로 AI와 자유롭게 토론합니다.

---

## 10A. 서바이벌 잉글리시 — 실전 듣기와 말하기

예고 없이 시작되는 평범하고 비의학적인 생활 대화를 연습하는 첫 화면 핵심 탭입니다.

* **랜덤 / 서프라이즈**: 상황을 직접 고르거나 AI의 첫마디가 나오기 전까지 숨길 수 있습니다. 아직 해보지 않은 상황과 조합을 우선적으로 선택합니다.
* **속사포 스몰토크**: 구체적인 일상 질문에 답하는 도중 주제가 예고 없이 바뀝니다.
* **듣기 프로필**: 15개의 최선형 억양 프롬프트, 5가지 전달 방식, 세션마다 바뀌는 유효 AI 목소리를 조합합니다. 실제 억양 구현 정도는 음성 제공자에 따라 달라지며 보장되지 않습니다.
* **보장되는 실제 속도**: 세션 중에도 재생 속도를 **0.5×~2.5×**로 조절합니다. OpenAI Realtime은 문서에 명시된 서버 속도를 1.5×까지 사용하고, 그보다 빠른 배수만 피치를 유지해 로컬 처리합니다. Gemini Live에는 문서화된 속도 필드가 없으므로 짧은 저지연 지터 버퍼를 거쳐 수신 오디오를 즉시 피치 보존 배속합니다. 말하는 도중 바꾼 속도는 다음 턴부터 적용됩니다.
* **귀로만 듣기**: AI 자막은 숨기되 전체 대화는 분석을 위해 안전하게 저장합니다. 꼭 필요할 때만 **마지막 문장 보기**를 누르세요.
* **못 들었을 때의 대응도 실력**: “Sorry?”, “Could you say that again?”처럼 다시 묻거나 이름·숫자를 확인하는 행동을 감점하지 않고 보상합니다.
* **리스닝 랩**: 이 탭의 버튼으로 짧은 세부정보 듣기 시험을 엽니다. 자막을 보기 전에 이름·숫자·시간·가격·방향을 적고 항목별 정답을 확인합니다. 억양과 말하기 속도는 TTS 지시이므로 보장되지는 않지만, 카페·대중교통·복도 울림·전화 효과는 같은 문제에서 동일하게 재현됩니다. 첫 듣기 정답률, 반복·대본 확인, 대처 전략, 응답 시간, 선택적 실생활다움/억양 일치/자연스러움 평가를 저장하고 약한 항목을 다시 배정합니다.

현재 한계와 후속 개발 단계는 `docs/legacy/records/REAL_LIFE_ENGLISH_AUDIT_AND_ROADMAP.md`에 정리되어 있습니다.

---

## 11. 자유 시나리오 연습 (Custom Scenario)

학습자가 원하는 특정 임상 상황이나 면접 질문을 직접 코딩하여 저장하고 불러와 연습할 수 있습니다.
* **Scenario name**: 맞춤 시나리오의 고유 이름.
* **Persona / Context**: AI가 수행할 세밀한 역할 지시문(System prompt).
* **Eval template**: 평가에 사용할 템플릿(예: SPIKES bad-news protocol).
* **Custom eval criteria**: 나만의 특별한 채점 기준 명시.

---

## 12. 피드백 창 완벽 분석

세션이 종료되면 학습자의 강점과 약점을 집중 분석한 피드백 창이 열립니다.

1. **Scores (점수)**:
   * AI의 객관적 평가 점수(0~10점)와 내가 제출한 자기 평가 점수를 시각적으로 대조하여 보여줍니다.
   * 점수 격차(Delta)가 **2.0점 이상** 벌어질 경우, 왜 판단의 차이가 생겼는지 성찰해 볼 수 있도록 노란색 **Reflection Prompt** 카드를 띄워 줍니다.
2. **Fluency (유창성 메트릭스)**:
   * **WPM (Words Per Minute)**: 분당 발화 단어 수 측정. (IMG의 추천 목표 속도인 100~130 WPM 영역과 비교하여 너무 빠르거나 느린지 코칭합니다).
   * **Filler Words**: `um`, `uh`, `like` 등 불필요하게 사용된 추임새 비율을 밀도(%)로 환산하고, 침묵(confident pause)을 사용하는 교정 팁을 제시합니다.
3. **Checklist (체크리스트)**:
   * 진료 가이드라인이나 시나리오 핵심 질문의 수행 여부를 판별합니다.
   * 내가 발화했던 실제 문장들이 **Evidence(근거)** 열에 직접 인용되어 보여지므로 객관적인 학습이 가능합니다.
4. **SOAP Note**:
   * 내 진료 내용을 토대로 AI가 완성해 준 SOAP Note와 케이스의 모범 답안 SOAP Note를 좌우에 나란히(Side-by-side) 배치하여 누락된 의학 정보를 비교 학습합니다.
5. **Corrections (문장 교정)**:
   * 콩글리시, 부자연스러운 문장, 문법 오류를 올바른 표현과 상세한 이유 및 문법 카테고리 태그와 함께 제시합니다.
6. **Shadowing (섀도잉 훈련)**:
   * 내 어색했던 문장들을 시니어 스태프 수준의 고급 의학 영어 문장(Ideal version)으로 재작성하여 제안합니다.
   * **다중 엔진 TTS (Windows 기본 / OpenAI tts-1 / Gemini 오디오 모달리티)**를 통해 원어민의 자연스러운 음성을 즉시 재생하고 따라 소리 내어 말하는(Shadowing) 훈련을 지원합니다.
7. **Summary (종합 피드백)**:
   * 텍스트 형태의 종합 총평과 함께, **`Share Card`** 버튼을 제공하여 개인 식별 정보(환자명 등)가 제거된 깔끔한 성적 요약 카드 이미지를 학습 나눔용으로 생성할 수 있습니다.

---

## 13. AI 튜터와 디버깅 (Debrief with AI Tutor)

피드백 창 하단의 **Debrief with AI Tutor** 버튼을 누르면 나의 든든한 멘토 교수와 1:1 상담 창이 열립니다.

* **소크라테스식 문답법(Socratic dialogue)**: "이 부분이 틀렸으니 고쳐라"라는 단편적 지시 대신, "방금 흉통 환자에게 운동 시 호흡곤란 여부를 물어보지 않았는데, 이것이 감별 진단에 왜 중요할까요?" 등 유도 질문을 던져 학습자가 스스로 실수를 깨닫고 성장할 수 있도록 돕습니다.
* **이력 보존**: 세션마다 나눈 디버깅 대화는 DB에 안전하게 보존되어, 언제든지 탭을 끄고 켠 뒤에도 대화를 이어서 학습할 수 있습니다.

---

## 14. 에러 트래커와 약점 복습 (Error SRS Tracker & Fuzzy Identity)

내가 대화 중 저지른 실수는 휘발되지 않고 시스템에 영구히 저장되어 관리됩니다.

* **Fuzzy Identity 매칭 시스템**:
  * AI가 수정본을 생성할 때 조사나 일부 단어를 미세하게 바꾸더라도 (예: *"check with the pharmacist"* vs. *"consult a pharmacist"*), 로컬 Fuzzy 알고리즘(Jaccard + SequenceMatcher)을 가동하여 **동일한 실수의 반복으로 감지**합니다.
  * 이를 통해 중복을 피하고 고질적인 실수(Leech/Stubborn)를 정확히 판별해냅니다.
* **Spaced Repetition (망각 곡선 복습)**:
  * 에러들은 학습 주기에 따라 복습 예정일이 계산됩니다.
  * 대시보드에서 `▶ Review due errors` 또는 Patient Encounter의 `Practice My Mistakes` 모드를 실행하면, 해당 에러를 입으로 소리 내어 고쳐 말해야 하는 음성 퀴즈가 펼쳐집니다.

---

## 15. 주치의 케이스 발표 연쇄 (Attending Case Presentation Chaining)

환자 문진 능력을 넘어, 진료 내용을 동료 의사 및 상급자에게 체계적으로 구두 요약 및 보고하는 의사의 핵심 능력을 연습합니다 (지연 복습 지원).

1. **Patient Encounter** 탭에서 환자 면담 세션을 완료합니다.
2. **Session History** 탭으로 이동하여 해당 세션을 클릭하고 **`📋 Present Case`** 버튼을 누릅니다.
3. Patient Encounter 탭으로 화면이 이동하며, AI 주치의(Attending)가 대화를 시작합니다: *"의사 선생님, 4번 방 환자 상태를 발표해 주세요."*
4. 학습자는 수집된 정보를 바탕으로 환자 인계 및 구두 발표(Case presentation) 형식(SBAR 또는 SOAP)에 맞춰 입으로 발표를 시작하고, AI 주치의는 발표 내용을 바탕으로 감별 진단 계획, 검사 처방, 환자 교육 방안에 대해 질문을 던집니다.

---

## 16. Anki 카드 & Word 보고서 내보내기

* **Anki `.apkg` 파일 내보내기**:
  * 세션에서 발생한 Corrections가 안키 카드 앞뒷면 형식으로 즉시 저장됩니다. 피드백 창의 **Export Anki** 또는 히스토리 탭에서 내보내기가 가능합니다.
* **Word 보고서 `.docx` 내보내기**:
  * 환자의 병력, 점수, 피드백 요약, SOAP 노트가 담긴 공식 리포트를 Word 파일로 저장합니다. Preferences 메뉴에서 자동 저장을 활성화할 수 있습니다.

---

## 17. API 비용 보고서 및 환경설정

**Preferences** 메뉴를 통해 하드웨어 사양 및 필요 모델을 세밀하게 구성할 수 있습니다:

* **Voice & Feedback (음성 및 피드백)**:
  - 실시간 음성 백엔드(Gemini Live, OpenAI Realtime, Demo) 선택.
  - 사후 분석 피드백 AI 백엔드(Claude, Gemini, OpenAI, Demo) 선택.
  - **하울링 예방 (Echo Prevention)**: AI가 말할 동안 내 마이크 입력 신호를 차단(Mute)하여 스피커 소리가 다시 입력되지 않도록 방지(이어폰이 없을 때 필수 추천).
  - **AI 말하기 속도 (AI Speaking Pace)**: Slow learner, Normal, Fast, Challenge 모드 중 선택하여 미국 병원 현장의 실제 리스닝 속도에 대비.
* **Audio Devices (오디오 장치 설정)**:
  - 입출력 마이크 및 스피커/헤드셋 하드웨어를 직접 선택.
  - **마이크 입력 레벨 바 (Mic Level)**: 실시간 음성 강도를 바 그래프 형태로 시각화. *Tip: 일부 Windows 노트북 사운드 카드 드라이버(WASAPI)가 음성 캡처를 차단할 경우, 기기 목록에서 [MME]가 붙은 드라이버 명칭을 선택하면 해결됩니다.*
  - **스피커 비프 테스트 (Speaker Test)**: 짧은 음원 소리를 재생하여 올바른 출력을 귀로 확인.
* **API Keys**: API 키를 입력하면 자동 마스킹 처리 후 로컬 `.env` 파일에 암호화 보존됩니다.
* **Export & Learning**:
  - Word 보고서 경로, 자동 저장 토글, SOAP 타이핑 필수화 옵션 설정.
  - **모국어 설정 (Native Language)**: 한국어(Korean) 등 모국어에 따른 문법 피드백 최적화 및 맞춤형 통역 드릴 리스트 자동 갱신.
* **Analysis**:
  - **발음 분석 활성화 (Pronunciation Analysis)**: 세션 완료 후 발음 녹음 버퍼를 Gemini API로 전송하여 한국인 취약 발음 교정 피드백 수집 (세션당 약 $0.01 추가).
  - TTS 재생 엔진(Windows, Gemini, OpenAI) 선택.

---

## 18. 자주 묻는 질문 (FAQ) 및 점수 기준표

**Q: 마이크 인식이 안 되며 대답이 없습니다.**
* Windows 설정 → 개인 정보 및 보안 → 마이크 권한을 켜고, Preferences에서 올바른 녹음 장치가 선택되어 있는지 확인해 주세요. 10초 이상 녹음 수치가 0에 가까우면 화면에 마이크 경고 팝업이 출력됩니다.

---

### 📝 평가 항목별 상세 채점 가이드라인 (0-10점)

* **9-10 (원어민/교수 레벨)**: 오류가 전혀 없고, 완벽히 자연스러운 원어민 임상 어휘 구사. 정확하고 안전한 진료 방향 제시. 막힘없는 말하기 속도.
* **7-8 (임상 수행 가능)**: 사소한 문법 오차가 있으나 완벽히 소통 가능. 필수 위험 인자 차단 및 감별 진단 수행.
* **5-6 (보완 필요)**: 일부 구조적인 문법 실수가 잦으며 상대가 귀 기울여야 알아들음. 임상 추론 및 감별이 다소 비체계적임.
* **1-4 (불합격/위험 수준)**: 심각한 의학적 오진이나 위험 사항 미확인. 단어 위주의 발화 혹은 잦은 멈춤으로 정상적인 대화 불가.
