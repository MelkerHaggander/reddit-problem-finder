"""The shapes that pass between the steps: the user's request, the plan and the finished report."""

from __future__ import annotations

from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from rpf.sources import places

Lang = Literal["sv", "en"]
Mode = Literal["validate", "discover"]
Purpose = Literal["general", "business", "product", "understanding"]
Ranking = Literal["combined", "frequency", "severity"]
Kind = Literal["observation", "interpretation", "hypothesis"]


class AnalysisRequest(BaseModel):
    """What the user fills in. Every field except the required one has a default that gives a full analysis."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: Mode
    problem: str = Field("", max_length=4000)
    area: str = Field("", max_length=300)
    audience: str = Field("", max_length=300)
    questions: str = Field("", max_length=2000)
    focus: str = Field("", max_length=300)
    exclude_topics: str = Field("", max_length=500)
    purpose: str = Field("", max_length=300)
    top_n: int = Field(10, ge=1, le=30)
    start: date
    end: date
    source: Literal["forums", "files", "demo"] = "forums"
    # Which of the open sources to read (places.SOURCES). An empty list means all that are ready to use.
    sources: list[Literal["hackernews", "lemmy", "discourse", "github", "reddit"]] = Field([], max_length=20)
    datasets: list[str] = Field([], max_length=200)
    language: Literal["all", "en", "sv"] = "all"
    geo: str = Field("", max_length=200)
    depth: Literal["quick", "standard", "deep"] = "standard"
    sub_mode: Literal["auto", "manual"] = "auto"
    include_subs: list[str] = Field([], max_length=200)
    exclude_subs: list[str] = Field([], max_length=200)
    ranking: Ranking = "combined"
    min_evidence: int = Field(3, ge=1, le=100)
    content: Literal["both", "posts", "comments"] = "both"
    budget_usd: float = Field(2.0, gt=0, le=1000)
    report_language: Lang = "sv"

    @model_validator(mode="before")
    @classmethod
    def _from_before(cls, data: Any) -> Any:
        """Until version 1.1 Reddit was a source of its own."""
        if isinstance(data, dict) and data.get("source") == "reddit":
            return {**data, "source": "forums", "sources": ["reddit"]}
        return data

    @field_validator("include_subs", "exclude_subs")
    @classmethod
    def _places(cls, value: list[str]) -> list[str]:
        out = []
        for name in value:
            if name.strip():
                if not (place := places.parse(name)):
                    raise ValueError("bad_subreddit")
                out.append(place)
        return list(dict.fromkeys(out))

    @model_validator(mode="after")
    def _complete(self) -> AnalysisRequest:
        if self.mode == "validate" and len(self.problem) < 10:
            raise ValueError("problem_missing")
        if self.mode == "discover" and len(self.area) < 2:
            raise ValueError("area_missing")
        if self.start > self.end:
            raise ValueError("period_reversed")
        if self.sub_mode == "manual" and not self.include_subs:
            raise ValueError("manual_without_subreddits")
        return self

    @property
    def start_ts(self) -> int:
        return int(datetime(self.start.year, self.start.month, self.start.day, tzinfo=UTC).timestamp())

    @property
    def end_ts(self) -> int:
        """The last second of the last day."""
        day = datetime(self.end.year, self.end.month, self.end.day, tzinfo=UTC) + timedelta(days=1)
        return int(day.timestamp()) - 1

    def subject(self) -> str:
        return self.problem if self.mode == "validate" else self.area

    def heading(self) -> str:
        """What the analysis is called until it has been planned: the user's own words, with a capital letter first."""
        words = " ".join(self.subject().split())[:120]
        # A name such as iPhone is left as it is.
        return words[:1].upper() + words[1:] if words.split(" ")[0].islower() else words

    def may_choose(self, source: str) -> bool:
        """May the app itself pick forums from this source? Otherwise it reads only those that the user has named."""
        return self.sub_mode == "auto" and (not self.sources or source in self.sources)


def default_period(today: date | None = None, months: int = 12) -> tuple[date, date]:
    """The last months, up to today. Ends on the last day of the month when the day does not exist (29 February)."""
    end = today or datetime.now(UTC).date()
    year, month = divmod(end.year * 12 + end.month - 1 - months, 12)
    return date(year, month + 1, min(end.day, monthrange(year, month + 1)[1])), end


