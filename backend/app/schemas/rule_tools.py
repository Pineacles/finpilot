"""Models of the rule preview, apply and suggestion routes of the agent API."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.core.money import MoneyIn, MoneyOut
from app.schemas.agent import MatchFieldName, MatchTypeName


class RuleDraft(BaseModel):
    """A rule that is not saved: where to look, how to match, and optional limits."""

    match_field: MatchFieldName = "counterparty_name"
    match_type: MatchTypeName = "equals"
    pattern: str = Field(min_length=1, max_length=255)
    account_id: str | None = None
    amount_min: MoneyIn | None = None
    amount_max: MoneyIn | None = None


class RulePreviewRequest(BaseModel):
    """Preview a draft (`pattern` and friends) or a saved rule (`rule_id`). `category_id` is the
    category the rule would set; without it the counts are given but there is no `diff_hash`."""

    rule_id: str | None = None
    match_field: MatchFieldName | None = None
    match_type: MatchTypeName | None = None
    pattern: str | None = Field(default=None, min_length=1, max_length=255)
    account_id: str | None = None
    amount_min: MoneyIn | None = None
    amount_max: MoneyIn | None = None
    category_id: str | None = None
    include_auto: bool = True
    sample: int = Field(default=5, ge=0, le=20)

    @model_validator(mode="after")
    def _needs_a_rule(self) -> "RulePreviewRequest":
        if self.rule_id is None and self.pattern is None:
            raise ValueError("give a pattern (a draft rule) or a rule_id (a saved rule)")
        return self


class PreviewRow(BaseModel):
    id: str
    date: dt.date
    merchant: str
    amount: MoneyOut
    currency: str
    category_id: str | None
    category_name: str | None
    category_source: str | None


class Counterparty(BaseModel):
    name: str
    rows: int
    id: str | None = None  # a category id when this lists category candidates


class PreviewCounts(BaseModel):
    matched: int
    uncategorized: int
    auto_categorized: int
    hand_set: int  # never changed
    other_kinds: int  # transfers, settlements, adjustments: never changed
    already_in_category: int  # auto lines that already have the rule's category
    would_change: int  # what "apply to old rows" would change (0 without a category)


class RulePreview(BaseModel):
    allowed: bool  # false: the strict gate would refuse to save this rule
    problems: list[str]
    max_counterparties: int
    counterparty_count: int
    counterparties: list[Counterparty]
    counts: PreviewCounts
    samples: dict[str, list[PreviewRow]]
    category_id: str | None
    category_name: str | None
    include_auto: bool
    diff_hash: str | None  # pass it to apply: it names exactly the lines shown
    note: str


class ApplyRequest(BaseModel):
    diff_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    include_auto: bool = True


class ApplyResult(BaseModel):
    rule_id: str
    category_id: str
    category_name: str | None
    updated: int
    skipped_hand_set: int
    already_in_category: int
    audit_ids: list[int]
    undo_token: str | None = None


class RuleProposal(BaseModel):
    receiver: str
    uncategorized_rows: int
    total: dict[str, MoneyOut]
    first_date: dt.date
    last_date: dt.date
    category_id: str | None  # null when unsure
    category_name: str | None
    confidence: Literal["high", "medium", "unsure"]
    basis: list[str]
    candidates: list[Counterparty]
    rule: RuleDraft | None
    rule_basis: str | None
    rule_ok: bool  # a category is proposed and the strict gate accepts the rule
    problems: list[str]
    covers_all_rows: bool
    preview: RulePreview | None
    sample: list[PreviewRow]


class RuleSuggestions(BaseModel):
    uncategorized_total: int
    unattributable_rows: int  # lines with no receiver name: categorize them one by one
    receivers: int
    scope: str
    items: list[RuleProposal]
    offset: int
    limit: int
    next_offset: int | None = None


class MerchantPreviewRequest(BaseModel):
    """The patterns of a merchant rule as typed in the form (separated by `|`), before saving."""

    patterns: str = Field(min_length=1, max_length=2000)
    default_category_id: str | None = None


class PatternPreview(BaseModel):
    pattern: str
    allowed: bool  # false: a payment channel, saving would be refused
    problems: list[str]
    matched: int
    uncategorized: int
    auto_categorized: int
    hand_set: int  # never changed
    receiver_count: int
    receivers: list[str]  # the biggest few


class MerchantPreview(BaseModel):
    items: list[PatternPreview]
    note: str
