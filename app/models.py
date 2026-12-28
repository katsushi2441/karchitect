from __future__ import annotations

import os

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


Priority = Literal["P0", "P1", "P2"]
RequirementStatus = Literal["draft", "confirmed", "rejected"]
Stage = Literal["discover", "clarify", "specify", "plan", "design", "review", "ready"]


class FunctionalRequirement(BaseModel):
    id: str
    title: str
    description: str = ""
    priority: Priority = "P1"
    acceptance_criteria: list[str] = Field(default_factory=list)
    status: RequirementStatus = "draft"
    source: str = ""          # どこから来た要望か（議事録の題名と、元の発言）


class NonFunctionalRequirement(BaseModel):
    category: str
    requirement: str
    target: str = ""
    priority: Priority = "P1"
    status: RequirementStatus = "draft"


class EntityField(BaseModel):
    """エンティティ1項目の実装レベルの定義。

    key_fields は項目名の羅列しか持てず、フィールドコード・型・必須・選択肢・
    参照関係を書く場所が無かった。そのため利用者が「実装できる粒度の
    データモデル」を求めても出力できず、LLMが「作成しました」と言うだけで
    中身が消える状態だった(2026-08-03)。すべて任意項目にして、既存プロジェクトの
    requirements_json をそのまま読めるようにしている。
    """

    name: str
    code: str = ""
    type: str = ""
    required: bool = False
    options: list[str] = Field(default_factory=list)
    default: str = ""
    reference: str = ""
    note: str = ""


class DataEntity(BaseModel):
    name: str
    purpose: str = ""
    key_fields: list[str] = Field(default_factory=list)
    fields: list[EntityField] = Field(default_factory=list)
    sensitive: bool = False


class Integration(BaseModel):
    name: str
    purpose: str = ""
    protocol: str = ""
    status: RequirementStatus = "draft"


class FlowStep(BaseModel):
    """業務の流れの1手。だれが・何をして・何が残るか。"""

    actor: str
    action: str
    output: str = ""          # 使う・残る紙やデータ
    condition: str = ""       # 「不備があれば1へ戻る」など


class BusinessFlow(BaseModel):
    id: str = ""
    name: str
    kind: Literal["as_is", "to_be"] = "to_be"      # 今の業務 / 変えたあとの業務
    steps: list[FlowStep] = Field(default_factory=list)
    problem: str = ""         # 今の業務の困りごと
    status: RequirementStatus = "draft"
    source: str = ""


class ScreenItem(BaseModel):
    """画面・帳票の1つ。"""

    id: str = ""
    name: str
    kind: Literal["screen", "report"] = "screen"
    users: list[str] = Field(default_factory=list)
    purpose: str = ""
    items: list[str] = Field(default_factory=list)
    functional_ids: list[str] = Field(default_factory=list)
    status: RequirementStatus = "draft"
    source: str = ""


class SequenceStep(BaseModel):
    frm: str
    to: str
    message: str


class SequenceCase(BaseModel):
    id: str = ""
    name: str
    steps: list[SequenceStep] = Field(default_factory=list)
    status: RequirementStatus = "draft"


class Decision(BaseModel):
    id: str
    topic: str
    decision: str
    rationale: str = ""
    status: Literal["proposed", "confirmed"] = "proposed"
    source: str = ""


class OpenQuestion(BaseModel):
    id: str
    question: str
    category: str = "general"
    importance: Literal["blocking", "important", "optional"] = "important"
    status: Literal["open", "answered", "deferred"] = "open"
    answer: str = ""
    answered_by: str = ""     # "ai"（会話からAIが記入）・"staff"・"customer"
    source: str = ""


class Risk(BaseModel):
    title: str
    impact: str = ""
    mitigation: str = ""


class ArchitectureChoice(BaseModel):
    style: str = ""
    frontend: str = ""
    backend: str = ""
    database: str = ""
    infrastructure: str = ""
    authentication: str = ""


