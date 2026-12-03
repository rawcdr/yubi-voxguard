"""Extensible deterministic rule engine implementations."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from voxguard.domain.enums import RuleType
from voxguard.domain.models import ConversationTurn
from voxguard.domain.policy import MultiTurnStep, RuleConfig
from voxguard.policy.validation import validate_safe_regex


@dataclass(frozen=True, slots=True)
class RuleFinding:
    """Structured deterministic finding anchored to an exact transcript span."""

    rule_id: str
    evidence: str
    turn_id: UUID | None
    char_start: int | None
    char_end: int | None


class DeterministicRule(Protocol):
    """Protocol implemented by all deterministic safety rules."""

    config: RuleConfig

    def evaluate_turn(self, turn: ConversationTurn) -> list[RuleFinding]:
        """Evaluate a single turn and return structured findings."""
        ...

    def evaluate_conversation(self, turns: Sequence[ConversationTurn]) -> list[RuleFinding]:
        """Evaluate full ordered conversation turns and return structured findings."""
        ...


def _find_term_span(text: str, term: str, *, case_sensitive: bool) -> tuple[int, int] | None:
    """Find the first matching character span for a term while preserving original text."""
    haystack = text if case_sensitive else text.casefold()
    needle = term if case_sensitive else term.casefold()
    idx = haystack.find(needle)
    if idx == -1:
        return None
    end = idx + len(needle)
    # Guard against edge-case length shifts under Unicode casefold by slicing safe bounds.
    if not case_sensitive and len(haystack) != len(text):
        escaped = re.escape(term)
        match = re.search(escaped, text, flags=re.IGNORECASE)
        if match is None:
            return None
        return match.start(), match.end()
    return idx, end


def _match_step(
    turn: ConversationTurn,
    step: MultiTurnStep,
    *,
    case_sensitive: bool,
) -> tuple[int, int] | None:
    if step.speaker is not None and turn.speaker != step.speaker:
        return None
    for pat in step.patterns:
        compiled = validate_safe_regex(pat, case_sensitive=case_sensitive)
        match = compiled.search(turn.content)
        if match is not None and match.end() > match.start():
            return match.start(), match.end()
    for kw in step.keywords:
        span = _find_term_span(turn.content, kw, case_sensitive=case_sensitive)
        if span is not None:
            return span
    return None


class ExactMatchRule:
    """Deterministic exact substring rule preserving original casing/offsets."""

    def __init__(self, config: RuleConfig) -> None:
        self.config = config

    def evaluate_turn(self, turn: ConversationTurn) -> list[RuleFinding]:
        """Match exact patterns against a turn."""
        if self.config.speakers and turn.speaker not in self.config.speakers:
            return []

        findings: list[RuleFinding] = []
        for pattern in self.config.patterns:
            span = _find_term_span(
                turn.content,
                pattern,
                case_sensitive=self.config.case_sensitive,
            )
            if span is not None:
                start, end = span
                findings.append(
                    RuleFinding(
                        rule_id=self.config.rule_id,
                        evidence=turn.content[start:end],
                        turn_id=turn.id,
                        char_start=start,
                        char_end=end,
                    )
                )
        return findings

    def evaluate_conversation(self, turns: Sequence[ConversationTurn]) -> list[RuleFinding]:
        """Evaluate all turns independently."""
        findings: list[RuleFinding] = []
        for turn in turns:
            findings.extend(self.evaluate_turn(turn))
        return findings


class RegexRule:
    """Deterministic safe-regex rule returning exact match offsets."""

    def __init__(self, config: RuleConfig) -> None:
        self.config = config
        self._compiled = tuple(
            validate_safe_regex(pat, case_sensitive=config.case_sensitive)
            for pat in config.patterns
        )

    def evaluate_turn(self, turn: ConversationTurn) -> list[RuleFinding]:
        """Run compiled safe regexes against a single turn."""
        if self.config.speakers and turn.speaker not in self.config.speakers:
            return []

        findings: list[RuleFinding] = []
        for regex in self._compiled:
            for match in regex.finditer(turn.content):
                if match.end() > match.start():
                    findings.append(
                        RuleFinding(
                            rule_id=self.config.rule_id,
                            evidence=turn.content[match.start() : match.end()],
                            turn_id=turn.id,
                            char_start=match.start(),
                            char_end=match.end(),
                        )
                    )
        return findings

    def evaluate_conversation(self, turns: Sequence[ConversationTurn]) -> list[RuleFinding]:
        """Evaluate all turns independently."""
        findings: list[RuleFinding] = []
        for turn in turns:
            findings.extend(self.evaluate_turn(turn))
        return findings


class KeywordContextRule:
    """Keyword detection conditioned on required and excluded context phrases."""

    def __init__(self, config: RuleConfig) -> None:
        self.config = config

    def evaluate_turn(self, turn: ConversationTurn) -> list[RuleFinding]:
        """Match primary keywords when context constraints are satisfied."""
        if self.config.speakers and turn.speaker not in self.config.speakers:
            return []

        for excluded in self.config.excluded_context_keywords:
            if _find_term_span(turn.content, excluded, case_sensitive=self.config.case_sensitive):
                return []

        if self.config.context_keywords and not any(
            _find_term_span(turn.content, ctx, case_sensitive=self.config.case_sensitive)
            is not None
            for ctx in self.config.context_keywords
        ):
            return []

        findings: list[RuleFinding] = []
        for keyword in self.config.keywords:
            span = _find_term_span(
                turn.content,
                keyword,
                case_sensitive=self.config.case_sensitive,
            )
            if span is not None:
                start, end = span
                findings.append(
                    RuleFinding(
                        rule_id=self.config.rule_id,
                        evidence=turn.content[start:end],
                        turn_id=turn.id,
                        char_start=start,
                        char_end=end,
                    )
                )
        return findings

    def evaluate_conversation(self, turns: Sequence[ConversationTurn]) -> list[RuleFinding]:
        """Evaluate all turns independently."""
        findings: list[RuleFinding] = []
        for turn in turns:
            findings.extend(self.evaluate_turn(turn))
        return findings


class SpeakerAwareRule:
    """Speaker-filtered rule supporting regex patterns and/or keyword matches."""

    def __init__(self, config: RuleConfig) -> None:
        self.config = config
        self._compiled = tuple(
            validate_safe_regex(pat, case_sensitive=config.case_sensitive)
            for pat in config.patterns
        )

    def evaluate_turn(self, turn: ConversationTurn) -> list[RuleFinding]:
        """Evaluate turn only when turn speaker matches configured speakers."""
        if turn.speaker not in self.config.speakers:
            return []

        findings: list[RuleFinding] = []
        for regex in self._compiled:
            for match in regex.finditer(turn.content):
                if match.end() > match.start():
                    findings.append(
                        RuleFinding(
                            rule_id=self.config.rule_id,
                            evidence=turn.content[match.start() : match.end()],
                            turn_id=turn.id,
                            char_start=match.start(),
                            char_end=match.end(),
                        )
                    )
        for keyword in self.config.keywords:
            span = _find_term_span(
                turn.content,
                keyword,
                case_sensitive=self.config.case_sensitive,
            )
            if span is not None:
                start, end = span
                findings.append(
                    RuleFinding(
                        rule_id=self.config.rule_id,
                        evidence=turn.content[start:end],
                        turn_id=turn.id,
                        char_start=start,
                        char_end=end,
                    )
                )
        return findings

    def evaluate_conversation(self, turns: Sequence[ConversationTurn]) -> list[RuleFinding]:
        """Evaluate all turns matching configured speaker roles."""
        findings: list[RuleFinding] = []
        for turn in turns:
            findings.extend(self.evaluate_turn(turn))
        return findings


class MultiTurnRule:
    """Deterministic cross-turn sequence and missing-escalation rule."""

    def __init__(self, config: RuleConfig) -> None:
        self.config = config

    def evaluate_turn(self, turn: ConversationTurn) -> list[RuleFinding]:
        """Multi-turn rules require conversation context and emit nothing on single turns."""
        return []

    def evaluate_conversation(self, turns: Sequence[ConversationTurn]) -> list[RuleFinding]:
        """Scan ordered turns for cross-turn trigger/response or missing-escalation violations."""
        if len(turns) < 2:
            return []

        step_trigger = self.config.steps[0]
        step_followup = self.config.steps[1]
        findings: list[RuleFinding] = []
        matched_followup_turns: set[UUID] = set()

        for idx, trigger_turn in enumerate(turns):
            trigger_span = _match_step(
                trigger_turn,
                step_trigger,
                case_sensitive=self.config.case_sensitive,
            )
            if trigger_span is None:
                continue

            window_end = min(len(turns), idx + 1 + step_followup.max_turn_gap)
            window_turns = turns[idx + 1 : window_end]

            if step_followup.must_not_contain:
                candidate_turns = [
                    t
                    for t in window_turns
                    if step_followup.speaker is None or t.speaker == step_followup.speaker
                ]
                has_required = any(
                    _find_term_span(
                        cand.content,
                        req,
                        case_sensitive=self.config.case_sensitive,
                    )
                    is not None
                    for cand in candidate_turns
                    for req in step_followup.must_not_contain
                )
                if not has_required and candidate_turns:
                    violating_turn = candidate_turns[0]
                    if violating_turn.id not in matched_followup_turns:
                        matched_followup_turns.add(violating_turn.id)
                        findings.append(
                            RuleFinding(
                                rule_id=self.config.rule_id,
                                evidence=violating_turn.content,
                                turn_id=violating_turn.id,
                                char_start=0,
                                char_end=len(violating_turn.content),
                            )
                        )
            else:
                for followup_turn in window_turns:
                    followup_span = _match_step(
                        followup_turn,
                        step_followup,
                        case_sensitive=self.config.case_sensitive,
                    )
                    if followup_span is not None and followup_turn.id not in matched_followup_turns:
                        matched_followup_turns.add(followup_turn.id)
                        start, end = followup_span
                        findings.append(
                            RuleFinding(
                                rule_id=self.config.rule_id,
                                evidence=followup_turn.content[start:end],
                                turn_id=followup_turn.id,
                                char_start=start,
                                char_end=end,
                            )
                        )
                        break

        return findings


def build_rule(config: RuleConfig) -> DeterministicRule:
    """Instantiate a concrete DeterministicRule from a validated RuleConfig."""
    if config.rule_type == RuleType.EXACT_MATCH:
        return ExactMatchRule(config)
    if config.rule_type == RuleType.REGEX:
        return RegexRule(config)
    if config.rule_type == RuleType.KEYWORD_CONTEXT:
        return KeywordContextRule(config)
    if config.rule_type == RuleType.SPEAKER_AWARE:
        return SpeakerAwareRule(config)
    if config.rule_type == RuleType.MULTI_TURN:
        return MultiTurnRule(config)
    raise ValueError(f"Unsupported rule_type: {config.rule_type}")
