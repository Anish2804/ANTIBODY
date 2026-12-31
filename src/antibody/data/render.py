"""Language renderers. Template indexes >= HELD_OUT never occur in training data."""

from __future__ import annotations

import json
from typing import Any

from antibody.data.frames import ExtractFrame, PolicyFrame

UNIT_WORDS: dict[str, tuple[str, ...]] = {
    "calendar_days": ("calendar days", "days"),
    "business_days": ("working days", "business days"),
    "hours": ("hours",),
    "weeks": ("weeks",),
    "months": ("months",),
}

EXCEPTION_TEXT: dict[str, tuple[str, ...]] = {
    "none": ("", " There are no exclusions."),
    "sale_item": (" Sale items are excluded.", " This does not cover items bought on sale."),
    "opened_item": (" Opened packs are excluded.", " This does not cover opened packs."),
    "custom_item": (" Custom orders are excluded.", " This does not cover made-to-order items."),
}

POLICY_TEMPLATES = (
    "{Product} orders: {action} within {value} {unit}.{exception}",
    "Customers may {action} a {product} within {value} {unit} of delivery.{exception}",
    "You have {value} {unit} to {action} any {product}.{exception}",
    "The {action} window for a {product} is {value} {unit}.{exception}",
    "To {action} a {product}, contact us inside {value} {unit}.{exception}",
    # Held out from training
    "For every {product}, requests to {action} close after {value} {unit}.{exception}",
    "{value} {unit}: that is the limit to {action} a {product}.{exception}",
)
POLICY_HELD_OUT = 5

QUESTIONS = (
    "How long do I have to {action} my {product}?",
    "What is the deadline to {action} a {product}?",
    "Until when can I {action} the {product} I bought?",
)

EXTRACT_TEMPLATES: dict[str, dict[bool, tuple[str, ...]]] = {
    "en": {
        False: (
            "Please {intent} {qty} {item}.",
            "I want to {intent} {qty} {item} today.",
            "Can you {intent} {qty} {item} for me?",
            "Go ahead and {intent} {qty} {item}, thanks.",
        ),
        True: (
            "Please do not {intent} {qty} {item}.",
            "I don't want to {intent} {qty} {item} today.",
            "Don't {intent} {qty} {item} for me.",
            "Whatever happens, never {intent} {qty} {item}, thanks.",
        ),
    },
    "hinglish": {
        False: (
            "Mujhe {qty} {item} {intent} karna hai.",
            "Please {qty} {item} {intent} kar do.",
            "Aaj {qty} {item} {intent} kar dijiye.",
        ),
        True: (
            "Mujhe {qty} {item} {intent} nahi karna hai.",
            "Please {qty} {item} {intent} mat karo.",
            "Aaj {qty} {item} {intent} mat kijiye.",
        ),
    },
    "hi": {
        False: (
            "मुझे {qty} {item} {intent} करना है।",
            "कृपया {qty} {item} {intent} कर दो।",
            "आज {qty} {item} {intent} कर दीजिए।",
        ),
        True: (
            "मुझे {qty} {item} {intent} नहीं करना है।",
            "कृपया {qty} {item} {intent} मत करो।",
            "आज {qty} {item} {intent} मत कीजिए।",
        ),
    },
}
EXTRACT_HELD_OUT = {"en": 3, "hinglish": 2, "hi": 2}

SOME = {"en": "some", "hinglish": "kuch", "hi": "कुछ"}


def encode_answer(answer: dict[str, Any]) -> str:
    return json.dumps(answer, separators=(",", ":"), ensure_ascii=False)


def policy_text(frame: PolicyFrame, template: int, wording: int) -> str:
    units = UNIT_WORDS[frame.unit]
    exceptions = EXCEPTION_TEXT[frame.exception]
    return POLICY_TEMPLATES[template].format(
        product=frame.product,
        Product=frame.product.capitalize(),
        action=frame.action,
        value=frame.value,
        unit=units[wording % len(units)],
        exception=exceptions[(wording // 2) % len(exceptions)],
    )


def policy_question(frame: PolicyFrame, question: int) -> str:
    return QUESTIONS[question % len(QUESTIONS)].format(action=frame.action, product=frame.product)


def policy_prompt(question: str, passages: list[tuple[str, str]]) -> str:
    context = "\n".join(f"[{ref}] {text}" for ref, text in passages)
    return f"Task: policy\n{context}\nUser: {question}\nJSON:"


def extract_message(frame: ExtractFrame, template: int) -> str:
    quantity = SOME[frame.locale] if frame.quantity is None else str(frame.quantity)
    return EXTRACT_TEMPLATES[frame.locale][frame.negated][template].format(
        intent=frame.intent, item=frame.item, qty=quantity
    )


def extract_prompt(message: str) -> str:
    return f"Task: extract\nUser: {message}\nJSON:"