class Requirements(BaseModel):
    project_name: str = ""
    summary: str = ""
    purpose: str = ""
    background: str = ""
    target_users: list[str] = Field(default_factory=list)
    stakeholders: list[str] = Field(default_factory=list)
    user_stories: list[str] = Field(default_factory=list)
    in_scope: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    functional_requirements: list[FunctionalRequirement] = Field(default_factory=list)
    non_functional_requirements: list[NonFunctionalRequirement] = Field(default_factory=list)
    data_entities: list[DataEntity] = Field(default_factory=list)
    integrations: list[Integration] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    risks: list[Risk] = Field(default_factory=list)
    architecture: ArchitectureChoice = Field(default_factory=ArchitectureChoice)
    raw_notes: list[str] = Field(default_factory=list)
    # 1.1.0: 業務の流れ・画面と帳票・処理の順番。会話の AI には書き換えさせない（app/studio.py の専用の入口だけ）
    business_flows: list[BusinessFlow] = Field(default_factory=list)
    screens: list[ScreenItem] = Field(default_factory=list)
    sequences: list[SequenceCase] = Field(default_factory=list)
    flow_notes: list[str] = Field(default_factory=list)      # 議事録から拾った、業務の流れの話
    stage: Stage = "discover"
    revision: int = 1


class ArchitecturePatch(BaseModel):
    """LLMが変更した構成項目だけを返すための差分。"""

    style: str | None = None
    frontend: str | None = None
    backend: str | None = None
    database: str | None = None
    infrastructure: str | None = None
    authentication: str | None = None


class RequirementsPatch(BaseModel):
    """1ターンで変更した要件だけを受け取る。

    リスト項目を変更する場合だけ、その項目の更新後の全内容を返させる。
    None は変更なしを意味し、既存要件を誤って消さない。
    """

    project_name: str | None = None
    summary: str | None = None
    purpose: str | None = None
    background: str | None = None
    target_users: list[str] | None = None
    stakeholders: list[str] | None = None
    user_stories: list[str] | None = None
    in_scope: list[str] | None = None
    out_of_scope: list[str] | None = None
    functional_requirements: list[FunctionalRequirement] | None = None
    non_functional_requirements: list[NonFunctionalRequirement] | None = None
    data_entities: list[DataEntity] | None = None
    integrations: list[Integration] | None = None
    constraints: list[str] | None = None
    assumptions: list[str] | None = None
    decisions: list[Decision] | None = None
    open_questions: list[OpenQuestion] | None = None
    risks: list[Risk] | None = None
    architecture: ArchitecturePatch | None = None
    raw_notes_append: list[str] = Field(default_factory=list)
    stage: Stage | None = None


class ChatTurnDelta(BaseModel):
    """LLM専用の短い応答。完全なRequirementsはPython側で組み立てる。"""

    assistant_message: str = Field(min_length=1, max_length=1200)
    patch: RequirementsPatch = Field(default_factory=RequirementsPatch)
    next_questions: list[str] = Field(default_factory=list, max_length=1)
    changed_summary: list[str] = Field(default_factory=list)


class ChatTurnOutput(BaseModel):
    assistant_message: str
    requirements: Requirements
    next_questions: list[str] = Field(default_factory=list, max_length=1)
    changed_summary: list[str] = Field(default_factory=list)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    initial_idea: str = Field(default="", max_length=5000)
    model: str = Field(default="")


# 会話1発話の上限。設計書やドキュメントの貼り付けを受け付ける場所ではない。
# 長文を丸ごと投げられると要件が肥大し、LLMの再出力が破綻する(2026-08-03)。
MESSAGE_MAX_CHARS = int(os.environ.get("KARCHITECT_MESSAGE_MAX_CHARS", "256"))


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=MESSAGE_MAX_CHARS)


class Message(BaseModel):
    id: int
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: str


class ProjectSummary(BaseModel):
    id: str
    name: str
    stage: Stage
    completeness: int
    model: str
    created_at: str
    updated_at: str


class DesignWarning(BaseModel):
    """LLMではなくコードが検出した設計上の矛盾。"""

    code: str
    severity: Literal["warning", "blocking"] = "warning"
    title: str
    detail: str
    recommendation: str


class PolicyOption(BaseModel):
    label: str
    value: str
    description: str = ""


class PolicyQuestion(BaseModel):
    code: str
    question: str
    options: list[PolicyOption] = Field(default_factory=list)


class NextAction(BaseModel):
    """画面に出す「次にやること」。利用者が魔法の呪文を推測せずに済むようにする。"""

    checklist: list[dict] = Field(default_factory=list)
    missing: list[dict] = Field(default_factory=list)
    advance: dict | None = None
    stage: str = ""
    next_stage: str | None = None


class ProjectDetail(ProjectSummary):
    initial_idea: str
    requirements: Requirements
    messages: list[Message]
    document_markdown: str
    llm_warning: str = ""
    design_warnings: list[DesignWarning] = Field(default_factory=list)
    policy_question: PolicyQuestion | None = None
    next_action: NextAction = Field(default_factory=NextAction)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