class PlannedSubreddit(BaseModel):
    """A subreddit or any other forum. The old word is kept inside the app, so that saved analyses can be read."""

    name: str
    size: Literal["broad", "focused"]
    why: str


class Plan(BaseModel):
    """How the analysis is carried out. Written by the strong model from the user's own words."""

    title: str
    interpretation: str
    area: str
    audience: str
    purpose_profile: Purpose
    topic_phrases: list[str]
    problem_phrases: list[str]
    search_queries: list[str]
    # The model is asked for "forums".
    subreddits: list[PlannedSubreddit] = Field(validation_alias=AliasChoices("forums", "subreddits"))
    questions: list[str]
    exclude: list[str]


class Claim(BaseModel):
    """One sentence in the report with the evidence it rests on."""

    text: str
    kind: Kind = "observation"
    # Ids of quotes in the same problem, or of problems in the overall part.
    evidence: list[str] = []
    support: Literal["supported", "partly", "unchecked"] = "unchecked"


class Quote(BaseModel):
    id: str
    text: str
    # The quote with the words around it. This is what the models saw when they wrote and checked the claims.
    context: str = ""
    summary: str = ""
    sub: str
    date: str
    link: str = ""
    indirect: bool = False
    opposite: bool = False
    # Which of the dots in ProblemReport.pods wrote it, counted from 0. None when the writer is not counted.
    person: int | None = None


class SeverityPart(BaseModel):
    dim: str
    level: float | None = None
    people: int = 0
    # How many people are at level 1, 2 and 3.
    levels: list[int] = []


class ProblemReport(BaseModel):
    id: str
    rank: int | None = None
    title: str
    definition: str
    kind: Literal["main", "core", "adjacent"] = "core"
    description: list[Claim] = []
    # Counts
    mentions: int = 0
    authors: int = 0
    authors_known: bool = True
    general: int = 0
    discussions: int = 0
    # How many people there would be if the same number of texts had been read on every site. None in older reports.
    balanced: float | None = None
    # Every person once, grouped by discussion, as how hard they are hit: 0 (states no loss) to 3.
    pods: list[list[int]] = []
    subreddits: list[dict[str, Any]] = []
    share_of_read: float = 0.0
    indirect_share: float = 0.0
    opposite: int = 0
    trend: dict[str, Any] = {}
    # Scores, 0 to 100
    frequency: float = 0.0
    severity: float = 0.0
    severity_known: float = 0.0
    severity_parts: list[SeverityPart] = []
    consequences_score: float = 0.0
    spread: float = 0.0
    evidence_factor: float = 1.0
    score: float = 0.0
    parts: dict[str, float] = {}
    evidence_level: Literal["strong", "moderate", "weak", "insufficient"] = "insufficient"
    emotions: list[dict[str, Any]] = []
    sections: dict[str, list[Claim]] = {}
    missing: list[str] = []
    # Every quote that a claim cites, and a few more. Claims refer to them by id within the same problem.
    quotes: list[Quote] = []
    # Other discussions that mention the problem.
    links: list[str] = []
    deep: bool = False
    deep_failed: bool = False


class QaCheck(BaseModel):
    id: str
    ok: bool | None = None
    values: dict[str, Any] = {}


class Report(BaseModel):
    """Everything that the page, the PDF, the Markdown and the JSON file show. The only source for all four."""

    version: int = 1
    id: str
    created: str
    app_version: str
    demo: bool = False
    complete: bool = True
    language: Lang
    title: str
    request: dict[str, Any]
    plan: Plan | None = None
    notices: list[dict[str, Any]] = []
    period: dict[str, Any] = {}
    summary: list[Claim] = []
    verdict: dict[str, Any] | None = None
    answers: list[dict[str, Any]] = []
    problems: list[ProblemReport] = []
    adjacent: list[ProblemReport] = []
    # Ranked problems below the number that the user asked for, and problems with too little evidence to rank.
    more: list[dict[str, Any]] = []
    weak: list[dict[str, Any]] = []
    overall: dict[str, list[Claim]] = {}
    method: dict[str, Any] = {}
    qa: list[QaCheck] = []
    usage: dict[str, Any] = {}
