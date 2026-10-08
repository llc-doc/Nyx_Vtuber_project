"""Character-owned identity and event-derived cognition projections."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import json
from typing import Any, Iterable

from .stage_runtime import StageEvent


def _strings(value: Any, *, limit: int = 16) -> tuple[str, ...]:
    if isinstance(value, str):
        values: Iterable[Any] = (value,)
    elif isinstance(value, (list, tuple)):
        values = value
    else:
        values = ()
    result: list[str] = []
    for item in values:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return tuple(result)


@dataclass(frozen=True)
class CharacterConstitution:
    """Stable identity constraints that a single live turn cannot rewrite."""

    profile_id: str
    identity: str
    worldview: str = ""
    values: tuple[str, ...] = ()
    long_term_desires: tuple[str, ...] = ()
    interests: tuple[str, ...] = ()
    aversions: tuple[str, ...] = ()
    contradictions: tuple[str, ...] = ()
    humor: str = ""
    relationship_principles: tuple[str, ...] = ()
    knowledge_boundaries: tuple[str, ...] = ()
    evolution_rules: tuple[str, ...] = ()
    version: int = 1

    @classmethod
    def from_mapping(
        cls,
        mapping: dict[str, Any] | None,
        *,
        profile_id: str,
        fallback_prompt: str = "",
    ) -> "CharacterConstitution":
        data = mapping if isinstance(mapping, dict) else {}
        identity = str(data.get("identity", "")).strip() or str(fallback_prompt).strip()
        if not identity:
            identity = "Nyx 是一名诚实区分已知、未知和正在学习内容的 AI VTuber。"
        return cls(
            profile_id=str(profile_id).strip() or "default",
            identity=identity,
            worldview=str(data.get("worldview", "")).strip(),
            values=_strings(data.get("values")),
            long_term_desires=_strings(data.get("long_term_desires")),
            interests=_strings(data.get("interests")),
            aversions=_strings(data.get("aversions")),
            contradictions=_strings(data.get("contradictions")),
            humor=str(data.get("humor", "")).strip(),
            relationship_principles=_strings(data.get("relationship_principles")),
            knowledge_boundaries=_strings(data.get("knowledge_boundaries")),
            evolution_rules=_strings(data.get("evolution_rules")),
            version=max(1, int(data.get("version", 1))),
        )

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(asdict(self), ensure_ascii=False))

    def prompt_block(self) -> str:
        sections: list[str] = [f"身份：{self.identity}"]
        scalar = (("世界观", self.worldview), ("幽默方式", self.humor))
        sections.extend(f"{label}：{value}" for label, value in scalar if value)
        lists = (
            ("价值倾向", self.values),
            ("长期欲望", self.long_term_desires),
            ("持续兴趣", self.interests),
            ("厌恶", self.aversions),
            ("内在矛盾", self.contradictions),
            ("关系原则", self.relationship_principles),
            ("知识边界", self.knowledge_boundaries),
            ("自我演化规则", self.evolution_rules),
        )
        sections.extend(f"{label}：{'；'.join(values)}" for label, values in lists if values)
        return "\n".join(sections)


@dataclass(frozen=True)
class SelfBelief:
    belief_id: str
    kind: str
    statement: str
    confidence: float
    evidence: tuple[str, ...]
    first_revision: int
    last_revision: int
    status: str = "active"


@dataclass(frozen=True)
class EvolvingSelfModel:
    """Slow, evidence-bound preferences projected from accepted events."""

    beliefs: tuple[SelfBelief, ...] = ()
    revision: int = 0

    @property
    def interests(self) -> tuple[str, ...]:
        return tuple(
            belief.statement
            for belief in self.beliefs
            if belief.kind == "interest" and belief.status == "active"
        )

    @property
    def attitudes(self) -> tuple[str, ...]:
        return tuple(
            belief.statement
            for belief in self.beliefs
            if belief.kind == "attitude" and belief.status == "active"
        )

    @property
    def open_questions(self) -> tuple[str, ...]:
        return tuple(
            belief.statement
            for belief in self.beliefs
            if belief.kind == "question" and belief.status == "active"
        )

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps({
            "revision": self.revision,
            "interests": list(self.interests),
            "attitudes": list(self.attitudes),
            "open_questions": list(self.open_questions),
            "beliefs": [asdict(belief) for belief in self.beliefs],
        }, ensure_ascii=False))

    def apply(self, event: StageEvent, revision: int) -> "EvolvingSelfModel":
        if event.kind not in {"nyx.self.updated", "nyx.self.retracted"}:
            return replace(self, revision=revision)
        payload = event.payload
        belief_id = str(payload.get("belief_id", event.event_id)).strip()
        current = {belief.belief_id: belief for belief in self.beliefs}
        if event.kind == "nyx.self.retracted":
            belief = current.get(belief_id)
            if belief is not None:
                current[belief_id] = replace(
                    belief,
                    status="retracted",
                    last_revision=revision,
                )
        else:
            statement = str(payload.get("statement", "")).strip()
            if statement:
                previous = current.get(belief_id)
                current[belief_id] = SelfBelief(
                    belief_id=belief_id,
                    kind=str(payload.get("kind", "interest")).strip(),
                    statement=statement,
                    confidence=max(0.0, min(1.0, float(payload.get("confidence", 0.0)))),
                    evidence=_strings(payload.get("evidence"), limit=12),
                    first_revision=(previous.first_revision if previous else revision),
                    last_revision=revision,
                )
        beliefs = sorted(current.values(), key=lambda item: (item.first_revision, item.belief_id))
        return EvolvingSelfModel(tuple(beliefs[-32:]), revision)


@dataclass(frozen=True)
class TopicNode:
    topic_id: str
    topic: str
    origin: str
    why_nyx_cares: str
    stance: str
    possible_branches: tuple[str, ...]
    factual_anchors: tuple[str, ...]
    callback_plan: str
    status: str
    first_revision: int
    last_revision: int


@dataclass(frozen=True)
class TopicGraph:
    """Nyx-owned open topics, reconstructed from accepted stage events."""

    nodes: tuple[TopicNode, ...] = ()
    revision: int = 0

    @property
    def active(self) -> tuple[TopicNode, ...]:
        return tuple(node for node in self.nodes if node.status in {"active", "paused"})

    def to_dict(self, *, max_nodes: int = 8) -> dict[str, Any]:
        nodes = self.nodes[-max(1, int(max_nodes)):]
        return json.loads(json.dumps({
            "revision": self.revision,
            "nodes": [asdict(node) for node in nodes],
        }, ensure_ascii=False))

    def apply(self, event: StageEvent, revision: int) -> "TopicGraph":
        current = {node.topic_id: node for node in self.nodes}
        if event.kind == "show.beat.completed":
            payload = event.payload
            topic = str(payload.get("topic", "")).strip()
            if topic:
                replaced_id = str(payload.get("replaced_segment_id", "")).strip()
                if replaced_id in current:
                    current[replaced_id] = replace(
                        current[replaced_id],
                        status="abandoned",
                        last_revision=revision,
                    )
                topic_id = str(payload.get("segment_id", "") or event.correlation_id or event.event_id)
                previous = current.get(topic_id)
                current[topic_id] = TopicNode(
                    topic_id=topic_id,
                    topic=topic,
                    origin=str(payload.get("origin", "")).strip(),
                    why_nyx_cares=str(payload.get("why_nyx_cares", "")).strip(),
                    stance=str(payload.get("stance", "")).strip(),
                    possible_branches=_strings(payload.get("possible_branches"), limit=6),
                    factual_anchors=_strings(payload.get("factual_anchors"), limit=8),
                    callback_plan=str(payload.get("callback_plan", "")).strip(),
                    status="active",
                    first_revision=previous.first_revision if previous else revision,
                    last_revision=revision,
                )
        elif event.kind == "show.segment.completed":
            target_id = str(event.payload.get("segment_id", "")).strip()
            if target_id in current:
                current[target_id] = replace(
                    current[target_id],
                    status="resolved",
                    last_revision=revision,
                )
        elif event.kind in {"topic.resolved", "topic.abandoned", "topic.paused"}:
            target_id = str(event.payload.get("topic_id", "")).strip()
            target_text = str(event.payload.get("topic", "")).strip()
            status = event.kind.split(".", 1)[1]
            for topic_id, node in list(current.items()):
                if (target_id and topic_id == target_id) or (target_text and node.topic == target_text):
                    current[topic_id] = replace(node, status=status, last_revision=revision)
        nodes = sorted(current.values(), key=lambda item: (item.first_revision, item.topic_id))
        return TopicGraph(tuple(nodes[-32:]), revision)


@dataclass(frozen=True)
class CognitionProjection:
    self_model: EvolvingSelfModel = field(default_factory=EvolvingSelfModel)
    topic_graph: TopicGraph = field(default_factory=TopicGraph)

    @classmethod
    def from_events(
        cls,
        events: Iterable[tuple[StageEvent, int]],
    ) -> "CognitionProjection":
        self_model = EvolvingSelfModel()
        topic_graph = TopicGraph()
        for event, revision in events:
            self_model = self_model.apply(event, revision)
            topic_graph = topic_graph.apply(event, revision)
        return cls(self_model=self_model, topic_graph=topic_graph)
