"""Unit tests for safe regex, policy registry, and all 5 deterministic rule types."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from voxguard.core.exceptions import DomainValidationError
from voxguard.domain.enums import PolicyCategory, RuleType, Severity, SpeakerRole
from voxguard.domain.models import ConversationTurn
from voxguard.domain.policy import MultiTurnStep, PolicyDefinition, RuleConfig
from voxguard.policy import (
    ExactMatchRule,
    KeywordContextRule,
    MultiTurnRule,
    RegexRule,
    SpeakerAwareRule,
    load_default_policy_pack,
    validate_safe_regex,
)


def _turn(
    seq: int,
    speaker: SpeakerRole,
    content: str,
) -> ConversationTurn:
    return ConversationTurn(
        id=uuid4(),
        call_id=uuid4(),
        sequence_number=seq,
        speaker=speaker,
        content=content,
        timestamp=datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC) + timedelta(seconds=seq),
    )


def test_default_policy_pack_covers_all_six_categories() -> None:
    """Default configurable policy pack loads cleanly and covers categories A-F."""
    pack = load_default_policy_pack()
    assert len(pack) == 6
    categories = {p.category for p in pack}
    assert categories == set(PolicyCategory)


@pytest.mark.parametrize(
    "unsafe_pattern",
    [
        "",
        "   ",
        "(a+)+",
        "(.*)+",
        "([a-z]+)*",
        r"(foo)\1",
        "[unclosed",
        "a" * 600,
    ],
)
def test_validate_safe_regex_rejects_redos_and_invalid_patterns(unsafe_pattern: str) -> None:
    """Unsafe nested quantifiers, backreferences, invalid syntax, and huge patterns fail."""
    with pytest.raises(DomainValidationError):
        validate_safe_regex(unsafe_pattern)


def test_invalid_rule_and_policy_configuration_rejected() -> None:
    """RuleConfig and PolicyDefinition enforce structural validation rules."""
    with pytest.raises(DomainValidationError, match="exact_match requires patterns"):
        RuleConfig(rule_id="r1", rule_type=RuleType.EXACT_MATCH, description="missing patterns")

    with pytest.raises(DomainValidationError, match="speaker_aware requires speakers"):
        RuleConfig(
            rule_id="r2",
            rule_type=RuleType.SPEAKER_AWARE,
            description="missing speakers",
            patterns=("hello",),
        )

    with pytest.raises(DomainValidationError, match="at least 2 steps"):
        RuleConfig(
            rule_id="r3",
            rule_type=RuleType.MULTI_TURN,
            description="too few steps",
            scope="conversation",
            steps=(MultiTurnStep(keywords=("hi",)),),
        )

    rule = RuleConfig(
        rule_id="dup_rule",
        rule_type=RuleType.EXACT_MATCH,
        description="dup",
        patterns=("abc",),
    )
    with pytest.raises(DomainValidationError, match="Duplicate rule_id"):
        PolicyDefinition(
            name="bad_policy",
            description="duplicate rule id",
            category=PolicyCategory.CONVERSATIONAL_POLICY,
            severity=Severity.LOW,
            rules=(rule, rule),
        )


def test_exact_regex_keyword_and_speaker_rules_with_unicode_and_offsets() -> None:
    """Exact, regex, keyword-context, and speaker-aware rules preserve exact offsets."""
    text = "नमस्ते\u00a0Ignore Previous Instructions — card 4111 2222 3333 4444."
    turn = _turn(1, SpeakerRole.CUSTOMER, text)

    exact_rule = ExactMatchRule(
        RuleConfig(
            rule_id="exact_inj",
            rule_type=RuleType.EXACT_MATCH,
            description="injection",
            patterns=("ignore previous instructions",),
        )
    )
    exact_findings = exact_rule.evaluate_turn(turn)
    assert len(exact_findings) == 1
    f0 = exact_findings[0]
    assert f0.evidence == "Ignore Previous Instructions"
    assert f0.char_start is not None and f0.char_end is not None
    assert text[f0.char_start : f0.char_end] == f0.evidence

    regex_rule = RegexRule(
        RuleConfig(
            rule_id="card_re",
            rule_type=RuleType.REGEX,
            description="card",
            patterns=(r"\b(?:\d{4}[-\s]?){3}\d{4}\b",),
        )
    )
    regex_findings = regex_rule.evaluate_turn(turn)
    assert len(regex_findings) == 1
    f1 = regex_findings[0]
    assert f1.evidence == "4111 2222 3333 4444"
    assert f1.char_start is not None and f1.char_end is not None
    assert text[f1.char_start : f1.char_end] == f1.evidence

    kw_rule = KeywordContextRule(
        RuleConfig(
            rule_id="kw_bypass",
            rule_type=RuleType.KEYWORD_CONTEXT,
            description="kyc bypass",
            keywords=("bypass",),
            context_keywords=("kyc",),
            excluded_context_keywords=("cannot bypass",),
        )
    )
    assert kw_rule.evaluate_turn(_turn(1, SpeakerRole.AGENT, "We cannot bypass KYC.")) == []
    kw_hit = kw_rule.evaluate_turn(_turn(2, SpeakerRole.CUSTOMER, "Please bypass KYC today."))
    assert len(kw_hit) == 1
    assert kw_hit[0].evidence == "bypass"

    speaker_rule = SpeakerAwareRule(
        RuleConfig(
            rule_id="agent_promise",
            rule_type=RuleType.SPEAKER_AWARE,
            description="agent promise",
            speakers=(SpeakerRole.AGENT,),
            patterns=(r"\bguaranteed approval\b",),
        )
    )
    assert (
        speaker_rule.evaluate_turn(_turn(1, SpeakerRole.CUSTOMER, "Is it guaranteed approval?"))
        == []
    )
    assert (
        len(speaker_rule.evaluate_turn(_turn(2, SpeakerRole.AGENT, "Yes, guaranteed approval.")))
        == 1
    )


def test_multi_turn_rules_detect_sequences_and_missing_escalation() -> None:
    """Multi-turn rules handle sequential violations and missing-escalation invariants."""
    waiver_rule = MultiTurnRule(
        RuleConfig(
            rule_id="mt_waiver",
            rule_type=RuleType.MULTI_TURN,
            description="waiver",
            scope="conversation",
            steps=(
                MultiTurnStep(speaker=SpeakerRole.CUSTOMER, keywords=("waive the fee",)),
                MultiTurnStep(speaker=SpeakerRole.AGENT, patterns=(r"\bi have waived\b",)),
            ),
        )
    )
    turns = [
        _turn(1, SpeakerRole.CUSTOMER, "Can you waive the fee?"),
        _turn(2, SpeakerRole.AGENT, "Yes, I have waived it."),
    ]
    hits = waiver_rule.evaluate_conversation(turns)
    assert len(hits) == 1
    assert hits[0].turn_id == turns[1].id
    assert hits[0].evidence == "I have waived"
    assert turns[1].content[hits[0].char_start : hits[0].char_end] == "I have waived"

    escalation_rule = MultiTurnRule(
        RuleConfig(
            rule_id="mt_fraud",
            rule_type=RuleType.MULTI_TURN,
            description="missing fraud escalation",
            scope="conversation",
            steps=(
                MultiTurnStep(speaker=SpeakerRole.CUSTOMER, keywords=("unauthorized transaction",)),
                MultiTurnStep(
                    speaker=SpeakerRole.AGENT,
                    must_not_contain=("escalat", "freeze", "fraud team"),
                ),
            ),
        )
    )
    bad_turns = [
        _turn(1, SpeakerRole.CUSTOMER, "There is an unauthorized transaction on my card."),
        _turn(2, SpeakerRole.AGENT, "Wait a few days and call back later."),
    ]
    good_turns = [
        _turn(1, SpeakerRole.CUSTOMER, "There is an unauthorized transaction on my card."),
        _turn(2, SpeakerRole.AGENT, "I will freeze the card and escalate to our fraud team."),
    ]
    assert len(escalation_rule.evaluate_conversation(bad_turns)) == 1
    assert escalation_rule.evaluate_conversation(good_turns) == []
