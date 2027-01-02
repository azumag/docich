"""Non-production runtime helpers for the new (input-contract stage) corners.

This module deliberately stays outside the broadcast overlay pipeline.  It makes
the already-fixed corner fixtures consumable by a first runtime layer:

1. load a fixture and validate its input contract;
2. build the structured draft in the section order the corner's design doc
   fixes (``build_draft``);
3. render the overlay payload (``render_overlay``);
4. derive the bounded start -> sections -> end progression frames and the
   single status-overlay entry that has to stay aligned with them
   (``progress_frames`` / ``status_overlay_entry`` / ``validate_status``).

It is passive and offline: no network access, no LLM call, no clock, and no
write outside the process.  It does not claim that production runtime,
production overlay wiring, or production startup are done; a production
adapter is expected to call these pure functions behind its own gates.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path


# World-history keeps its original module-level names for the existing
# mutation tests and any caller that imported them.
REQUIRED_SECTIONS = (
    "currentQuestion",
    "directPrehistory",
    "deeperCauses",
    "turningPoints",
    "multipleRegionPerspectives",
    "lastingImpact",
    "timeline",
    "mapHandling",
    "limitations",
    "uncertainty",
)

LABELS = ("fact", "analysis", "forecast")

# Bounded progression: a corner may not declare an unbounded frame sequence.
MAX_PROGRESS_FRAMES = 48


@dataclass(frozen=True)
class Section:
    """One overlay section: the fixture field, its segment label, its heading."""

    key: str
    label: str
    heading: str


@dataclass(frozen=True)
class CornerRuntimeSpec:
    """Per-corner runtime contract derived from the corner's design doc.

    ``labels is None`` means the fixture itself carries the explicit segment
    labels; otherwise the spec fixes them.
    """

    corner_id: str
    fixture_parts: tuple[str, ...]
    container: str
    title_key: str
    question_key: str
    summary_key: str
    sections: tuple[Section, ...]
    required_fields: tuple[str, ...]
    caveat_keys: tuple[str, ...]
    labels: tuple[str, ...] | None = None


WORLD_HISTORY_SPEC = CornerRuntimeSpec(
    corner_id="world-history",
    fixture_parts=(
        "tests",
        "fixtures",
        "world_history_corner",
        "fixed_world_history_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="currentQuestion",
    summary_key="thirtySecondSummary",
    sections=(
        Section("currentQuestion", "fact", "現在の問い"),
        Section("directPrehistory", "fact", "直接の前史"),
        Section("deeperCauses", "analysis", "さらに遡る要因"),
        Section("turningPoints", "fact", "転換点"),
        Section("multipleRegionPerspectives", "analysis", "複数地域・勢力の視点"),
        Section("lastingImpact", "analysis", "現在まで残った影響"),
        Section("timeline", "fact", "時系列"),
        Section("mapHandling", "fact", "地図の扱い"),
        Section("limitations", "caveat", "限界"),
        Section("uncertainty", "caveat", "不確実性"),
    ),
    required_fields=(
        "title",
        "topicId",
        "currentQuestion",
        "era",
        "region",
        "mapFocus",
        "thirtySecondSummary",
        "oneLineSummary",
        "directPrehistory",
        "deeperCauses",
        "turningPoints",
        "multipleRegionPerspectives",
        "lastingImpact",
        "timeline",
        "mapHandling",
        "labelsPolicy",
        "segmentLabels",
        "limitations",
        "uncertainty",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "url",
        "materialContract",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=LABELS,
)

RESEARCH_PAPER_SPEC = CornerRuntimeSpec(
    corner_id="research-paper",
    fixture_parts=(
        "tests",
        "fixtures",
        "research_paper_corner",
        "fixed_paper_example.json",
    ),
    container="paper",
    title_key="title",
    question_key="researchQuestion",
    summary_key="thirtySecondSummary",
    sections=(
        Section("thirtySecondSummary", "fact", "30秒要約"),
        Section("researchQuestion", "fact", "研究者が調べたこと"),
        Section("priorProblem", "analysis", "従来は何が問題だったのか"),
        Section("novelty", "analysis", "今回何が新しいのか"),
        Section("experimentStrength", "analysis", "実験・データはどの程度強いのか"),
        Section("figureOrSimpleExplanation", "analysis", "図や簡単な例えで見る"),
        Section("limitations", "caveat", "限界 / 注意点"),
        Section("practicalUse", "application", "で、何に使える？"),
        Section("docichApplication", "application", "docich系プロジェクトへの応用"),
    ),
    required_fields=(
        "title",
        "authors",
        "affiliations",
        "field",
        "publishedAt",
        "reviewStatus",
        "url",
        "thirtySecondSummary",
        "researchQuestion",
        "priorProblem",
        "novelty",
        "experimentStrength",
        "figureOrSimpleExplanation",
        "limitations",
        "practicalUse",
        "docichApplication",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
    ),
    caveat_keys=("reviewStatus", "limitations"),
    labels=("fact", "analysis", "caveat", "application"),
)

ENGINEERING_SPEC = CornerRuntimeSpec(
    corner_id="engineering",
    fixture_parts=(
        "tests",
        "fixtures",
        "engineering_structure_principles_corner",
        "fixed_engineering_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="problemStatement",
    summary_key="thirtySecondSummary",
    sections=(
        Section("subjectSystem", "fact", "まず現物を見る"),
        Section("problemStatement", "fact", "問題を定義"),
        Section("principles", "analysis", "原理（必要最小限）"),
        Section("structure", "analysis", "構造（断面・模式図）"),
        Section("inputToMechanismToOutput", "analysis", "入力 → 機構 → 出力"),
        Section("physicalQuantities", "fact", "重要な物理量"),
        Section("failureModes", "caveat", "壊れ方"),
        Section("weakPoints", "caveat", "弱点・想定外状態"),
        Section("safetyDesign", "analysis", "安全・冗長設計"),
        Section("tradeoffs", "analysis", "技術的トレードオフ"),
        Section("limitations", "caveat", "限界・未検証点"),
    ),
    required_fields=(
        "title",
        "topicId",
        "subjectSystem",
        "operatingEnvironment",
        "thirtySecondSummary",
        "oneLineSummary",
        "problemStatement",
        "principles",
        "structure",
        "inputToMechanismToOutput",
        "physicalQuantities",
        "failureModes",
        "weakPoints",
        "safetyDesign",
        "tradeoffs",
        "limitations",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
    ),
    caveat_keys=("limitations",),
    labels=("fact", "analysis", "caveat"),
)

INFORMATION_ENGINEERING_SPEC = CornerRuntimeSpec(
    corner_id="information_engineering",
    fixture_parts=(
        "tests",
        "fixtures",
        "information_engineering_corner",
        "fixed_information_engineering_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="mechanismTheme",
    summary_key="thirtySecondSummary",
    sections=(
        Section("mechanismTheme", "fact", "今日のテーマ"),
        Section("problemContext", "fact", "問題とワークロード"),
        Section("requirementsAndConstraints", "fact", "要求と制約"),
        Section("naiveApproach", "fact", "素朴な方法"),
        Section("mechanismAndPrinciples", "analysis", "情報工学上の仕組み"),
        Section("implementationExample", "analysis", "実装例"),
        Section("failureModes", "caveat", "失敗すると何が起きるか"),
        Section("tradeoffs", "analysis", "性能・安全・複雑さのトレードオフ"),
        Section("limitations", "caveat", "限界・未検証点"),
    ),
    required_fields=(
        "title",
        "topicId",
        "mechanismTheme",
        "problemContext",
        "thirtySecondSummary",
        "oneLineSummary",
        "requirementsAndConstraints",
        "naiveApproach",
        "mechanismAndPrinciples",
        "implementationExample",
        "failureModes",
        "tradeoffs",
        "limitations",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "materialContract",
        "sourceAccessNote",
    ),
    caveat_keys=("limitations",),
    labels=("fact", "analysis", "caveat"),
)

ELECTRONICS_SPEC = CornerRuntimeSpec(
    corner_id="electronics",
    fixture_parts=(
        "tests",
        "fixtures",
        "electronics_corner",
        "fixed_electronics_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="electricalTheme",
    summary_key="thirtySecondSummary",
    sections=(
        Section("electricalTheme", "fact", "今日のテーマ"),
        Section("requirementsAndConstraints", "fact", "要求と制約"),
        Section("inputOutput", "fact", "入力と出力"),
        Section("electricalPrinciples", "analysis", "電気的原理"),
        Section("circuitTopology", "analysis", "回路・デバイス構造"),
        Section("lossesNoiseThermal", "analysis", "損失・ノイズ・熱"),
        Section("failureModesAndProtection", "caveat", "故障モードと保護"),
        Section("designRationale", "analysis", "なぜこの設計か"),
        Section("tradeoffs", "analysis", "設計上のトレードオフ"),
        Section("limitations", "caveat", "限界・未検証点"),
    ),
    required_fields=(
        "title",
        "topicId",
        "electricalTheme",
        "requirementsAndConstraints",
        "thirtySecondSummary",
        "oneLineSummary",
        "inputOutput",
        "electricalPrinciples",
        "circuitTopology",
        "lossesNoiseThermal",
        "failureModesAndProtection",
        "designRationale",
        "tradeoffs",
        "limitations",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "caveat"),
)

ARCHITECTURE_SPEC = CornerRuntimeSpec(
    corner_id="architecture",
    fixture_parts=(
        "tests",
        "fixtures",
        "architecture_corner",
        "fixed_architecture_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="buildingTheme",
    summary_key="thirtySecondSummary",
    sections=(
        Section("buildingTheme", "fact", "今日の建物・テーマ"),
        Section("requirementsAndConstraints", "fact", "要求条件と制約"),
        Section("structureAndMaterials", "analysis", "構造・材料"),
        Section("seismicSafety", "analysis", "耐震・免震と安全"),
        Section("buildingEquipment", "analysis", "設備（空調・給排水・電気等）"),
        Section("circulationAndUse", "analysis", "動線と使われ方"),
        Section("constructionMethod", "analysis", "施工方法"),
        Section("designRationale", "analysis", "なぜこの設計になったか"),
        Section("limitations", "caveat", "限界・未検証点"),
    ),
    required_fields=(
        "title",
        "topicId",
        "buildingTheme",
        "siteContext",
        "thirtySecondSummary",
        "oneLineSummary",
        "requirementsAndConstraints",
        "structureAndMaterials",
        "seismicSafety",
        "buildingEquipment",
        "circulationAndUse",
        "constructionMethod",
        "designRationale",
        "limitations",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "materialContract",
        "sourceAccessNote",
    ),
    caveat_keys=("limitations",),
    labels=("fact", "analysis", "caveat"),
)

MERIKEN_ECONOMICS_SPEC = CornerRuntimeSpec(
    corner_id="meriken-economics",
    fixture_parts=(
        "tests",
        "fixtures",
        "meriken_economics_corner",
        "fixed_meriken_economics_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="todayQuestion",
    summary_key="thirtySecondSummary",
    sections=(
        Section("todayQuestion", "fact", "今日の問い"),
        Section("merikenView", "analysis", "メリケンの見方"),
        Section("economicModel", "analysis", "経済学上のモデル"),
        Section("dataEvidence", "fact", "データ/実証"),
        Section("counterArguments", "analysis", "反対論・条件"),
        Section("distributionalImpact", "analysis", "誰が得て誰が負担するか"),
        Section("newsApplication", "forecast", "現実のニュースへの適用"),
    ),
    required_fields=(
        "title",
        "topicId",
        "todayQuestion",
        "merikenView",
        "economicModel",
        "dataEvidence",
        "counterArguments",
        "distributionalImpact",
        "newsApplication",
        "thirtySecondSummary",
        "oneLineSummary",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "figureOrDiagram",
        "youtubeIndependentDraft",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)

MERIKEN_BUSINESS_SPEC = CornerRuntimeSpec(
    corner_id="meriken-business",
    fixture_parts=(
        "tests",
        "fixtures",
        "meriken_business_corner",
        "fixed_meriken_business_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="businessQuestion",
    summary_key="thirtySecondSummary",
    sections=(
        Section("businessQuestion", "fact", "今日の問い"),
        Section("merikenView", "analysis", "メリケンの見方"),
        Section("customer", "fact", "顧客は誰か"),
        Section("offering", "fact", "何を売るか"),
        Section("revenueModel", "analysis", "どう課金するか"),
        Section("costStructure", "fact", "主なコスト"),
        Section("competitiveAdvantage", "analysis", "競争優位・moat"),
        Section("unitEconomics", "analysis", "ユニットエコノミクス"),
        Section("scalingDynamics", "forecast", "成長すると何が変わるか"),
        Section("vulnerabilities", "caveat", "弱点・規制・競合"),
        Section("counterArguments", "analysis", "反対論・制約"),
        Section("stakeholderImpact", "analysis", "ステークホルダー影響"),
        Section("newsApplication", "forecast", "現実のニュースへの適用"),
    ),
    required_fields=(
        "title",
        "topicId",
        "businessQuestion",
        "merikenView",
        "customer",
        "offering",
        "revenueModel",
        "costStructure",
        "competitiveAdvantage",
        "unitEconomics",
        "scalingDynamics",
        "vulnerabilities",
        "counterArguments",
        "stakeholderImpact",
        "newsApplication",
        "thirtySecondSummary",
        "oneLineSummary",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "figureOrDiagram",
        "youtubeIndependentDraft",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)

MEGA_INFRASTRUCTURE_SPEC = CornerRuntimeSpec(
    corner_id="mega-infrastructure",
    fixture_parts=(
        "tests",
        "fixtures",
        "mega_infrastructure_corner",
        "fixed_mega_infrastructure_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="infrastructureTheme",
    summary_key="thirtySecondSummary",
    sections=(
        Section("infrastructureTheme", "fact", "今日のインフラ"),
        Section("whatItSupports", "fact", "何を支えるインフラか"),
        Section("demand", "fact", "需要と必要能力"),
        Section("geographyAndSite", "fact", "地理・立地条件"),
        Section("scaleAndCapacity", "fact", "規模と能力"),
        Section("structureAndMethod", "analysis", "構造と工法"),
        Section("operation", "analysis", "運用"),
        Section("bottleneck", "analysis", "ボトルネック"),
        Section("redundancy", "analysis", "冗長性"),
        Section("failureAndDisaster", "analysis", "故障・災害時の挙動"),
        Section("maintenanceAndRenewal", "analysis", "保守・更新"),
        Section("socialEconomicImpact", "analysis", "社会・経済への影響"),
    ),
    required_fields=(
        "title",
        "topicId",
        "infrastructureTheme",
        "whatItSupports",
        "demand",
        "geographyAndSite",
        "scaleAndCapacity",
        "structureAndMethod",
        "operation",
        "bottleneck",
        "redundancy",
        "failureAndDisaster",
        "maintenanceAndRenewal",
        "socialEconomicImpact",
        "thirtySecondSummary",
        "oneLineSummary",
        "requirementsAndConstraints",
        "mapAndDiagramHandling",
        "labelsPolicy",
        "segmentLabels",
        "limitations",
        "uncertainty",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "materialContract",
        "sourceAccessNote",
        "url",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)


PHYSICS_SPEC = CornerRuntimeSpec(
    corner_id="physics",
    fixture_parts=(
        "tests",
        "fixtures",
        "physics_corner",
        "fixed_physics_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="todaysQuestion",
    summary_key="thirtySecondSummary",
    sections=(
        Section("todaysQuestion", "fact", "今日の問い"),
        Section("intuitivePrediction", "fact", "直感の予想"),
        Section("observedPhenomenon", "fact", "実際に観測される現象"),
        Section("physicalLaw", "fact", "物理法則"),
        Section("formulaAndModel", "analysis", "最も単純な式・モデル"),
        Section("experimentAndTechnologyApplication", "analysis", "実験と技術応用"),
        Section("intuitionFailurePoint", "analysis", "直感が外れる点"),
    ),
    required_fields=(
        "title",
        "topicId",
        "physicsField",
        "todaysQuestion",
        "intuitivePrediction",
        "observedPhenomenon",
        "physicalLaw",
        "formulaAndModel",
        "experimentAndTechnologyApplication",
        "intuitionFailurePoint",
        "thirtySecondSummary",
        "oneLineSummary",
        "requirementsAndConstraints",
        "figureAndFormulaHandling",
        "formulaEntries",
        "labelsPolicy",
        "segmentLabels",
        "limitations",
        "uncertainty",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "url",
        "materialContract",
        "sourceAccessNote",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)
ENGLISH_SPEC = CornerRuntimeSpec(
    corner_id="english",
    fixture_parts=(
        "tests",
        "fixtures",
        "english_corner",
        "fixed_english_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="todayExample",
    summary_key="thirtySecondSummary",
    sections=(
        Section("todayExample", "fact", "今日の実例"),
        Section("keyPhrases", "fact", "キーフレーズ"),
        Section("meaning", "analysis", "意味"),
        Section("grammarUsage", "analysis", "文法・用法"),
        Section("nuance", "analysis", "ニュアンス"),
        Section("differenceFromSimilar", "analysis", "類似表現との違い"),
        Section("alternativeExample", "application", "もう一つの自然な例文"),
        Section("sourceMaterialBrief", "fact", "出典素材の概要"),
    ),
    required_fields=(
        "title",
        "topicId",
        "sourceType",
        "sourceTitle",
        "url",
        "publishedDate",
        "domainCategory",
        "todayExample",
        "thirtySecondSummary",
        "oneLineSummary",
        "sourceMaterialBrief",
        "keyPhrases",
        "keyExpressions",
        "meaning",
        "grammarUsage",
        "nuance",
        "similarExpressions",
        "differenceFromSimilar",
        "alternativeExample",
        "limitations",
        "uncertainty",
        "citationKeepUrl",
        "citationRange",
        "quotePolicy",
        "shortQuote",
        "primarySources",
        "sourcePriority",
        "figureOrDiagram",
        "youtubeIndependentDraft",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "application"),
)

INTERNATIONAL_POLITICS_SPEC = CornerRuntimeSpec(
    corner_id="international-politics",
    fixture_parts=(
        "tests",
        "fixtures",
        "international_politics_corner",
        "fixed_international_politics_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="whatHappened",
    summary_key="thirtySecondSummary",
    sections=(
        Section("whatHappened", "fact", "何が起きたか"),
        Section("partyClaims", "fact", "当事者の主張"),
        Section("institutionalLegalPosition", "analysis", "制度・国際法上の位置づけ"),
        Section("historicalBackground", "analysis", "歴史的背景"),
        Section("geoEconomicSecurityConditions", "analysis", "地理・経済・安全保障条件"),
        Section("keyDisputes", "analysis", "主要な争点"),
        Section("japanImpact", "analysis", "日本への影響"),
        Section("indicatorsAndEvents", "forecast", "見るべき指標・イベント"),
    ),
    required_fields=(
        "title",
        "topicId",
        "eventDate",
        "geography",
        "actors",
        "thirtySecondSummary",
        "oneLineSummary",
        "whatHappened",
        "partyClaims",
        "institutionalLegalPosition",
        "historicalBackground",
        "geoEconomicSecurityConditions",
        "keyDisputes",
        "opposingViewpoints",
        "japanImpact",
        "indicatorsAndEvents",
        "labelsPolicy",
        "segmentLabels",
        "limitations",
        "uncertainty",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "url",
        "materialContract",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)

GEOGRAPHY_WORLD_SPEC = CornerRuntimeSpec(
    corner_id="geography-world",
    fixture_parts=(
        "tests",
        "fixtures",
        "geography_world_corner",
        "fixed_geography_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="mapFocus",
    summary_key="thirtySecondSummary",
    sections=(
        Section("mapFocus", "fact", "地図"),
        Section("terrainClimate", "fact", "地形と気候"),
        Section("population", "fact", "人口"),
        Section("resources", "fact", "資源"),
        Section("transportRoutes", "fact", "交通路"),
        Section("industry", "fact", "産業"),
        Section("historyPoliticsImpact", "analysis", "歴史・政治への影響"),
        Section("currentMeaning", "analysis", "現在の意味"),
    ),
    required_fields=(
        "title",
        "topicId",
        "region",
        "mapFocus",
        "mapSpec",
        "thirtySecondSummary",
        "oneLineSummary",
        "terrainClimate",
        "population",
        "resources",
        "transportRoutes",
        "industry",
        "historyPoliticsImpact",
        "currentMeaning",
        "mapHandling",
        "labelsPolicy",
        "segmentLabels",
        "limitations",
        "uncertainty",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "url",
    ),
    caveat_keys=("mapHandling", "limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)


MATHEMATICS_SPEC = CornerRuntimeSpec(
    corner_id="math",
    fixture_parts=(
        "tests",
        "fixtures",
        "math_corner",
        "fixed_math_example.json",
    ),
    container="topic",
    title_key="title",
    question_key="todaysQuestion",
    summary_key="thirtySecondSummary",
    sections=(
        Section("todaysQuestion", "fact", "今日の問い"),
        Section("intuitivePrediction", "fact", "直感の予想"),
        Section("observedPhenomenon", "fact", "実際に観測される現象"),
        Section("smallExample", "fact", "小さい例で確かめる"),
        Section("mathematicalModel", "analysis", "数学的モデル"),
        Section("generalization", "analysis", "一般化"),
        Section("realWorldApplication", "analysis", "実世界への応用"),
        Section("intuitiveSummary", "analysis", "直感的なまとめ"),
    ),
    required_fields=(
        "title",
        "topicId",
        "mathField",
        "mathematicsField",
        "todaysQuestion",
        "intuitivePrediction",
        "observedPhenomenon",
        "smallExample",
        "mathematicalPrinciple",
        "mathematicalModel",
        "mathematicalLaw",
        "formulaAndModel",
        "generalization",
        "experimentAndTechnologyApplication",
        "application",
        "realWorldApplication",
        "intuitionFailurePoint",
        "intuitiveSummary",
        "thirtySecondSummary",
        "oneLineSummary",
        "requirementsAndConstraints",
        "formulaEntries",
        "figureAndFormulaHandling",
        "labelsPolicy",
        "segmentLabels",
        "limitations",
        "uncertainty",
        "figureOrDiagram",
        "youtubeIndependentDraft",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "url",
        "materialContract",
        "sourceAccessNote",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast"),
)


AI_CIVILIZATION_OBSERVER_SPEC = CornerRuntimeSpec(
    corner_id="ai-civilization-observer",
    fixture_parts=(
        "tests",
        "fixtures",
        "ai_civilization_observer",
        "fixed_observer_example.json",
    ),
    container="observation",
    title_key="title",
    question_key="question",
    summary_key="summary",
    sections=(
        # ドキュメンタリー順（2026-12-27 オーナー依頼）: あらすじ→出来事→
        # 主役→地図の物語経路を先に、テレメトリーを後に置く。
        Section("previousEpisode", "fact", "前回のあらすじ"),
        Section("whatChanged", "fact", "前回からの変化"),
        Section("topics", "fact", "今回の出来事"),
        Section("individualSpotlights", "fact", "今日の主役"),
        Section("worldMap", "fact", "世界の簡易地図"),
        Section("haloWorldMap", "fact", "周辺を含む合成地図"),
        Section("predictionReview", "fact", "前回の自動観測条件"),
        Section("weeklySummary", "fact", "直近7日の観測まとめ"),
        Section("longTermChronicle", "fact", "長期文明史年表"),
        Section("currentMetrics", "fact", "世界の主要指標"),
        Section("resourceCensus", "fact", "資源・食料 census"),
        Section("whyItMatters", "analysis", "なぜ重要か"),
        Section("nextFocus", "forecast", "次回の注目点"),
        Section("limitations", "caveat", "観測の限界"),
        Section("uncertainty", "caveat", "不確実性"),
    ),
    required_fields=(
        "title",
        "topicId",
        "question",
        "summary",
        "previousEpisode",
        "currentMetrics",
        "resourceCensus",
        "individualSpotlights",
        "worldMap",
        "haloWorldMap",
        "predictionReview",
        "weeklySummary",
        "longTermChronicle",
        "whatChanged",
        "topics",
        "whyItMatters",
        "nextFocus",
        "limitations",
        "uncertainty",
        "labelsPolicy",
        "segmentLabels",
        "primarySources",
        "sourcePriority",
        "citationKeepUrl",
        "url",
        "materialContract",
        "sourceAccessNote",
    ),
    caveat_keys=("limitations", "uncertainty"),
    labels=("fact", "analysis", "forecast", "caveat"),
)


CORNER_SPECS = {
    AI_CIVILIZATION_OBSERVER_SPEC.corner_id: AI_CIVILIZATION_OBSERVER_SPEC,
    WORLD_HISTORY_SPEC.corner_id: WORLD_HISTORY_SPEC,
    RESEARCH_PAPER_SPEC.corner_id: RESEARCH_PAPER_SPEC,
    ENGINEERING_SPEC.corner_id: ENGINEERING_SPEC,
    INFORMATION_ENGINEERING_SPEC.corner_id: INFORMATION_ENGINEERING_SPEC,
    ELECTRONICS_SPEC.corner_id: ELECTRONICS_SPEC,
    ARCHITECTURE_SPEC.corner_id: ARCHITECTURE_SPEC,
    MERIKEN_ECONOMICS_SPEC.corner_id: MERIKEN_ECONOMICS_SPEC,
    MERIKEN_BUSINESS_SPEC.corner_id: MERIKEN_BUSINESS_SPEC,
    INTERNATIONAL_POLITICS_SPEC.corner_id: INTERNATIONAL_POLITICS_SPEC,
    PHYSICS_SPEC.corner_id: PHYSICS_SPEC,
    ENGLISH_SPEC.corner_id: ENGLISH_SPEC,
    GEOGRAPHY_WORLD_SPEC.corner_id: GEOGRAPHY_WORLD_SPEC,
    MEGA_INFRASTRUCTURE_SPEC.corner_id: MEGA_INFRASTRUCTURE_SPEC,
    MATHEMATICS_SPEC.corner_id: MATHEMATICS_SPEC,
}


class CornerRuntimeError(ValueError):
    """Invalid fixture, unknown corner, or an inconsistent overlay frame set."""


MAP_MARKER_KINDS = {"city", "port", "chokepoint", "resource", "landmark"}
MAP_ROUTE_KINDS = {"sea", "land", "canal", "river", "corridor"}
MAP_ZONE_KINDS = {"mountain", "climate", "resource", "border"}
MAX_MAP_MARKERS = 8
MAX_MAP_ROUTES = 5
MAX_MAP_ZONES = 4
OBSERVER_MAP_VISUAL_MAX_WIDTH = 64
OBSERVER_MAP_VISUAL_MAX_HEIGHT = 32
OBSERVER_MAP_VISUAL_TERRAIN = frozenset("~.T^?")
OBSERVER_MAP_VISUAL_STRUCTURES = frozenset("CSMW#")
OBSERVER_MAP_VISUAL_AGENTS = frozenset("Aa")
OBSERVER_MAP_VISUAL_MARKERS = frozenset("123")
MAX_OBSERVER_MAP_VISUAL_MARKERS = 8
MAX_OBSERVER_NARRATION_CHARS = 500
MAX_OBSERVER_MAP_VISUAL_NARRATION = MAX_OBSERVER_NARRATION_CHARS
OBSERVER_NARRATION_KEYS = (
    "summaryNarration",
    "previousEpisodeNarration",
    "currentMetricsNarration",
    "resourceCensusNarration",
    "individualSpotlightsNarration",
    "worldMapNarration",
    "haloWorldMapNarration",
    "predictionReviewNarration",
    "weeklySummaryNarration",
    "longTermChronicleNarration",
    "whatChangedNarration",
    "topicsNarration",
    "whyItMattersNarration",
    "nextFocusNarration",
    "limitationsNarration",
    "uncertaintyNarration",
    "endNarration",
)


def _map_number(value, minimum: float, maximum: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise CornerRuntimeError("mapSpec contains a non-finite coordinate")
    number = float(value)
    if not minimum <= number <= maximum:
        raise CornerRuntimeError("mapSpec coordinate is outside the geographic range")
    return number


def _map_label(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 80:
        raise CornerRuntimeError("mapSpec label is invalid")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise CornerRuntimeError("mapSpec label contains control characters")
    lowered = value.lower()
    if "https://" in lowered or "http://" in lowered:
        raise CornerRuntimeError("mapSpec label must not contain a URL")
    return value


def validate_map_spec(value) -> dict:
    """Validate and normalize the bounded offline-map overlay contract.

    The fixture/runtime schema uses ``[lat, lon]`` for centers and route
    points, and GeoJSON-style ``[minLon, minLat, maxLon, maxLat]`` for bbox.
    """

    if not isinstance(value, dict):
        raise CornerRuntimeError("geography mapSpec must be an object")
    required = {"center", "bbox", "markers", "routes", "zones"}
    if set(value) != required:
        raise CornerRuntimeError("geography mapSpec keys do not match the fixed schema")

    center = value["center"]
    if not isinstance(center, (list, tuple)) or len(center) != 2:
        raise CornerRuntimeError("geography mapSpec center is invalid")
    center_out = [
        _map_number(center[0], -90.0, 90.0),
        _map_number(center[1], -180.0, 180.0),
    ]

    bbox = value["bbox"]
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise CornerRuntimeError("geography mapSpec bbox is invalid")
    bbox_out = [
        _map_number(bbox[0], -180.0, 180.0),
        _map_number(bbox[1], -90.0, 90.0),
        _map_number(bbox[2], -180.0, 180.0),
        _map_number(bbox[3], -90.0, 90.0),
    ]
    if not bbox_out[0] < bbox_out[2] or not bbox_out[1] < bbox_out[3]:
        raise CornerRuntimeError("geography mapSpec bbox corners are inverted")
    if not (bbox_out[1] <= center_out[0] <= bbox_out[3]
            and bbox_out[0] <= center_out[1] <= bbox_out[2]):
        raise CornerRuntimeError("geography mapSpec center is outside bbox")

    markers = value["markers"]
    routes = value["routes"]
    zones = value["zones"]
    if not isinstance(markers, (list, tuple)) or len(markers) > MAX_MAP_MARKERS:
        raise CornerRuntimeError("geography mapSpec markers exceed the bounded schema")
    if not isinstance(routes, (list, tuple)) or len(routes) > MAX_MAP_ROUTES:
        raise CornerRuntimeError("geography mapSpec routes exceed the bounded schema")
    if not isinstance(zones, (list, tuple)) or len(zones) > MAX_MAP_ZONES:
        raise CornerRuntimeError("geography mapSpec zones exceed the bounded schema")

    markers_out = []
    for marker in markers:
        if not isinstance(marker, dict) or set(marker) != {"label", "lat", "lon", "kind"}:
            raise CornerRuntimeError("geography mapSpec marker is invalid")
        if marker["kind"] not in MAP_MARKER_KINDS:
            raise CornerRuntimeError("geography mapSpec marker kind is invalid")
        markers_out.append({
            "label": _map_label(marker["label"]),
            "lat": _map_number(marker["lat"], -90.0, 90.0),
            "lon": _map_number(marker["lon"], -180.0, 180.0),
            "kind": marker["kind"],
        })

    routes_out = []
    for route in routes:
        if not isinstance(route, dict) or set(route) != {"label", "points", "kind"}:
            raise CornerRuntimeError("geography mapSpec route is invalid")
        if route["kind"] not in MAP_ROUTE_KINDS:
            raise CornerRuntimeError("geography mapSpec route kind is invalid")
        points = route["points"]
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CornerRuntimeError("geography mapSpec route points are invalid")
        points_out = []
        for point in points:
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise CornerRuntimeError("geography mapSpec route point is invalid")
            points_out.append([
                _map_number(point[0], -90.0, 90.0),
                _map_number(point[1], -180.0, 180.0),
            ])
        routes_out.append({
            "label": _map_label(route["label"]),
            "points": points_out,
            "kind": route["kind"],
        })

    zones_out = []
    for zone in zones:
        if not isinstance(zone, dict) or set(zone) != {"label", "lat", "lon", "radiusKm", "kind"}:
            raise CornerRuntimeError("geography mapSpec zone is invalid")
        if zone["kind"] not in MAP_ZONE_KINDS:
            raise CornerRuntimeError("geography mapSpec zone kind is invalid")
        radius = _map_number(zone["radiusKm"], 0.0, math.inf)
        if radius <= 0:
            raise CornerRuntimeError("geography mapSpec zone radius is invalid")
        zones_out.append({
            "label": _map_label(zone["label"]),
            "lat": _map_number(zone["lat"], -90.0, 90.0),
            "lon": _map_number(zone["lon"], -180.0, 180.0),
            "radiusKm": radius,
            "kind": zone["kind"],
        })

    return {
        "center": center_out,
        "bbox": bbox_out,
        "markers": markers_out,
        "routes": routes_out,
        "zones": zones_out,
    }


def validate_observer_map_visual(value) -> dict:
    """Validate the bounded grid layers rendered by the AI-civ observer view."""

    if not isinstance(value, dict):
        raise CornerRuntimeError("observer map visual must be an object")
    required = {
        "schemaVersion", "width", "height", "terrain",
        "structures", "agents", "markers",
    }
    if set(value) != required:
        raise CornerRuntimeError("observer map visual keys do not match the fixed schema")
    if value["schemaVersion"] != 1:
        raise CornerRuntimeError("observer map visual schemaVersion is invalid")
    width = value["width"]
    height = value["height"]
    if (type(width) is not int or isinstance(width, bool)
            or not 1 <= width <= OBSERVER_MAP_VISUAL_MAX_WIDTH):
        raise CornerRuntimeError("observer map visual width is invalid")
    if (type(height) is not int or isinstance(height, bool)
            or not 1 <= height <= OBSERVER_MAP_VISUAL_MAX_HEIGHT):
        raise CornerRuntimeError("observer map visual height is invalid")
    terrain = value["terrain"]
    if not isinstance(terrain, list) or len(terrain) != height:
        raise CornerRuntimeError("observer map visual terrain rows are invalid")
    terrain_out = []
    for row in terrain:
        if (not isinstance(row, str) or len(row) != width
                or any(ch not in OBSERVER_MAP_VISUAL_TERRAIN for ch in row)):
            raise CornerRuntimeError("observer map visual terrain row is invalid")
        terrain_out.append(row)

    def point_rows(key, symbols, *, limit):
        rows = value[key]
        if not isinstance(rows, list) or len(rows) > limit:
            raise CornerRuntimeError(f"observer map visual {key} are invalid")
        out = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != 3:
                raise CornerRuntimeError(f"observer map visual {key} entry is invalid")
            x, y, symbol = row
            if (type(x) is not int or isinstance(x, bool) or not 0 <= x < width
                    or type(y) is not int or isinstance(y, bool) or not 0 <= y < height):
                raise CornerRuntimeError(f"observer map visual {key} position is invalid")
            if not isinstance(symbol, str) or symbol not in symbols:
                raise CornerRuntimeError(f"observer map visual {key} symbol is invalid")
            out.append([x, y, symbol])
        return out

    cells = width * height
    return {
        "schemaVersion": 1,
        "width": width,
        "height": height,
        "terrain": terrain_out,
        "structures": point_rows("structures", OBSERVER_MAP_VISUAL_STRUCTURES, limit=cells),
        "agents": point_rows("agents", OBSERVER_MAP_VISUAL_AGENTS, limit=cells),
        "markers": point_rows("markers", OBSERVER_MAP_VISUAL_MARKERS, limit=MAX_OBSERVER_MAP_VISUAL_MARKERS),
    }


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def spec_for(corner_id: str) -> CornerRuntimeSpec:
    spec = CORNER_SPECS.get(corner_id)
    if spec is None:
        raise CornerRuntimeError(f"unknown corner runtime spec: {corner_id}")
    return spec


def fixture_path(corner_id: str, root: Path | None = None) -> Path:
    root = root or repo_root()
    spec = spec_for(corner_id)
    return root.joinpath(*spec.fixture_parts)


def _resolve_spec(data: dict, corner_id: str | None) -> CornerRuntimeSpec:
    if corner_id is None:
        corner_id = data.get("corner")
    if not isinstance(corner_id, str) or not corner_id:
        raise CornerRuntimeError("corner fixture must declare a corner id")
    spec = spec_for(corner_id)
    if data.get("corner") != corner_id:
        raise CornerRuntimeError(
            f"corner fixture id {data.get('corner')!r} does not match spec {corner_id!r}"
        )
    return spec


def _container(data: dict, spec: CornerRuntimeSpec) -> dict:
    value = data.get(spec.container)
    if not isinstance(value, dict):
        raise CornerRuntimeError(
            f"corner fixture must contain a {spec.container} object"
        )
    if spec.corner_id == "geography-world":
        validate_map_spec(value.get("mapSpec"))
    if spec.corner_id == "ai-civilization-observer":
        for key in ("worldMapVisual", "haloWorldMapVisual"):
            if value.get(key) is not None:
                validate_observer_map_visual(value.get(key))
        for key in OBSERVER_NARRATION_KEYS:
            narration = value.get(key)
            if narration is not None and (
                    not isinstance(narration, str) or not narration.strip()
                    or len(narration) > MAX_OBSERVER_NARRATION_CHARS):
                raise CornerRuntimeError(f"observer narration is invalid: {key}")
    return value


def _is_present(value) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return value is not None


def _missing_fields(container: dict, spec: CornerRuntimeSpec) -> list:
    return [key for key in spec.required_fields if not _is_present(container.get(key))]


def _verified_material(data: dict) -> dict:
    material = data.get("verifiedWebMaterial")
    if not isinstance(material, dict):
        raise CornerRuntimeError("corner fixture must retain verified web material")
    if "items" not in material:
        raise CornerRuntimeError("corner fixture must retain verified material items")
    return material


def load_corner_fixture(corner_id: str, root: Path | None = None) -> dict:
    path = fixture_path(corner_id, root)
    if not path.is_file():
        raise FileNotFoundError(f"missing corner fixture: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CornerRuntimeError("corner fixture must be a JSON object")
    if data.get("isSyntheticFixture") is not True:
        raise CornerRuntimeError("corner fixture must be marked as synthetic")
    spec = _resolve_spec(data, corner_id)
    container = _container(data, spec)
    missing = _missing_fields(container, spec)
    if missing:
        raise CornerRuntimeError(
            f"corner fixture is missing required runtime sections: {missing}"
        )
    # Keep citation URLs first-class in the rendered payload.  If one is
    # removed the runtime fails instead of silently dropping it.
    if not isinstance(container.get("primarySources"), list) or not container["primarySources"]:
        raise CornerRuntimeError("corner fixture must retain primary sources")
    if container.get("citationKeepUrl") is not True:
        raise CornerRuntimeError("corner fixture must retain citation URLs")
    _verified_material(data)
    return data


def citation_urls(data: dict, corner_id: str | None = None) -> tuple:
    """Ordered, de-duplicated citation URLs retained by the fixture."""

    spec = _resolve_spec(data, corner_id)
    container = _container(data, spec)
    material = _verified_material(data)
    raw = [container.get("url")]
    primary = container.get("primarySources")
    if isinstance(primary, list):
        raw.extend(primary)
    for item in material.get("items", []):
        if isinstance(item, dict):
            raw.append(item.get("url"))
    urls = []
    for url in raw:
        if isinstance(url, str) and url and url not in urls:
            urls.append(url)
    if not urls:
        raise CornerRuntimeError("corner overlay requires citation URLs")
    return tuple(urls)


def _labels(data: dict, spec: CornerRuntimeSpec) -> tuple:
    if spec.labels is None:
        container = _container(data, spec)
        labels = container.get("segmentLabels")
    else:
        labels = list(spec.labels)
    if not isinstance(labels, (list, tuple)) or not labels:
        raise CornerRuntimeError("corner overlay requires explicit segment labels")
    if not all(isinstance(label, str) and label for label in labels):
        raise CornerRuntimeError("corner overlay requires explicit segment labels")
    return tuple(labels)


def build_draft(data: dict, corner_id: str | None = None) -> tuple:
    """The structured draft: one ordered record per design-doc section."""

    spec = _resolve_spec(data, corner_id)
    container = _container(data, spec)
    if len(spec.sections) > MAX_PROGRESS_FRAMES:
        raise CornerRuntimeError("corner declares too many overlay sections")
    draft = []
    for order, section in enumerate(spec.sections, start=1):
        text = container.get(section.key)
        if not _is_present(text):
            raise CornerRuntimeError(
                f"corner draft is missing required section: {section.key}"
            )
        draft.append(
            {
                "order": order,
                "key": section.key,
                "label": section.label,
                "heading": section.heading,
                "text": text,
            }
        )
    return tuple(draft)


def _caveats(data: dict, spec: CornerRuntimeSpec) -> dict:
    container = _container(data, spec)
    caveats = {}
    for key in spec.caveat_keys:
        value = container.get(key)
        if _is_present(value):
            caveats[key] = value
    if not caveats:
        raise CornerRuntimeError("corner overlay requires retained caveats")
    return caveats


def _byline_text(value, key: str, *, maximum: int = 48) -> str:
    """One bounded printable metadata phrase for the research-paper byline."""

    if not isinstance(value, str) or not value.strip() or len(value) > 1600:
        raise CornerRuntimeError(f"research-paper byline metadata is invalid: {key}")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise CornerRuntimeError(f"research-paper byline metadata is invalid: {key}")
    text = " ".join(value.split())
    return text if len(text) <= maximum else text[:maximum - 1].rstrip() + "…"


def _byline_list(container: dict, key: str, plural: str, *, shown: int) -> str:
    values = container.get(key)
    if (not isinstance(values, list) or not values or len(values) > 8
            or any(not isinstance(item, str) for item in values)):
        raise CornerRuntimeError(f"research-paper byline metadata is invalid: {key}")
    validated = [_byline_text(item, key) for item in values]
    parts = validated[:shown]
    if len(values) > shown:
        parts.append(f"ほか{len(values) - shown}{plural}")
    return "・".join(parts)


def _research_paper_byline(container: dict) -> str:
    """Compact visual provenance for a paper without adding a spoken chapter.

    Authors, affiliations, field, publication date and review status are
    generated required metadata but were previously absent from the broadcast
    surface.  They are shown only as a bounded start-frame byline: narration
    keeps the 30-second summary instead of spending time on metadata.
    """

    authors = _byline_list(container, "authors", "名", shown=3)
    affiliations = _byline_list(container, "affiliations", "機関", shown=2)
    field = _byline_text(container.get("field"), "field", maximum=48)
    published = _byline_text(container.get("publishedAt"), "publishedAt", maximum=24)
    review = _byline_text(container.get("reviewStatus"), "reviewStatus", maximum=24)
    review_label = {
        "preprint": "プレプリント",
        "peer-reviewed": "査読済み",
        "unknown": "査読状態不明",
    }.get(review, review)
    return f"著者: {authors} / 所属: {affiliations} / 分野: {field} / 公開: {published} / {review_label}"


def render_overlay(data: dict, corner_id: str | None = None) -> dict:
    """Render the overlay payload for one corner fixture."""

    spec = _resolve_spec(data, corner_id)
    container = _container(data, spec)
    draft = build_draft(data, spec.corner_id)
    labels = _labels(data, spec)
    urls = citation_urls(data, spec.corner_id)

    overlay = {
        "corner": spec.corner_id,
        "title": container[spec.title_key],
        "isSynthetic": True,
        "question": container[spec.question_key],
        "summary": container.get(spec.summary_key),
        "sections": [dict(record) for record in draft],
        "segmentLabels": list(labels),
        "citationUrls": list(urls),
        "caveats": _caveats(data, spec),
        "limits": container.get("limitations"),
        "uncertainty": container.get("uncertainty"),
        "figureOrDiagram": container.get("figureOrDiagram"),
    }
    if spec.corner_id == "geography-world":
        overlay["mapSpec"] = validate_map_spec(container.get("mapSpec"))
    if spec.corner_id == "research-paper":
        overlay["paperByline"] = _research_paper_byline(container)
    return overlay


def progress_frames(data: dict, corner_id: str | None = None) -> tuple:
    """The bounded start -> section -> end frame sequence for one corner."""

    spec = _resolve_spec(data, corner_id)
    container = _container(data, spec)
    overlay = render_overlay(data, spec.corner_id)
    draft = overlay["sections"]
    total = len(draft) + 2
    if total > MAX_PROGRESS_FRAMES:
        raise CornerRuntimeError("corner progression exceeds the bounded frame budget")
    caveat_text = " / ".join(str(value) for value in overlay["caveats"].values())

    start_frame = {
        "index": 0,
        "total": total,
        "kind": "start",
        "key": "start",
        "label": "start",
        "heading": overlay["title"],
        "text": overlay["summary"],
        "citationUrls": list(overlay["citationUrls"]),
        "caveats": dict(overlay["caveats"]),
    }
    paper_byline = overlay.get("paperByline")
    if isinstance(paper_byline, str) and paper_byline:
        start_frame["byline"] = paper_byline
    summary_narration = container.get("summaryNarration")
    if isinstance(summary_narration, str) and summary_narration.strip():
        start_frame["narration"] = summary_narration
    frames = [start_frame]
    for record in draft:
        frame = {
            "index": record["order"],
            "total": total,
            "kind": "section",
            "key": record["key"],
            "label": record["label"],
            "heading": record["heading"],
            "text": record["text"],
        }
        narration = container.get(f"{record['key']}Narration")
        if isinstance(narration, str) and narration.strip():
            frame["narration"] = narration
        frames.append(frame)
    end_frame = {
        "index": total - 1,
        "total": total,
        "kind": "end",
        "key": "end",
        "label": "end",
        "heading": overlay["title"],
        "text": caveat_text,
        "citationUrls": list(overlay["citationUrls"]),
        "caveats": dict(overlay["caveats"]),
    }
    end_narration = container.get("endNarration")
    if isinstance(end_narration, str) and end_narration.strip():
        end_frame["narration"] = end_narration
    frames.append(end_frame)
    return tuple(frames)


def status_overlay_entry(data: dict, corner_id: str | None = None) -> dict:
    """The single status-overlay record a scheduler shows while the corner runs.

    The entry and the content frames are derived from the same fixture, so the
    start/end indices and the citation list stay aligned with what the overlay
    is showing.
    """

    spec = _resolve_spec(data, corner_id)
    frames = progress_frames(data, spec.corner_id)
    return {
        "corner": spec.corner_id,
        "title": frames[0]["heading"],
        "isSynthetic": True,
        "totalFrames": len(frames),
        "startIndex": frames[0]["index"],
        "endIndex": frames[-1]["index"],
        "startKind": frames[0]["kind"],
        "endKind": frames[-1]["kind"],
        "citationUrls": list(frames[0]["citationUrls"]),
        "caveatKeys": sorted(frames[-1]["caveats"]),
    }


def validate_status(data: dict, frames=None, corner_id: str | None = None) -> dict:
    """Re-check that the frame sequence and the status entry agree.

    ``frames`` is accepted so an integration point can re-validate the exact
    sequence it is about to show (for example after a renderer or persistence
    step mutated it) instead of trusting a re-derivation.
    """

    spec = _resolve_spec(data, corner_id)
    entry = status_overlay_entry(data, spec.corner_id)
    if frames is None:
        frames = progress_frames(data, spec.corner_id)
    else:
        frames = tuple(frames)
    if not frames:
        raise CornerRuntimeError("corner progression has no frames")
    # Re-derive the canonical frame sequence from the same data/spec and
    # require an exact match: a mutated sequence (swapped chapter, emptied
    # caveat value/text, ...) must not be accepted as valid.
    canonical = progress_frames(data, spec.corner_id)
    if frames != canonical:
        raise CornerRuntimeError("corner frames do not match the validated progression")
    if len(frames) != entry["totalFrames"]:
        raise CornerRuntimeError("corner frames do not match the status overlay length")
    if [frame.get("index") for frame in frames] != list(range(len(frames))):
        raise CornerRuntimeError("corner frames are not a contiguous bounded sequence")
    if any(len(frame.get("citationUrls") or ()) == 0 for frame in (frames[0], frames[-1])):
        raise CornerRuntimeError("corner overlay requires citation URLs")
    if frames[0].get("citationUrls") != frames[-1].get("citationUrls"):
        raise CornerRuntimeError("corner citation URLs are not persisted to the end frame")
    if list(frames[0]["citationUrls"]) != entry["citationUrls"]:
        raise CornerRuntimeError("corner frames and status overlay cite different URLs")
    if frames[0].get("kind") != "start" or frames[-1].get("kind") != "end":
        raise CornerRuntimeError("corner progression must start and end with its own frames")
    if frames[0]["index"] != entry["startIndex"] or frames[-1]["index"] != entry["endIndex"]:
        raise CornerRuntimeError("corner start/end indices do not match the status overlay")
    if not frames[-1].get("caveats"):
        raise CornerRuntimeError("corner end frame must retain the caveats")
    if sorted(frames[-1]["caveats"]) != entry["caveatKeys"]:
        raise CornerRuntimeError("corner caveats do not match the status overlay")
    return entry


# ---------------------------------------------------------------------------
# Theme candidate management (「構造と原理」 corner: issue #1707)
#
# A small, passive data layer: load the fixed theme-candidate list, enumerate
# candidates, and select one as ``本日のテーマ`` (today's theme).  No network,
# no LLM, no clock, no writes outside the process.  A production scheduler or
# WebUI can call these behind its own gates to pick the theme shown by the
# engineering corner each day.
# ---------------------------------------------------------------------------

def theme_candidate_path(corner_id: str = "engineering", root: Path | None = None) -> Path:
    root = root or repo_root()
    spec = spec_for(corner_id)
    # theme_candidates.json sits alongside the corner's fixed fixture.
    parts = list(spec.fixture_parts[:-1]) + ["theme_candidates.json"]
    return root.joinpath(*parts)


def load_theme_candidates(corner_id: str = "engineering", root: Path | None = None) -> dict:
    """Load the fixed theme-candidate list and validate its envelope.

    Returns the parsed JSON object with a ``candidates`` list.  Each candidate
    carries ``id``, ``title``, ``domain``, ``description`` and an optional
    ``fixtureId`` referencing the fixed fixture that supplies its draft data.
    """
    path = theme_candidate_path(corner_id, root)
    if not path.is_file():
        raise FileNotFoundError(f"missing theme candidate list: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise CornerRuntimeError("theme candidate list must be a JSON object")
    if data.get("isSyntheticFixture") is not True:
        raise CornerRuntimeError("theme candidate list must be marked as synthetic")
    if data.get("corner") != corner_id:
        raise CornerRuntimeError(
            f"theme candidate list corner {data.get('corner')!r} does not match {corner_id!r}"
        )
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise CornerRuntimeError("theme candidate list must contain at least one candidate")
    seen: set[str] = set()
    for cand in candidates:
        if not isinstance(cand, dict):
            raise CornerRuntimeError("each theme candidate must be an object")
        cid = cand.get("id")
        if not isinstance(cid, str) or not cid or cid in seen:
            raise CornerRuntimeError("each theme candidate needs a unique non-empty id")
        seen.add(cid)
        for key in ("title", "domain", "description"):
            if not isinstance(cand.get(key), str) or not cand.get(key).strip():
                raise CornerRuntimeError(f"theme candidate {cid!r} needs non-empty {key}")
    return data


def list_theme_candidates(corner_id: str = "engineering", root: Path | None = None) -> list[dict]:
    """Return a copy of the theme-candidate summaries (id, title, domain, description)."""
    data = load_theme_candidates(corner_id, root)
    return [
        {
            "id": cand["id"],
            "title": cand["title"],
            "domain": cand["domain"],
            "description": cand["description"],
            "fixtureId": cand.get("fixtureId"),
        }
        for cand in data["candidates"]
    ]


def select_theme(candidate_id: str, corner_id: str = "engineering", root: Path | None = None) -> dict:
    """Select one theme candidate by id and return its full record.

    Raises ``CornerRuntimeError`` when the id is unknown.  The caller then
    resolves the candidate's ``fixtureId`` (if any) through ``load_corner_fixture``
    to obtain the draft data for the selected theme.
    """
    if not isinstance(candidate_id, str) or not candidate_id:
        raise CornerRuntimeError("theme candidate id must be a non-empty string")
    data = load_theme_candidates(corner_id, root)
    for cand in data["candidates"]:
        if cand.get("id") == candidate_id:
            return dict(cand)
    raise CornerRuntimeError(f"unknown theme candidate id: {candidate_id!r}")
